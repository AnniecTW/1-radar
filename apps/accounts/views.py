import logging
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from apps.attendance.selectors import count_events_attended, get_semester_attendance
from apps.discovery.selectors import get_campus_timezone
from apps.engagement.selectors import list_saved_events
from apps.engagement.services import remove_saved_event
from apps.events.selectors import list_hosted_events
from apps.interests.selectors import get_selected_interest_ids, list_interests_by_group, list_user_interests
from apps.organizations.models import OrganizationFollow
from apps.organizations.selectors import list_followed_organizations
from apps.organizations.services import set_follow_notifications, unfollow_organization
from apps.rsvps.selectors import list_past_rsvps, list_upcoming_tickets

from . import google_oauth
from .exceptions import AccountDeletionBlockedError, EmailAlreadyRegisteredError, InvalidPasswordResetLinkError, InvalidVerificationTokenError
from .forms import (
    DeleteAccountForm,
    FeedPreferencesForm, ForgotPasswordForm, LocationPreferencesForm, LoginForm, ProfileForm, ResetPasswordForm,
    SignupForm,
)
from .selectors import (
    NOTIFICATION_UPDATES, get_account_deletion_blockers, get_initials, get_preferences, get_recommendation_reset_at,
)
from .services import (
    clear_login_failures,
    delete_account as delete_user_account,
    is_login_locked,
    record_failed_login,
    get_user_for_password_reset,
    request_password_reset as send_password_reset,
    reset_user_password,
    create_user_account,
    get_or_create_profile,
    make_verification_token,
    reset_recommendation_history,
    undo_recommendation_reset,
    save_feed_preferences,
    save_location_preferences,
    send_verification_email,
    sign_in_with_google,
    update_profile,
    verify_user_email,
)

logger = logging.getLogger(__name__)

PROFILE_TABS = (
    ('overview', 'Overview'),
    ('tickets', 'My Tickets'),
    ('saved', 'Saved'),
    ('following', 'Following'),
    ('hosting', 'Hosting'),
    ('past', 'Past events'),
)


def get_safe_next_url(request: HttpRequest) -> str:
    """Return the `next` URL only if it stays on this site; otherwise the dashboard."""
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    is_safe = url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )
    return next_url if is_safe else reverse('dashboard')


def get_onboarding_url(next_url: str) -> str:
    return f"{reverse('onboarding_interests')}?{urlencode({'next': next_url})}"


def get_account_shell_context(user) -> dict:
    """The name and initials the sidebar layout's top bar shows."""
    profile = get_or_create_profile(user)
    display_name = profile.display_name or user.get_full_name() or user.email
    return {'profile': profile, 'display_name': display_name, 'initials': get_initials(display_name)}


def send_verification_email_to(request: HttpRequest) -> bool:
    """Return False instead of raising, so a mail outage never turns signup into a 500."""
    token = make_verification_token(request.user)
    verification_url = request.build_absolute_uri(reverse('verify_email', args=[token]))
    try:
        send_verification_email(request.user, verification_url)
    except Exception:
        logger.exception('Could not send verification email to user %s', request.user.pk)
        messages.error(request, 'We could not send the verification email. Please try resending it.')
        return False
    return True


@require_http_methods(['GET', 'POST'])
def login_user(request: HttpRequest) -> HttpResponse:
    next_url = get_safe_next_url(request)
    if request.user.is_authenticated:
        return redirect(next_url)

    form = LoginForm(request.POST) if request.method == 'POST' else LoginForm()
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email']
        ip_address = request.META.get('REMOTE_ADDR', '')
        if is_login_locked(email=email, ip_address=ip_address):
            form.add_error(None, 'Too many failed sign-in attempts. Try again in 15 minutes.')
            return render(request, 'accounts/login.html', {'form': form, 'next': next_url, **_google_context()},
                          status=429)
        user = authenticate(request, username=email, password=form.cleaned_data['password'])
        if user is None:
            record_failed_login(email=email, ip_address=ip_address)
            # One message for unknown email and wrong password so neither is revealed.
            form.add_error(None, 'Incorrect email or password.')
        else:
            clear_login_failures(email=email)
            login(request, user)
            if not form.cleaned_data['remember']:
                request.session.set_expiry(0)
            return redirect(next_url if user.onboarding_completed else get_onboarding_url(next_url))
    return render(request, 'accounts/login.html', {'form': form, 'next': next_url, **_google_context()})


