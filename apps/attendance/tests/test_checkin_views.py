from datetime import timedelta

from django.contrib.gis.geos import Point
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.attendance.models import CheckIn
from apps.events.models import Event, EventCheckInStaff
from apps.organizations.models import Organization, OrganizationMembership
from apps.rsvps.models import RSVP, Ticket


class CheckInViewTests(TestCase):
    def setUp(self):
        self.owner = self.make_user('owner@views.test')
        self.staff = self.make_user('staff@views.test')
        self.unassigned = self.make_user('unassigned@views.test')
        self.attendee = self.make_user('attendee@views.test')
        org = Organization.objects.create(
            name='Views Org', slug='views-org', org_type=Organization.OrgType.RSO, created_by=self.owner
        )
        OrganizationMembership.objects.create(
            organization=org, user=self.staff, role=OrganizationMembership.Role.CHECKIN_STAFF
        )
        OrganizationMembership.objects.create(
            organization=org, user=self.unassigned, role=OrganizationMembership.Role.CHECKIN_STAFF
        )
        now = timezone.now()
        self.event = Event.objects.create(
            slug='views-event', title='Views Event', host_user=self.owner, organization=org,
            start_at=now + timedelta(hours=1), end_at=now + timedelta(hours=2), location_text='Room A',
            location=Point(-88.22, 40.10, srid=4326), status=Event.Status.PUBLISHED,
        )
        EventCheckInStaff.objects.create(event=self.event, user=self.staff, assigned_by=self.owner)
        rsvp = RSVP.objects.create(event=self.event, user=self.attendee, status=RSVP.Status.GOING)
        self.ticket = Ticket.objects.create(rsvp=rsvp, code='view-test-code')
        self.scan_url = reverse('checkin_scan', args=[self.event.pk])
        self.page_url = reverse('checkin_mode', args=[self.event.pk])

    @staticmethod
    def make_user(email):
        return User.objects.create_user(
            username=email.split('@')[0], email=email, password='test-password-42', is_email_verified=True
        )

    def test_assigned_staff_opens_check_in_mode(self):
        self.client.force_login(self.staff)
        response = self.client.get(self.page_url)
        self.assertContains(response, 'Check-in mode')
        self.assertContains(response, 'attendee@views.test')

    def test_unassigned_staff_and_guests_cannot_open_it(self):
        self.client.force_login(self.unassigned)
        self.assertEqual(self.client.get(self.page_url).status_code, 404)
        self.assertEqual(self.client.post(self.scan_url, {'code': self.ticket.code}).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.page_url).status_code, 302)

    def test_scan_succeeds_once_then_reports_already_checked_in(self):
        self.client.force_login(self.staff)
        first = self.client.post(self.scan_url, {'code': self.ticket.code}).json()
        self.assertTrue(first['ok'])
        self.assertEqual(first['checked_in'], 1)
        second = self.client.post(self.scan_url, {'code': self.ticket.code}).json()
        self.assertFalse(second['ok'])
        self.assertIn('Already checked in at', second['message'])

    def test_scan_rejects_unknown_code(self):
        self.client.force_login(self.staff)
        result = self.client.post(self.scan_url, {'code': 'nope'}).json()
        self.assertFalse(result['ok'])

    def test_manual_check_in_and_search(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.page_url, {'q': 'attendee'}), 'attendee@views.test')
        self.assertNotContains(self.client.get(self.page_url, {'q': 'zzz'}), 'attendee@views.test')
        self.client.post(
            reverse('checkin_manual', args=[self.event.pk]), {'attendee_id': self.attendee.pk}
        )
        self.assertTrue(CheckIn.objects.filter(event=self.event, user=self.attendee).exists())

    def test_cancelled_event_rejects_scan(self):
        self.event.status = Event.Status.CANCELLED
        self.event.save()
        self.client.force_login(self.staff)
        self.assertFalse(self.client.post(self.scan_url, {'code': self.ticket.code}).json()['ok'])
