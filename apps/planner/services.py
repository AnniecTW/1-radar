"""My Week: the week's calendar, its suggestions and "Fill open spots".

What shows on the calendar:
- Events the user hosts, is going to, or is waitlisted for. They are read live and always show, so cancelling an
  RSVP takes the event off. They can't be removed here.
- Events the user planned (PlanItem). Planning isn't an RSVP.

Suggestions are ranked by the same scoring as "Recommended for you" (rank_events), without its 10-event cap,
category cap or impression logging. Saved and "Interested" events stay eligible.
"""
from dataclasses import dataclass, field
from datetime import datetime

from django.db import transaction
from django.db.models import QuerySet

from apps.attendance.models import CheckIn
from apps.discovery.recommendations import (
    build_profile, dismissed_event_ids, history_start, hosted_event_ids, rank_events, recent_dismissals,
    recommendation_reason,
)
from apps.discovery.selectors import get_campus_timezone, list_upcoming_events
from apps.engagement.models import EventSave
from apps.events.models import Event
from apps.rsvps.models import RSVP

from .models import PlanItem, PlannerPreference
from .week import Week, fits_free_time, free_hours, hours_between, overlaps, week_of

HOST, GOING, WAITLISTED, PLANNED = 'host', 'going', 'waitlisted', 'planned'
FIXED_KINDS = {HOST, GOING, WAITLISTED}


@dataclass
class Entry:
    """One event on the calendar or in "More for you", with what the page needs to show it."""
    event: Event
    kind: str = ''  # HOST, GOING, WAITLISTED or PLANNED; empty for a suggestion
    fits: bool = True
    overlaps_with: list = field(default_factory=list)
    chips: list = field(default_factory=list)  # "Saved", "Interested"
    reason: str = ''

    @property
    def hours(self) -> float:
        return hours_between(self.event.start_at, self.event.end_at)

    @property
    def fixed(self) -> bool:
        return self.kind in FIXED_KINDS


@dataclass
class WeekPlan:
    week: Week
    preference: PlannerPreference
    calendar: list
    suggestions: list

    @property
    def event_count(self) -> int:
        return len(self.calendar)

    @property
    def hour_total(self) -> float:
        return sum(entry.hours for entry in self.calendar)

    @property
    def overlap_count(self) -> int:
        return sum(1 for entry in self.calendar if entry.overlaps_with)


def get_preference(user) -> PlannerPreference | None:
    return PlannerPreference.objects.filter(user=user).first()


def save_preference(user, *, free_slots, events_per_week, hours_per_week) -> tuple[PlannerPreference, bool]:
    """Create or update the user's preferences. Returns (preference, created)."""
    return PlannerPreference.objects.update_or_create(
        user=user, defaults={'free_slots': free_slots, 'events_per_week': events_per_week,
                             'hours_per_week': hours_per_week},
    )


def _live(events: QuerySet) -> QuerySet:
    """Published, not deleted, with times. Taken-down events are drafts and cancelled ones are cancelled, so
    both drop off."""
    return events.filter(status=Event.Status.PUBLISHED, deleted_at__isnull=True,
                         start_at__isnull=False, end_at__isnull=False)


def _in_week(events: QuerySet, week: Week) -> QuerySet:
    return events.filter(start_at__gte=week.start, start_at__lt=week.end)


def _calendar_entries(user, week: Week) -> list[Entry]:
    """Everything on the user's calendar this week, soonest first: hosted, RSVP'd, then planned events."""
    events = _live(_in_week(Event.objects.select_related('venue', 'organization'), week))
    kinds = {}
    for event in events.filter(pk__in=hosted_event_ids(user)):
        kinds[event.pk] = (event, HOST)
    rsvps = (RSVP.objects.filter(user=user, status__in=[RSVP.Status.GOING, RSVP.Status.WAITLISTED],
                                 event__in=events).select_related('event__venue', 'event__organization'))
    for rsvp in rsvps:
        kinds.setdefault(rsvp.event_id, (rsvp.event, GOING if rsvp.status == RSVP.Status.GOING else WAITLISTED))
    planned = (PlanItem.objects.filter(user=user, status=PlanItem.Status.PLANNED, event__in=events)
               .select_related('event__venue', 'event__organization'))
    for item in planned:
        kinds.setdefault(item.event_id, (item.event, PLANNED))
    entries = [Entry(event=event, kind=kind) for event, kind in kinds.values()]
    return sorted(entries, key=lambda entry: (entry.event.start_at, entry.event.title))


def _candidates(user, now: datetime, week: Week, since) -> QuerySet:
    """Events this week the user could still add: listed, not started, and not already theirs. Saved and
    "Interested" events stay; hosted, going, waitlisted, checked-in, planned and "Not interested" ones don't."""
    taken = RSVP.objects.filter(user=user, status__in=[RSVP.Status.GOING, RSVP.Status.WAITLISTED])
    return (
        _in_week(list_upcoming_events(now), week).filter(start_at__gt=now)
        .exclude(pk__in=hosted_event_ids(user))
        .exclude(pk__in=taken.values('event_id'))
        .exclude(pk__in=CheckIn.objects.filter(user=user).values('event_id'))
        .exclude(pk__in=PlanItem.objects.filter(user=user, status=PlanItem.Status.PLANNED).values('event_id'))
        .exclude(pk__in=dismissed_event_ids(user, since))
    )


