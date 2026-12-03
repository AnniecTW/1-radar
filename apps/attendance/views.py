from urllib.parse import urlencode
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.events.models import Event

from .permissions import user_can_check_in_attendees
from .selectors import get_checkin_counts, list_checkin_attendees
from .services import check_in_with_ticket, manual_check_in


def _get_checkin_event_or_404(user, event_id):
    """FR-30: only the host, an Owner/Admin, or Check-in Staff assigned to the event may open Check-in mode."""
    event = get_object_or_404(Event.objects.select_related('organization'), pk=event_id)
    if not user_can_check_in_attendees(user, event):
        raise Http404
    return event


def _attendee_name(user):
    profile = getattr(user, 'profile', None)
    return (profile.display_name if profile else '') or user.username


def _error_text(error):
    return ' '.join(error.messages) if hasattr(error, 'messages') else str(error)


@login_required
@require_GET
def show_checkin_mode(request, event_id):
    """Camera scanner, live counter, and an attendee list for manual check-in (FR-30, FR-32)."""
    from apps.accounts.views import get_account_shell_context

    event = _get_checkin_event_or_404(request.user, event_id)
    query = request.GET.get('q', '')
    return render(request, 'attendance/checkin_mode.html', {
        **get_account_shell_context(request.user),
        'active_nav': 'my_dashboard',
        'event': event,
        'query': query,
        'attendees': list_checkin_attendees(event, query),
        'counts': get_checkin_counts(event),
        'checkin_open': event.status == Event.Status.PUBLISHED and event.is_free and event.rsvp_required,
    })


@login_required
@require_POST
def scan_ticket(request, event_id):
    """FR-31: validate one scanned QR code and return a pass/fail result as JSON."""
    event = _get_checkin_event_or_404(request.user, event_id)
    code = request.POST.get('code', '').strip()
    try:
        checkin = check_in_with_ticket(actor=request.user, event_id=event.pk, ticket_code=code)
    except PermissionDenied:
        raise Http404
    except ValidationError as error:
        return JsonResponse({'ok': False, 'message': _error_text(error), **get_checkin_counts(event)})
    return JsonResponse({
        'ok': True,
        'message': f'Checked in — {_attendee_name(checkin.user)}',
        **get_checkin_counts(event),
    })


@login_required
@require_POST
def check_in_manually(request, event_id):
    """FR-32: check in a Going attendee picked from the list (fallback for dead phones)."""
    event = _get_checkin_event_or_404(request.user, event_id)
    try:
        checkin = manual_check_in(
            actor=request.user, event_id=event.pk, attendee_id=UUID(request.POST.get('attendee_id', ''))
        )
    except PermissionDenied:
        raise Http404
    except (ValueError, ValidationError) as error:
        messages.error(request, _error_text(error) if hasattr(error, 'messages') else 'Choose an attendee.')
    else:
        messages.success(request, f'Checked in — {_attendee_name(checkin.user)}')
    url = reverse('checkin_mode', args=[event.pk])
    query = request.POST.get('q', '')
    return redirect(f'{url}?{urlencode({"q": query})}' if query else url)
