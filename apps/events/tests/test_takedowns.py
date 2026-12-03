"""Taking events down (FR-49): hosts must edit and get staff approval to put one back, and once-public drafts are
hidden instead of deleted."""
from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services import delete_account
from apps.attendance.models import CheckIn
from apps.events.models import Event, EventReport, EventTakedown
from apps.events.moderation import review_reported_events
from apps.events.services import delete_draft_event, duplicate_event, publish_event, update_event
from apps.events.takedowns import review_submission, submit_for_review
from apps.interests.models import Interest
from apps.notifications.models import Notification
from apps.notifications.presentation import describe_notification
from apps.organizations.models import Organization, OrganizationFollow, OrganizationMembership
from apps.rsvps.models import RSVP, Ticket
from apps.rsvps.services import cancel_rsvp, update_event_capacity

from .test_my_events import HostTestCase

Type = Notification.Type


class TakedownTestCase(HostTestCase):
    def setUp(self):
        super().setUp()
        self.staff = self.make_user('mod')
        self.staff.is_staff = True
        self.staff.save()
        self.sam = self.make_user('sam')
        self.event = self.make_event('Spam Party', description='Buy my coins', published_at=timezone.now())
        self.page = reverse('event_detail', args=[self.event.slug])

    def take_down(self, decision='unpublish', event=None):
        event = event or self.event
        EventReport.objects.create(event=event, reported_by=self.sam, reason='spam', details='Crypto ads')
        review_reported_events(actor=self.staff, event_ids=[event.pk], decision=decision)
        event.refresh_from_db()
        return event.takedowns.latest('pk')

    def edit(self, **changes):
        return update_event(actor=self.host, event_id=self.event.pk, changes=changes)

    def submit(self):
        return submit_for_review(actor=self.host, event_id=self.event.pk)

    def decide(self, takedown, decision, note=''):
        return review_submission(actor=self.staff, takedown_id=takedown.pk, decision=decision,
                                 submitted_at=takedown.submitted_at.isoformat(), note=note)

    def notices(self, user, type):
        return [describe_notification(row) for row in Notification.objects.filter(user=user, type=type)]


class RepublishTests(TakedownTestCase):
    def test_a_taken_down_event_cannot_be_published_even_after_an_edit(self):
        self.take_down()
        for _ in range(2):
            with self.assertRaisesMessage(ValidationError, 'submit it for review'):
                publish_event(actor=self.host, event_id=self.event.pk)
            self.edit(description='A normal party')
        self.client.post(reverse('publish_draft_event', args=[self.event.pk]))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DRAFT)

    def test_another_organization_admin_cannot_publish_it_when_the_host_is_suspended(self):
        organization = Organization.objects.create(name='Club', slug='club', created_by=self.host,
                                                   org_type=Organization.OrgType.RSO)
        admin = self.make_user('admin')
        OrganizationMembership.objects.create(organization=organization, user=admin,
                                              role=OrganizationMembership.Role.ADMIN)
        Event.objects.filter(pk=self.event.pk).update(organization=organization)
        self.take_down('suspend')
        with self.assertRaises(ValidationError):
            publish_event(actor=admin, event_id=self.event.pk)
        self.assertEqual(len(self.notices(admin, Type.HOST_EVENT_TAKEN_DOWN)), 1)

    def test_it_cannot_be_duplicated(self):
        self.take_down()
        with self.assertRaises(ValidationError):
            duplicate_event(actor=self.host, event_id=self.event.pk)
        self.client.post(reverse('duplicate_hosted_event', args=[self.event.pk]))
        self.assertEqual(Event.objects.count(), 1)

    def test_submitting_needs_a_real_edit(self):
        self.take_down()
        edits = [{}, {'description': '  Buy my\n coins '}, {'visibility': 'unlisted'}]
        for changes in edits:
            self.edit(**changes)
            with self.assertRaisesMessage(ValidationError, 'Change what was wrong'):
                self.submit()
        self.edit(description='A normal party')
        self.edit(description='Buy my coins')  # Undone again.
        with self.assertRaisesMessage(ValidationError, 'Change what was wrong'):
            self.submit()

    def test_a_category_change_counts_as_an_edit(self):
        self.take_down()
        self.event.interests.add(Interest.objects.filter(is_active=True).first())
        self.assertEqual(self.submit().status, EventTakedown.Status.IN_REVIEW)

    def test_only_hosts_can_submit_and_only_taken_down_events(self):
        with self.assertRaisesMessage(ValidationError, "wasn't taken down"):
            self.submit()
        self.take_down()
        self.edit(title='Party')
        with self.assertRaises(PermissionDenied):
            submit_for_review(actor=self.sam, event_id=self.event.pk)

    def test_an_event_that_ended_needs_a_new_date(self):
        self.take_down()
        now = timezone.now()
        self.edit(title='Party', start_at=now - timedelta(hours=3), end_at=now - timedelta(hours=1))
        with self.assertRaisesMessage(ValidationError, 'already ended'):
            self.submit()

    def test_an_incomplete_event_cannot_be_submitted(self):
        self.take_down()
        self.edit(title='')
        with self.assertRaises(ValidationError):
            self.submit()
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DRAFT)

    def test_it_cannot_be_edited_while_in_review(self):
        self.take_down()
        self.edit(description='A normal party')
        self.submit()
        with self.assertRaisesMessage(ValidationError, 'being reviewed'):
            self.edit(description='Buy my coins')
        self.assertRedirects(self.client.get(reverse('edit_event', args=[self.event.pk])),
                             reverse('my_events') + '?tab=drafts')
        with self.assertRaisesMessage(ValidationError, 'already being reviewed'):
            self.submit()


