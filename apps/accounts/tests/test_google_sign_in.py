"""Sign in with Google. Google is never called: fetch_user_info (or urlopen) is mocked."""
import json
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.gis.geos import Point
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts import google_oauth
from apps.accounts.models import CampusDomain, Profile, User

CONFIGURED = {'GOOGLE_OAUTH_CLIENT_ID': 'client-id', 'GOOGLE_OAUTH_CLIENT_SECRET': 'client-secret',
              'SITE_URL': 'http://testserver'}
FETCH = 'apps.accounts.views.google_oauth.fetch_user_info'


def google_profile(email='alex@gmail.com', verified=True, **extra):
    return {'sub': '1234567890', 'email': email, 'email_verified': verified,
            'given_name': 'Alex', 'family_name': 'Chen', 'name': 'Alex Chen', **extra}


@override_settings(**CONFIGURED)
class GoogleSignInFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        CampusDomain.objects.get_or_create(domain='illinois.edu', defaults={
            'campus_name': 'UIUC', 'center_point': Point(-88.2272, 40.1020, srid=4326)})

    def start(self, next_url=''):
        """Step 1: returns Google's sign-in URL and the state Radar saved."""
        response = self.client.get(reverse('google_login'), {'next': next_url} if next_url else {})
        self.assertEqual(response.status_code, 302)
        return response['Location'], self.client.session['google_sign_in']['state']

    def finish(self, profile=None, state=None, **params):
        """Step 2: Google sends the browser back with a code."""
        query = {'state': state, 'code': 'auth-code', **params}
        with mock.patch(FETCH, return_value=profile or google_profile()) as fetch:
            response = self.client.get(reverse('google_callback'), {k: v for k, v in query.items() if v is not None})
        return response, fetch

    def signed_in_user(self):
        user_id = self.client.session.get('_auth_user_id')
        return User.objects.get(pk=user_id) if user_id else None

    def test_redirects_to_google_with_pkce_and_state(self):
        location, state = self.start()
        url = urlparse(location)
        query = parse_qs(url.query)
        self.assertEqual(f'{url.scheme}://{url.netloc}{url.path}', google_oauth.AUTHORIZE_URL)
        self.assertEqual(query['client_id'], ['client-id'])
        self.assertEqual(query['redirect_uri'], ['http://testserver/accounts/google/callback/'])
        self.assertEqual(query['scope'], ['openid email profile'])
        self.assertEqual(query['state'], [state])
        self.assertEqual(query['code_challenge_method'], ['S256'])
        verifier = self.client.session['google_sign_in']['verifier']
        self.assertEqual(query['code_challenge'], [google_oauth.code_challenge(verifier)])
        self.assertNotIn('client-secret', location)

    def test_a_new_google_user_gets_an_account_and_goes_to_onboarding(self):
        _, state = self.start(next_url='/explore/')
        response, fetch = self.finish(state=state)
        user = self.signed_in_user()
        self.assertEqual((user.email, user.first_name, user.last_name), ('alex@gmail.com', 'Alex', 'Chen'))
        self.assertTrue(user.is_email_verified)
        self.assertFalse(user.is_campus_verified)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(Profile.objects.get(user=user).display_name, 'Alex')
        self.assertEqual(fetch.call_args.kwargs['redirect_uri'], 'http://testserver/accounts/google/callback/')
        self.assertEqual(response['Location'], f"{reverse('onboarding_interests')}?next=%2Fexplore%2F")
        self.assertNotIn('google_sign_in', self.client.session)

    def test_an_existing_account_with_the_same_email_is_signed_in(self):
        existing = User.objects.create_user(username='alex', email='Alex@Gmail.com', password='Old-Pass-123')
        User.objects.filter(pk=existing.pk).update(onboarding_completed=True)
        _, state = self.start(next_url='/explore/')
        response, _ = self.finish(state=state)
        self.assertEqual(self.signed_in_user().pk, existing.pk)
        self.assertEqual(User.objects.count(), 1)
        existing.refresh_from_db()
        self.assertTrue(existing.is_email_verified)
        self.assertTrue(existing.check_password('Old-Pass-123'))  # the password still works
        self.assertEqual(response['Location'], '/explore/')

    def test_a_campus_google_account_is_campus_verified(self):
        _, state = self.start()
        self.finish(profile=google_profile(email='alex2@illinois.edu'), state=state)
        self.assertTrue(self.signed_in_user().is_campus_verified)

    def test_an_email_google_has_not_verified_is_refused(self):
        User.objects.create_user(username='victim', email='victim@gmail.com', password='Old-Pass-123')
        _, state = self.start()
        response, _ = self.finish(profile=google_profile(email='victim@gmail.com', verified=False), state=state)
        self.assertIsNone(self.signed_in_user())
        self.assertTrue(response['Location'].startswith(reverse('login')))
        self.assertContains(self.client.get(response['Location']), 'has not verified the email')

    def test_a_wrong_or_missing_state_is_refused(self):
        self.start()
        for state in ('forged-state', None):
            with self.subTest(state=state):
                response, fetch = self.finish(state=state)
                fetch.assert_not_called()
                self.assertIsNone(self.signed_in_user())
                self.assertTrue(response['Location'].startswith(reverse('login')))

    def test_a_callback_without_starting_is_refused(self):
        response, fetch = self.finish(state='anything')
        fetch.assert_not_called()
        self.assertIsNone(self.signed_in_user())

    def test_the_state_works_only_once(self):
        _, state = self.start()
        self.finish(state=state)
        self.client.logout()
        response, fetch = self.finish(state=state)
        fetch.assert_not_called()
        self.assertIsNone(self.signed_in_user())

    def test_cancelling_at_google_returns_to_sign_in(self):
        _, state = self.start()
        response, fetch = self.finish(state=state, code=None, error='access_denied')
        fetch.assert_not_called()
        self.assertIsNone(self.signed_in_user())
        self.assertContains(self.client.get(response['Location']), 'Google sign-in was cancelled')

    def test_an_inactive_account_cannot_sign_in(self):
        User.objects.create_user(username='gone', email='gone@gmail.com', password='x', is_active=False)
        _, state = self.start()
        self.finish(profile=google_profile(email='gone@gmail.com'), state=state)
        self.assertIsNone(self.signed_in_user())

    def test_google_errors_return_to_sign_in_with_a_message(self):
        _, state = self.start()
        with mock.patch(FETCH, side_effect=google_oauth.GoogleAuthError("We couldn't reach Google. Please try again.")):
            response = self.client.get(reverse('google_callback'), {'state': state, 'code': 'auth-code'})
        self.assertIsNone(self.signed_in_user())
        self.assertContains(self.client.get(response['Location']), 'reach Google')

    def test_an_unsafe_next_is_replaced(self):
        _, state = self.start(next_url='https://evil.example/steal')
        User.objects.create_user(username='alex', email='alex@gmail.com', password='x', onboarding_completed=True)
        response, _ = self.finish(state=state)
        self.assertEqual(response['Location'], reverse('dashboard'))

    def test_the_button_shows_on_sign_in_and_sign_up(self):
        for name in ('login', 'signup'):
            with self.subTest(page=name):
                self.assertContains(self.client.get(reverse(name)), reverse('google_login'))


