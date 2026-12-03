"""My Week end to end: preferences, the calendar, suggestions, Fill open spots, add, remove and export."""
from datetime import datetime
from unittest.mock import patch

from django.urls import reverse

from apps.discovery.selectors import get_campus_timezone
from apps.engagement.models import EventSave
from apps.events.models import Event
from apps.events.semantic_search import EmbeddingError
from apps.events.tests.test_my_events import HostTestCase
from apps.planner.models import PlanItem, PlannerPreference
from apps.rsvps.models import RSVP

EVENINGS = ['mon_evening', 'tue_evening', 'wed_evening', 'thu_evening', 'fri_evening']


class MyWeekTestCase(HostTestCase):
    """The clock is fixed at Wednesday Dec 9, 2026, 9 AM campus time, so the week is Dec 7–13."""

    def setUp(self):
        patcher = patch('apps.events.semantic_search.embed_text', side_effect=EmbeddingError('offline'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tz = get_campus_timezone()
        self.now = self.at(9, 9)
        clock = patch('django.utils.timezone.now', return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        super().setUp()
        self.organizer = self.make_user('organizer')
        self.student = self.make_user('student')
        self.client.force_login(self.student)

    def at(self, day, hour, minute=0):
        return datetime(2026, 12, day, hour, minute, tzinfo=self.tz)

    def event(self, title, day, start, end, *, host=None, **fields):
        return self.make_event(title, host=host or self.organizer, start_at=self.at(day, start),
                               end_at=self.at(day, end), **fields)

    def prefer(self, slots=EVENINGS, events=4, hours=10):
        return PlannerPreference.objects.create(user=self.student, free_slots=slots, events_per_week=events,
                                                hours_per_week=hours)

    def week(self):
        return self.client.get(reverse('my_week'))

    def planned_titles(self):
        return set(PlanItem.objects.filter(user=self.student, status=PlanItem.Status.PLANNED)
                   .values_list('event__title', flat=True))


class PreferencesTests(MyWeekTestCase):
    def test_needs_sign_in_and_starts_at_preferences(self):
        self.assertRedirects(self.week(), reverse('my_week_preferences'))
        self.client.logout()
        self.assertEqual(self.week().status_code, 302)
        self.assertEqual(self.client.get(reverse('my_week_preferences')).status_code, 302)

    def test_first_save_builds_the_week(self):
        self.event('Robotics Demo', 9, 18, 20)
        self.event('Too Early', 9, 10, 11)  # not in the student's free time
        response = self.client.post(reverse('my_week_preferences'), {
            'free_slots': EVENINGS, 'events_per_week': 4, 'hours_per_week': 10})
        self.assertRedirects(response, reverse('my_week'))
        preference = PlannerPreference.objects.get(user=self.student)
        self.assertEqual(preference.free_slots, EVENINGS)
        self.assertEqual(self.planned_titles(), {'Robotics Demo'})
        self.assertEqual(PlanItem.objects.get(event__title='Robotics Demo').added_by, PlanItem.AddedBy.AUTO)

    def test_needs_a_free_time_and_limits_in_range(self):
        response = self.client.post(reverse('my_week_preferences'), {
            'free_slots': [], 'events_per_week': 40, 'hours_per_week': 0})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Pick at least one time')
        self.assertFalse(PlannerPreference.objects.exists())

    def test_saving_again_changes_nothing_on_the_calendar(self):
        self.prefer()
        self.event('Robotics Demo', 9, 18, 20)
        self.client.post(reverse('my_week_preferences'), {
            'free_slots': ['sat_morning'], 'events_per_week': 2, 'hours_per_week': 5})
        self.assertEqual(PlannerPreference.objects.get(user=self.student).events_per_week, 2)
        self.assertEqual(self.planned_titles(), set())


class CalendarTests(MyWeekTestCase):
    def test_shows_hosted_and_rsvpd_events_but_not_others(self):
        self.prefer()
        self.event('My Study Group', 10, 12, 13, host=self.student)
        going = self.event('Resume Review', 7, 18, 20)
        waitlisted = self.event('Startup Mixer', 11, 18, 19)
        cancelled_rsvp = self.event('Dropped Talk', 8, 18, 19)
        draft = self.event('Taken Down Night', 8, 19, 20, status=Event.Status.DRAFT)
        next_week = self.event('Next Week Social', 15, 18, 19)
        for event, status in [(going, RSVP.Status.GOING), (waitlisted, RSVP.Status.WAITLISTED),
                              (cancelled_rsvp, RSVP.Status.CANCELLED), (draft, RSVP.Status.GOING),
                              (next_week, RSVP.Status.GOING)]:
            RSVP.objects.create(event=event, user=self.student, status=status)

        response = self.week()
        calendar = response.context['plan'].calendar
        self.assertEqual({(entry.event.title, entry.kind) for entry in calendar}, {
            ('Resume Review', 'going'), ('My Study Group', 'host'), ('Startup Mixer', 'waitlisted')})
        fits = {entry.event.title: entry.fits for entry in calendar}
        self.assertFalse(fits['My Study Group'])  # Thursday noon isn't free
        self.assertTrue(fits['Resume Review'])
        self.assertContains(response, 'tag-waitlist')
        self.assertContains(response, 'tag-outside')
        self.assertEqual(response.context['event_count'], 3)

    def test_overlaps_are_flagged_not_blocked(self):
        self.prefer()
        jam = self.event('AI Study Jam', 10, 18, 20)
        acoustic = self.event('Acoustic Night', 10, 19, 21)
        RSVP.objects.create(event=jam, user=self.student, status=RSVP.Status.GOING)
        self.client.post(reverse('my_week_add', args=[acoustic.pk]))
        response = self.week()
        self.assertEqual(response.context['plan'].overlap_count, 2)
        self.assertContains(response, 'is-overlap')

    def test_selected_event_explains_itself(self):
        self.prefer()
        going = self.event('Resume Review', 10, 18, 20)
        RSVP.objects.create(event=going, user=self.student, status=RSVP.Status.GOING)
        response = self.client.get(reverse('my_week'), {'event': going.pk})
        self.assertContains(response, 'Cancel your RSVP on the event page')
        self.assertNotContains(response, 'Remove from plan')
        self.assertContains(response, f'id="selected" role="dialog"')
        self.assertContains(response, f'href="{reverse("my_week")}" aria-label="Close"')
        self.assertNotContains(self.week(), 'id="selected"')

    def test_every_event_has_its_details_ready_so_opening_one_needs_no_reload(self):
        self.prefer()
        going = self.event('Resume Review', 10, 18, 20)
        planned = self.event('Open Gym', 11, 18, 19, rsvp_required=False)
        RSVP.objects.create(event=going, user=self.student, status=RSVP.Status.GOING)
        RSVP.objects.create(event=planned, user=self.student, status=RSVP.Status.INTERESTED)
        self.client.post(reverse('my_week_add', args=[planned.pk]))

        body = self.week().content.decode()
        self.assertEqual(body.count('role="dialog"'), 2)
        self.assertEqual(body.count('role="dialog"'), body.count(' hidden role="dialog"'))  # all closed
        self.assertIn(f'data-popover="{planned.pk}"', body)
        self.assertIn('✓ Interested', body)  # planned events' RSVPs are read in one query, not per popover

        body = self.client.get(reverse('my_week'), {'event': planned.pk}).content.decode()
        self.assertEqual(body.count(' hidden role="dialog"'), 1)  # only the picked one is open


    def test_planned_event_says_how_to_go(self):
        self.prefer()
        events = [self.event('Career Night', 10, 18, 19), self.event('Open Gym', 10, 19, 20, rsvp_required=False),
                  self.event('Concert', 11, 18, 20, is_free=False)]
        for event in events:
            self.client.post(reverse('my_week_add', args=[event.pk]))
        labels = {'Career Night': 'Not RSVP’d yet', 'Open Gym': 'Drop-in, no RSVP needed',
                  'Concert': 'Tickets from the host'}
        for event in events:
            self.assertContains(self.client.get(reverse('my_week'), {'event': event.pk}), labels[event.title])

        RSVP.objects.create(event=events[1], user=self.student, status=RSVP.Status.INTERESTED)
        self.assertContains(self.client.get(reverse('my_week'), {'event': events[1].pk}), '✓ Interested')


class SuggestionTests(MyWeekTestCase):
    def test_keeps_saved_and_interested_events_but_not_going_ones(self):
        self.prefer()
        saved = self.event('Robotics Demo', 10, 18, 20)
        interested = self.event('Pitch Practice', 10, 17, 18)
        going = self.event('Resume Review', 11, 18, 20)
        self.event('Started Already', 9, 8, 10)
        EventSave.objects.create(event=saved, user=self.student)
        RSVP.objects.create(event=interested, user=self.student, status=RSVP.Status.INTERESTED)
        RSVP.objects.create(event=going, user=self.student, status=RSVP.Status.GOING)

        suggestions = {entry.event.title: entry for entry in self.week().context['plan'].suggestions}
        self.assertEqual(set(suggestions), {'Robotics Demo', 'Pitch Practice'})
        self.assertEqual(suggestions['Robotics Demo'].chips, ['Saved'])
        self.assertEqual(suggestions['Pitch Practice'].chips, ['Interested'])

    def test_events_outside_free_time_come_last(self):
        self.prefer()
        self.event('Lunch Talk', 10, 12, 13)
        self.event('Evening Talk', 10, 18, 19)
        response = self.week()
        cards = response.context['cards']
        self.assertEqual([(card['entry'].event.title, card['heading']) for card in cards], [
            ('Evening Talk', 'Fits your free time'), ('Lunch Talk', 'Outside your free time')])

    def test_shows_seven_cards_then_load_more(self):
        self.prefer()
        for number in range(9):
            self.event(f'Talk {number}', 10 + number % 3, 12 + number, 13 + number)
        response = self.week()
        self.assertEqual([card['extra'] for card in response.context['cards']], [False] * 7 + [True] * 2)
        self.assertContains(response, 'data-load-more')
        self.assertContains(response, 'data-extra hidden', count=2)

    def test_one_suggestion_per_repeated_event(self):
        self.prefer()
        self.make_event('Open Gym', host=self.organizer, slug='open-gym-1', start_at=self.at(10, 18),
                        end_at=self.at(10, 19))
        self.make_event('Open Gym', host=self.organizer, slug='open-gym-2', start_at=self.at(11, 18),
                        end_at=self.at(11, 19))
        titles = [entry.event.title for entry in self.week().context['plan'].suggestions]
        self.assertEqual(titles, ['Open Gym'])


class FillTests(MyWeekTestCase):
    def test_fills_free_time_without_overlaps_or_going_over_limits(self):
        self.prefer(events=3, hours=5)
        going = self.event('Resume Review', 10, 18, 20)
        RSVP.objects.create(event=going, user=self.student, status=RSVP.Status.GOING)
        self.event('Clashes With Review', 10, 19, 21)
        self.event('Volleyball', 9, 18, 20)
        self.event('Long Night', 11, 17, 22)   # would pass 5 hours
        self.event('Lunch Talk', 11, 12, 13)   # outside free time
        self.event('Trivia', 8, 18, 19)        # Tuesday is over

        self.client.post(reverse('my_week_fill'))
        self.assertEqual(self.planned_titles(), {'Volleyball'})

    def test_never_adds_back_a_removed_event(self):
        self.prefer()
        jam = self.event('AI Study Jam', 10, 18, 20)
        self.client.post(reverse('my_week_fill'))
        self.assertEqual(self.planned_titles(), {'AI Study Jam'})

        self.client.post(reverse('my_week_remove', args=[jam.pk]))
        self.client.post(reverse('my_week_fill'))
        self.assertEqual(self.planned_titles(), set())

        # The student can still add it back by hand.
        self.client.post(reverse('my_week_add', args=[jam.pk]))
        self.assertEqual(self.planned_titles(), {'AI Study Jam'})
        self.assertEqual(PlanItem.objects.get(event=jam).added_by, PlanItem.AddedBy.USER)


class AddRemoveTests(MyWeekTestCase):
    def test_cannot_add_events_past_next_week_or_unlisted(self):
        self.prefer()
        later = self.event('Later Social', 22, 18, 19)
        unlisted = self.event('Secret Show', 10, 18, 19, visibility=Event.Visibility.UNLISTED)
        for event in (later, unlisted):
            self.client.post(reverse('my_week_add', args=[event.pk]))
        self.assertEqual(self.planned_titles(), set())

    def test_cannot_remove_rsvpd_events_or_other_peoples_plans(self):
        self.prefer()
        going = self.event('Resume Review', 10, 18, 20)
        RSVP.objects.create(event=going, user=self.student, status=RSVP.Status.GOING)
        self.assertEqual(self.client.post(reverse('my_week_remove', args=[going.pk])).status_code, 404)

        other = self.make_user('other')
        jam = self.event('AI Study Jam', 11, 18, 20)
        PlanItem.objects.create(user=other, event=jam)
        self.assertEqual(self.client.post(reverse('my_week_remove', args=[jam.pk])).status_code, 404)
        self.assertEqual(PlanItem.objects.get(user=other).status, PlanItem.Status.PLANNED)

    def test_actions_need_post(self):
        self.prefer()
        jam = self.event('AI Study Jam', 10, 18, 20)
        self.assertEqual(self.client.get(reverse('my_week_add', args=[jam.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse('my_week_fill')).status_code, 405)


class ExportTests(MyWeekTestCase):
    def test_exports_everything_on_the_calendar(self):
        self.prefer()
        going = self.event('Resume Review', 7, 18, 20)
        RSVP.objects.create(event=going, user=self.student, status=RSVP.Status.GOING)
        jam = self.event('AI Study Jam', 10, 18, 20)
        self.client.post(reverse('my_week_add', args=[jam.pk]))
        self.event('Not Planned', 11, 18, 20)

        response = self.client.get(reverse('my_week_export'))
        self.assertEqual(response['Content-Type'], 'text/calendar; charset=utf-8')
        self.assertIn('radar-week-2026-12-07.ics', response['Content-Disposition'])
        body = response.content.decode()
        self.assertEqual(body.count('BEGIN:VEVENT'), 2)
        self.assertIn('SUMMARY:Resume Review', body)
        self.assertIn('SUMMARY:AI Study Jam', body)
        self.assertNotIn('Not Planned', body)

    def test_sidebar_links_to_my_week(self):
        self.prefer()
        response = self.week()
        self.assertContains(response, f'href="{reverse("my_week")}"')
        self.assertNotContains(response, '>Recommendations</a>')


class NextWeekTests(MyWeekTestCase):
    def test_next_week_has_its_own_calendar_fill_and_export(self):
        self.prefer()
        self.event('This Week Jam', 10, 18, 20)
        self.event('Next Week Social', 15, 18, 19)

        response = self.client.get(reverse('my_week'), {'week': 'next'})
        self.assertEqual(response.context['plan'].week.monday.isoformat(), '2026-12-14')
        self.assertEqual([entry.event.title for entry in response.context['plan'].suggestions], ['Next Week Social'])

        response = self.client.post(reverse('my_week_fill'), {'week': 'next'})
        self.assertRedirects(response, reverse('my_week') + '?week=next', fetch_redirect_response=False)
        self.assertEqual(self.planned_titles(), {'Next Week Social'})

        export = self.client.get(reverse('my_week_export'), {'week': 'next'})
        self.assertIn('radar-week-2026-12-14.ics', export['Content-Disposition'])
        self.assertIn('SUMMARY:Next Week Social', export.content.decode())
        self.assertNotIn('This Week Jam', export.content.decode())

    def test_sidebar_starts_pinned_on_home_only(self):
        self.prefer()
        week = self.week()
        self.assertContains(week, 'data-sidebar-pin')
        self.assertContains(week, 'data-sidebar-key="radar-sidebar-pinned"')
        self.assertNotContains(week, 'shell-collapsible sidebar-pinned')
        home = self.client.get(reverse('dashboard'))
        self.assertContains(home, 'shell shell-collapsible sidebar-pinned" data-sidebar-key="radar-sidebar-pinned-home"')
