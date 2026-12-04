"""Content moderation (Azure AI Content Safety). Azure is never called: urlopen or _analyze is mocked."""
import base64
import io
import json
import os
import shutil
import tempfile
import urllib.error
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.ai import moderation
from apps.events.models import Event
from apps.events.tests.test_my_events import HostTestCase
from apps.flyers.models import FlyerUpload
from apps.flyers.tests.test_flyer_flow import CALL_MODEL, flyer_file
from apps.interests.models import Interest
from apps.organizations.models import Organization

ENABLED = {
    'CONTENT_SAFETY_ENABLED': True,
    'AZURE_CONTENT_SAFETY_ENDPOINT': 'https://radar-test.cognitiveservices.azure.com/',
    'AZURE_CONTENT_SAFETY_KEY': 'test-key',
}
URLOPEN = 'apps.ai.moderation.urllib.request.urlopen'
ANALYZE = 'apps.ai.moderation._analyze'
MEDIA = tempfile.mkdtemp()
LOCAL_STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
CLEAN = {'Hate': 0, 'Sexual': 0, 'Violence': 0, 'SelfHarm': 0}


def azure_response(**severities):
    scores = {**CLEAN, **severities}
    body = mock.MagicMock()
    body.__enter__.return_value.read.return_value = json.dumps(
        {'categoriesAnalysis': [{'category': c, 'severity': s} for c, s in scores.items()]}).encode()
    return body


def image_bytes(size=(200, 200), mode='RGB', fmt='PNG'):
    buffer = io.BytesIO()
    Image.new(mode, size, 'orange').save(buffer, fmt)
    return buffer.getvalue()


def scores(image=None, text=None):
    """A stand-in for _analyze: each argument is a dict of severities, or an exception to raise."""
    def analyze(operation, body):
        result = image if operation == 'image:analyze' else text
        if isinstance(result, type) and issubclass(result, Exception):
            raise result
        return {**CLEAN, **(result or {})}
    return analyze


class DefaultsTests(SimpleTestCase):
    def test_tests_run_with_moderation_off(self):
        """So no test anywhere calls Azure, even with the keys in the environment."""
        from django.conf import settings
        self.assertFalse(settings.CONTENT_SAFETY_ENABLED)
        self.assertFalse(moderation.is_enabled())


