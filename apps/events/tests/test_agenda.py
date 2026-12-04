from datetime import time, timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.discovery.selectors import get_campus_timezone
from apps.events.models import Event, EventAgendaItem
from apps.events.tests.test_event_form import LOCAL_STORAGES, MEDIA
from apps.events.tests.test_my_events import HostTestCase
from apps.interests.models import Interest


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=LOCAL_STORAGES)
class AgendaTests(HostTestCase):
    """Create Event › Schedule: optional timed items, sorted by time and shown on the event page."""

    def setUp(self):
        super().setUp()
        self.tech = Interest.objects.create(name='Careers', slug='careers-test', is_active=True)
        self.day = timezone.localdate() + timedelta(days=10)

    def data(self, **overrides):
        data = {
            'host': 'me', 'title': 'Career Night', 'description': 'Meet alumni in tech.',
            'interests': [self.tech.pk], 'date': self.day.isoformat(), 'start_time': '18:00', 'end_time': '21:00',
            'location_text': 'Illini Union 210', 'latitude': '40.1092', 'longitude': '-88.2272',
            'kind': 'rsvp', 'capacity': '80', 'waitlist_enabled': 'on', 'visibility': 'public', 'action': 'publish',
            'agenda_time': ['19:00', '18:00', '18:30'],
            'agenda_title': ['Alumni talk', 'Check-in', 'Opening'],
            'agenda_description': ['Three short talks.', 'Name tags outside.', ''],
        }
        data.update(overrides)
        return {k: v for k, v in data.items() if v is not None}

    def create(self, **overrides):
        return self.client.post(reverse('create_event'), self.data(**overrides))

    def event(self):
        return Event.objects.get(title='Career Night')

    def agenda(self, event=None):
        return [(f'{i.start_time:%H:%M}', i.title, i.description)
                for i in (event or self.event()).agenda_items.all()]

    def test_form_has_an_empty_optional_schedule(self):
        response = self.client.get(reverse('create_event'))
        self.assertContains(response, 'Schedule')
        self.assertContains(response, 'Add item')

    def test_items_are_saved_sorted_by_time_and_shown_on_the_page(self):
        response = self.create()
        event = self.event()
        self.assertEqual(self.agenda(event), [('18:00', 'Check-in', 'Name tags outside.'),
                                              ('18:30', 'Opening', ''),
                                              ('19:00', 'Alumni talk', 'Three short talks.')])
        page = self.client.get(response['Location']).content.decode()
        self.assertIn('Schedule', page)
        self.assertLess(page.index('6:00 PM'), page.index('6:30 PM'))
        self.assertLess(page.index('6:30 PM'), page.index('7:00 PM'))
        self.assertIn('Three short talks.', page)

    def test_events_without_a_schedule_show_no_section(self):
        response = self.create(agenda_time=None, agenda_title=None, agenda_description=None)
        self.assertEqual(self.agenda(), [])
        self.assertNotContains(self.client.get(response['Location']), 'agenda-heading')

    def test_item_outside_the_event_time_is_refused_and_kept_in_the_form(self):
        response = self.create(agenda_time=['18:00', '21:30'], agenda_title=['Check-in', 'After-party'],
                               agenda_description=['', ''])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'is outside the event')
        self.assertContains(response, 'value="After-party"')
        self.assertFalse(Event.objects.filter(title='Career Night').exists())

    def test_item_needs_a_time_and_a_title(self):
        response = self.create(agenda_time=['18:00'], agenda_title=[''], agenda_description=['Something'])
        self.assertContains(response, 'needs a time and a title')
        self.assertFalse(Event.objects.filter(title='Career Night').exists())

    def test_blank_rows_are_ignored(self):
        self.create(agenda_time=['18:00', ''], agenda_title=['Check-in', ''], agenda_description=['', ''])
        self.assertEqual(self.agenda(), [('18:00', 'Check-in', '')])

    def test_more_than_ten_items_are_refused(self):
        times = [f'18:{m:02d}' for m in range(0, 55, 5)]
        response = self.create(agenda_time=times, agenda_title=[f'Item {i}' for i in range(11)],
                               agenda_description=[''] * 11)
        self.assertContains(response, 'up to 10 items')

    def test_saving_a_draft_keeps_the_schedule(self):
        self.create(action='save')
        self.assertEqual(self.event().status, Event.Status.DRAFT)
        self.assertEqual(len(self.agenda()), 3)

    def test_editing_replaces_the_schedule(self):
        self.create()
        event = self.event()
        response = self.client.get(reverse('edit_event', args=[event.pk]))
        self.assertContains(response, 'value="Alumni talk"')
        self.client.post(reverse('edit_event', args=[event.pk]), self.data(
            action='save', agenda_time=['20:00'], agenda_title=['Networking'], agenda_description=['Food provided.']))
        self.assertEqual(self.agenda(), [('20:00', 'Networking', 'Food provided.')])

    def test_changing_the_event_time_rechecks_the_schedule(self):
        self.create()
        event = self.event()
        response = self.client.post(reverse('edit_event', args=[event.pk]),
                                    self.data(action='save', start_time='18:45', end_time='21:00'))
        self.assertContains(response, 'is outside the event')
        self.assertEqual(len(self.agenda()), 3)  # Unchanged.

    def test_duplicate_copies_the_schedule(self):
        from apps.events.services import duplicate_event

        self.create()
        copy = duplicate_event(actor=self.host, event_id=self.event().pk)
        self.assertEqual(self.agenda(copy), self.agenda())

    def test_extra_dates_get_the_schedule_moved_with_their_start_time(self):
        later = (self.day + timedelta(days=7)).isoformat()
        same = (self.day + timedelta(days=14)).isoformat()
        self.create(also_on=[later, same], also_on_start=['18:30', ''], also_on_end=['20:00', ''],
                    also_on_description=['', ''])
        events = list(Event.objects.filter(title='Career Night').order_by('start_at'))
        self.assertEqual(len(events), 3)
        # 30 minutes later, ending at 20:00: the 19:00 talk moves to 19:30; nothing falls outside.
        self.assertEqual([a[0] for a in self.agenda(events[1])], ['18:30', '19:00', '19:30'])
        self.assertEqual([a[0] for a in self.agenda(events[2])], ['18:00', '18:30', '19:00'])

    def test_extra_date_drops_items_that_no_longer_fit(self):
        later = (self.day + timedelta(days=7)).isoformat()
        self.create(also_on=[later], also_on_start=['18:00'], also_on_end=['18:45'], also_on_description=[''])
        events = list(Event.objects.filter(title='Career Night').order_by('start_at'))
        self.assertEqual([a[1] for a in self.agenda(events[1])], ['Check-in', 'Opening'])


class AgendaTakedownTests(HostTestCase):
    """Takedown review treats the schedule as content attendees see."""

    def test_schedule_is_part_of_the_reviewed_content(self):
        from apps.events.takedowns import get_content, list_changes

        start = timezone.now() + timedelta(days=3)
        event = Event.objects.create(title='Career Night', host_user=self.host, start_at=start,
                                     end_at=start + timedelta(hours=3), location_text='Union')
        before = get_content(event)
        EventAgendaItem.objects.create(event=event, start_time=time(18, 0), title='Check-in')
        changes = list_changes(before, get_content(event))
        self.assertEqual([change['label'] for change in changes], ['Schedule'])
        self.assertIn('18:00 Check-in', changes[0]['after'])