def _rank(candidates: QuerySet, user, now: datetime, since, profile) -> list[Event]:
    """Best first. With a taste profile, the recommender's scores (its best 40); otherwise events in the user's
    interests first, then by popularity."""
    if profile.vector is not None:
        return rank_events(candidates, user, now, profile.vector, None, recent_dismissals(user, now, since))
    events = list(candidates.order_by('-popularity_score', 'start_at'))
    chosen = profile.chosen_interest_ids
    if chosen:
        # A stable sort keeps the popularity order within each group.
        events.sort(key=lambda event: not any(interest.pk in chosen for interest in event.interests.all()))
    return events


def _one_per_title(events: list[Event]) -> list[Event]:
    """An event repeated on several dates this week is one suggestion: its best-ranked date."""
    seen, kept = set(), []
    for event in events:
        key = event.title.strip().lower()
        if key not in seen:
            seen.add(key)
            kept.append(event)
    return kept


def _mark(entries: list[Entry], calendar: list[Entry], ranges: dict, tz) -> None:
    """Fill in fits and overlaps_with: against the rest of the calendar for calendar entries, against the
    whole calendar for suggestions."""
    for entry in entries:
        event = entry.event
        entry.fits = fits_free_time(event.start_at, event.end_at, ranges, tz)
        entry.overlaps_with = [
            other.event for other in calendar
            if other.event.pk != event.pk and overlaps(event.start_at, event.end_at, other.event.start_at,
                                                       other.event.end_at)
        ]


def build_week(user, now: datetime, preference: PlannerPreference, offset: int = 0) -> WeekPlan:
    """A week's calendar and suggestions: this week (offset 0) or next week (1). Read-only."""
    tz = get_campus_timezone()
    week = week_of(now, tz, offset)
    ranges = free_hours(preference.free_slots)
    calendar = _calendar_entries(user, week)
    _mark(calendar, calendar, ranges, tz)

    since = history_start(user, now)
    profile = build_profile(user, now, since)
    ranked = _one_per_title(_rank(_candidates(user, now, week, since), user, now, since, profile))
    saved = set(EventSave.objects.filter(user=user, event__in=ranked).values_list('event_id', flat=True))
    interested = set(RSVP.objects.filter(user=user, status=RSVP.Status.INTERESTED, event__in=ranked)
                     .values_list('event_id', flat=True))
    suggestions = []
    for event in ranked:
        chips = (['Saved'] if event.pk in saved else []) + (['Interested'] if event.pk in interested else [])
        reason = recommendation_reason(event, profile.chosen_interest_ids, profile.anchors, event.embedding)
        suggestions.append(Entry(event=event, chips=chips, reason=reason))
    _mark(suggestions, calendar, ranges, tz)
    # Events that fit the user's free time first, each group in ranked order.
    suggestions.sort(key=lambda entry: not entry.fits)
    return WeekPlan(week=week, preference=preference, calendar=calendar, suggestions=suggestions)


@transaction.atomic
def fill_open_spots(user, now: datetime, preference: PlannerPreference, offset: int = 0) -> list[Event]:
    """Add the best suggestions that fit the user's free time, overlap nothing on the calendar and keep both
    weekly limits. Never removes anything, and never adds back an event the user removed. Returns what it added."""
    plan = build_week(user, now, preference, offset)
    removed = set(PlanItem.objects.filter(user=user, status=PlanItem.Status.REMOVED).values_list('event_id', flat=True))
    taken = [(entry.event.start_at, entry.event.end_at) for entry in plan.calendar]
    count, hours = plan.event_count, plan.hour_total
    added = []
    for entry in plan.suggestions:
        event = entry.event
        if count >= preference.events_per_week:
            break
        if event.pk in removed or not entry.fits or hours + entry.hours > preference.hours_per_week:
            continue
        if any(overlaps(event.start_at, event.end_at, start, end) for start, end in taken):
            continue
        PlanItem.objects.update_or_create(user=user, event=event, defaults={
            'status': PlanItem.Status.PLANNED, 'added_by': PlanItem.AddedBy.AUTO})
        taken.append((event.start_at, event.end_at))
        count, hours = count + 1, hours + entry.hours
        added.append(event)
    return added


def addable_event(user, now: datetime, event_id) -> Event | None:
    """An event the user may add to their plan: listed, in this week or next week, and not over yet."""
    tz = get_campus_timezone()
    start, end = week_of(now, tz).start, week_of(now, tz, 1).end
    return (list_upcoming_events(now, with_interests=False)
            .filter(pk=event_id, start_at__gte=start, start_at__lt=end).first())


def add_to_plan(user, event: Event) -> None:
    PlanItem.objects.update_or_create(user=user, event=event, defaults={
        'status': PlanItem.Status.PLANNED, 'added_by': PlanItem.AddedBy.USER})


def remove_from_plan(user, event_id) -> Event | None:
    """Mark a planned event removed, so "Fill open spots" won't add it back. Returns the event, or None when it
    wasn't in the plan. Hosted and RSVP'd events aren't plan items, so they can't be removed here."""
    item = (PlanItem.objects.select_related('event')
            .filter(user=user, event_id=event_id, status=PlanItem.Status.PLANNED).first())
    if item is None:
        return None
    item.status = PlanItem.Status.REMOVED
    item.save(update_fields=['status', 'updated_at'])
    return item.event


def interest_names(user) -> list[str]:
    return list(user.interests.select_related('interest').order_by('interest__name')
                .values_list('interest__name', flat=True))
