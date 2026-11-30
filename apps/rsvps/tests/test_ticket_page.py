from datetime import timedelta

from django.contrib.gis.geos import Point
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.events.models import Event
from apps.rsvps.models import RSVP, Ticket


class TicketPageTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user(username='host', email='host@ticket.test', password='test-password-42')
        self.attendee = User.objects.create_user(
            username='attendee', email='attendee@ticket.test', password='test-password-42', is_email_verified=True
        )
        now = timezone.now()
        self.event = Event.objects.create(
            slug='ticket-event', title='Ticket Event', host_user=self.host, start_at=now + timedelta(days=1),
            end_at=now + timedelta(days=1, hours=1), location_text='Room A',
            location=Point(-88.22, 40.10, srid=4326), status=Event.Status.PUBLISHED,
        )
        self.rsvp = RSVP.objects.create(event=self.event, user=self.attendee, status=RSVP.Status.GOING)
        self.ticket = Ticket.objects.create(rsvp=self.rsvp, code='ticket-page-code')
        self.url = reverse('event_ticket', args=[self.event.pk])

    def test_owner_sees_qr(self):
        self.client.force_login(self.attendee)
        response = self.client.get(self.url)
        self.assertContains(response, '<svg')
        self.assertContains(response, 'Ticket Event')

    def test_other_users_and_guests_do_not(self):
        self.client.force_login(self.host)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_cancelled_rsvp_has_no_ticket_page(self):
        self.rsvp.status = RSVP.Status.CANCELLED
        self.rsvp.save()
        self.client.force_login(self.attendee)
        self.assertEqual(self.client.get(self.url).status_code, 404)
