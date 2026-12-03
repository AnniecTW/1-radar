"""My Week time rules that need no database."""
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.test import RequestFactory, SimpleTestCase

from apps.events.ics import build_calendar
from apps.planner.week import (
    calendar_hours, clean_free_slots, fits_free_time, free_hours, lay_out_lanes, overlaps, week_of,
)

CENTRAL = ZoneInfo('America/Chicago')


def at(day, hour, minute=0):
    """A campus-time moment in the week of Mon Dec 7, 2026."""
    return datetime(2026, 12, day, hour, minute, tzinfo=CENTRAL)


class WeekTests(SimpleTestCase):
    def test_week_runs_monday_to_monday_in_campus_time(self):
        # Sunday 11 PM in Chicago is already Monday in UTC; it still belongs to the week before.
        week = week_of(at(13, 23), CENTRAL)
        self.assertEqual((week.start, week.end), (at(7, 0), at(14, 0)))
        self.assertEqual(week_of(at(7, 0), CENTRAL).monday.isoformat(), '2026-12-07')

    def test_free_slots_keep_known_keys_in_order(self):
        self.assertEqual(clean_free_slots(['sat_morning', 'bogus', 'mon_evening', 'mon_evening']),
                         ['mon_evening', 'sat_morning'])

    def test_touching_blocks_merge(self):
        ranges = free_hours(['fri_afternoon', 'fri_evening', 'mon_morning', 'mon_evening'])
        self.assertEqual(ranges[4], [(12, 22)])
        self.assertEqual(ranges[0], [(8, 12), (17, 22)])
        self.assertEqual(ranges[6], [])

    def test_an_event_fits_only_inside_one_free_range(self):
        ranges = free_hours(['mon_morning', 'mon_evening', 'fri_afternoon', 'fri_evening'])
        self.assertTrue(fits_free_time(at(7, 18), at(7, 20), ranges, CENTRAL))
        self.assertTrue(fits_free_time(at(11, 16), at(11, 18), ranges, CENTRAL))  # afternoon into evening
        self.assertFalse(fits_free_time(at(7, 11), at(7, 13), ranges, CENTRAL))   # morning into a busy afternoon
        self.assertFalse(fits_free_time(at(8, 18), at(8, 20), ranges, CENTRAL))   # Tuesday isn't free
        self.assertFalse(fits_free_time(at(7, 21), at(8, 1), ranges, CENTRAL))    # past midnight

    def test_touching_events_do_not_overlap(self):
        self.assertFalse(overlaps(at(7, 18), at(7, 19), at(7, 19), at(7, 20)))
        self.assertTrue(overlaps(at(7, 18), at(7, 20), at(7, 19, 30), at(7, 21)))

    def test_overlapping_events_share_lanes(self):
        a, b, c, d = (SimpleNamespace(start=at(10, s), end=at(10, e)) for s, e in [(18, 20), (19, 21), (20, 22), (8, 9)])
        lanes = lay_out_lanes([a, b, c, d], lambda x: x.start, lambda x: x.end)
        self.assertEqual(lanes[id(a)], (0, 2))
        self.assertEqual(lanes[id(b)], (1, 2))
        self.assertEqual(lanes[id(c)], (0, 2))  # reuses the lane a freed
        self.assertEqual(lanes[id(d)], (0, 1))

    def test_calendar_grows_to_fit_early_and_late_events(self):
        self.assertEqual(calendar_hours([(at(7, 9), at(7, 10))], CENTRAL), (8, 22))
        self.assertEqual(calendar_hours([(at(7, 7, 30), at(7, 8)), (at(8, 21), at(8, 22, 30))], CENTRAL), (7, 23))


class IcsTests(SimpleTestCase):
    def test_writes_utc_times_escaped_text_and_folded_lines(self):
        event = SimpleNamespace(
            pk='0b5c', slug='jazz-night', title='Jazz, Blues; and more', description='Bring a friend.\nFree food.',
            start_at=at(10, 19), end_at=at(10, 21), venue=None, location_text='Krannert Center',
            status='published', Status=SimpleNamespace(CANCELLED='cancelled'),
        )
        body = build_calendar([event], RequestFactory().get('/'), at(1, 12), name='My Week on Radar')
        self.assertTrue(body.startswith('BEGIN:VCALENDAR\r\n'))
        self.assertIn('DTSTART:20261211T010000Z\r\n', body)  # 7 PM Central is 1 AM UTC the next day
        self.assertIn('DTEND:20261211T030000Z\r\n', body)
        self.assertIn('SUMMARY:Jazz\\, Blues\\; and more\r\n', body)
        self.assertIn('LOCATION:Krannert Center\r\n', body)
        self.assertIn('UID:0b5c@testserver\r\n', body)
        self.assertTrue(all(len(line.encode()) <= 75 for line in body.split('\r\n')))
        self.assertIn('\r\n ', body)  # the long description was folded
