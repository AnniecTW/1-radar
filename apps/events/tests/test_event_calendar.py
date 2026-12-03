"""Add to calendar: one event as an .ics file."""
from django.urls import reverse

from apps.events.models import Event
from apps.events.tests.test_my_events import HostTestCase


class EventCalendarTests(HostTestCase):
    def test_downloads_the_event_for_anyone(self):
        event = self.make_event('Jazz Night', description='Bring a friend.')
        self.client.logout()
        response = self.client.get(reverse('event_calendar', args=[event.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/calendar; charset=utf-8')
        self.assertIn('filename="jazz-night.ics"', response['Content-Disposition'])
        body = response.content.decode()
        self.assertIn('SUMMARY:Jazz Night', body)
        self.assertIn(f'UID:{event.pk}@testserver', body)
        self.assertIn('LOCATION:Siebel 1404', body)
        self.assertIn('/events/jazz-night/', body.replace('\r\n ', ''))
        self.assertNotIn('STATUS:CANCELLED', body)

    def test_cancelled_events_are_marked_and_drafts_are_hidden(self):
        cancelled = self.make_event('Rained Out', status=Event.Status.CANCELLED)
        self.assertIn('STATUS:CANCELLED', self.client.get(reverse('event_calendar', args=[cancelled.slug])).content.decode())
        draft = self.make_event('Secret Draft', status=Event.Status.DRAFT, slug='secret-draft')
        self.assertEqual(self.client.get(reverse('event_calendar', args=[draft.slug])).status_code, 404)

    def test_event_page_shows_the_button_for_published_events(self):
        event = self.make_event('Jazz Night')
        self.assertContains(self.client.get(reverse('event_detail', args=[event.slug])),
                            reverse('event_calendar', args=[event.slug]))
