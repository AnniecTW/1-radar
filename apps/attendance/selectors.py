from datetime import datetime

from django.db.models import Count, F, OuterRef, Q, Subquery

from apps.interests.models import Interest
from apps.rsvps.models import RSVP
from apps.rsvps.selectors import list_past_rsvps

from .models import CheckIn

TOP_INTEREST_COUNT = 3


def count_events_attended(user) -> int:
    return CheckIn.objects.filter(user=user).count()


def get_semester_start(now: datetime) -> datetime:
    """Spring starts in January, summer in June and fall in August."""
    start_month = 8 if now.month >= 8 else 6 if now.month >= 6 else 1
    return now.replace(month=start_month, day=1, hour=0, minute=0, second=0, microsecond=0)


def get_semester_attendance(user, now: datetime) -> dict:
    """How many of this semester's past RSVPs the user checked in to, and for which interests."""
    start = get_semester_start(now)
    rsvps = list_past_rsvps(user, now).filter(event__start_at__gte=start)
    total = rsvps.count()
    attended = rsvps.filter(attended=True).count()
    top_interests = (
        Interest.objects.filter(events__checkins__user=user, events__start_at__gte=start)
        .annotate(attended_count=Count('events', distinct=True))
        .order_by('-attended_count', 'name')[:TOP_INTEREST_COUNT]
    )
    return {
        'total': total,
        'attended': attended,
        'percent': round(attended / total * 100) if total else 0,
        'top_interests': list(top_interests),
    }


def get_checkin_counts(event) -> dict:
    """The live "84 / 120 checked in" counter."""
    return {
        'checked_in': CheckIn.objects.filter(event=event).count(),
        'going': RSVP.objects.filter(event=event, status=RSVP.Status.GOING).count(),
    }


def list_checkin_attendees(event, query: str = ''):
    """Going attendees (name, email, checked-in time) for manual check-in, matched on name or email."""
    checked_in_at = CheckIn.objects.filter(event=event, user=OuterRef('user')).values('checked_in_at')[:1]
    rsvps = (
        RSVP.objects.filter(event=event, status=RSVP.Status.GOING)
        .select_related('user')
        .annotate(checked_in_at=Subquery(checked_in_at), attendee_name=F('user__profile__display_name'))
        .order_by('user__email')
    )
    query = query.strip()
    if query:
        rsvps = rsvps.filter(
            Q(user__email__icontains=query)
            | Q(user__username__icontains=query)
            | Q(user__profile__display_name__icontains=query)
        )
    return rsvps