class ReviewTests(TakedownTestCase):
    def submitted(self, description='A normal party'):
        self.edit(description=description)
        return self.submit()

    def test_approval_publishes_it_again_without_telling_followers(self):
        organization = Organization.objects.create(name='Club', slug='club', created_by=self.host,
                                                   org_type=Organization.OrgType.RSO)
        OrganizationFollow.objects.create(organization=organization, user=self.sam)
        Event.objects.filter(pk=self.event.pk).update(organization=organization)
        first_published = self.event.published_at
        self.take_down()
        takedown = self.decide(self.submitted(), 'approve')
        self.event.refresh_from_db()
        self.assertEqual((self.event.status, self.event.published_at), (Event.Status.PUBLISHED, first_published))
        self.assertEqual((takedown.status, takedown.reviewed_by), (EventTakedown.Status.RESTORED, self.staff))
        self.assertFalse(Notification.objects.filter(type=Type.FOLLOWED_ORG_NEW_EVENT).exists())
        self.assertEqual(self.notices(self.host, Type.HOST_EDIT_REVIEWED)[0]['headline'], 'Spam Party is live again')

    def test_rejection_keeps_it_down_and_the_same_version_cannot_be_sent_again(self):
        self.take_down()
        self.decide(self.submitted(), 'reject', note='Still selling coins.')
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DRAFT)
        [notice] = self.notices(self.host, Type.HOST_EDIT_REVIEWED)
        self.assertIn('Still selling coins.', notice['detail'])
        self.assertContains(self.tab('drafts'), 'Still selling coins.')
        with self.assertRaisesMessage(ValidationError, "wasn't approved"):
            self.submit()
        self.assertEqual(self.submitted('A quiet party').status, EventTakedown.Status.IN_REVIEW)

    def test_staff_cannot_approve_a_version_they_have_not_seen(self):
        self.take_down()
        old = self.submitted()
        seen = old.submitted_at.isoformat()
        self.decide(old, 'reject')
        new = self.submitted('Buy more coins')
        with self.assertRaisesMessage(ValidationError, 'no longer waiting'):
            review_submission(actor=self.staff, takedown_id=new.pk, decision='approve', submitted_at=seen)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DRAFT)

    def test_only_staff_can_review(self):
        self.take_down()
        takedown = self.submitted()
        with self.assertRaises(PermissionDenied):
            review_submission(actor=self.host, takedown_id=takedown.pk, decision='approve',
                              submitted_at=takedown.submitted_at.isoformat())
        url = reverse('review_edited_event', args=[takedown.pk])
        self.assertEqual(self.client.post(url, {'decision': 'approve'}).status_code, 404)

    def test_an_approved_event_can_be_taken_down_again(self):
        self.take_down()
        self.decide(self.submitted(), 'approve')
        again = self.take_down()
        self.assertEqual(again.content['description'], 'A normal party')
        self.assertEqual(self.event.takedowns.count(), 2)

    def test_staff_review_it_on_the_reports_page(self):
        self.take_down()
        takedown = self.submitted()
        alerts = self.notices(self.staff, Type.EVENT_RESUBMITTED)
        self.assertEqual([alert['url'] for alert in alerts], [reverse('staff_reports') + '?tab=edited'])
        self.client.force_login(self.staff)
        page = self.client.get(reverse('staff_reports') + '?tab=edited')
        self.assertContains(page, 'Buy my coins')
        self.assertContains(page, 'A normal party')
        self.assertEqual([change['key'] for change in page.context['submissions'][0].changes], ['description'])
        version = page.context['submissions'][0].version
        self.assertContains(page, f'value="{version}"')
        self.client.post(reverse('review_edited_event', args=[takedown.pk]),
                         {'decision': 'approve', 'submitted_at': version})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PUBLISHED)
        self.assertContains(self.client.get(reverse('staff_reports') + '?tab=edited'), 'No edited events waiting')

    def test_changed_dates_show_as_dates(self):
        self.take_down()
        start = self.event.start_at + timedelta(days=1)
        self.edit(start_at=start, end_at=start + timedelta(hours=2))
        self.submit()
        self.client.force_login(self.staff)
        page = self.client.get(reverse('staff_reports') + '?tab=edited')
        changes = page.context['submissions'][0].changes
        self.assertEqual([change['key'] for change in changes], ['start_at', 'end_at'])
        self.assertEqual(changes[0]['after'], start.replace(second=0, microsecond=0))
        self.assertNotContains(page, '+00:00</td>')