@require_http_methods(['GET', 'POST'])
def signup_user(request: HttpRequest) -> HttpResponse:
    next_url = get_safe_next_url(request)
    if request.user.is_authenticated:
        return redirect(next_url)

    form = SignupForm(request.POST) if request.method == 'POST' else SignupForm()
    if request.method == 'POST' and form.is_valid():
        try:
            user = create_user_account(
                email=form.cleaned_data['email'],
                password=form.cleaned_data['password1'],
                first_name=form.cleaned_data['first_name'],
                last_name=form.cleaned_data['last_name'],
            )
        except EmailAlreadyRegisteredError:
            form.add_error('email', 'An account with this email already exists.')
        else:
            login(request, user)
            send_verification_email_to(request)
            return redirect(f"{reverse('verification_sent')}?{urlencode({'next': get_onboarding_url(next_url)})}")
    return render(request, 'accounts/signup.html', {'form': form, 'next': next_url, **_google_context()})


# Sign in with Google. The state, PKCE verifier and `next` wait in the session between the two steps.
GOOGLE_SESSION_KEY = 'google_sign_in'


def _google_context() -> dict:
    """Show the Google button only when Google sign-in is configured, so it never appears broken."""
    return {'google_sign_in_enabled': google_oauth.is_configured()}


def _google_redirect_uri() -> str:
    # Built from SITE_URL so it matches the redirect URI registered with Google exactly.
    return settings.SITE_URL.rstrip('/') + reverse('google_callback')


def _back_to_login(request: HttpRequest, message: str, next_url: str) -> HttpResponse:
    messages.error(request, message)
    return redirect(f"{reverse('login')}?{urlencode({'next': next_url})}")


@require_http_methods(['GET'])
def google_login(request: HttpRequest) -> HttpResponse:
    next_url = get_safe_next_url(request)
    if request.user.is_authenticated:
        return redirect(next_url)
    if not google_oauth.is_configured():
        return _back_to_login(request, 'Google sign-in isn’t available right now. Use your email and password.', next_url)
    state, verifier = google_oauth.new_state(), google_oauth.new_code_verifier()
    request.session[GOOGLE_SESSION_KEY] = {'state': state, 'verifier': verifier, 'next': next_url}
    return redirect(google_oauth.authorization_url(
        redirect_uri=_google_redirect_uri(), state=state, code_verifier=verifier,
    ))


@require_http_methods(['GET'])
def google_callback(request: HttpRequest) -> HttpResponse:
    pending = request.session.pop(GOOGLE_SESSION_KEY, None) or {}
    next_url = pending.get('next') or reverse('dashboard')
    state = request.GET.get('state', '')
    if not pending.get('state') or not secrets.compare_digest(state, pending['state']):
        return _back_to_login(request, 'That Google sign-in link expired. Please try again.', next_url)
    if request.GET.get('error'):
        return _back_to_login(request, 'Google sign-in was cancelled.', next_url)
    code = request.GET.get('code', '')
    if not code:
        return _back_to_login(request, 'Google sign-in didn’t work. Please try again.', next_url)
    try:
        info = google_oauth.fetch_user_info(
            code=code, redirect_uri=_google_redirect_uri(), code_verifier=pending['verifier'],
        )
        user, _created = sign_in_with_google(info)
    except google_oauth.GoogleAuthError as error:
        return _back_to_login(request, str(error), next_url)
    except (ValidationError, PermissionDenied) as error:
        message = error.messages[0] if isinstance(error, ValidationError) else 'This account can’t sign in.'
        return _back_to_login(request, message, next_url)
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
    return redirect(next_url if user.onboarding_completed else get_onboarding_url(next_url))