@override_settings(**ENABLED)
class ModerationTests(SimpleTestCase):
    def test_off_without_keys_or_during_tests(self):
        for settings in ({'AZURE_CONTENT_SAFETY_KEY': ''}, {'AZURE_CONTENT_SAFETY_ENDPOINT': ''},
                         {'CONTENT_SAFETY_ENABLED': False}):
            with self.subTest(settings=settings), override_settings(**settings), mock.patch(URLOPEN) as urlopen:
                self.assertEqual(moderation.check_image(image_bytes()).status, moderation.OFF)
                self.assertEqual(moderation.check_text('anything').status, moderation.OFF)
                urlopen.assert_not_called()

    @mock.patch(URLOPEN)
    def test_an_image_request_and_an_allowed_result(self, urlopen):
        urlopen.return_value = azure_response()
        data = image_bytes()
        self.assertEqual(moderation.check_image(data), moderation.Verdict(moderation.ALLOWED))
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, 'https://radar-test.cognitiveservices.azure.com/contentsafety/'
                                           'image:analyze?api-version=2024-09-01')
        self.assertEqual(request.get_header('Ocp-apim-subscription-key'), 'test-key')
        self.assertEqual(base64.b64decode(json.loads(request.data)['image']['content']), data)  # sent unchanged

    @mock.patch(URLOPEN)
    def test_medium_or_higher_severity_is_blocked(self, urlopen):
        urlopen.return_value = azure_response(Sexual=4, Violence=6, Hate=2)
        verdict = moderation.check_image(image_bytes())
        self.assertEqual(verdict, moderation.Verdict(moderation.BLOCKED, ('Sexual', 'Violence')))
        self.assertIn('sexual or violent content', moderation.blocked_message(verdict, 'image'))

    @mock.patch(URLOPEN)
    def test_the_threshold_is_a_setting(self, urlopen):
        urlopen.return_value = azure_response(Hate=2)
        with override_settings(CONTENT_SAFETY_BLOCK_SEVERITY=2):
            self.assertTrue(moderation.check_text('x').blocked)
        urlopen.return_value = azure_response(Hate=2)
        self.assertFalse(moderation.check_text('x').blocked)

    @mock.patch(URLOPEN)
    def test_failures_are_unavailable_and_never_log_the_key(self, urlopen):
        failures = [urllib.error.HTTPError('u', 401, 'denied', {}, None), urllib.error.URLError('down'),
                    TimeoutError(), None]
        for failure in failures:
            with self.subTest(failure=failure):
                if failure is None:  # a reply without scores
                    body = mock.MagicMock()
                    body.__enter__.return_value.read.return_value = b'{"error": "odd"}'
                    urlopen.side_effect, urlopen.return_value = None, body
                else:
                    urlopen.side_effect = failure
                with self.assertLogs('apps.ai.moderation', 'WARNING') as logs:
                    self.assertTrue(moderation.check_image(image_bytes()).unavailable)
                self.assertNotIn('test-key', '\n'.join(logs.output))

    @mock.patch(URLOPEN)
    def test_images_azure_would_reject_are_converted_first(self, urlopen):
        urlopen.return_value = azure_response()
        for data in (image_bytes((20, 20)), image_bytes((60, 60), fmt='ICO'), image_bytes((80, 80), mode='RGBA')):
            moderation.check_image(data)
            sent = base64.b64decode(json.loads(urlopen.call_args.args[0].data)['image']['content'])
            with Image.open(io.BytesIO(sent)) as image:
                self.assertGreaterEqual(min(image.size), 50)
                self.assertIn(image.format, moderation.ACCEPTED_FORMATS)

    @mock.patch(URLOPEN)
    def test_an_unreadable_image_is_unavailable(self, urlopen):
        with self.assertLogs('apps.ai.moderation', 'WARNING'):
            self.assertTrue(moderation.check_image(b'not an image' * 400_000).unavailable)
        urlopen.assert_not_called()

    @mock.patch(URLOPEN)
    def test_text_is_joined_and_long_text_is_split(self, urlopen):
        urlopen.return_value = azure_response()
        self.assertEqual(moderation.check_text('', None, '  ').status, moderation.ALLOWED)
        urlopen.assert_not_called()
        moderation.check_text('Title', 'Description')
        self.assertEqual(json.loads(urlopen.call_args.args[0].data)['text'], 'Title\n\nDescription')
        urlopen.reset_mock()
        urlopen.side_effect = [azure_response(), azure_response(Hate=6), azure_response()]
        self.assertEqual(moderation.check_text('a' * 16_000), moderation.Verdict(moderation.BLOCKED, ('Hate',)))
        self.assertEqual(urlopen.call_count, 3)

    @mock.patch(URLOPEN)
    def test_text_with_one_piece_unavailable_and_none_blocked_is_unavailable(self, urlopen):
        urlopen.side_effect = [azure_response(), TimeoutError()]
        with self.assertLogs('apps.ai.moderation', 'WARNING'):
            self.assertTrue(moderation.check_text('a' * 8_000).unavailable)

    def test_upload_validation_rewinds_the_file(self):
        upload = SimpleUploadedFile('cover.png', image_bytes(), content_type='image/png')
        for result, message in ((scores(image={'Hate': 4}), 'hateful'), (scores(image=moderation._Unavailable),
                                                                           "couldn't check")):
            with self.subTest(message=message), mock.patch(ANALYZE, side_effect=result):
                with self.assertRaisesMessage(ValidationError, message):
                    moderation.validate_uploaded_image(upload)
                self.assertEqual(upload.tell(), 0)
        with mock.patch(ANALYZE, side_effect=scores()):
            moderation.validate_uploaded_image(upload)  # allowed: no error


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=LOCAL_STORAGES, **ENABLED)
class FlyerModerationTests(HostTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        super().setUp()
        day = timezone.localdate() + timedelta(days=10)
        self.answer = json.dumps({'title': 'Robot Battle Night', 'description': 'Build a bot, then battle it.',
                                  'date': f'{day:%b} {day.day}', 'start_time': '7 PM', 'location': 'Siebel'})

    def stored(self):
        folder = os.path.join(MEDIA, 'flyers')
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def upload(self, analyze, blocked=False):
        with mock.patch(ANALYZE, side_effect=analyze), \
                mock.patch(CALL_MODEL, return_value=self.answer) as call:
            if not blocked:
                return self.client.post(reverse('upload_flyer'), {'flyer': flyer_file()}), call
            with self.assertLogs('apps.flyers.services', 'WARNING'):
                return self.client.post(reverse('upload_flyer'), {'flyer': flyer_file()}), call

    def test_a_clean_flyer_is_read_and_attached_as_before(self):
        response, _ = self.upload(scores())
        flyer = FlyerUpload.objects.get()
        self.assertEqual(flyer.status, FlyerUpload.Status.SUCCEEDED)
        self.assertTrue(flyer.image.endswith('.jpg'))
        self.assertEqual(self.client.get(response['Location']).context['pending_cover']['url'], flyer.image)

    def test_a_blocked_image_is_refused_before_the_ai_reads_it(self):
        before = self.stored()
        response, call = self.upload(scores(image={'Sexual': 6}), blocked=True)
        self.assertContains(response, 'appears to contain sexual content', status_code=400)
        call.assert_not_called()  # no Cloudflare call is spent on it
        flyer = FlyerUpload.objects.get()  # still counts toward the daily limit
        self.assertEqual((flyer.status, flyer.image), (FlyerUpload.Status.FAILED, ''))
        self.assertIn('Sexual', flyer.error_message)
        self.assertEqual(self.stored(), before)

    def test_blocked_text_on_the_flyer_is_refused_and_the_image_deleted(self):
        before = self.stored()
        response, _ = self.upload(scores(text={'Hate': 4}), blocked=True)
        self.assertContains(response, 'appears to contain hateful content', status_code=400)
        flyer = FlyerUpload.objects.get()
        self.assertEqual((flyer.status, flyer.image, flyer.extracted_data), (FlyerUpload.Status.FAILED, '', None))
        self.assertEqual(self.stored(), before)

    def test_when_moderation_is_down_the_flyer_is_read_but_not_attached(self):
        before = self.stored()
        with self.assertLogs('apps.ai.moderation', 'WARNING'):
            with mock.patch(URLOPEN, side_effect=urllib.error.URLError('down')), \
                    mock.patch(CALL_MODEL, return_value=self.answer):
                response = self.client.post(reverse('upload_flyer'), {'flyer': flyer_file()})
        flyer = FlyerUpload.objects.get()
        self.assertEqual((flyer.status, flyer.image), (FlyerUpload.Status.SUCCEEDED, ''))
        self.assertEqual(self.stored(), before)
        page = self.client.get(response['Location'])
        self.assertContains(page, 'value="Robot Battle Night"')  # still pre-filled
        self.assertContains(page, "We couldn&#x27;t check the flyer image right now")
        self.assertNotContains(page, 'Your flyer</h2>')
        self.assertIsNone(page.context['pending_cover'])


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=LOCAL_STORAGES, **ENABLED)
class EventFormModerationTests(HostTestCase):
    def setUp(self):
        super().setUp()
        self.tech = Interest.objects.create(name='Robots', slug='robots-moderation', is_active=True)

    def post(self, analyze, **extra):
        data = {
            'host': 'me', 'title': 'Robot Battle Night', 'description': 'Build a bot, then battle it.',
            'interests': [self.tech.pk], 'date': (timezone.localdate() + timedelta(days=10)).isoformat(),
            'start_time': '19:00', 'end_time': '21:00', 'location_text': 'Siebel 1404',
            'kind': 'rsvp', 'visibility': 'public', 'action': 'publish', **extra,
        }
        with mock.patch(ANALYZE, side_effect=analyze) as analyze_call:
            return self.client.post(reverse('create_event'), data), analyze_call

    def test_clean_text_and_cover_publish(self):
        cover = SimpleUploadedFile('cover.png', image_bytes(), content_type='image/png')
        self.post(scores(), cover=cover)
        self.assertIn('event_covers/', Event.objects.get(title='Robot Battle Night').cover_image)

    def test_blocked_text_is_not_saved(self):
        response, _ = self.post(scores(text={'Hate': 6}), description='[hateful words]')
        self.assertContains(response, 'appears to contain hateful content')
        self.assertFalse(Event.objects.exists())

    def test_the_text_sent_includes_title_description_and_details(self):
        _, analyze = self.post(scores(), price_text='')
        sent = analyze.call_args_list[0].args[1]['text']
        self.assertIn('Robot Battle Night', sent)
        self.assertIn('Build a bot', sent)
        self.assertIn('Siebel 1404', sent)

    def test_a_blocked_cover_is_refused_and_never_kept(self):
        cover = SimpleUploadedFile('cover.png', image_bytes(), content_type='image/png')
        response, _ = self.post(scores(image={'Violence': 4}), cover=cover)
        self.assertContains(response, 'appears to contain violent content')
        self.assertFalse(Event.objects.exists())
        self.assertIsNone(response.context['pending_cover'])

    def test_text_goes_through_when_moderation_is_down(self):
        self.post(scores(text=moderation._Unavailable))
        self.assertTrue(Event.objects.filter(title='Robot Battle Night').exists())

    AGENDA = {'agenda_time': ['19:00', '19:30'], 'agenda_title': ['Check-in', 'Battles'],
              'agenda_description': ['', '[agenda words]']}

    def test_a_clean_schedule_is_checked_and_saved(self):
        _, analyze = self.post(scores(), **self.AGENDA)
        sent = [call.args[1]['text'] for call in analyze.call_args_list]
        self.assertTrue(any('Check-in' in text and '[agenda words]' in text for text in sent))
        self.assertEqual(Event.objects.get(title='Robot Battle Night').agenda_items.count(), 2)

    def test_a_blocked_schedule_is_not_saved(self):
        def analyze(operation, body):  # Only the schedule's text is violent.
            return {**CLEAN, 'Violence': 6 if '[agenda words]' in body['text'] else 0}
        response, _ = self.post(analyze, **self.AGENDA)
        self.assertContains(response, 'This schedule can&#x27;t be used on Radar because it appears to contain violent')
        self.assertFalse(Event.objects.exists())

    def test_no_schedule_means_no_extra_check(self):
        _, analyze = self.post(scores())
        self.assertEqual(analyze.call_count, 1)  # Only the event's own text.


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=LOCAL_STORAGES, **ENABLED)
class OrganizationModerationTests(HostTestCase):
    FORM = {'name': 'Chess Club', 'org_type': 'rso', 'description': 'We play chess.',
            'contact_email': 'chess@example.edu'}

    def post(self, analyze, **extra):
        with mock.patch(ANALYZE, side_effect=analyze):
            return self.client.post(reverse('create_organization'), {**self.FORM, **extra})

    def test_a_clean_logo_is_saved(self):
        self.post(scores(), logo=SimpleUploadedFile('logo.png', image_bytes(), content_type='image/png'))
        self.assertTrue(Organization.objects.get(name='Chess Club').logo.name.startswith('organization_logos/'))

    def test_a_blocked_logo_is_refused(self):
        response = self.post(scores(image={'Hate': 6}),
                             logo=SimpleUploadedFile('logo.png', image_bytes(), content_type='image/png'))
        self.assertContains(response, 'appears to contain hateful content')
        self.assertFalse(Organization.objects.filter(name='Chess Club').exists())

    def test_a_blocked_name_or_description_is_refused(self):
        response = self.post(scores(text={'Hate': 4}))
        self.assertContains(response, 'appears to contain hateful content')
        self.assertFalse(Organization.objects.filter(name='Chess Club').exists())
