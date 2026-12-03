from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.discovery.selectors import get_campus_timezone
from apps.events.models import Event
from apps.events.tests.test_event_form import LOCAL_STORAGES, MEDIA
from apps.events.tests.test_my_events import HostTestCase
from apps.interests.models import Interest
from apps.notifications.models import Notification
from apps.organizations.models import Organization, OrganizationFollow, OrganizationMembership


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=LOCAL_STORAGES)
class ExtraDatesTests(HostTestCase):
    """Create Event › "Also on": each extra date is published as its own event."""

    def setUp(self):
        super().setUp()
        self.tech = Interest.objects.create(name='Robots', slug='robots-test', is_active=True)
        self.first = timezone.localdate() + timedelta(days=10)

    def day(self, offset):
        return (self.first + timedelta(days=offset)).isoformat()

    def data(self, **overrides):
        data = {
            'host': 'me', 'title': 'Robotics Club Meeting', 'description': 'Weekly build night.',
            'interests': [self.tech.pk], 'date': self.first.isoformat(), 'start_time': '18:00', 'end_time': '20:00',
            'location_text': 'Siebel 1404', 'latitude': '40.1138', 'longitude': '-88.2249',
            'kind': 'rsvp', 'capacity': '40', 'waitlist_enabled': 'on', 'visibility': 'public', 'action': 'publish',
        }
        data.update(overrides)
        return {k: v for k, v in data.items() if v is not None}

    def create(self, **overrides):
        return self.client.post(reverse('create_event'), self.data(**overrides))

    def meetings(self):
        return list(Event.objects.filter(title='Robotics Club Meeting').order_by('start_at'))

    def test_form_offers_also_on_for_new_events(self):
        response = self.client.get(reverse('create_event'))
        self.assertContains(response, 'Also on')
        self.assertContains(response, 'Add another date')

    def test_each_extra_date_becomes_its_own_published_event(self):
        response = self.create(also_on=[self.day(7), self.day(28)])
        events = self.meetings()
        self.assertEqual(len(events), 3)
        self.assertRedirects(response, reverse('event_detail', args=[events[0].slug]), fetch_redirect_response=False)
        tz = get_campus_timezone()
        self.assertEqual([timezone.localtime(e.start_at, tz).date().isoformat() for e in events],
                         [self.first.isoformat(), self.day(7), self.day(28)])
        for event in events:
            start, end = timezone.localtime(event.start_at, tz), timezone.localtime(event.end_at, tz)
            self.assertEqual((start.hour, end.hour), (18, 20))
            self.assertEqual((event.status, event.capacity, event.location_text, event.description),
                             (Event.Status.PUBLISHED, 40, 'Siebel 1404', 'Weekly build night.'))
            self.assertEqual(list(event.interests.all()), [self.tech])
        self.assertEqual(len({event.slug for event in events}), 3)
        page = self.client.get(response['Location'])
        self.assertContains(page, 'plus 2 more dates')

    def test_dates_are_independent(self):
        self.create(also_on=[self.day(7)])
        first, second = self.meetings()
        second.description = 'Special guest this week.'
        second.save()
        first.refresh_from_db()
        self.assertEqual(first.description, 'Weekly build night.')

    def test_blank_rows_and_repeats_of_the_main_date_are_ignored(self):
        self.create(also_on=['', self.first.isoformat(), self.day(7), self.day(7)])
        self.assertEqual(len(self.meetings()), 2)

    def test_a_past_date_blocks_publishing_and_saves_nothing(self):
        past = (timezone.localdate() - timedelta(days=1)).isoformat()
        response = self.create(also_on=[self.day(7), past])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'has already passed')
        self.assertContains(response, f'value="{self.day(7)}"')  # The dates stay in the form.
        self.assertEqual(self.meetings(), [])

    def test_too_many_dates_are_refused(self):
        response = self.create(also_on=[self.day(i) for i in range(1, 15)])
        self.assertContains(response, 'up to 12 extra dates')
        self.assertEqual(self.meetings(), [])

    def test_save_draft_keeps_only_the_main_event_and_says_so(self):
        response = self.create(action='save', also_on=[self.day(7)])
        self.assertEqual([e.status for e in self.meetings()], [Event.Status.DRAFT])
        self.assertContains(self.client.get(response['Location']), 'Extra dates aren’t saved with drafts')

    def test_each_date_can_have_its_own_times_and_description(self):
        self.create(also_on=[self.day(7), self.day(14)], also_on_start=['19:30', ''], also_on_end=['21:00', ''],
                    also_on_description=['Chapters 1-5 of Pride and Prejudice.', ''])
        first, custom, plain = self.meetings()
        tz = get_campus_timezone()
        self.assertEqual((timezone.localtime(custom.start_at, tz).strftime('%H:%M'),
                          timezone.localtime(custom.end_at, tz).strftime('%H:%M')), ('19:30', '21:00'))
        self.assertEqual(custom.description, 'Chapters 1-5 of Pride and Prejudice.')
        self.assertEqual((timezone.localtime(plain.start_at, tz).hour, plain.description), (18, 'Weekly build night.'))
        self.assertEqual(first.description, 'Weekly build night.')

    def test_end_before_start_on_an_extra_date_is_refused(self):
        response = self.create(also_on=[self.day(7)], also_on_start=['21:00'], also_on_end=['19:00'],
                               also_on_description=['Late one'])
        self.assertContains(response, 'the end time must be after the start time')
        self.assertContains(response, 'Late one')  # Kept in the form.
        self.assertEqual(self.meetings(), [])

    def test_a_row_with_details_but_no_date_is_refused(self):
        response = self.create(also_on=[''], also_on_start=[''], also_on_end=[''], also_on_description=['Guest night'])
        self.assertContains(response, 'Pick a date for each extra date')
        self.assertEqual(self.meetings(), [])

    def test_published_events_do_not_offer_extra_dates(self):
        self.create()
        event = self.meetings()[0]
        response = self.client.get(reverse('edit_event', args=[event.pk]))
        self.assertNotContains(response, 'Add another date')
        self.client.post(reverse('edit_event', args=[event.pk]), self.data(action='save', also_on=[self.day(7)]))
        self.assertEqual(len(self.meetings()), 1)

    def test_followers_are_notified_once_not_per_date(self):
        organization = Organization.objects.create(name='Robotics', slug='robotics', created_by=self.host,
                                                   org_type=Organization.OrgType.RSO, is_verified=True)
        OrganizationMembership.objects.get_or_create(organization=organization, user=self.host,
                                                     defaults={'role': OrganizationMembership.Role.OWNER})
        from apps.accounts.models import User

        fan = User.objects.create_user(username='fan', email='fan@example.com', password='x')
        OrganizationFollow.objects.create(user=fan, organization=organization, source='org_page')
        self.create(host='robotics', also_on=[self.day(7), self.day(14)])
        self.assertEqual(len(self.meetings()), 3)
        self.assertEqual(Notification.objects.filter(user=fan, type=Notification.Type.FOLLOWED_ORG_NEW_EVENT).count(), 1)
        self.assertTrue(all(event.organization == organization for event in self.meetings()))


