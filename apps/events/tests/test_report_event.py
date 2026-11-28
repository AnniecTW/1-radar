from datetime import timedelta

from django.contrib.admin.sites import site
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.events.models import Event, EventReport
from apps.organizations.models import Organization, OrganizationMembership


class ReportEventTests(TestCase):
    """FR-77: signed-in users report an event once; hosts can't report their own; the page never names reporters."""

    def setUp(self):
        cache.clear()
        self.host = User.objects.create_user(username='host', email='host@example.edu', password='x',
                                             is_campus_verified=True, is_email_verified=True)
        self.sam = User.objects.create_user(username='sam', email='sam@example.com', password='x',
                                            is_email_verified=True)
        start = timezone.now() + timedelta(days=2)
        self.event = Event.objects.create(
            slug='robot-battle', title='Robot Battle', host_user=self.host, start_at=start,
            end_at=start + timedelta(hours=2), location_text='Siebel 1404', status=Event.Status.PUBLISHED,
        )
        self.page = reverse('event_detail', args=[self.event.slug])
        self.url = reverse('report_event', args=[self.event.pk])

    def report(self, user=None, reason='spam', details='Selling things.', event=None):
        self.client.force_login(user or self.sam)
        return self.client.post(reverse('report_event', args=[(event or self.event).pk]),
                                {'reason': reason, 'details': details})

    def test_signed_in_user_sees_the_form(self):
        self.client.force_login(self.sam)
        response = self.client.get(self.page)
        self.assertContains(response, 'Report this event')
        self.assertContains(response, 'Wrong or misleading details')
        self.assertContains(response, f'action="{self.url}"')

    def test_guest_gets_a_sign_in_link_instead(self):
        response = self.client.get(self.page)
        self.assertContains(response, 'Sign in to report this event')
        self.assertNotContains(response, f'action="{self.url}"')
        post = self.client.post(self.url, {'reason': 'spam'})
        self.assertEqual(post.status_code, 302)
        self.assertIn(reverse('login'), post['Location'])
        self.assertFalse(EventReport.objects.exists())

    def test_report_is_saved_and_the_page_confirms_it(self):
        response = self.report()
        self.assertRedirects(response, self.page + '#report', fetch_redirect_response=False)
        report = EventReport.objects.get()
        self.assertEqual((report.reported_by, report.reason, report.details, report.status),
                         (self.sam, 'spam', 'Selling things.', EventReport.Status.OPEN))
        page = self.client.get(self.page)
        self.assertContains(page, 'You reported this event')
        self.assertNotContains(page, f'action="{self.url}"')

    def test_second_open_report_on_the_same_event_is_refused(self):
        self.report()
        response = self.report(reason='other')
        self.assertEqual(EventReport.objects.count(), 1)
        self.assertContains(self.client.get(response['Location']), 'You already reported this event')

    def test_can_report_again_after_the_first_report_was_reviewed(self):
        self.report()
        EventReport.objects.update(status=EventReport.Status.DISMISSED)
        self.report(reason='inaccurate')
        self.assertEqual(EventReport.objects.count(), 2)

    def test_host_cannot_report_their_own_event_and_sees_no_link(self):
        self.client.force_login(self.host)
        self.assertNotContains(self.client.get(self.page), 'Report this event')
        self.report(user=self.host)
        self.assertFalse(EventReport.objects.exists())

    def test_organization_admin_cannot_report_its_events(self):
        organization = Organization.objects.create(name='Robotics', slug='robotics', created_by=self.host,
                                                   org_type=Organization.OrgType.RSO)
        OrganizationMembership.objects.create(organization=organization, user=self.sam,
                                              role=OrganizationMembership.Role.ADMIN)
        self.event.organization = organization
        self.event.save()
        self.client.force_login(self.sam)
        self.assertNotContains(self.client.get(self.page), 'Report this event')
        self.report()
        self.assertFalse(EventReport.objects.exists())

    def test_reason_is_required(self):
        response = self.report(reason='')
        self.assertFalse(EventReport.objects.exists())
        self.assertContains(self.client.get(response['Location']), 'Choose a reason for the report.')

    def test_details_are_trimmed_to_the_limit(self):
        self.report(details='x' * 5000)
        self.assertEqual(len(EventReport.objects.get().details), 1000)

    def test_reports_are_rate_limited(self):
        events = [self.event]
        for index in range(6):
            start = timezone.now() + timedelta(days=3 + index)
            events.append(Event.objects.create(
                slug=f'event-{index}', title=f'Event {index}', host_user=self.host, start_at=start,
                end_at=start + timedelta(hours=1), location_text='Room', status=Event.Status.PUBLISHED,
            ))
        for event in events:
            self.report(event=event)
        self.assertEqual(EventReport.objects.count(), 5)

    def test_drafts_cannot_be_reported(self):
        self.event.status = Event.Status.DRAFT
        self.event.save()
        self.assertEqual(self.report().status_code, 404)

    def test_host_never_sees_who_reported(self):
        self.report()
        self.client.force_login(self.host)
        for url in [self.page, reverse('my_events')]:
            self.assertNotContains(self.client.get(url), 'sam@example.com')