class HostPageTests(TakedownTestCase):
    def form_data(self, **changes):
        page = self.client.get(reverse('edit_event', args=[self.event.pk]))
        form = page.context['form']
        data = {name: form[name].value() for name in form.fields}
        data['date'] = data['date'].isoformat()
        for name in ('start_time', 'end_time'):
            data[name] = data[name].strftime('%H:%M')
        return {name: value for name, value in {**data, **changes}.items() if value not in (None, False, '')}

    def test_saving_the_form_without_edits_is_not_a_change(self):
        # The form drops seconds and clears a free event's ticket fields.
        start = (timezone.now() + timedelta(days=2)).replace(hour=18, minute=5, second=41, microsecond=7)
        Event.objects.filter(pk=self.event.pk).update(
            start_at=start, end_at=start + timedelta(hours=2), external_url='https://example.com', price_text='$5')
        self.event.interests.add(Interest.objects.filter(is_active=True).first())
        self.take_down()
        url = reverse('edit_event', args=[self.event.pk])
        response = self.client.post(url, self.form_data(action='publish'), follow=True)
        self.assertContains(response, 'Change what was wrong')
        response = self.client.post(url, self.form_data(action='publish', description='A normal party'), follow=True)
        self.assertContains(response, 'is waiting for review')
        self.event.refresh_from_db()
        self.assertEqual((self.event.status, self.event.takedowns.get().status), ('draft', 'in_review'))

    def test_my_events_offers_review_instead_of_publish(self):
        self.take_down()
        submit_url = reverse('submit_event_for_review', args=[self.event.pk])
        page = self.tab('drafts')
        self.assertContains(page, 'Taken down')
        self.assertContains(page, submit_url)
        self.assertNotContains(page, reverse('publish_draft_event', args=[self.event.pk]))
        self.assertContains(self.client.get(reverse('edit_event', args=[self.event.pk])), 'Submit for review')
        self.edit(title='Party')
        self.client.post(submit_url)
        page = self.tab('drafts')
        self.assertContains(page, 'In review')
        self.assertNotContains(page, submit_url)
        self.assertNotContains(page, reverse('edit_event', args=[self.event.pk]))


