from urllib.parse import urlencode

import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.views import get_safe_next_url
from apps.events.models import Event

from .models import RSVP, Ticket
from .services import RSVPServiceError, cancel_rsvp, request_rsvp

SUCCESS_MESSAGES = {
    RSVP.Status.GOING: "You're going! It's on your Profile under My Tickets.",
    RSVP.Status.INTERESTED: 'Marked as interested.',
}


@require_POST
def rsvp_to_event_or_cancel(request: HttpRequest, event_id) -> HttpResponse:
    """RSVP, join the waitlist, tap Interested, or cancel. HTML forms can't send DELETE, so `action` picks."""
    next_url = get_safe_next_url(request)
    if not request.user.is_authenticated:
        return redirect(f"{reverse('login')}?{urlencode({'next': next_url})}")
    event = get_object_or_404(Event, pk=event_id)

    if request.POST.get('action') == 'cancel':
        try:
            rsvp = cancel_rsvp(event_id=event.pk, actor=request.user)
        except (RSVP.DoesNotExist, PermissionDenied):
            messages.error(request, "You don't have an RSVP for this event.")
        else:
            messages.success(request, 'Your RSVP is cancelled.')
        return redirect(next_url)

    try:
        rsvp = request_rsvp(event_id=event.pk, actor=request.user)
    except RSVPServiceError as error:
        messages.error(request, str(error))
    else:
        if rsvp.status == RSVP.Status.WAITLISTED:
            messages.success(request, f"This event is full. You're #{rsvp.waitlist_position} on the waitlist.")
        else:
            messages.success(request, SUCCESS_MESSAGES[rsvp.status])
    return redirect(next_url)


@login_required
@require_GET
def show_ticket(request: HttpRequest, event_id) -> HttpResponse:
    """FR-25: the signed-in user's digital ticket for an event, with the QR code the host scans."""
    from apps.accounts.views import get_account_shell_context

    ticket = (
        Ticket.objects.select_related('rsvp__event', 'rsvp__event__organization')
        .filter(rsvp__event_id=event_id, rsvp__user=request.user, rsvp__status=RSVP.Status.GOING)
        .exclude(rsvp__event__status=Event.Status.DRAFT)  # Taken down by staff.
        .first()
    )
    if ticket is None:
        raise Http404
    # The QR carries only the ticket's random code; the server looks everything else up.
    qr_svg = segno.make(ticket.code, error='m').svg_inline(scale=8, border=2, dark='#000', light='#fff')
    return render(request, 'rsvps/ticket.html', {
        **get_account_shell_context(request.user),
        'active_nav': 'profile',
        'event': ticket.rsvp.event,
        'ticket': ticket,
        'qr_svg': qr_svg,
    })
