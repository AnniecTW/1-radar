from unittest import mock

from django.urls import reverse

from apps.accounts.models import Profile
from apps.ai.moderation import BLOCKED, Verdict
from apps.attendance.models import CheckIn
from apps.events.models import Event, EventCheckInStaff
from apps.events.tests.test_my_events import HostTestCase
from apps.reviews.models import EventReview
from apps.reviews.selectors import get_review_analytics, get_review_summary, short_name
from apps.rsvps.models import RSVP


class ReviewTestCase(HostTestCase):
    def setUp(self):
        super().setUp()
        self.fan = self.make_user('fan')
        Profile.objects.create(user=self.fan, display_name='Jessica Park')
        self.event = self.make_event('Robotics Night', hours_away=-5)  # ended 3 hours ago
        self.client.force_login(self.fan)

    def check_in(self, user, event=None):
        return CheckIn.objects.create(event=event or self.event, user=user, method=CheckIn.Method.MANUAL)

    def post(self, event=None, **data):
        return self.client.post(reverse('review_event', args=[(event or self.event).pk]), data)


class WhoCanReviewTests(ReviewTestCase):
    def test_checked_in_attendee_can_review_and_edit(self):
        self.check_in(self.fan)
        response = self.post(rating='4', comment='  Great demos  ')
        self.assertRedirects(response, '/events/robotics-night/#reviews', fetch_redirect_response=False)
        review = EventReview.objects.get()
        self.assertEqual((review.rating, review.comment), (4, 'Great demos'))
        self.post(rating='5', comment='Even better on reflection')
        self.assertEqual(EventReview.objects.get().rating, 5)

    def test_people_who_did_not_check_in_cannot_review(self):
        RSVP.objects.create(event=self.event, user=self.fan, status=RSVP.Status.GOING)
        self.post(rating='5')
        self.assertFalse(EventReview.objects.exists())

    def test_drop_in_events_accept_people_who_marked_interested(self):
        event = self.make_event('Open Mic', hours_away=-5, rsvp_required=False)
        RSVP.objects.create(event=event, user=self.fan, status=RSVP.Status.INTERESTED)
        self.post(event, rating='3')
        self.assertEqual(EventReview.objects.filter(event=event).count(), 1)

    def test_drop_in_and_paid_events_accept_campus_members_who_say_they_went(self):
        drop_in = self.make_event('Open Mic', hours_away=-5, rsvp_required=False)
        paid = self.make_event('Gala', hours_away=-5, is_free=False, price_text='$15')
        for event in (drop_in, paid):
            self.post(event, rating='4')  # without ticking "I went"
            self.assertFalse(EventReview.objects.filter(event=event).exists())
            self.post(event, rating='4', went='1')
            self.assertEqual(EventReview.objects.filter(event=event).count(), 1)

    def test_drop_in_events_need_a_campus_email_unless_you_marked_interested(self):
        drop_in = self.make_event('Open Mic', hours_away=-5, rsvp_required=False)
        self.fan.is_campus_verified = False
        self.fan.save(update_fields=['is_campus_verified'])
        self.post(drop_in, rating='4', went='1')
        self.assertFalse(EventReview.objects.exists())
        RSVP.objects.create(event=drop_in, user=self.fan, status=RSVP.Status.INTERESTED)
        self.post(drop_in, rating='4')  # marked interested: no confirmation needed
        self.assertEqual(EventReview.objects.count(), 1)

    def test_no_reviews_before_the_event_ends(self):
        upcoming = self.make_event('Future Night', hours_away=24)
        self.check_in(self.fan, upcoming)
        self.post(upcoming, rating='5')
        self.assertFalse(EventReview.objects.exists())

    def test_cancelled_events_cannot_be_reviewed(self):
        self.check_in(self.fan)
        Event.objects.filter(pk=self.event.pk).update(status=Event.Status.CANCELLED)
        self.post(rating='5')
        self.assertFalse(EventReview.objects.exists())

    def test_host_and_checkin_staff_cannot_review(self):
        staff = self.make_user('staff')
        EventCheckInStaff.objects.create(event=self.event, user=staff, assigned_by=self.host)
        for user in (self.host, staff):
            self.check_in(user)
            self.client.force_login(user)
            self.post(rating='5')
        self.assertFalse(EventReview.objects.exists())

    def test_guests_are_sent_to_sign_in(self):
        self.client.logout()
        response = self.post(rating='5')
        self.assertIn(reverse('login'), response.url)


class ReviewValidationTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.check_in(self.fan)

    def test_rating_must_be_one_to_five(self):
        for bad in ('0', '6', 'five', ''):
            self.post(rating=bad)
        self.assertFalse(EventReview.objects.exists())

    def test_comment_length_is_capped(self):
        self.post(rating='4', comment='x' * 501)
        self.assertFalse(EventReview.objects.exists())

    def test_blocked_text_is_refused(self):
        with mock.patch('apps.ai.moderation.check_text', return_value=Verdict(BLOCKED, ('Hate',))):
            response = self.post(rating='1', comment='something hateful')
        self.assertFalse(EventReview.objects.exists())
        self.assertIn('hateful', str(list(response.wsgi_request._messages)[0]))

    def test_delete(self):
        self.post(rating='4')
        self.post(action='delete')
        self.assertFalse(EventReview.objects.exists())


class ReviewDisplayTests(ReviewTestCase):
    def add_reviews(self, *ratings):
        start = EventReview.objects.count()
        for number, rating in enumerate(ratings, start):
            user = self.make_user(f'attendee{number}')
            EventReview.objects.create(event=self.event, user=user, rating=rating, comment=f'Comment {number}')

    def test_average_waits_for_three_reviews(self):
        self.add_reviews(1, 2)
        self.assertIsNone(get_review_summary(self.event)['average'])
        self.add_reviews(5)
        summary = get_review_summary(self.event)
        self.assertEqual((summary['count'], summary['average']), (3, 2.7))
        self.assertEqual([row['count'] for row in summary['breakdown']], [1, 0, 0, 1, 1])

    def test_hosts_see_the_average_from_the_first_review(self):
        self.add_reviews(4)
        self.check_in(self.fan)
        data = get_review_analytics(self.event)
        self.assertEqual(data['review_summary']['average'], 4.0)
        self.assertEqual(data['review_rate'], 100)  # 1 review from 1 check-in

    def test_short_names(self):
        self.assertEqual(short_name(self.fan), 'Jessica P.')

    def test_event_page_shows_reviews_and_the_form(self):
        self.check_in(self.fan)
        self.add_reviews(5, 4, 4)
        response = self.client.get('/events/robotics-night/')
        self.assertContains(response, 'Reviews <span class="reviews-count">(3)</span>', html=False)
        self.assertContains(response, 'Comment 0')
        self.assertContains(response, 'How was it?')

    def test_upcoming_events_show_a_placeholder(self):
        self.make_event('Future Night', hours_away=24)
        response = self.client.get('/events/future-night/')
        self.assertContains(response, "This event hasn't started yet.")
        self.assertNotContains(response, 'How was it?')

    def test_cancelled_events_without_reviews_hide_the_section(self):
        self.make_event('Called Off', hours_away=24, status=Event.Status.CANCELLED)
        self.assertNotContains(self.client.get('/events/called-off/'), 'id="reviews"')

    def test_host_analytics_lists_comments(self):
        self.add_reviews(5)
        self.client.force_login(self.host)
        response = self.client.get(reverse('event_analytics', args=[self.event.pk]))
        self.assertContains(response, 'Comment 0')


class RecentlyEndedTests(ReviewTestCase):
    def rate(self, event, *ratings):
        for rating in ratings:
            EventReview.objects.create(event=event, user=self.make_user(f'r{EventReview.objects.count()}'), rating=rating)

    def test_home_lists_recent_reviewed_events_best_rated_first(self):
        from django.utils import timezone

        from apps.reviews.selectors import list_past_events_with_ratings

        okay = self.make_event('Okay Night', hours_away=-30)
        self.make_event('No Reviews', hours_away=-30)
        old = self.make_event('Long Ago', hours_away=-24 * 20)
        cancelled = self.make_event('Called Off', hours_away=-30, status=Event.Status.CANCELLED)
        self.rate(self.event, 5, 4)
        self.rate(okay, 3)
        self.rate(old, 5, 5, 5)
        self.rate(cancelled, 5)
        events = list_past_events_with_ratings(timezone.now())
        self.assertEqual([event.title for event in events], ['Robotics Night', 'Okay Night'])
        self.assertEqual(events[0].review_count, 2)
        home = self.client.get('/')
        self.assertContains(home, 'Recently ended')
        self.assertContains(home, 'Rated 3.0 out of 5 from 1 review"')  # shown even with one review

    def test_organization_page_shows_ratings_on_past_events(self):
        from apps.organizations.models import Organization

        org = Organization.objects.create(name='Robotics Club', slug='robotics-club', org_type=Organization.OrgType.RSO,
                                          created_by=self.host)
        Event.objects.filter(pk=self.event.pk).update(organization=org)
        self.rate(self.event, 5, 4, 4)
        response = self.client.get(reverse('show_organization_profile', args=[org.slug]))
        self.assertContains(response, 'Rated 4.3 out of 5 from 3 reviews')
