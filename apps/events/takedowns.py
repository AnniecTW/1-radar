"""Taking events down, and putting them back up (FR-49).

1. Staff take a published event down. It becomes a draft, and an EventTakedown keeps what attendees could see.
2. The host edits it and submits it for review. At least one thing attendees see must be different.
3. Staff approve it (it's published again) or reject it (the host can edit it and submit it again).

publish_event refuses an event with an open takedown, so staff approval is the only way back. The event can't be
edited while it's in review, so staff approve exactly what they read.
Lock order everywhere: the event row first, then its takedown.
"""
from datetime import datetime, timezone as dt_timezone

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Event, EventTakedown
from .permissions import require_staff, user_can_edit_event

Status = EventTakedown.Status
MAX_REVIEW_NOTE = 500

# Everything attendees see. Settings such as capacity and visibility don't count as an edit.
CONTENT_LABELS = {
    'title': 'Title',
    'description': 'Description',
    'cover_image': 'Cover image',
    'start_at': 'Starts',
    'end_at': 'Ends',
    'venue': 'Building',
    'location_text': 'Location details',
    'pin': 'Map pin',
    'price': 'Price',
    'external_url': 'Ticket link',
    'contact_info': 'Contact',
    'categories': 'Categories',
    'agenda': 'Schedule',
}


def _minute(value) -> str:
    return value.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M+00:00') if value else ''


def get_content(event) -> dict[str, str]:
    """What attendees see, as text. Saving the form without edits must give the same result, so this follows what
    the form does: times have no seconds, the pin defaults to the building's, and only paid events have ticket fields.
    """
    point = event.location or (event.venue.location if event.venue_id else None)
    paid = not event.is_free
    return {
        'title': event.title,
        'description': event.description,
        'cover_image': event.cover_image,
        'start_at': _minute(event.start_at),
        'end_at': _minute(event.end_at),
        'venue': event.venue.name if event.venue_id else '',
        'location_text': event.location_text,
        'pin': f'{point.y:.4f}, {point.x:.4f}' if point else '',
        'price': event.price_text if paid else 'Free',
        'external_url': (event.external_url or '') if paid else '',
        'contact_info': (event.contact_info or '') if paid else '',
        'categories': ', '.join(event.interests.order_by('name').values_list('name', flat=True)),
        'agenda': '\n'.join(
            f"{item.start_time:%H:%M} {item.title}" + (f' — {item.description}' if item.description else '')
            for item in event.agenda_items.all()
        ),
    }


def list_changes(before: dict, after: dict) -> list[dict]:
    """The fields that differ, ignoring spaces and line breaks."""
    def squash(content, key):
        return ''.join(content.get(key, '').split())

    return [
        {'key': key, 'label': label, 'before': before.get(key, ''), 'after': after.get(key, '')}
        for key, label in CONTENT_LABELS.items() if squash(before, key) != squash(after, key)
    ]


def _lock_event(event_id) -> Event:
    return Event.objects.select_for_update(of=('self',)).select_related('organization', 'venue').get(pk=event_id)


def get_open_takedowns(event_ids) -> dict:
    """{event id: its open takedown}."""
    takedowns = EventTakedown.objects.filter(event_id__in=list(event_ids)).exclude(status=Status.RESTORED)
    return {takedown.event_id: takedown for takedown in takedowns}


def get_open_takedown(event) -> EventTakedown | None:
    """The takedown keeping this event down, if any. Only drafts can have one."""
    if event.status != Event.Status.DRAFT:
        return None
    return get_open_takedowns([event.pk]).get(event.pk)


def require_not_in_review(event) -> None:
    takedown = get_open_takedown(event)
    if takedown and takedown.status == Status.IN_REVIEW:
        raise ValidationError("This event is being reviewed, so it can't be edited right now.")


@transaction.atomic
def take_down_events(*, actor, event_ids, reasons_by_event=None) -> int:
    """Take down the published events in `event_ids`, and tell their hosts and attendees. Returns how many."""
    from apps.notifications.services import notify_event_taken_down

    require_staff(actor)
    now = timezone.now()
    events = list(
        Event.objects.select_for_update(of=('self',)).select_related('organization', 'venue')
        .filter(pk__in=event_ids, status=Event.Status.PUBLISHED).order_by('pk')
    )
    for event in events:
        # Still open only if something outside the review, such as a seed script, published the event again.
        EventTakedown.objects.filter(event=event).exclude(status=Status.RESTORED).update(status=Status.RESTORED)
        EventTakedown.objects.create(event=event, content=get_content(event), taken_down_by=actor, taken_down_at=now)
        event.status = Event.Status.DRAFT
        event.save(update_fields=['status', 'updated_at'])
        notify_event_taken_down(event=event, reasons=(reasons_by_event or {}).get(event.pk, []))
    return len(events)


