from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.ai import moderation
from apps.organizations.models import OrganizationMembership
from apps.organizations.permissions import user_can_manage_events
from apps.notifications.models import Notification
from apps.notifications.services import notify, notify_followers_of_new_event
from apps.rsvps.models import RSVP, Ticket

from .models import Event, EventAgendaItem, EventCheckInStaff, EventInterest, EventReport
from .permissions import user_can_edit_event
from .takedowns import get_open_takedown, remove_draft, require_not_in_review


def _unique_event_slug(event, avoid=frozenset()):
    base = slugify(event.title)[:170].strip('-') or f'event-{event.pk.hex[:12]}'
    slug = base
    suffix = 2
    while slug in avoid or Event.objects.filter(slug=slug).exclude(pk=event.pk).exists():
        suffix_text = f'-{suffix}'
        slug = f'{base[:170 - len(suffix_text)]}{suffix_text}'
        suffix += 1
    return slug


@transaction.atomic
def create_event(*, actor, organization=None, **fields):
    if not getattr(actor, 'is_authenticated', False) or not actor.is_campus_verified:
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied('A verified campus member is required to host events.')
    if organization and not user_can_manage_events(actor, organization):
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied('You cannot create events for this organization.')
    if fields.get('status', Event.Status.DRAFT) != Event.Status.DRAFT:
        raise ValidationError('Create the event as a draft, then publish it through publish_event.')
    fields.pop('host_user', None)
    return Event.objects.create(host_user=actor, organization=organization, **fields)


@transaction.atomic
def update_event(*, actor, event_id, changes):
    event = Event.objects.select_for_update(of=('self',)).select_related('organization', 'venue').get(pk=event_id)
    if not user_can_edit_event(actor, event):
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied('You cannot edit this event.')
    require_not_in_review(event)
    protected_fields = {'id', 'host_user', 'organization', 'status', 'capacity', 'published_at', 'deleted_at'}
    if protected_fields.intersection(changes):
        raise ValidationError('Use a dedicated service to change protected event fields.')
    for field, value in changes.items():
        if field not in {field.name for field in Event._meta.fields}:
            raise ValidationError({field: 'Unknown event field.'})
        setattr(event, field, value)
    if event.status == Event.Status.PUBLISHED:
        event.full_clean()
    event.save()
    return event


def assign_checkin_staff(*, actor, event_id, user_id):
    with transaction.atomic():
        event = Event.objects.select_for_update(of=('self',)).select_related('organization').get(pk=event_id)
        if not event.organization_id or not user_can_manage_events(actor, event.organization):
            raise ValidationError('Only the organization Owner or Admin can assign event staff.')
        membership = OrganizationMembership.objects.filter(
            organization=event.organization,
            user_id=user_id,
            role=OrganizationMembership.Role.CHECKIN_STAFF,
        ).first()
        if membership is None:
            raise ValidationError('The assignee must be Check-in Staff for this organization.')
        assignment, _ = EventCheckInStaff.objects.get_or_create(
            event=event, user=membership.user, defaults={'assigned_by': actor}
        )
        return assignment


def remove_checkin_staff_assignment(*, actor, event_id, user_id):
    event = Event.objects.select_related('organization').get(pk=event_id)
    if not event.organization_id or not user_can_manage_events(actor, event.organization):
        raise ValidationError('Only the organization Owner or Admin can remove event staff.')
    EventCheckInStaff.objects.filter(event=event, user_id=user_id).delete()