class PublishSlugRaceTests(HostTestCase):
    """Two requests publishing the same title at once must not crash on the slug."""

    def test_taken_slug_is_retried(self):
        from unittest import mock

        from apps.events import services

        start = timezone.now() + timedelta(days=5)
        Event.objects.create(slug='reading-fridays', title='Reading Fridays', host_user=self.host, start_at=start,
                             end_at=start + timedelta(hours=1), location_text='Library', status=Event.Status.PUBLISHED)
        draft = Event.objects.create(title='Reading Fridays', host_user=self.host, start_at=start,
                                     end_at=start + timedelta(hours=1), location_text='Library')
        real = services._unique_event_slug
        calls = []

        def stale_then_real(event, avoid=frozenset()):
            calls.append(avoid)
            return 'reading-fridays' if len(calls) == 1 else real(event, avoid)  # The first check was too early.

        with mock.patch.object(services, '_unique_event_slug', side_effect=stale_then_real):
            published = services.publish_event(actor=self.host, event_id=draft.pk)
        self.assertEqual(published.slug, 'reading-fridays-2')
        self.assertEqual(published.status, Event.Status.PUBLISHED)


class PublishExtraDatesServiceTests(HostTestCase):
    """publish_extra_dates is fast (no Cloudflare call per date) and all-or-nothing."""

    def setUp(self):
        super().setUp()
        from apps.events.services import publish_event

        start = timezone.now() + timedelta(days=5)
        draft = Event.objects.create(title='Reading Fridays', description='Bring a book.', host_user=self.host,
                                     start_at=start, end_at=start + timedelta(hours=1), location_text='Library')
        Event.objects.filter(pk=draft.pk).update(embedding=[0.25] * 384)
        self.source = publish_event(actor=self.host, event_id=draft.pk)
        tz = get_campus_timezone()
        start = timezone.localtime(self.source.start_at, tz).time()
        end = timezone.localtime(self.source.end_at, tz).time()
        self.rows = [{'day': timezone.localdate() + timedelta(days=offset), 'start': start, 'end': end, 'description': ''}
                     for offset in (12, 19)]

    def test_copies_reuse_the_embedding_without_calling_cloudflare(self):
        from unittest import mock

        from apps.events.services import publish_extra_dates

        with mock.patch('apps.events.semantic_search.embed_text', side_effect=AssertionError('no Cloudflare')):
            copies = publish_extra_dates(actor=self.host, source=self.source, rows=self.rows,
                                         tz=get_campus_timezone())
        self.assertEqual(len(copies), 2)
        for copy in Event.objects.filter(pk__in=[c.pk for c in copies]):
            self.assertEqual(copy.status, Event.Status.PUBLISHED)
            self.assertAlmostEqual(list(copy.embedding)[0], 0.25)

    def test_only_dates_with_their_own_description_are_embedded(self):
        from unittest import mock

        from apps.events.services import publish_extra_dates

        self.rows[1]['description'] = 'Guest author visit.'
        with mock.patch('apps.events.semantic_search.embed_text', return_value=[0.5] * 384) as embed:
            copies = publish_extra_dates(actor=self.host, source=self.source, rows=self.rows,
                                         tz=get_campus_timezone())
        self.assertEqual(embed.call_count, 1)
        plain, custom = (Event.objects.get(pk=c.pk) for c in copies)
        self.assertAlmostEqual(list(plain.embedding)[0], 0.25)
        self.assertAlmostEqual(list(custom.embedding)[0], 0.5)
        self.assertEqual(custom.description, 'Guest author visit.')

    def test_a_failure_publishes_none_of_the_extra_dates(self):
        from unittest import mock

        from django.core.exceptions import ValidationError

        from apps.events import services

        real = services.publish_event
        calls = []

        def fail_second(**kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise ValidationError('boom')
            return real(**kwargs)

        with mock.patch.object(services, 'publish_event', side_effect=fail_second):
            with self.assertRaises(ValidationError):
                services.publish_extra_dates(actor=self.host, source=self.source, rows=self.rows,
                                             tz=get_campus_timezone())
        self.assertEqual(Event.objects.filter(title='Reading Fridays').count(), 1)  # Only the original.
