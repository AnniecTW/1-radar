from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .services import FlyerUploadError, process_flyer, upload_form_context


@login_required
@require_http_methods(['GET', 'POST'])
def upload_flyer_page(request):
    """Snap-a-Flyer step 1: upload a flyer photo. Step 2 is the Create Event form, pre-filled.

    The Create Event page posts here from its pop-up with Accept: application/json, and gets
    {"redirect": url} or {"error": message} back so a problem shows in the pop-up.
    """
    from apps.accounts.views import get_account_shell_context

    user = request.user
    wants_json = 'application/json' in request.headers.get('Accept', '')
    context = {**get_account_shell_context(user), 'active_nav': 'create_event'}
    if not user.is_campus_verified:
        if wants_json and request.method == 'POST':
            return JsonResponse({'error': 'A verified campus member is required to host events.'}, status=403)
        context['needs_campus'] = True
        return render(request, 'flyers/upload.html', context)

    error = None
    if request.method == 'POST':
        upload = request.FILES.get('flyer')
        if not upload:
            error = 'Choose a photo of your flyer first.'
        else:
            try:
                flyer = process_flyer(user=user, upload=upload)
            except FlyerUploadError as exc:
                error = str(exc)
            except PermissionDenied:
                error = 'A verified campus member is required to host events.'
            else:
                if flyer.status != flyer.Status.SUCCEEDED:
                    notice = "We couldn't read this flyer, so fill in the form yourself."
                    if flyer.image:
                        notice += ' Your flyer is already attached as the cover image.'
                    messages.warning(request, notice)
                elif not flyer.image:
                    # Content moderation couldn't be reached, so the image wasn't kept.
                    messages.warning(
                        request,
                        "We couldn't check the flyer image right now, so it isn't attached as the cover. "
                        'Add a cover image yourself if you like.',
                    )
                review_url = f"{reverse('create_event')}?flyer={flyer.pk}"
                if wants_json:
                    return JsonResponse({'redirect': review_url})
                return redirect(review_url)

    form_context = upload_form_context(user)
    if wants_json and error:
        return JsonResponse({'error': error, 'uploads_left': form_context['uploads_left']}, status=400)
    context.update({'error': error, **form_context})
    return render(request, 'flyers/upload.html', context, status=400 if error else 200)