class AttendeeTests(TakedownTestCase):
    def test_hosts_and_attendees_are_told(self):
        for user in (self.sam, self.host):
            RSVP.objects.create(event=self.event, user=user, status=RSVP.Status.GOING)
        with self.captureOnCommitCallbacks(execute=True):
            self.take_down()
        [notice] = self.notices(self.host, Type.HOST_EVENT_TAKEN_DOWN)
        self.assertIn('Spam or advertising', notice['detail'])
        self.assertNotIn('Crypto ads', notice['detail'])  # Details could reveal who reported it.
        self.assertEqual(self.notices(self.host, Type.EVENT_TAKEN_DOWN), [])
        [notice] = self.notices(self.sam, Type.EVENT_TAKEN_DOWN)
        self.assertEqual(notice['url'], reverse('list_notifications'))
        self.assertIn(['host@example.edu'], [message.to for message in mail.outbox])
        self.assertFalse(any('Crypto ads' in message.body for message in mail.outbox))
        self.edit(title='Party')
        self.decide(self.submit(), 'approve')
        self.assertEqual(self.notices(self.sam, Type.EVENT_RESTORED)[0]['url'], self.page)

    def test_the_page_and_ticket_are_hidden_while_it_is_down(self):
        rsvp = RSVP.objects.create(event=self.event, user=self.sam, status=RSVP.Status.GOING)
        Ticket.objects.create(rsvp=rsvp, code='code')
        ticket = reverse('event_ticket', args=[self.event.pk])
        self.client.force_login(self.sam)
        self.assertEqual(self.client.get(ticket).status_code, 200)
        self.take_down()
        for url in (self.page, ticket):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_the_waitlist_waits_until_it_is_back(self):
        alex = self.make_user('alex')
        Event.objects.filter(pk=self.event.pk).update(capacity=1)
        RSVP.objects.create(event=self.event, user=self.sam, status=RSVP.Status.GOING)
        waiting = RSVP.objects.create(event=self.event, user=alex, status=RSVP.Status.WAITLISTED,
                                      waitlisted_at=timezone.now(), waitlist_position=1)
        self.take_down()
        cancel_rsvp(event_id=self.event.pk, actor=self.sam)
        update_event_capacity(actor=self.host, event_id=self.event.pk, capacity=2)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, RSVP.Status.WAITLISTED)
        self.edit(title='Party')
        self.decide(self.submit(), 'approve')
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, RSVP.Status.GOING)

    def test_an_rsvp_can_be_cancelled_when_the_host_cleared_the_date(self):
        Event.objects.filter(pk=self.event.pk).update(capacity=1)
        RSVP.objects.create(event=self.event, user=self.sam, status=RSVP.Status.GOING)
        self.take_down()
        self.edit(start_at=None, end_at=None)
        self.assertEqual(cancel_rsvp(event_id=self.event.pk, actor=self.sam).status, RSVP.Status.CANCELLED)


