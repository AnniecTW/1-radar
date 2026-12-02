"""Sign in with Google: the OAuth 2.0 / OpenID Connect authorization-code flow with PKCE.

Only the Google side lives here (building the sign-in URL, exchanging the code, reading the profile).
Deciding which Radar account to sign in is `sign_in_with_google` in services.py.

Google is called with plain HTTPS requests, like the other external services in Radar. The profile is read
from Google's userinfo endpoint with the access token from the code exchange, so no ID-token signature
checking is needed.
"""
import base64
import hashlib
import json
import logging
import secrets
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

AUTHORIZE_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
USERINFO_URL = 'https://openidconnect.googleapis.com/v1/userinfo'
SCOPES = 'openid email profile'
TIMEOUT_SECONDS = 10


class GoogleAuthError(Exception):
    """Google sign-in didn't complete. The message is safe to show the user."""


def is_configured() -> bool:
    return bool(getattr(settings, 'GOOGLE_OAUTH_CLIENT_ID', '') and getattr(settings, 'GOOGLE_OAUTH_CLIENT_SECRET', ''))


def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_code_verifier() -> str:
    return secrets.token_urlsafe(64)  # 86 characters, within PKCE's 43–128


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def authorization_url(*, redirect_uri: str, state: str, code_verifier: str) -> str:
    query = {
        'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': SCOPES,
        'state': state,
        'code_challenge': code_challenge(code_verifier),
        'code_challenge_method': 'S256',
        'prompt': 'select_account',
    }
    return f'{AUTHORIZE_URL}?{urllib.parse.urlencode(query)}'


def _request_json(request: urllib.request.Request, what: str) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        # Google's error body can echo request details; log only the status.
        logger.warning('Google %s failed with HTTP %s', what, error.code)
        raise GoogleAuthError("Google sign-in didn't work. Please try again.") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        logger.warning('Google %s unavailable (%s)', what, type(error).__name__)
        raise GoogleAuthError("We couldn't reach Google. Please try again.") from None
    if not isinstance(data, dict):
        raise GoogleAuthError("Google sign-in didn't work. Please try again.")
    return data


def fetch_user_info(*, code: str, redirect_uri: str, code_verifier: str) -> dict:
    """Exchange the authorization code for an access token, then return Google's profile for that user.

    The returned dict has at least `sub`, `email` and `email_verified`; usually also `given_name`,
    `family_name` and `name`.
    """
    body = urllib.parse.urlencode({
        'code': code,
        'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
        'client_secret': settings.GOOGLE_OAUTH_CLIENT_SECRET,
        'redirect_uri': redirect_uri,
        'grant_type': 'authorization_code',
        'code_verifier': code_verifier,
    }).encode('ascii')
    token_request = urllib.request.Request(
        TOKEN_URL, data=body, method='POST', headers={'Content-Type': 'application/x-www-form-urlencoded'},
    )
    access_token = _request_json(token_request, 'token exchange').get('access_token')
    if not access_token:
        raise GoogleAuthError("Google sign-in didn't work. Please try again.")

    userinfo_request = urllib.request.Request(USERINFO_URL, headers={'Authorization': f'Bearer {access_token}'})
    info = _request_json(userinfo_request, 'profile request')
    if not info.get('sub') or not info.get('email'):
        raise GoogleAuthError("Google didn't share an email address for this account.")
    return info