@transaction.atomic
def submit_for_review(*, actor, event_id) -> EventTakedown:
    """The host asks staff to put an edited event back up."""
    from apps.notifications.services import notify_staff_of_resubmission

    event = _lock_event(event_id)
    if not user_can_edit_event(actor, event):
        raise PermissionDenied('You cannot submit this event.')
    takedown = get_open_takedown(event)
    if takedown is None:
        raise ValidationError("This event wasn't taken down, so it doesn't need a review.")
    if takedown.status == Status.IN_REVIEW:
        raise ValidationError('This event is already being reviewed.')
    content = get_content(event)
    if not list_changes(takedown.content, content):
        raise ValidationError('Change what was wrong with the event before you submit it for review.')
    if takedown.rejected_content and not list_changes(takedown.rejected_content, content):
        raise ValidationError("This is the version that wasn't approved. Edit it before you submit it again.")
    _check_ready_to_publish(event)
    if event.end_at <= timezone.now():
        raise ValidationError('This event has already ended. Pick a new date first.')
    takedown.status = Status.IN_REVIEW
    takedown.submitted_by = actor
    takedown.submitted_at = timezone.now()
    takedown.save(update_fields=['status', 'submitted_by', 'submitted_at'])
    notify_staff_of_resubmission(event=event)
    return takedown


def _check_ready_to_publish(event) -> None:
    """Run the publish checks without publishing: the event stays a draft."""
    event.status = Event.Status.PUBLISHED
    try:
        event.full_clean()
    finally:
        event.status = Event.Status.DRAFT


@transaction.atomic
def review_submission(*, actor, takedown_id, decision: str, submitted_at: str, note: str = '') -> EventTakedown:
    """Staff 'approve' or 'reject' an edited event.

    `submitted_at` (ISO) is the submission the reviewer was looking at. If the host has submitted a newer version
    since the page loaded, nothing happens, so staff never approve something they haven't read.
    """
    from apps.notifications.services import notify_event_restored, notify_host_of_rejection
    from apps.rsvps.services import promote_into_open_spots

    require_staff(actor)
    if decision not in ('approve', 'reject'):
        raise ValidationError('Unknown decision.')
    event = _lock_event(EventTakedown.objects.values_list('event_id', flat=True).get(pk=takedown_id))
    takedown = EventTakedown.objects.select_for_update().get(pk=takedown_id)
    waiting = event.status == Event.Status.DRAFT and not event.deleted_at and takedown.status == Status.IN_REVIEW
    if not waiting or takedown.submitted_at.isoformat() != submitted_at:
        raise ValidationError('This version is no longer waiting for review. Check the latest one.')

    takedown.reviewed_by = actor
    takedown.reviewed_at = timezone.now()
    takedown.review_note = note.strip()[:MAX_REVIEW_NOTE]
    if decision == 'reject':
        takedown.status = Status.DOWN
        takedown.rejected_content = get_content(event)
        takedown.save()
        notify_host_of_rejection(event=event, note=takedown.review_note)
        return takedown

    _check_ready_to_publish(event)
    takedown.status = Status.RESTORED
    takedown.save()
    event.status = Event.Status.PUBLISHED
    event.published_at = event.published_at or timezone.now()
    event.save(update_fields=['status', 'published_at', 'updated_at'])
    # Followers aren't told again: they heard about the event when it was first published.
    notify_event_restored(event=event)
    promote_into_open_spots(event)
    return takedown


def list_submissions() -> list[EventTakedown]:
    """Edited events waiting for staff, oldest first, each with `changes` since the takedown."""
    takedowns = list(
        EventTakedown.objects.filter(status=Status.IN_REVIEW, event__status=Event.Status.DRAFT,
                                     event__deleted_at__isnull=True)
        .select_related('event__organization', 'event__venue', 'event__host_user__profile')
        .order_by('submitted_at')
    )
    for takedown in takedowns:
        takedown.changes = list_changes(takedown.content, get_content(takedown.event))
        for change in takedown.changes:
            if change['key'] in ('start_at', 'end_at'):
                for side in ('before', 'after'):
                    change[side] = datetime.fromisoformat(change[side]) if change[side] else ''
        takedown.version = takedown.submitted_at.isoformat()
    return takedowns


def count_submissions() -> int:
    return EventTakedown.objects.filter(status=Status.IN_REVIEW, event__status=Event.Status.DRAFT,
                                        event__deleted_at__isnull=True).count()


def remove_draft(event) -> None:
    """Delete a draft for good only if it was never public. Otherwise hide it and keep its reports, RSVPs and
    check-ins. `published_at` alone isn't enough: some events went live without it, such as older seeded ones."""
    if event.published_at or event.takedowns.exists() or event.reports.exists():
        event.deleted_at = timezone.now()
        event.save(update_fields=['deleted_at', 'updated_at'])
    else:
        event.delete()
