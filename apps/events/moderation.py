"""Platform-admin moderation of reported events (FR-49, FR-66, FR-77).

Staff review every open report on an event together and close them in one step:
- dismiss: nothing is wrong with the event;
- unpublish: the report is valid, so the event is taken down (takedowns.py) until staff approve an edited version;
- suspend: also block the host from signing in.
The staff panel and the Django admin both call these, so they behave the same.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Prefetch, Q
from django.utils import timezone

from .models import Event, EventReport
from .permissions import require_staff
from .takedowns import take_down_events

Status = EventReport.Status

REASON_LABELS = {
    EventReport.Reason.SPAM: 'Spam or advertising',
    EventReport.Reason.INAPPROPRIATE: 'Inappropriate or offensive',
    EventReport.Reason.INACCURATE: 'Wrong or misleading details',
    EventReport.Reason.OTHER: 'Something else',
}


def _close_open_reports(actor, event_ids, status) -> int:
    return EventReport.objects.filter(event_id__in=event_ids, status=Status.OPEN).update(
        status=status, reviewed_by=actor, resolved_at=timezone.now()
    )


def _suspend_hosts(actor, event_ids) -> int:
    from apps.accounts.models import User

    host_ids = set(Event.objects.filter(pk__in=event_ids).values_list('host_user_id', flat=True)) - {actor.pk}
    # Staff accounts are never suspended from here; that needs the Django admin's Users page.
    return User.objects.filter(pk__in=host_ids, is_active=True, is_staff=False, is_superuser=False).update(
        is_active=False
    )


@transaction.atomic
def review_reported_events(*, actor, event_ids, decision: str) -> dict:
    """Close all open reports on these events. `decision` is 'dismiss', 'unpublish' or 'suspend'.

    Returns how many reports were closed, events unpublished and hosts suspended.
    """
    require_staff(actor)
    # Only events still waiting for review, so a second click (or two staff at once) changes nothing.
    event_ids = set(
        EventReport.objects.select_for_update().filter(event_id__in=list(event_ids), status=Status.OPEN)
        .values_list('event_id', flat=True)
    )
    if decision not in ('dismiss', 'unpublish', 'suspend'):
        raise ValidationError('Unknown decision.')
    reporters = _open_reporters(event_ids)
    if decision == 'dismiss':
        result = {'reports': _close_open_reports(actor, event_ids, Status.DISMISSED), 'events': 0, 'hosts': 0}
    else:
        hosts = _suspend_hosts(actor, event_ids) if decision == 'suspend' else 0
        # Before the reports close: the host is told the reasons on the open ones.
        events = take_down_events(actor=actor, event_ids=event_ids, reasons_by_event=_open_reasons(event_ids))
        result = {'reports': _close_open_reports(actor, event_ids, Status.ACTIONED), 'events': events, 'hosts': hosts}
    # Reporters hear the outcome, never whether the host was suspended.
    from apps.notifications.services import notify_reporters_of_review

    notify_reporters_of_review(reports_by_event=reporters,
                               decision='dismissed' if decision == 'dismiss' else 'actioned')
    return result


@transaction.atomic
def unpublish_events(*, actor, event_ids) -> dict:
    """Take down any events, reported or not. Open reports on them are closed as usual."""
    event_ids = list(event_ids)
    result = review_reported_events(actor=actor, event_ids=event_ids, decision='unpublish')
    result['events'] += take_down_events(actor=actor, event_ids=event_ids)  # The ones without open reports.
    return result


def _open_reasons(event_ids) -> dict:
    """{event id: [reason labels]}. Never the details, which could reveal who reported."""
    reasons = {}
    for event_id, reason in EventReport.objects.filter(event_id__in=event_ids, status=Status.OPEN).values_list(
            'event_id', 'reason').order_by('reason').distinct():
        reasons.setdefault(event_id, []).append(str(REASON_LABELS.get(reason, reason)))
    return reasons


def _open_reporters(event_ids) -> dict:
    events = {event.pk: event for event in Event.objects.filter(pk__in=event_ids)}
    reporters = {}
    for event_id, user_id in EventReport.objects.filter(event_id__in=event_ids, status=Status.OPEN,
                                                        reported_by__is_active=True).values_list('event_id', 'reported_by_id'):
        reporters.setdefault(events[event_id], []).append(user_id)
    return reporters


def list_reported_events(*, reviewed: bool = False, limit: int = 50) -> list[Event]:
    """Events with open reports, most reported first (or, with `reviewed`, the latest closed reports).

    Each event gets `report_count`, `last_reported_at`, `reason_counts` [(label, n)] and `report_rows`.
    Reporters are not included: staff decide on what was reported, not on who reported it.
    """
    status_filter = ~Q(reports__status=Status.OPEN) if reviewed else Q(reports__status=Status.OPEN)
    report_filter = ~Q(status=Status.OPEN) if reviewed else Q(status=Status.OPEN)
    events = (
        Event.objects.filter(status_filter)
        .annotate(report_count=Count('reports', filter=status_filter, distinct=True),
                  last_reported_at=Max('reports__created_at', filter=status_filter),
                  last_resolved_at=Max('reports__resolved_at', filter=status_filter))
        .select_related('organization', 'host_user', 'venue')
        .prefetch_related(Prefetch(
            'reports', queryset=EventReport.objects.filter(report_filter).select_related('reviewed_by')
            .order_by('-created_at'), to_attr='report_rows',
        ))
    )
    events = events.order_by('-last_resolved_at') if reviewed else events.order_by('-report_count', '-last_reported_at')
    events = list(events[:limit])
    for event in events:
        counts = {}
        for report in event.report_rows:
            report.reason_label = REASON_LABELS.get(report.reason, report.reason)
            counts[report.reason_label] = counts.get(report.reason_label, 0) + 1
        event.reason_counts = sorted(counts.items(), key=lambda item: -item[1])
        if reviewed and event.report_rows:
            latest = max(event.report_rows, key=lambda report: report.resolved_at or report.created_at)
            event.decision = 'Dismissed' if latest.status == Status.DISMISSED else 'Unpublished'
            event.decided_by = latest.reviewed_by
            event.decided_at = latest.resolved_at
    return events


def count_open_reported_events() -> int:
    return Event.objects.filter(reports__status=Status.OPEN).distinct().count()