@transaction.atomic
def cancel_event(*, actor, event_id, reason=''):
    event = Event.objects.select_for_update(of=('self',)).select_related('organization').get(pk=event_id)
    allowed = (
        user_can_manage_events(actor, event.organization)
        if event.organization_id
        else actor.is_authenticated and event.host_user_id == actor.pk
    )
    if not allowed:
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied('You cannot cancel this event.')
    if event.status != Event.Status.PUBLISHED:
        raise ValidationError('Only a published event can be cancelled.')
    event.status = Event.Status.CANCELLED
    event.cancel_reason = reason
    event.cancelled_at = timezone.now()
    event.save(update_fields=['status', 'cancel_reason', 'cancelled_at', 'updated_at'])
    for rsvp in RSVP.objects.filter(
        event=event,
        status__in=[RSVP.Status.GOING, RSVP.Status.WAITLISTED, RSVP.Status.INTERESTED],
    ).select_related('user'):
        notify(user=rsvp.user, event=event, type=Notification.Type.EVENT_CANCELLED, payload={'reason': reason})
        Ticket.objects.filter(rsvp=rsvp).update(status=Ticket.Status.VOID, used_at=None)
    return event


# Reporting (FR-77). The host is never told who reported; platform admins review reports in the Django admin.
REPORTS_PER_HOUR = 5
MAX_REPORT_DETAILS = 1000


def report_event(*, actor, event_id, reason, details=''):
    """File a report. Raises PermissionDenied for guests and ValidationError for anything not allowed."""
    from django.core.cache import cache
    from django.core.exceptions import PermissionDenied

    if not getattr(actor, 'is_authenticated', False):
        raise PermissionDenied('Sign in before reporting an event.')
    with transaction.atomic():
        event = Event.objects.select_for_update(of=('self',)).select_related('organization').get(pk=event_id)
        if event.status == Event.Status.DRAFT:
            raise Event.DoesNotExist
        if user_can_edit_event(actor, event) or event.host_user_id == actor.pk:
            raise ValidationError('You cannot report your own event.')
        if EventReport.objects.filter(event=event, reported_by=actor, status=EventReport.Status.OPEN).exists():
            raise ValidationError('You already reported this event. Our team will review it.')
        report = EventReport(event=event, reported_by=actor, reason=reason, details=details.strip()[:MAX_REPORT_DETAILS])
        report.full_clean()  # Checks the reason before the report counts toward the hourly limit.
        key = f'event-reports:{actor.pk}'
        cache.add(key, 0, 60 * 60)
        try:
            count = cache.incr(key)
        except ValueError:  # expired between add and incr
            cache.set(key, 1, 60 * 60)
            count = 1
        if count > REPORTS_PER_HOUR:
            raise ValidationError("You've sent several reports in the last hour. Please try again later.")
        report.save()
        from apps.notifications.services import notify_staff_of_report

        notify_staff_of_report(report=report)
    return report


def publish_event(*, actor, event_id, notify_followers=True):
    """Validate a draft, generate its public slug, and publish it atomically.

    `notify_followers=False` is for the extra dates of a repeating event: followers hear about the first date only.
    """
    with transaction.atomic():
        event = Event.objects.select_for_update(of=('self',)).select_related('organization', 'venue').get(pk=event_id)
        if not user_can_edit_event(actor, event):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied('You cannot publish this event.')
        if event.status != Event.Status.DRAFT:
            raise ValidationError('Only a draft event can be published.')
        if get_open_takedown(event):
            raise ValidationError('Our team took this event down. Edit it, then submit it for review.')

        had_slug = bool(event.slug)
        if not had_slug:
            event.slug = _unique_event_slug(event)
        event.status = Event.Status.PUBLISHED
        event.published_at = timezone.now()
        event.full_clean(exclude=['slug'])  # The database checks the slug is unique; a clash is retried below.
        for attempt in range(5):
            try:
                with transaction.atomic():  # A savepoint, so a taken slug can be retried.
                    event.save(update_fields=['slug', 'status', 'published_at', 'updated_at'])
                break
            except IntegrityError:
                # Another request published an event with the same title a moment ago and took this slug.
                if had_slug or attempt == 4:
                    raise
                event.slug = _unique_event_slug(event, avoid={event.slug})
        if notify_followers:
            notify_followers_of_new_event(event=event, actor=actor)
        return event