class ReportAdminTests(TestCase):
    """FR-49: platform admins dismiss reports, unpublish events or suspend hosts."""

    def setUp(self):
        self.admin = User.objects.create_superuser(username='admin', email='admin@example.edu', password='x')
        self.host = User.objects.create_user(username='host', email='host@example.edu', password='x')
        self.sam = User.objects.create_user(username='sam', email='sam@example.com', password='x')
        self.alex = User.objects.create_user(username='alex', email='alex@example.com', password='x')
        start = timezone.now() + timedelta(days=2)
        self.event = Event.objects.create(
            slug='spam-party', title='Spam Party', host_user=self.host, start_at=start,
            end_at=start + timedelta(hours=2), location_text='Somewhere', status=Event.Status.PUBLISHED,
        )
        self.first = EventReport.objects.create(event=self.event, reported_by=self.sam, reason='spam')
        self.second = EventReport.objects.create(event=self.event, reported_by=self.alex, reason='inappropriate')
        self.client.force_login(self.admin)
        self.changelist = reverse('admin:events_eventreport_changelist')

    def act(self, action, *reports):
        return self.client.post(self.changelist, {'action': action, '_selected_action': [r.pk for r in reports]})

    def test_admin_lists_and_opens_reports(self):
        self.assertContains(self.client.get(self.changelist), 'Spam Party')
        detail = self.client.get(reverse('admin:events_eventreport_change', args=[self.first.pk]))
        self.assertContains(detail, reverse('event_detail', args=[self.event.slug]))

    def test_dismiss_closes_every_open_report_on_the_event(self):
        self.act('dismiss_reports', self.first)
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((self.first.status, self.second.status), (EventReport.Status.DISMISSED,) * 2)
        self.assertEqual(self.first.reviewed_by, self.admin)
        self.assertIsNotNone(self.first.resolved_at)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PUBLISHED)

    def test_unpublish_hides_the_event_and_closes_all_its_reports(self):
        self.act('unpublish_reported_events', self.first)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DRAFT)
        self.assertEqual(set(EventReport.objects.values_list('status', flat=True)), {EventReport.Status.ACTIONED})
        self.client.logout()
        self.assertEqual(self.client.get(reverse('event_detail', args=[self.event.slug])).status_code, 404)

    def test_suspend_blocks_the_host_and_unpublishes_the_event(self):
        self.act('suspend_event_hosts', self.first)
        self.host.refresh_from_db()
        self.event.refresh_from_db()
        self.assertFalse(self.host.is_active)
        self.assertEqual(self.event.status, Event.Status.DRAFT)
        self.assertFalse(self.client.login(username='host', password='x'))

    def test_admins_are_never_suspended_by_the_action(self):
        self.event.host_user = self.admin
        self.event.save()
        self.act('suspend_event_hosts', self.first)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_report_admin_is_registered_without_an_add_button(self):
        model_admin = site._registry[EventReport]
        self.assertFalse(model_admin.has_add_permission(None))