class GoogleSignInNotConfiguredTests(TestCase):
    @override_settings(GOOGLE_OAUTH_CLIENT_ID='', GOOGLE_OAUTH_CLIENT_SECRET='')
    def test_the_button_is_hidden_and_the_route_falls_back(self):
        for name in ('login', 'signup'):
            with self.subTest(page=name):
                page = self.client.get(reverse(name))
                self.assertNotContains(page, 'Continue with Google')
        response = self.client.get(reverse('google_login'))
        self.assertTrue(response['Location'].startswith(reverse('login')))


@override_settings(**CONFIGURED)
class GoogleOAuthClientTests(TestCase):
    """The HTTP side, with urlopen mocked."""

    def respond(self, *payloads):
        responses = []
        for payload in payloads:
            body = mock.MagicMock()
            body.__enter__.return_value.read.return_value = json.dumps(payload).encode()
            responses.append(body)
        return responses

    @mock.patch('apps.accounts.google_oauth.urllib.request.urlopen')
    def test_exchanges_the_code_then_reads_the_profile(self, urlopen):
        urlopen.side_effect = self.respond({'access_token': 'tok'}, google_profile())
        info = google_oauth.fetch_user_info(code='c', redirect_uri='http://testserver/cb', code_verifier='v' * 43)
        self.assertEqual(info['email'], 'alex@gmail.com')
        token_request, userinfo_request = (call.args[0] for call in urlopen.call_args_list)
        sent = parse_qs(token_request.data.decode())
        self.assertEqual((sent['grant_type'], sent['code_verifier']), (['authorization_code'], ['v' * 43]))
        self.assertEqual(userinfo_request.get_header('Authorization'), 'Bearer tok')

    @mock.patch('apps.accounts.google_oauth.urllib.request.urlopen')
    def test_http_errors_become_a_safe_message(self, urlopen):
        import urllib.error
        urlopen.side_effect = urllib.error.HTTPError('u', 400, 'bad', {}, None)
        with self.assertRaises(google_oauth.GoogleAuthError):
            google_oauth.fetch_user_info(code='c', redirect_uri='r', code_verifier='v' * 43)

    @mock.patch('apps.accounts.google_oauth.urllib.request.urlopen')
    def test_a_profile_without_email_is_refused(self, urlopen):
        urlopen.side_effect = self.respond({'access_token': 'tok'}, {'sub': '1'})
        with self.assertRaises(google_oauth.GoogleAuthError):
            google_oauth.fetch_user_info(code='c', redirect_uri='r', code_verifier='v' * 43)