# Fields the Create/Edit Event form writes directly. Capacity goes through update_event_capacity.
EVENT_FORM_FIELDS = (
    'title', 'description', 'start_at', 'end_at', 'venue', 'location_text', 'location', 'cover_image',
    'visibility', 'rsvp_required', 'waitlist_enabled', 'is_free', 'price_text', 'external_url', 'contact_info',
)
# Changes attendees are told about (FR-22).
NOTIFY_ON_CHANGE = ('start_at', 'end_at', 'venue_id', 'location_text')


def set_event_interests(*, event, interests):
    from .models import EventInterest

    wanted = {interest.pk for interest in interests}
    EventInterest.objects.filter(event=event).exclude(interest_id__in=wanted).delete()
    existing = set(EventInterest.objects.filter(event=event).values_list('interest_id', flat=True))
    EventInterest.objects.bulk_create([EventInterest(event=event, interest_id=pk) for pk in wanted - existing])


@transaction.atomic
def save_event_from_form(*, actor, event=None, organization=None, fields, capacity, interests):
    """Create a draft, or update a draft or published event, from the manual form.

    Returns the saved event. Publishing stays a separate step (publish_event).
    """
    from apps.rsvps.services import update_event_capacity

    fields = {key: fields[key] for key in EVENT_FORM_FIELDS if key in fields}
    if event is None:
        event = create_event(actor=actor, organization=organization, **fields)
        before = {}
    else:
        before = {key: getattr(event, key) for key in NOTIFY_ON_CHANGE}
        event = update_event(actor=actor, event_id=event.pk, changes=fields)
    if capacity != event.capacity:
        event = update_event_capacity(actor=actor, event_id=event.pk, capacity=capacity)
    set_event_interests(event=event, interests=interests)

    changed = before and event.status == Event.Status.PUBLISHED and any(
        getattr(event, key) != value for key, value in before.items()
    )
    if changed:
        for rsvp in RSVP.objects.filter(
            event=event, status__in=[RSVP.Status.GOING, RSVP.Status.WAITLISTED, RSVP.Status.INTERESTED]
        ).select_related('user__profile'):
            notify(user=rsvp.user, event=event, type=Notification.Type.EVENT_UPDATED,
                   payload={'changed': 'time or place'})
    return event


# Agenda (optional schedule of the event: "18:00 Check-in", "18:30 Opening"...). Same day as the event.
MAX_AGENDA_ITEMS = EventAgendaItem.MAX_ITEMS


def clean_agenda(rows, *, start=None, end=None) -> tuple[list[dict], str]:
    """Check the Schedule rows from the form. `start` and `end` are the event's campus-time times, when known.

    Returns (items sorted by time, error message or ''). Fully blank rows are dropped; each other row needs a time
    and a title, and its time must fall within the event (from the start up to, not including, the end). Titles and
    descriptions go through content moderation like the rest of the event's text (let through if it's unavailable).
    """
    from datetime import time

    title_max = EventAgendaItem._meta.get_field('title').max_length
    description_max = EventAgendaItem._meta.get_field('description').max_length
    items = []
    for row in rows:
        value, title, description = ((row.get(key) or '').strip() for key in ('time', 'title', 'description'))
        if not (value or title or description):
            continue
        if not value or not title:
            return [], 'Each schedule item needs a time and a title.'
        try:
            start_time = time.fromisoformat(value).replace(second=0, microsecond=0)
        except ValueError:
            return [], f'"{value}" is not a valid time.'
        if start and end and not (start <= start_time < end):
            return [], (f'"{title}" at {start_time:%H:%M} is outside the event '
                        f'({start:%H:%M}–{end:%H:%M}). Change its time or the event time.')
        items.append({'start_time': start_time, 'title': title[:title_max], 'description': description[:description_max]})
    if len(items) > MAX_AGENDA_ITEMS:
        return [], f'A schedule can have up to {MAX_AGENDA_ITEMS} items.'
    text_check = moderation.check_text(*(part for item in items for part in (item['title'], item['description'])))
    if text_check.blocked:
        return [], moderation.blocked_message(text_check, 'schedule') + ' Edit it, then save again.'
    return sorted(items, key=lambda item: item['start_time']), ''