class StaffReportsPanelTests(TestCase):
    """The Reports tab of the staff panel: staff see reported events and dismiss or unpublish them."""

    def setUp(self):
        self.staff = User.objects.create_user(username='mod', email='mod@example.edu', password='x', is_staff=True)
        self.host = User.objects.create_user(username='host', email='host@example.edu', password='x')
        self.sam = User.objects.create_user(username='sam', email='sam@example.com', password='x')
        self.alex = User.objects.create_user(username='alex', email='alex@example.com', password='x')
        start = timezone.now() + timedelta(days=2)
        self.event = Event.objects.create(
            slug='spam-party', title='Spam Party', host_user=self.host, start_at=start,
            end_at=start + timedelta(hours=2), location_text='Somewhere', status=Event.Status.PUBLISHED,
        )
        self.calm = Event.objects.create(
            slug='book-club', title='Book Club', host_user=self.host, start_at=start,
            end_at=start + timedelta(hours=1), location_text='Library', status=Event.Status.PUBLISHED,
        )
        EventReport.objects.create(event=self.event, reported_by=self.sam, reason='spam', details='Crypto ads')
        EventReport.objects.create(event=self.event, reported_by=self.alex, reason='spam')
        EventReport.objects.create(event=self.calm, reported_by=self.sam, reason='inaccurate')
        self.page = reverse('staff_reports')
        self.client.force_login(self.staff)

    def review(self, event, decision):
        return self.client.post(reverse('review_reported_event', args=[event.pk]), {'decision': decision})

    def test_non_staff_get_404_and_see_no_tab(self):
        self.client.force_login(self.sam)
        self.assertEqual(self.client.get(self.page).status_code, 404)
        self.assertEqual(self.review(self.event, 'unpublish').status_code, 404)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PUBLISHED)

    def test_staff_see_reported_events_most_reported_first_without_reporters(self):
        response = self.client.get(self.page)
        html = response.content.decode()
        self.assertContains(response, 'Reported events')
        self.assertLess(html.index('Spam Party'), html.index('Book Club'))
        self.assertContains(response, 'Spam or advertising · 2')
        self.assertContains(response, 'Crypto ads')
        self.assertNotContains(response, 'sam@example.com')
        self.assertNotContains(response, 'alex@example.com')

    def test_tab_appears_in_the_staff_panel(self):
        response = self.client.get(reverse('search_dashboard'))
        self.assertContains(response, f'href="{self.page}"')

    def test_dismiss_keeps_the_event_and_moves_it_to_reviewed(self):
        response = self.review(self.event, 'dismiss')
        self.assertRedirects(response, self.page, fetch_redirect_response=False)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PUBLISHED)
        self.assertFalse(EventReport.objects.filter(event=self.event, status=EventReport.Status.OPEN).exists())
        self.assertNotContains(self.client.get(self.page), 'href="/events/spam-party/"')  # Card gone; the flash names it.
        reviewed = self.client.get(self.page + '?tab=reviewed')
        self.assertContains(reviewed, 'Spam Party')
        self.assertContains(reviewed, 'Dismissed')

    def test_unpublish_hides_the_event(self):
        self.review(self.event, 'unpublish')
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DRAFT)
        self.assertEqual(set(EventReport.objects.filter(event=self.event).values_list('status', flat=True)),
                         {EventReport.Status.ACTIONED})
        self.calm.refresh_from_db()
        self.assertEqual(self.calm.status, Event.Status.PUBLISHED)  # Only the reviewed event.
        self.assertContains(self.client.get(self.page + '?tab=reviewed'), 'Unpublished')

    def test_suspend_blocks_the_host(self):
        self.review(self.event, 'suspend')
        self.host.refresh_from_db()
        self.assertFalse(self.host.is_active)
        self.assertContains(self.client.get(self.page), 'Host suspended')  # Book Club is still open.

    def test_unknown_decision_is_refused(self):
        self.assertEqual(self.review(self.event, 'delete').status_code, 404)
        self.assertEqual(EventReport.objects.filter(status=EventReport.Status.OPEN).count(), 3)

    def test_reviewing_twice_says_it_was_already_done(self):
        self.review(self.event, 'dismiss')
        response = self.review(self.event, 'unpublish')
        self.assertContains(self.client.get(response['Location']), 'has no open reports')
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PUBLISHED)  # The dismissal stands.