@require_http_methods(['GET', 'POST'])
def request_password_reset(request: HttpRequest) -> HttpResponse:
    """FR-67: same confirmation whether or not the email has an account."""
    form = ForgotPasswordForm(request.POST) if request.method == 'POST' else ForgotPasswordForm()
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email']
        try:
            send_password_reset(
                email=email,
                ip_address=request.META.get('REMOTE_ADDR', ''),
                build_reset_url=lambda uid, token: request.build_absolute_uri(
                    reverse('confirm_password_reset', args=[uid, token])
                ),
            )
        except Exception:
            # A mail outage must not turn into an error page that reveals the account exists.
            logger.exception('Could not send password reset email')
        return render(request, 'accounts/password_reset_sent.html', {'email': email})
    return render(request, 'accounts/forgot_password.html', {'form': form})


@require_http_methods(['GET', 'POST'])
def confirm_password_reset(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    try:
        user = get_user_for_password_reset(uidb64, token)
    except InvalidPasswordResetLinkError:
        return render(request, 'accounts/reset_password.html', {'invalid': True}, status=400)
    form = ResetPasswordForm(request.POST, user=user) if request.method == 'POST' else ResetPasswordForm(user=user)
    if request.method == 'POST' and form.is_valid():
        reset_user_password(user=user, new_password=form.cleaned_data['password1'])
        messages.success(request, 'Your password is changed. Sign in with the new one.')
        return redirect('login')
    return render(request, 'accounts/reset_password.html', {'form': form})


@require_POST
def logout_user(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect('dashboard')


@login_required
@require_http_methods(['GET'])
def show_verification_sent(request: HttpRequest) -> HttpResponse:
    return render(request, 'accounts/verification.html', {
        'state': 'verified' if request.user.is_email_verified else 'sent',
        'next': get_safe_next_url(request),
    })


@login_required
@require_POST
def resend_verification_email(request: HttpRequest) -> HttpResponse:
    next_url = get_safe_next_url(request)
    if not request.user.is_email_verified:
        if send_verification_email_to(request):
            messages.info(request, 'We sent you a new verification link.')
    return redirect(f"{reverse('verification_sent')}?{urlencode({'next': next_url})}")


@require_http_methods(['GET'])
def verify_email(request: HttpRequest, token: str) -> HttpResponse:
    """Works without a session: people often open the link on a different device."""
    try:
        user = verify_user_email(token)
    except InvalidVerificationTokenError:
        return render(request, 'accounts/verification.html', {'state': 'invalid'}, status=400)
    next_url = reverse('dashboard') if user.onboarding_completed else get_onboarding_url(reverse('dashboard'))
    return render(request, 'accounts/verification.html', {'state': 'verified', 'next': next_url})


@login_required
@require_http_methods(['GET'])
def show_profile(request: HttpRequest) -> HttpResponse:
    """The signed-in user's dashboard. Students have no public profile page in the MVP (FR-4)."""
    now = timezone.now()
    user = request.user
    tab = request.GET.get('tab', 'overview')
    if tab not in dict(PROFILE_TABS):
        tab = 'overview'

    tickets = list(list_upcoming_tickets(user, now))
    saved_events = list(list_saved_events(user, now))
    follows = list(list_followed_organizations(user))
    context = {
        **get_account_shell_context(user),
        'active_page': 'profile',
        'tab': tab,
        'tabs': PROFILE_TABS,
        'tickets': tickets,
        'saved_events': saved_events,
        'follows': follows,
        'attended_count': count_events_attended(user),
        'interests': list_user_interests(user),
        'semester': get_semester_attendance(user, now),
    }
    if tab == 'hosting':
        context['hosted_events'] = list_hosted_events(user)
    elif tab == 'past':
        context['past_rsvps'] = list_past_rsvps(user, now)
    # Dates render in campus time, not the server's UTC.
    with timezone.override(get_campus_timezone()):
        return render(request, 'accounts/profile.html', context)


@login_required
@require_http_methods(['GET', 'POST'])
def edit_profile(request: HttpRequest) -> HttpResponse:
    shell = get_account_shell_context(request.user)
    profile = shell['profile']
    form = ProfileForm(request.POST) if request.method == 'POST' else ProfileForm(initial={
        'display_name': shell['display_name'],
        'bio': profile.bio,
        'major': profile.major or '',
        'graduation_year': profile.graduation_year,
    })
    if request.method == 'POST' and form.is_valid():
        update_profile(user=request.user, **form.cleaned_data)
        messages.success(request, 'Your profile is saved.')
        return redirect('profile')
    return render(request, 'accounts/profile_edit.html', {**shell, 'form': form, 'active_page': 'profile'})


@login_required
@require_http_methods(['GET', 'POST'])
def edit_preferences(request: HttpRequest) -> HttpResponse:
    """Feed & notifications: interests (FR-9), delivery settings, and the Following list (FR-58, FR-59)."""
    shell = get_account_shell_context(request.user)
    saved = get_preferences(shell['profile'])
    form = FeedPreferencesForm(request.POST) if request.method == 'POST' else FeedPreferencesForm()
    if request.method == 'POST' and form.is_valid():
        save_feed_preferences(user=request.user, cleaned_data=form.cleaned_data)
        messages.success(request, 'Your preferences are saved.')
        return redirect('preferences')

    if form.is_bound:
        # Keep what the person just chose on screen when the form has errors.
        selected_ids = {int(pk) for pk in request.POST.getlist('interests') if pk.isdigit()}
        is_on = lambda name: name in request.POST
        default_tab = request.POST.get('default_tab', saved['feed']['default_tab'])
        free_only = is_on('free_only')
    else:
        selected_ids = get_selected_interest_ids(request.user)
        is_on = lambda name: saved['notifications'][name.rsplit('_', 1)[0]][name.rsplit('_', 1)[1]]
        default_tab = saved['feed']['default_tab']
        free_only = saved['feed']['free_only']
    return render(request, 'accounts/preferences.html', {
        **shell,
        'form': form,
        'active_page': 'profile',
        'preferences_page': 'feed',
        'groups': list_interests_by_group(),
        'selected_ids': selected_ids,
        'notifications': [
            {'key': key, 'label': label, 'app': is_on(f'{key}_app'), 'email': is_on(f'{key}_email')}
            for key, label in NOTIFICATION_UPDATES
        ],
        'default_tab': default_tab,
        'free_only': free_only,
        'follows': list_followed_organizations(request.user),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def edit_account_preferences(request: HttpRequest) -> HttpResponse:
    """Account & privacy: location and map settings, sign-in details, and privacy notes."""
    shell = get_account_shell_context(request.user)
    form = LocationPreferencesForm(request.POST) if request.method == 'POST' else LocationPreferencesForm()
    if request.method == 'POST':
        if form.is_valid():
            save_location_preferences(user=request.user, cleaned_data=form.cleaned_data)
            messages.success(request, 'Your preferences are saved.')
            response = redirect('account_preferences')
            if form.cleaned_data['use'] == 'off':
                # Forget any location this browser shared for recommendations.
                from apps.discovery.recommendations import LOCATION_COOKIE
                response.delete_cookie(LOCATION_COOKIE)
            return response
        messages.error(request, 'We could not save those settings. Please try again.')
    return render(request, 'accounts/preferences_account.html', {
        **shell,
        'active_page': 'profile',
        'preferences_page': 'account',
        'location': get_preferences(shell['profile'])['location'],
        'history_reset_at': get_recommendation_reset_at(shell['profile']),
        'history_undo': _pending_history_undo(request),
    })


# "Clear recommendation history" can be undone for this long, from the note it leaves on Account & privacy.
HISTORY_UNDO_SESSION_KEY = 'recommendation_history_undo'
HISTORY_UNDO_WINDOW = timedelta(minutes=10)


def _pending_history_undo(request: HttpRequest) -> dict | None:
    pending = request.session.get(HISTORY_UNDO_SESSION_KEY)
    try:
        if pending and timezone.now() - datetime.fromisoformat(pending['reset_at']) <= HISTORY_UNDO_WINDOW:
            return pending
    except (KeyError, TypeError, ValueError):
        pass
    request.session.pop(HISTORY_UNDO_SESSION_KEY, None)
    return None


@login_required
@require_POST
def clear_recommendation_history(request: HttpRequest) -> HttpResponse:
    """Recommendations start over from the user's interests and follows. Nothing is deleted, so it can be undone."""
    now = timezone.now()
    previous = reset_recommendation_history(user=request.user, now=now)
    request.session[HISTORY_UNDO_SESSION_KEY] = {'reset_at': now.isoformat(), 'previous': previous}
    return redirect(f"{reverse('account_preferences')}#recommendation-history")


@login_required
@require_POST
def undo_clear_recommendation_history(request: HttpRequest) -> HttpResponse:
    pending = _pending_history_undo(request)
    request.session.pop(HISTORY_UNDO_SESSION_KEY, None)
    if pending and undo_recommendation_reset(user=request.user, reset_at=pending['reset_at'],
                                             previous=pending['previous']):
        messages.success(request, 'Your recommendation history is back.')
    else:
        messages.error(request, 'That can no longer be undone.')
    return redirect(f"{reverse('account_preferences')}#recommendation-history")


@login_required
@require_http_methods(['GET', 'POST'])
def change_password(request: HttpRequest) -> HttpResponse:
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        # Changing the password would otherwise sign this session out.
        update_session_auth_hash(request, user)
        messages.success(request, 'Your password is changed.')
        return redirect('account_preferences')
    return render(request, 'accounts/password_change.html', {
        **get_account_shell_context(request.user), 'form': form, 'active_page': 'profile',
    })


@login_required
@require_POST
def update_followed_organization(request: HttpRequest, slug: str) -> HttpResponse:
    """Mute, unmute or unfollow from any Following list."""
    follow = get_object_or_404(
        OrganizationFollow.objects.select_related('organization'), user=request.user, organization__slug=slug
    )
    organization = follow.organization
    action = request.POST.get('action')
    if action == 'mute':
        set_follow_notifications(user=request.user, organization=organization, notify=False)
        messages.success(request, f'{organization.name} is muted. You still follow it.')
    elif action == 'unmute':
        set_follow_notifications(user=request.user, organization=organization, notify=True)
        messages.success(request, f'Notifications from {organization.name} are back on.')
    elif action == 'unfollow':
        unfollow_organization(user=request.user, organization=organization)
        messages.success(request, f'You unfollowed {organization.name}.')
    return redirect(get_safe_next_url(request))


@login_required
@require_POST
def remove_from_saved(request: HttpRequest, event_id) -> HttpResponse:
    remove_saved_event(user=request.user, event_id=event_id)
    messages.success(request, 'Removed from your saved events.')
    return redirect(get_safe_next_url(request))


@login_required
@require_http_methods(['GET', 'POST'])
def delete_account(request: HttpRequest) -> HttpResponse:
    """FR-69: list every blocker; offer the password confirmation only when none remain."""
    blockers = get_account_deletion_blockers(request.user)
    form = DeleteAccountForm(request.POST or None)
    if request.method == 'POST' and not blockers['has_blockers'] and form.is_valid():
        try:
            delete_user_account(user=request.user, password=form.cleaned_data['password'])
        except ValidationError as error:
            form.add_error('password', error.messages[0])
        except AccountDeletionBlockedError:
            return redirect('delete_account')
        else:
            logout(request)
            messages.success(request, 'Your account was deleted.')
            return redirect('dashboard')
    return render(request, 'accounts/delete_account.html', {
        **get_account_shell_context(request.user), 'active_page': 'profile', 'blockers': blockers, 'form': form,
    })