def set_event_agenda(*, event, items) -> None:
    """Replace the event's schedule with these cleaned items."""
    EventAgendaItem.objects.filter(event=event).delete()
    EventAgendaItem.objects.bulk_create(EventAgendaItem(event=event, **item) for item in items)


def copy_agenda(*, source, targets, tz=None) -> None:
    """Copy the source's schedule to other events. With `tz`, each copy's items move with its start time (an event
    that starts 30 minutes later has every item 30 minutes later), and items that would fall outside it are dropped."""
    from datetime import datetime, timedelta

    items = list(EventAgendaItem.objects.filter(event=source))
    if not items:
        return
    rows = []
    for target in targets:
        shift = timedelta(0)
        if tz and source.start_at and target.start_at:
            source_start = timezone.localtime(source.start_at, tz)
            target_start = timezone.localtime(target.start_at, tz)
            shift = (datetime.combine(target_start.date(), target_start.time())
                     - datetime.combine(target_start.date(), source_start.time()))
        for item in items:
            moved = (datetime.combine(datetime.min.date() + timedelta(days=1), item.start_time) + shift)
            if moved.date() != (datetime.min.date() + timedelta(days=1)):
                continue  # Shifted past midnight.
            if tz and target.start_at and target.end_at:
                local_start = timezone.localtime(target.start_at, tz).time()
                local_end = timezone.localtime(target.end_at, tz).time()
                if not (local_start <= moved.time() < local_end):
                    continue
            rows.append(EventAgendaItem(event=target, start_time=moved.time(), title=item.title,
                                        description=item.description))
    EventAgendaItem.objects.bulk_create(rows)


# Fields a duplicate starts with. Dates, slug, status and counts are never copied.
DUPLICATE_FIELDS = (
    'description', 'venue', 'location_text', 'location', 'cover_image', 'visibility', 'capacity',
    'rsvp_required', 'waitlist_enabled', 'is_free', 'price_text', 'external_url', 'contact_info',
)


@transaction.atomic
def duplicate_event(*, actor, event_id):
    """FR-22: copy an event into a new draft with no dates, so the host picks the new time."""
    event = Event.objects.select_related('organization').get(pk=event_id)
    if not user_can_edit_event(actor, event):
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied('You cannot duplicate this event.')
    if get_open_takedown(event):  # Or the copy could be published without a review.
        raise ValidationError("This event was taken down, so it can't be duplicated.")
    copy = Event.objects.create(
        host_user=actor,
        organization=event.organization,
        title=f'Copy of {event.title}'[:150],
        status=Event.Status.DRAFT,
        **{field: getattr(event, field) for field in DUPLICATE_FIELDS},
    )
    EventInterest.objects.bulk_create(
        EventInterest(event=copy, interest_id=interest_id)
        for interest_id in EventInterest.objects.filter(event=event).values_list('interest_id', flat=True)
    )
    copy_agenda(source=event, targets=[copy])  # Kept as is: the host picks the new date and time.
    return copy


# "Also on" dates (repeating events). Each date becomes its own published event, copied from the first one.
MAX_EXTRA_DATES = 12


MAX_EXTRA_DESCRIPTION = 5000


