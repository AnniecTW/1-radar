from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.events.models import Event

from .services import delete_review, save_review


@require_POST
def review_event(request, event_id):
    """Save, edit or delete the signed-in person's review, then go back to the reviews on the event page."""
    event = Event.objects.filter(pk=event_id, deleted_at__isnull=True).exclude(slug__isnull=True).first()
    if event is None:
        raise Http404
    back = f"{reverse('event_detail', args=[event.slug])}#reviews"
    if not request.user.is_authenticated:
        return redirect(f"{reverse('login')}?{urlencode({'next': back})}")
    if request.POST.get('action') == 'delete':
        if delete_review(user=request.user, event=event):
            messages.success(request, 'Your review was deleted.')
        return redirect(back)
    try:
        save_review(user=request.user, event=event, rating=request.POST.get('rating'),
                    comment=request.POST.get('comment', ''), now=timezone.now(),
                    went=request.POST.get('went') == '1')
    except PermissionDenied as error:
        messages.error(request, str(error))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, 'Thanks! Your review is posted.')
    return redirect(back)