class StaffReportNotificationTests(TestCase):
    """Platform admins hear about an event's first open report, in the app and by email."""

    def setUp(self):
        cache.clear()
        self.staff = User.objects.create_user(username='mod', email='mod@example.edu', password='x', is_staff=True,
                                              is_email_verified=True, first_name='Mo')
        self.retired = User.objects.create_user(username='old', email='old@example.edu', password='x',
                                                is_staff=True, is_active=False, is_email_verified=True)
        self.host = User.objects.create_user(username='host', email='host@example.edu', password='x')
        self.sam = User.objects.create_user(username='sam', email='sam@example.com', password='x')
        self.alex = User.objects.create_user(username='alex', email='alex@example.com', password='x')
        start = timezone.now() + timedelta(days=2)
        self.event = Event.objects.create(
            slug='spam-party', title='Spam Party', host_user=self.host, start_at=start,
            end_at=start + timedelta(hours=2), location_text='Somewhere', status=Event.Status.PUBLISHED,
        )

    def report(self, user, reason='spam'):
        from apps.events.services import report_event

        with self.captureOnCommitCallbacks(execute=True):
            return report_event(actor=user, event_id=self.event.pk, reason=reason)

    def alerts(self):
        from apps.notifications.models import Notification

        return Notification.objects.filter(type=Notification.Type.EVENT_REPORTED)

    def test_first_report_alerts_active_staff_in_app_and_by_email(self):
        from django.core import mail

        self.report(self.sam)
        self.assertEqual(list(self.alerts().values_list('user__username', flat=True)), ['mod'])
        self.assertEqual([m.to for m in mail.outbox], [['mod@example.edu']])
        self.assertEqual(mail.outbox[0].subject, 'New report to review: Spam Party')
        self.assertIn('Reason: Spam or advertising.', mail.outbox[0].body)
        self.assertIn('/staff/reports/', mail.outbox[0].body)
        self.assertNotIn('sam@example.com', mail.outbox[0].body)

    def test_more_reports_on_the_same_event_do_not_alert_again(self):
        self.report(self.sam)
        self.report(self.alex, reason='inappropriate')
        self.assertEqual(self.alerts().count(), 1)

    def test_a_new_report_after_review_alerts_again(self):
        self.report(self.sam)
        EventReport.objects.update(status=EventReport.Status.DISMISSED)
        self.report(self.alex)
        self.assertEqual(self.alerts().count(), 2)

    def test_notification_links_to_the_reports_tab(self):
        self.report(self.sam)
        self.client.force_login(self.staff)
        page = self.client.get(reverse('list_notifications'))
        self.assertContains(page, 'New report to review: Spam Party')
        alert = self.alerts().get()
        opened = self.client.post(reverse('open_notification', args=[alert.pk]))
        self.assertEqual(opened['Location'], reverse('staff_reports'))


class ReporterOutcomeNotificationTests(TestCase):
    """People who reported an event hear what staff decided, but not whether the host was suspended."""

    def setUp(self):
        self.staff = User.objects.create_user(username='mod', email='mod@example.edu', password='x', is_staff=True)
        self.host = User.objects.create_user(username='host', email='host@example.edu', password='x')
        self.sam = User.objects.create_user(username='sam', email='sam@example.com', password='x')
        self.alex = User.objects.create_user(username='alex', email='alex@example.com', password='x')
        start = timezone.now() + timedelta(days=2)
        self.event = Event.objects.create(
            slug='spam-party', title='Spam Party', host_user=self.host, start_at=start,
            end_at=start + timedelta(hours=2), location_text='Somewhere', status=Event.Status.PUBLISHED,
        )
        EventReport.objects.create(event=self.event, reported_by=self.sam, reason='spam')
        EventReport.objects.create(event=self.event, reported_by=self.alex, reason='other')
        self.client.force_login(self.staff)

    def review(self, decision):
        return self.client.post(reverse('review_reported_event', args=[self.event.pk]), {'decision': decision})

    def outcome(self, user):
        from apps.notifications.models import Notification
        from apps.notifications.presentation import describe_notification

        rows = Notification.objects.filter(user=user, type=Notification.Type.REPORT_REVIEWED)
        return [describe_notification(row) for row in rows]

    def test_dismissal_tells_every_reporter_the_event_stays_up(self):
        self.review('dismiss')
        for user in (self.sam, self.alex):
            [row] = self.outcome(user)
            self.assertEqual(row['headline'], 'We reviewed your report on Spam Party')
            self.assertIn('stays up', row['detail'])
            self.assertEqual(row['url'], reverse('event_detail', args=['spam-party']))
        self.assertEqual(self.outcome(self.host), [])

    def test_unpublishing_tells_reporters_it_was_taken_down(self):
        self.review('unpublish')
        [row] = self.outcome(self.sam)
        self.assertIn('took the event down', row['detail'])
        self.assertEqual(row['url'], reverse('list_notifications'))

    def test_suspension_reads_the_same_as_unpublishing(self):
        self.review('suspend')
        [row] = self.outcome(self.sam)
        self.assertNotIn('suspend', (row['headline'] + row['detail']).lower())
        self.assertIn('took the event down', row['detail'])

    def test_reviewing_again_sends_nothing_more(self):
        self.review('dismiss')
        self.review('unpublish')
        self.assertEqual(len(self.outcome(self.sam)), 1)

    def test_reporter_sees_it_in_their_notifications(self):
        self.review('dismiss')
        self.client.force_login(self.sam)
        self.assertContains(self.client.get(reverse('list_notifications')), 'We reviewed your report on Spam Party')