class DeleteTests(TakedownTestCase):
    def test_a_never_published_draft_is_deleted_for_good(self):
        draft = self.make_event('Idea', status=Event.Status.DRAFT)
        delete_draft_event(actor=self.host, event_id=draft.pk)
        self.assertFalse(Event.objects.filter(pk=draft.pk).exists())

    def test_a_taken_down_event_is_hidden_and_its_records_are_kept(self):
        # No published_at: some older events went live without it.
        Event.objects.filter(pk=self.event.pk).update(published_at=None)
        RSVP.objects.create(event=self.event, user=self.sam, status=RSVP.Status.GOING)
        CheckIn.objects.create(event=self.event, user=self.sam, method=CheckIn.Method.MANUAL)
        self.take_down()
        self.edit(title='Party')
        takedown = self.submit()
        self.client.post(reverse('delete_hosted_draft', args=[self.event.pk]))
        self.event.refresh_from_db()
        self.assertIsNotNone(self.event.deleted_at)
        for records in (self.event.reports, self.event.takedowns, self.event.rsvps, self.event.checkins):
            self.assertEqual(records.count(), 1)
        self.assertNotContains(self.tab('drafts'), 'href="' + reverse('edit_event', args=[self.event.pk]))
        self.assertEqual(self.tab('drafts').context['rows'], [])
        for url in [self.page] + [reverse(name, args=[self.event.pk]) for name in (
                'edit_event', 'event_analytics', 'export_attendee_csv', 'checkin_mode')]:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for action in (publish_event, duplicate_event, delete_draft_event, submit_for_review):
            with self.assertRaises(PermissionDenied):
                action(actor=self.host, event_id=self.event.pk)
        with self.assertRaises(ValidationError):
            self.decide(takedown, 'approve')
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.page), 'Deleted by the host')
        self.assertContains(self.client.get(reverse('staff_reports') + '?tab=reviewed'), 'Deleted by host')
        self.assertContains(self.client.get(reverse('staff_reports') + '?tab=edited'), 'No edited events waiting')

    def test_deleting_an_account_hides_taken_down_events_and_deletes_other_drafts(self):
        draft = self.make_event('Idea', status=Event.Status.DRAFT)
        self.take_down()
        delete_account(user=self.host, password='Strong-Pass-123')
        self.event.refresh_from_db()
        self.assertIsNotNone(self.event.deleted_at)
        self.assertEqual(self.event.reports.count(), 1)
        self.assertFalse(Event.objects.filter(pk=draft.pk).exists())

    def test_the_database_layer_refuses_to_delete_a_reported_event(self):
        self.take_down()
        with self.assertRaises(ProtectedError):
            self.event.delete()


class AdminAndBackfillTests(TakedownTestCase):
    def unpublish_in_admin(self):
        self.staff.is_superuser = True
        self.staff.save()
        self.client.force_login(self.staff)
        return self.client.post(reverse('admin:events_event_changelist'),
                                {'action': 'unpublish_events', '_selected_action': [self.event.pk]})

    def test_the_admin_action_records_a_takedown_without_a_report(self):
        self.unpublish_in_admin()
        takedown = EventTakedown.objects.get()
        self.assertEqual((takedown.event, takedown.taken_down_by), (self.event, self.staff))
        with self.assertRaises(ValidationError):
            publish_event(actor=self.host, event_id=self.event.pk)
        self.assertContains(self.client.get(reverse('admin:events_eventtakedown_changelist')), 'Spam Party')

    def test_the_admin_action_closes_open_reports(self):
        EventReport.objects.create(event=self.event, reported_by=self.sam, reason='spam')
        self.unpublish_in_admin()
        self.assertEqual(EventReport.objects.get().status, EventReport.Status.ACTIONED)
        self.assertEqual(EventTakedown.objects.count(), 1)

    def test_backfill_lists_first_then_adds_one_record(self):
        self.make_event('Idea', status=Event.Status.DRAFT)
        Event.objects.filter(pk=self.event.pk).update(status=Event.Status.DRAFT)
        EventReport.objects.create(event=self.event, reported_by=self.sam, reason='spam', reviewed_by=self.staff,
                                   status=EventReport.Status.ACTIONED, resolved_at=timezone.now())
        out = StringIO()
        call_command('backfill_event_takedowns', stdout=out)
        self.assertIn('Spam Party', out.getvalue())
        self.assertNotIn('Idea', out.getvalue())
        self.assertFalse(EventTakedown.objects.exists())
        for _ in range(2):
            call_command('backfill_event_takedowns', '--apply', stdout=out)
        self.assertEqual(EventTakedown.objects.get().taken_down_by, self.staff)
        with self.assertRaises(ValidationError):
            publish_event(actor=self.host, event_id=self.event.pk)
