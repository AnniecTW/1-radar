from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.events.models import Event
from apps.rsvps.models import RSVP, Ticket

from .models import CheckIn
from .permissions import user_can_check_in_attendees


def _require_checkin_open(event):
    """Only published, free, RSVP-required events have Radar tickets to check in."""
    if event.status != Event.Status.PUBLISHED:
        raise ValidationError('Check-in is only open for published events.')
    if not (event.is_free and event.rsvp_required):
        raise ValidationError('This event has no Radar tickets to check in.')


def _checked_in_message(when):
    from apps.discovery.selectors import get_campus_timezone

    local = timezone.localtime(when, get_campus_timezone())
    return f"Already checked in at {local.strftime('%I:%M %p').lstrip('0')}."


@transaction.atomic
def check_in_with_ticket(*, actor, event_id, ticket_code):
    event = Event.objects.select_for_update().get(pk=event_id)
    if not user_can_check_in_attendees(actor, event):
        raise PermissionDenied('You are not assigned to check in this event.')
    _require_checkin_open(event)
    ticket = Ticket.objects.select_for_update().select_related('rsvp__user', 'rsvp__event').filter(
        code=ticket_code
    ).first()
    if ticket is None:
        raise ValidationError('Ticket not recognised.')
    if ticket.rsvp.event_id != event.pk:
        raise ValidationError('Ticket not for this event.')
    if ticket.status == Ticket.Status.USED and ticket.used_at:
        raise ValidationError(_checked_in_message(ticket.used_at))
    if ticket.status != Ticket.Status.VALID:
        raise ValidationError('This ticket is no longer valid.')
    checkin, created = CheckIn.objects.get_or_create(
        event=event,
        user=ticket.rsvp.user,
        defaults={
            'ticket': ticket,
            'method': CheckIn.Method.HOST_SCAN,
            'checked_in_by': actor,
        },
    )
    if not created:
        raise ValidationError(_checked_in_message(checkin.checked_in_at))
    ticket.status = Ticket.Status.USED
    ticket.used_at = timezone.now()
    ticket.save(update_fields=['status', 'used_at'])
    return checkin


@transaction.atomic
def manual_check_in(*, actor, event_id, attendee_id):
    event = Event.objects.select_for_update().get(pk=event_id)
    if not user_can_check_in_attendees(actor, event):
        raise PermissionDenied('You are not assigned to check in this event.')
    _require_checkin_open(event)
    rsvp = RSVP.objects.select_for_update().filter(
        event=event, user_id=attendee_id, status=RSVP.Status.GOING
    ).first()
    if rsvp is None:
        raise ValidationError('The attendee must have a Going RSVP.')
    ticket = Ticket.objects.filter(rsvp=rsvp).first()
    checkin, created = CheckIn.objects.get_or_create(
        event=event,
        user_id=attendee_id,
        defaults={
            'ticket': ticket,
            'method': CheckIn.Method.MANUAL,
            'checked_in_by': actor,
        },
    )
    if not created:
        raise ValidationError(_checked_in_message(checkin.checked_in_at))
    if checkin.ticket_id:
        Ticket.objects.filter(pk=checkin.ticket_id).update(
            status=Ticket.Status.USED, used_at=timezone.now()
        )
    return checkin
