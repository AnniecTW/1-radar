from datetime import datetime

from django.db.models import Avg, Count, Exists, OuterRef

from apps.attendance.models import CheckIn
from apps.events.models import Event, EventCheckInStaff
from apps.events.permissions import user_can_edit_event
from apps.rsvps.models import RSVP

from .models import MAX_RATING, MIN_RATING, EventReview

# Below this many reviews the page shows the count but no average: one bad night shouldn't read as "1.0".
MIN_REVIEWS_FOR_AVERAGE = 3
REVIEWABLE_STATUSES = (Event.Status.PUBLISHED, Event.Status.COMPLETED)


def is_event_team(user, event: Event) -> bool:
    """Hosts, the organization's event managers and check-in staff can't rate their own event."""
    return (event.host_user_id == user.pk or user_can_edit_event(user, event)
            or EventCheckInStaff.objects.filter(event=event, user=user).exists())


def radar_checks_attendance(event: Event) -> bool:
    """Free RSVP events check people in on Radar. Drop-in and paid events don't, so anyone could have gone."""
    return event.rsvp_required and event.is_free


def attended_event(user, event: Event) -> bool:
    """Checked in, or, for a free drop-in event (no check-in there), marked Interested or Going."""
    if CheckIn.objects.filter(event=event, user=user).exists():
        return True
    return (not event.rsvp_required and event.is_free and RSVP.objects.filter(
        event=event, user=user, status__in=[RSVP.Status.INTERESTED, RSVP.Status.GOING]).exists())


def get_review_state(user, event: Event, now: datetime) -> dict:
    """What the review box on the event page shows to this person."""
    if event.status not in REVIEWABLE_STATUSES or event.deleted_at:
        return {'state': 'closed'}
    if event.end_at is None or event.end_at > now:
        return {'state': 'not_yet'}
    if not user.is_authenticated:
        return {'state': 'guest'}
    if is_event_team(user, event):
        return {'state': 'host'}
    review = EventReview.objects.filter(event=event, user=user).first()
    if review is not None:
        return {'state': 'reviewed', 'review': review}
    if attended_event(user, event):
        return {'state': 'can_review', 'confirm_went': False}
    if radar_checks_attendance(event):
        return {'state': 'not_attended'}
    # Drop-in and paid events: any campus-verified member can review, after confirming they went.
    if not user.is_campus_verified:
        return {'state': 'campus_required'}
    return {'state': 'can_review', 'confirm_went': True}


def get_review_summary(event: Event) -> dict:
    """Count, average and 5-to-1 star breakdown. `average` is None until there are enough reviews."""
    totals = EventReview.objects.filter(event=event).aggregate(count=Count('id'), average=Avg('rating'))
    count = totals['count']
    by_rating = dict(EventReview.objects.filter(event=event).values_list('rating').annotate(n=Count('id')))
    breakdown = [{'stars': stars, 'count': by_rating.get(stars, 0),
                  'percent': round(100 * by_rating.get(stars, 0) / count) if count else 0}
                 for stars in range(MAX_RATING, MIN_RATING - 1, -1)]
    shown = count >= MIN_REVIEWS_FOR_AVERAGE
    return {
        'count': count,
        'average': round(totals['average'], 1) if shown else None,
        'stars_filled': round(totals['average']) if shown else 0,
        'breakdown': breakdown,
        'min_for_average': MIN_REVIEWS_FOR_AVERAGE,
    }


def short_name(user) -> str:
    """"Jessica Park" -> "Jessica P.": enough to feel personal without a full name on a public page."""
    profile = getattr(user, 'profile', None)
    name = ((profile.display_name if profile else '') or user.get_full_name() or '').split()
    if not name:
        return 'Attendee'
    return name[0] if len(name) == 1 else f'{name[0]} {name[-1][0]}.'


def list_reviews(event: Event, limit: int | None = None) -> list[EventReview]:
    """Newest first, each with `author` (a short name), `initial`, `checked_in` and `marked_interested`."""
    reviews = (EventReview.objects.filter(event=event).select_related('user__profile')
               .annotate(checked_in=Exists(CheckIn.objects.filter(event=event, user=OuterRef('user'))),
                         marked_interested=Exists(RSVP.objects.filter(
                             event=event, user=OuterRef('user'), status__in=[RSVP.Status.INTERESTED, RSVP.Status.GOING])))
               .order_by('-created_at'))
    reviews = list(reviews[:limit] if limit else reviews)
    for review in reviews:
        review.author = short_name(review.user)
        review.initial = review.author[0].upper()
    return reviews


def get_review_analytics(event: Event) -> dict:
    """The Reviews section of the host's analytics page. Hosts see the average from the first review."""
    summary = get_review_summary(event)
    reviews = list_reviews(event)
    if summary['count']:
        summary['average'] = round(sum(review.rating for review in reviews) / len(reviews), 1)
        summary['stars_filled'] = round(summary['average'])
    if not event.is_free:
        attendees = 0  # Tickets are sold on the host's site, so Radar doesn't know who went.
    elif event.rsvp_required:
        attendees = CheckIn.objects.filter(event=event).count()
    else:
        attendees = RSVP.objects.filter(event=event, status__in=[RSVP.Status.INTERESTED, RSVP.Status.GOING]).count()
    return {
        'review_summary': summary,
        'reviews': reviews,
        'review_comments': [review for review in reviews if review.comment],
        'review_rate': round(100 * summary['count'] / attendees) if attendees else None,
        'review_base': 'went' if not event.is_free else 'checked in' if event.rsvp_required else 'marked interested',
    }


PAST_EVENTS_DAYS = 14
PAST_EVENTS_LIMIT = 20


def list_past_events_with_ratings(now: datetime, days: int = PAST_EVENTS_DAYS,
                                  limit: int = PAST_EVENTS_LIMIT) -> list[Event]:
    """Home page "Recently ended": discoverable events that ended in the last `days` days and have at least
    one review, highest average first (then more reviews, then most recent). Each has `review_count` and
    `review_average`."""
    from datetime import timedelta

    from apps.events.selectors import filter_discoverable_events

    events = (filter_discoverable_events(Event.objects.filter(
                  end_at__lte=now, end_at__gte=now - timedelta(days=days), deleted_at__isnull=True))
              .select_related('venue')
              .annotate(review_count=Count('reviews'), review_average=Avg('reviews__rating'))
              .filter(review_count__gte=1)
              .order_by('-review_average', '-review_count', '-end_at'))
    return list(events[:limit])