def clean_extra_dates(rows, *, main_date, main_start, main_end, today, now, tz) -> tuple[list, str]:
    """Parse the "Also on" rows. Each row is a dict with 'date', and optional 'start', 'end' (HH:MM) and 'description';
    blank start, end or description means "same as the main event".

    Returns (rows sorted by date as dicts with day, start, end, description, or [] on error; error message or '').
    Blank rows and repeats of the main date or of an earlier row are dropped.
    """
    from datetime import date, datetime, time

    def parse_time(value, default):
        value = (value or '').strip()
        return time.fromisoformat(value) if value else default

    cleaned = {}
    for row in rows:
        value = (row.get('date') or '').strip()
        if not value:
            if any((row.get(key) or '').strip() for key in ('start', 'end', 'description')):
                return [], 'Pick a date for each extra date, or remove the empty one.'
            continue
        try:
            day = date.fromisoformat(value)
            start = parse_time(row.get('start'), main_start)
            end = parse_time(row.get('end'), main_end)
        except ValueError:
            return [], 'One of the extra dates or times is not valid.'
        label = f'{day:%b} {day.day}'
        if day < today:
            return [], f'{label} has already passed. Remove it or pick another date.'
        if day == main_date or day in cleaned:
            continue
        if start is None or end is None:
            return [], f'Add a start and end time for {label}.'
        if end <= start:
            return [], f'On {label}, the end time must be after the start time.'
        if datetime.combine(day, start, tzinfo=tz) <= now:
            return [], f'{label} at {start:%H:%M} has already started. Pick a later time.'
        cleaned[day] = {'day': day, 'start': start, 'end': end,
                        'description': (row.get('description') or '').strip()[:MAX_EXTRA_DESCRIPTION]}
    if len(cleaned) > MAX_EXTRA_DATES:
        return [], f'You can add up to {MAX_EXTRA_DATES} extra dates at a time.'
    return [cleaned[day] for day in sorted(cleaned)], ''


@transaction.atomic
def publish_extra_dates(*, actor, source, rows, tz) -> list:
    """Publish a copy of `source` (already published) for each row from clean_extra_dates: its own date, times and,
    if given, description; everything else is copied.

    Each copy is a separate event with its own page, RSVPs and analytics; editing one never changes the others.
    All dates are published or none are. Copies with the source's description reuse its search embedding (the text
    has no date in it), so they make no Cloudflare call; bulk_create skips the embedding signal. Only copies with
    their own description are embedded, one call each.
    """
    from datetime import datetime

    from .semantic_search import EmbeddingError, save_event_embedding

    embedding = Event.objects.filter(pk=source.pk).values_list('embedding', flat=True).first()
    shared = {field: getattr(source, field) for field in DUPLICATE_FIELDS}

    def build(row):
        fields = {**shared, 'description': row['description'] or source.description}
        return Event(
            host_user=actor, organization=source.organization, title=source.title, status=Event.Status.DRAFT,
            start_at=datetime.combine(row['day'], row['start'], tzinfo=tz),
            end_at=datetime.combine(row['day'], row['end'], tzinfo=tz),
            embedding=embedding if fields['description'] == source.description else None,
            **fields,
        )

    copies = Event.objects.bulk_create([build(row) for row in rows])
    interest_ids = list(EventInterest.objects.filter(event=source).values_list('interest_id', flat=True))
    EventInterest.objects.bulk_create(
        EventInterest(event=copy, interest_id=pk) for copy in copies for pk in interest_ids
    )
    copy_agenda(source=source, targets=copies, tz=tz)
    published = [publish_event(actor=actor, event_id=copy.pk, notify_followers=False) for copy in copies]
    for copy in published:
        if copy.embedding is None:
            try:
                save_event_embedding(copy, force=True)
            except EmbeddingError:  # Search finds it once rebuild_event_embeddings runs.
                pass
    return published


@transaction.atomic
def delete_draft_event(*, actor, event_id):
    """FR-75: delete a draft. One that was once public is only hidden (see remove_draft). Published events are
    cancelled instead."""
    event = Event.objects.select_for_update(of=('self',)).select_related('organization').get(pk=event_id)
    if not user_can_edit_event(actor, event):
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied('You cannot delete this event.')
    if event.status != Event.Status.DRAFT:
        raise ValidationError('Only a draft can be deleted. Cancel a published event instead.')
    title = event.title
    remove_draft(event)
    return title
