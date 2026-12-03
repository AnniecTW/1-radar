import io
import json
import urllib.error
from datetime import date, time
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.flyers.extraction import (
    MAX_IMAGE_PIXELS,
    ExtractionError,
    FlyerImageError,
    build_form_values,
    call_vision_model,
    match_categories,
    match_venue,
    parse_answer,
    parse_flyer_date,
    parse_flyer_times,
    prepare_image,
    read_stream,
)

TODAY = date(2026, 11, 15)  # a Sunday
INTERESTS = [SimpleNamespace(pk=i, name=name, slug=name.lower()) for i, name in enumerate(
    ['Tech', 'Career', 'Food', 'Music', 'Sports'], start=1)]
VENUES = [
    SimpleNamespace(pk=1, name='Siebel Center for Computer Science', aliases=[], building_code=None, location=None),
    SimpleNamespace(pk=2, name='Siebel Center for Design', aliases=[], building_code=None, location=None),
    SimpleNamespace(pk=3, name='Activities and Recreation Center (ARC)', aliases=[], building_code=None, location=None),
    SimpleNamespace(pk=4, name='Illini Union', aliases=['The Union'], building_code=None, location=None),
]


def raw(**fields):
    base = {key: '' for key in ('title', 'description', 'date', 'start_time', 'end_time', 'location',
                                'organizer', 'price', 'registration_url')}
    base['categories'] = []
    base.update(fields)
    return base


class ParseAnswerTests(SimpleTestCase):
    def test_reads_json_inside_a_code_fence(self):
        data = parse_answer('```json\n{"title": "Robot Night", "date": "Nov 21", "categories": "#tech, robots"}\n```')
        self.assertEqual(data['title'], 'Robot Night')
        self.assertEqual(data['categories'], ['tech', 'robots'])

    def test_treats_placeholder_words_as_empty(self):
        data = parse_answer('{"title": "Robot Night", "price": "N/A", "location": "TBA", "organizer": null}')
        self.assertEqual((data['price'], data['location'], data['organizer']), ('', '', ''))

    def test_rejects_answers_without_json(self):
        for answer in ['This is a poster for a concert.', '[1, 2]', '{"title": ', '{"organizer": "Robotics Club"}']:
            with self.subTest(answer=answer), self.assertRaises(ExtractionError):
                parse_answer(answer)


class DateAndTimeTests(SimpleTestCase):
    def test_dates_without_a_year_pick_the_next_one(self):
        self.assertEqual(parse_flyer_date('Nov 21', TODAY), (date(2026, 11, 21), 1.0))
        self.assertEqual(parse_flyer_date('Jan 9', TODAY), (date(2027, 1, 9), 0.8))

    def test_a_weekday_that_does_not_match_the_date_lowers_confidence(self):
        day, confidence = parse_flyer_date('Friday, Nov 21', TODAY)  # Nov 21, 2026 is a Saturday
        self.assertEqual((day, confidence), (date(2026, 11, 21), 0.5))

    def test_only_a_weekday_means_the_next_one(self):
        self.assertEqual(parse_flyer_date('Friday', TODAY), (date(2026, 11, 20), 0.6))

    def test_unreadable_dates_are_missing(self):
        self.assertEqual(parse_flyer_date('soon!', TODAY), (None, 0.0))

    def test_time_ranges_and_am_pm(self):
        self.assertEqual(parse_flyer_times('7-9 PM', '')[:2], (time(19), time(21)))
        self.assertEqual(parse_flyer_times('11 AM', '1 PM')[:2], (time(11), time(13)))
        self.assertEqual(parse_flyer_times('noon', '2pm')[:2], (time(12), time(14)))
        self.assertEqual(parse_flyer_times('19:00', '21:30')[:2], (time(19), time(21, 30)))

    def test_times_without_am_pm_are_evening_but_need_a_check(self):
        start, end, start_conf, end_conf = parse_flyer_times('7', '9')
        self.assertEqual((start, end), (time(19), time(21)))
        self.assertLess(start_conf, 0.8)

    def test_an_end_before_the_start_is_dropped(self):
        self.assertEqual(parse_flyer_times('9 PM', '8 PM')[1], None)

    def test_ranges_crossing_noon_are_read_correctly_and_flagged(self):
        # The start used to borrow the end's PM: "11-1 PM" became 11 PM, shown as certain, with no end.
        for start_text, end_text, start, end in [('11-1 PM', '', time(11), time(13)),
                                                 ('10-2pm', '', time(10), time(14)),
                                                 ('11:30-12:30 PM', '', time(11, 30), time(12, 30)),
                                                 ('11', '1 PM', time(11), time(13))]:
            with self.subTest(start=start_text, end=end_text):
                got_start, got_end, start_conf, end_conf = parse_flyer_times(start_text, end_text)
                self.assertEqual((got_start, got_end), (start, end))
                self.assertLess(start_conf, 0.8)  # the AM was guessed: amber
                self.assertEqual(end_conf, 1.0)  # the PM was printed

    def test_a_guessed_pm_end_is_flagged(self):
        self.assertEqual(parse_flyer_times('10 AM', '2'), (time(10), time(14), 1.0, 0.6))

    def test_ranges_that_share_one_am_pm_stay_certain(self):
        for start_text, end_text, start, end in [('7-9 PM', '', time(19), time(21)),
                                                 ('10-11 AM', '', time(10), time(11)),
                                                 ('12-2pm', '', time(12), time(14)),
                                                 ('7 PM - 9', '', time(19), time(21))]:
            with self.subTest(start=start_text):
                self.assertEqual(parse_flyer_times(start_text, end_text), (start, end, 1.0, 1.0))

    def test_a_printed_am_pm_is_never_changed(self):
        self.assertEqual(parse_flyer_times('11 AM - 1 PM', ''), (time(11), time(13), 1.0, 1.0))
        # An end after midnight can't be shown yet: it is left empty (red), never moved to the wrong half of the day.
        self.assertEqual(parse_flyer_times('9pm-1am', ''), (time(21), None, 1.0, 0.0))

    def test_ranges_ending_at_midnight(self):
        # Found by comparing old and new parsers: "7" to "midnight" briefly became 7 AM shown as certain.
        # Without an am/pm on the start, it keeps the earlier flagged guess (1–7 read as evening).
        # Both forms: one field ("7 – midnight") and separate start and end fields.
        for start_text, end_text, expected in [
            ('7 – midnight', '', (time(19), None, 0.6, 0.0)),
            ('7', 'midnight', (time(19), None, 0.6, 0.0)),
            ('9 – midnight', '', (time(9), None, 0.6, 0.0)),
            ('9', 'midnight', (time(9), None, 0.6, 0.0)),
            # A printed am/pm is kept; the form can't hold an end at midnight, so it is left empty (red)
            # rather than turned into noon.
            ('9 PM – midnight', '', (time(21), None, 1.0, 0.0)),
            ('9 PM', 'midnight', (time(21), None, 1.0, 0.0)),
            ('11 AM – midnight', '', (time(11), None, 1.0, 0.0)),
            ('11 AM', 'midnight', (time(11), None, 1.0, 0.0)),
        ]:
            with self.subTest(start=start_text, end=end_text):
                self.assertEqual(parse_flyer_times(start_text, end_text), expected)

    def test_a_range_ending_at_noon_in_one_field(self):
        # The end has no digits, so "10 AM to noon" used to be read as one time: a 12:00 start and no end.
        self.assertEqual(parse_flyer_times('10 AM to noon', ''), (time(10), time(12), 1.0, 1.0))
        # No am/pm on the start: noon's PM would put it after the end, so AM is guessed and flagged.
        self.assertEqual(parse_flyer_times('10 - noon', ''), (time(10), time(12), 0.6, 1.0))

    def test_overnight_events_keep_their_start_and_leave_the_end_empty(self):
        for start_text, end_text, start in [('10 PM', '2 AM', time(22)), ('9pm-1am', '', time(21)),
                                            ('11:30 PM', '12:30 AM', time(23, 30)), ('10 PM', '2', time(22))]:
            with self.subTest(start=start_text, end=end_text):
                self.assertEqual(parse_flyer_times(start_text, end_text), (start, None, 1.0, 0.0))

    def test_date_ranges_keep_the_first_day_and_ask_for_a_check(self):
        for text, day in [('Dec 1-3', date(2026, 12, 1)), ('Dec 1 - Dec 3', date(2026, 12, 1)),
                          ('December 1–3, 2026', date(2026, 12, 1)), ('Nov 20 & 21', date(2026, 11, 20)),
                          ('Nov 30 - Dec 2', date(2026, 11, 30)), ('12/5-12/7', date(2026, 12, 5)),
                          ('Fri-Sun', date(2026, 11, 20))]:
            with self.subTest(text=text):
                got, confidence = parse_flyer_date(text, TODAY)
                self.assertEqual(got, day)
                self.assertLess(confidence, 0.8)

    def test_ranges_with_a_year_on_both_ends(self):
        # Found in a live check: an exhibition flyer's "Nov 5, 2026 - Feb 27, 2027" came back empty.
        for text, day in [('Nov 5, 2026 - Feb 27, 2027', date(2026, 11, 5)),
                          ('Dec 20, 2026 – Jan 3, 2027', date(2026, 12, 20)),
                          ('Dec 5 2026 to Dec 7 2026', date(2026, 12, 5)),
                          ("Dec 5 '26 - Dec 7 '26", date(2026, 12, 5)),
                          ('Sept 30, 2026 through Oct 2, 2026', date(2026, 9, 30))]:
            with self.subTest(text=text):
                got, confidence = parse_flyer_date(text, TODAY)
                self.assertEqual(got, day)
                self.assertLess(confidence, 0.8)

    def test_single_dates_are_not_mistaken_for_ranges(self):
        self.assertEqual(parse_flyer_date('2026-12-05', TODAY), (date(2026, 12, 5), 1.0))
        self.assertEqual(parse_flyer_date('12/5', TODAY), (date(2026, 12, 5), 1.0))
        self.assertEqual(parse_flyer_date('03/24TH/2023', TODAY), (date(2023, 3, 24), 0.5))
        # A time after the date is not a second day (found while reviewing the range handling).
        self.assertEqual(parse_flyer_date('Nov 21 - 7 PM', TODAY), (date(2026, 11, 21), 1.0))
        self.assertEqual(parse_flyer_date('Nov 21 - 7:30', TODAY), (date(2026, 11, 21), 1.0))

    def test_short_printed_years_count_as_years(self):
        self.assertEqual(parse_flyer_date("Dec 5 '27", TODAY), (date(2027, 12, 5), 1.0))
        self.assertEqual(parse_flyer_date('12/5/27', TODAY), (date(2027, 12, 5), 1.0))

    def test_a_stray_number_never_becomes_the_year(self):
        # Before range handling, the parser read "Dec 1-3" as Dec 1, 2004.
        with mock.patch('apps.flyers.extraction._first_day_of_range', side_effect=lambda text: (text, False)):
            self.assertEqual(parse_flyer_date('Dec 1-3', TODAY), (None, 0.0))

    def test_leap_day(self):
        cases = [
            ('Feb 29', date(2028, 3, 15), (None, 0.0)),  # past, and 2029 has no Feb 29: left for the host
            ('Feb 29', date(2028, 2, 20), (date(2028, 2, 29), 1.0)),
            ('Feb 29, 2028', date(2028, 3, 15), (date(2028, 2, 29), 0.5)),  # printed year, in the past
            ('Feb 29', date(2027, 12, 1), (date(2028, 2, 29), 1.0)),  # 2027 has none; 2028 does
            ('Feb 29', TODAY, (None, 0.0)),  # 2026 and 2027 have none
        ]
        for text, today, expected in cases:
            with self.subTest(text=text, today=today):
                self.assertEqual(parse_flyer_date(text, today), expected)


class MatchingTests(SimpleTestCase):
    def test_venue_with_room(self):
        venue, room, score = match_venue('Room 1404, Siebel Center for Computer Science', VENUES)
        self.assertEqual((venue.pk, room, score), (1, 'Room 1404', 1.0))

    def test_short_names_and_aliases(self):
        self.assertEqual(match_venue('ARC', VENUES)[0].pk, 3)
        self.assertEqual(match_venue('The Union, 2nd floor', VENUES)[:2], (VENUES[3], '2nd floor'))

    def test_ambiguous_or_unknown_places_stay_as_text(self):
        self.assertEqual(match_venue('Siebel Center', VENUES), (None, 'Siebel Center', 0.0))
        self.assertEqual(match_venue('the north lawn', VENUES), (None, 'the north lawn', 0.0))

    def test_categories_from_topic_words_and_title(self):
        self.assertEqual([i.name for i in match_categories(['#robotics', 'free pizza'], '', INTERESTS)],
                         ['Tech', 'Food'])
        self.assertEqual([i.name for i in match_categories([], 'Resume review with free pizza', INTERESTS)],
                         ['Career', 'Food'])


class BuildFormValuesTests(SimpleTestCase):
    def build(self, **fields):
        return build_form_values(raw(**fields), today=TODAY, interests=INTERESTS, venues=VENUES, organizations=[])

    def test_a_complete_free_flyer(self):
        values, confidence, review = self.build(
            title='Robot Battle Night', description='Build a bot, then battle it.', date='Nov 21',
            start_time='7 PM', end_time='9 PM', location='Siebel Center for Computer Science 1404',
            price='Free', registration_url='go.illinois.edu/robots', categories=['robotics'],
        )
        self.assertEqual(values['date'], '2026-11-21')
        self.assertEqual((values['start_time'], values['end_time']), ('19:00', '21:00'))
        self.assertEqual((values['venue'], values['location_text']), (1, '1404'))
        self.assertEqual((values['kind'], values['interests']), ('rsvp', [1]))
        self.assertIn('Register: https://go.illinois.edu/robots', values['description'])
        self.assertEqual(review, {})

    def test_a_paid_flyer_keeps_its_price_and_ticket_link(self):
        values, _, review = self.build(title='Gala', price='$15', registration_url='https://tix.example.com/gala')
        self.assertEqual((values['kind'], values['price_text'], values['external_url']),
                         ('paid', '$15', 'https://tix.example.com/gala'))
        self.assertNotIn('external_url', review)

    def test_missing_fields_are_flagged_for_review(self):
        _, confidence, review = self.build(title='Open Mic', date='Friday')
        self.assertEqual(confidence['title'], 1.0)
        self.assertEqual(review['date'], 'check')
        for field in ('description', 'start_time', 'end_time', 'location_text'):
            self.assertEqual(review[field], 'missing')

    def test_organizer_matches_the_hosts_organization(self):
        org = SimpleNamespace(name='Robotics Club', slug='robotics-club')
        values, _, review = build_form_values(raw(title='Bot Night', organizer='UIUC Robotics Club'), today=TODAY,
                                              interests=INTERESTS, venues=VENUES, organizations=[org])
        self.assertEqual(values['host'], 'robotics-club')
        self.assertNotIn('host', review)


def png_bytes(size=(600, 800), mode='RGB'):
    from PIL import Image

    output = io.BytesIO()
    Image.new(mode, size, 'white').save(output, format='PNG')
    output.seek(0)
    return output


class PrepareImageTests(SimpleTestCase):
    def test_converts_to_a_smaller_jpeg(self):
        from PIL import Image

        jpeg = prepare_image(png_bytes((3000, 4000), 'RGBA'))
        image = Image.open(io.BytesIO(jpeg))
        self.assertEqual((image.format, max(image.size)), ('JPEG', 1600))

    def test_rejects_non_images_and_tiny_images(self):
        for upload in [io.BytesIO(b'%PDF-1.7 not an image'), png_bytes((80, 80))]:
            with self.subTest(), self.assertRaises(FlyerImageError):
                prepare_image(upload)

    def test_rejects_too_many_pixels_before_decoding(self):
        # 100 MP: Pillow only warns, and decoding it used to take ~890 MB. The test file is a header only.
        with mock.patch('PIL.ImageFile.ImageFile.load') as load, self.assertRaises(FlyerImageError) as error:
            prepare_image(png_header_only(10_000, 10_000))
        load.assert_not_called()
        self.assertIn('64 megapixels', str(error.exception))

    def test_rejects_decompression_bombs(self):
        # 200 MP: above Pillow's own limit, which used to raise an error the upload page didn't catch.
        with self.assertRaises(FlyerImageError) as error:
            prepare_image(png_header_only(20_000, 10_000))
        self.assertIn('64 megapixels', str(error.exception))

    def test_large_phone_photos_pass_the_pixel_check(self):
        # A 48 MP photo gets past the size check and on to decoding (stopped here so the test stays small).
        with mock.patch('PIL.ImageFile.ImageFile.load', side_effect=OSError('stop')) as load:
            with self.assertRaises(FlyerImageError) as error:
                prepare_image(png_header_only(8064, 6048))
        load.assert_called_once()
        self.assertNotIn('megapixels', str(error.exception))
        self.assertGreaterEqual(MAX_IMAGE_PIXELS, 8160 * 6144)  # 50 MP phone mode


def png_header_only(width, height):
    """A PNG that declares width × height pixels but holds no pixel data: opening it costs nothing."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    header = struct.pack('>IIBBBBB', width, height, 1, 0, 0, 0, 0)  # 1-bit greyscale
    return io.BytesIO(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(b''))
                      + chunk(b'IEND', b''))


def stream_lines(pieces, cumulative=True):
    """Server-sent events shaped like the live Cloudflare response for Moondream (Nov 2026)."""
    usage0 = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0, 'neurons': 0}
    events = [
        {'id': 'abc', 'status': 'processing', 'usage': usage0},
        {'mode': 'replace', 'name': 'input_tokens', 'value': 764,
         'usage': {'prompt_tokens': 764, 'completion_tokens': 0, 'total_tokens': 764, 'neurons': 20.8}},
        {'mode': 'replace', 'name': 'output_tokens', 'value': 75,
         'usage': {'prompt_tokens': 764, 'completion_tokens': 75, 'total_tokens': 839, 'neurons': 27.7}},
    ]
    sent = ''
    for index, piece in enumerate(pieces):
        sent += piece
        events.append({'chunk': {'answer': sent if cumulative else piece, 'caption': None, 'finish_reason': '',
                                 'objects': None, 'points': None, 'reasoning': None},
                       'index': index, 'usage': usage0})
    lines = [f'data: {json.dumps(event)}\n'.encode() for event in events]
    return [line for pair in zip(lines, [b'\n'] * len(lines)) for line in pair] + [b'data: [DONE]\n']


def response(lines):
    body = mock.MagicMock()
    body.__enter__.return_value = iter(lines)
    return body


class ReadStreamTests(SimpleTestCase):
    def test_rebuilds_the_answer_from_cumulative_pieces(self):
        answer, usage = read_stream(stream_lines(['{', '\n', '"title": "Robot Night"', '\n}']))
        self.assertEqual(json.loads(answer), {'title': 'Robot Night'})
        self.assertEqual(usage, {'prompt_tokens': 764, 'completion_tokens': 75, 'neurons': 27.7})

    def test_also_joins_plain_deltas(self):
        answer, _ = read_stream(stream_lines(['{"title": ', '"Robot Night"}'], cumulative=False))
        self.assertEqual(answer, '{"title": "Robot Night"}')

    def test_an_empty_stream_has_no_answer(self):
        self.assertEqual(read_stream([b'data: {"result": {}}\n', b'data: [DONE]\n'])[0], '')

    def test_errors_in_the_stream_raise(self):
        with self.assertRaises(ExtractionError):
            read_stream([b'data: {"errors": [{"code": 3010, "message": "bad image"}]}\n'])


@override_settings(CLOUDFLARE_ACCOUNT_ID='acct', CLOUDFLARE_API_TOKEN='token', FLYER_TIMEOUT=1)
class CallVisionModelTests(SimpleTestCase):
    @override_settings(CLOUDFLARE_ACCOUNT_ID='', CLOUDFLARE_API_TOKEN='')
    def test_needs_cloudflare_keys(self):
        with self.assertRaises(ExtractionError):
            call_vision_model(b'jpeg')

    @mock.patch('apps.flyers.extraction.urllib.request.urlopen')
    def test_streams_the_request_and_returns_the_answer(self, urlopen):
        urlopen.return_value = response(stream_lines(['{"title"', ': "x"}']))
        self.assertEqual(call_vision_model(b'jpeg'), '{"title": "x"}')
        sent = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual((sent['task'], sent['stream'], sent['reasoning']), ('query', True, False))
        self.assertTrue(sent['image'].startswith('data:image/jpeg;base64,'))

    @mock.patch('apps.flyers.extraction.urllib.request.urlopen')
    def test_an_empty_result_is_an_error(self, urlopen):
        # What the live API returns when streaming is off.
        urlopen.return_value = response([b'{"result":{},"success":true,"errors":[],"messages":[]}'])
        with self.assertRaises(ExtractionError):
            call_vision_model(b'jpeg')

    @mock.patch('apps.flyers.extraction.time.sleep')
    @mock.patch('apps.flyers.extraction.urllib.request.urlopen')
    def test_retries_once_on_a_server_error(self, urlopen, _sleep):
        error = urllib.error.HTTPError('url', 503, 'busy', {}, None)
        urlopen.side_effect = [error, response(stream_lines(['ok']))]
        self.assertEqual(call_vision_model(b'jpeg'), 'ok')
        self.assertEqual(urlopen.call_count, 2)

    @mock.patch('apps.flyers.extraction.urllib.request.urlopen')
    def test_does_not_retry_a_bad_request(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError('url', 400, 'bad', {}, None)
        with self.assertRaises(ExtractionError):
            call_vision_model(b'jpeg')
        self.assertEqual(urlopen.call_count, 1)

    @mock.patch('apps.flyers.extraction.time.sleep')
    @mock.patch('apps.flyers.extraction.urllib.request.urlopen')
    def test_gives_up_after_two_timeouts(self, urlopen, _sleep):
        urlopen.side_effect = TimeoutError
        with self.assertRaises(ExtractionError):
            call_vision_model(b'jpeg')
        self.assertEqual(urlopen.call_count, 2)


class RealFlyerAnswerTests(SimpleTestCase):
    """Moondream's actual answers for real campus flyers (live test, Nov 15 2026)."""

    venues = VENUES + [SimpleNamespace(pk=5, name='State Farm Center', aliases=[], building_code=None, location=None)]
    interests = INTERESTS + [SimpleNamespace(pk=9, name='Activism', slug='activism')]

    def build(self, answer):
        return build_form_values(parse_answer(answer), today=TODAY, interests=self.interests,
                                 venues=self.venues, organizations=[])

    def test_bargaining_session_flyer(self):
        values, _, review = self.build(
            '{\n  "title": "THE MOST IMPORTANT CONTRACT BARGAINING SESSION",\n  "description": "We are nearing the end '
            'of contract negotiations.",\n  "date": "03/24TH/2023",\n  "start_time": "10AM",\n  "end_time": "5PM",\n'
            '  "location": "SDRP, 301 E Gregory, Champaign (aka Ikenberry)",\n  "organizer": "GEO",\n  "price": "free",'
            '\n  "registration_url": null,\n  "categories": [\n    "contract",\n    "bargaining"\n  ]\n}'
        )
        self.assertEqual(values['date'], '2023-03-24')  # "24TH" no longer breaks the date
        self.assertEqual(review['date'], 'check')  # and a past date is flagged
        self.assertEqual((values['start_time'], values['end_time']), ('10:00', '17:00'))
        self.assertEqual(values['interests'], [9])  # bargaining → Activism

    def test_tailgate_flyer_matches_the_arena_but_asks_for_a_check(self):
        values, _, review = self.build(
            '{"title": "Homecoming Tailgate", "date": "Saturday, October 3rd", "start_time": "9:00 AM", '
            '"end_time": "9:00 PM", "location": "Tailgate Village (Outside State Farm Arena)", "organizer": "SHPE", '
            '"price": "free", "registration_url": null, "categories": ["tailgate", "football"]}'
        )
        self.assertEqual(values['venue'], 5)
        self.assertEqual(values['location_text'], 'Tailgate Village (Outside State Farm Arena)')
        self.assertEqual(review['location_text'], 'check')
        self.assertEqual(review['date'], 'check')  # Oct 3 with no year is ~11 months away: probably an old flyer

    def test_placeholder_words_and_overnight_end(self):
        values, _, review = self.build(
            '{"title": "Welcome Week Party", "date": "Friday, November 20", "start_time": "10PM", "end_time": "2AM", '
            '"location": "Champaign, Illinois", "organizer": "N/A", "price": "free", "registration_url": "N/A", '
            '"categories": ["music"]}'
        )
        self.assertEqual(values['start_time'], '22:00')
        self.assertEqual(values['end_time'], '')  # the form can't hold an end after midnight yet
        self.assertEqual(review['end_time'], 'missing')
        self.assertNotIn('Register', values['description'])

    def test_a_start_without_am_pm_takes_the_end_times(self):
        values, _, _ = self.build(
            '{"title": "Cancel Debt Teach-In", "date": "Monday, Feb. 22, 2021", "start_time": "5:00", '
            '"end_time": "6:30pm", "location": "CST", "price": "free", "registration_url": "tinyurl.com/CancelDebtTeachIn",'
            ' "categories": ["austerity", "debt"]}'
        )
        self.assertEqual((values['start_time'], values['end_time']), ('17:00', '18:30'))
        self.assertIn('Register: https://tinyurl.com/CancelDebtTeachIn', values['description'])


class CampusBuildingAliasTests(SimpleTestCase):
    """The building list from apps/venues/campus_buildings.py against Moondream's real location text."""

    def setUp(self):
        from apps.venues.campus_buildings import BUILDINGS

        self.venues = [
            SimpleNamespace(pk=i, name=b['name'], aliases=b.get('aliases', []), building_code=b.get('code'), location=None)
            for i, b in enumerate(BUILDINGS, start=1)
        ]

    def match(self, text):
        venue, room, score = match_venue(text, self.venues)
        return (venue.name if venue else None, room, score)

    def test_locations_from_real_flyers(self):
        self.assertEqual(self.match('OUTSIDE THE HENRY ADMINISTRATION BUILDING, WEST SIDE'),
                         ('Henry Administration Building', 'OUTSIDE THE HENRY ADMINISTRATION BUILDING, WEST SIDE', 1.0))
        self.assertEqual(self.match('UIUC SMITH MEMORIAL HALL'), ('Smith Memorial Hall', '', 1.0))
        self.assertEqual(self.match('SDRP, 301 E Gregory, Champaign (aka Ikenberry)')[0],
                         'Student Dining and Residential Programs Building')
        self.assertEqual(self.match('Tailgate Village (Outside State Farm Arena)')[0], 'State Farm Center')

    def test_short_names_students_use(self):
        for text, name in [('ECEB 1002', 'Electrical and Computer Engineering Building'),
                           ('BIF Atrium', 'Business Instructional Facility'),
                           ('Room 1404, Siebel Center for Computer Science', 'Siebel Center for Computer Science'),
                           ('Assembly Hall', 'State Farm Center'),
                           ('Smith Music Hall, Room 25', 'Smith Memorial Hall')]:
            with self.subTest(text=text):
                self.assertEqual(self.match(text)[0], name)

    def test_vague_places_stay_unmatched(self):
        for text in ['University of Illinois Urbana-Champaign', 'Champaign, Illinois', 'CST', 'Zoom']:
            with self.subTest(text=text):
                self.assertIsNone(self.match(text)[0])


class ReliabilityFormValueTests(SimpleTestCase):
    """Whole answers through build_form_values, the path the upload page takes."""

    def build(self, today=TODAY, **fields):
        return build_form_values(raw(title='Event', location='Illini Union', price='free', **fields), today=today,
                                 interests=INTERESTS, venues=VENUES, organizations=[])

    def test_a_leap_day_flyer_no_longer_crashes(self):
        values, _, review = self.build(date='Feb 29', start_time='7 PM', end_time='9 PM', today=date(2028, 3, 15))
        self.assertEqual((values['date'], review['date']), ('', 'missing'))
        self.assertEqual((values['start_time'], values['end_time']), ('19:00', '21:00'))

    def test_a_range_crossing_noon_is_flagged_on_the_start(self):
        values, _, review = self.build(date='Nov 21', start_time='11-1 PM')
        self.assertEqual((values['start_time'], values['end_time']), ('11:00', '13:00'))
        self.assertEqual(review.get('start_time'), 'check')
        self.assertNotIn('end_time', review)

    def test_a_multi_day_flyer_gets_its_first_day_flagged(self):
        values, _, review = self.build(date='Dec 1-3', start_time='10 AM', end_time='4 PM')
        self.assertEqual((values['date'], review['date']), ('2026-12-01', 'check'))


class ParsingEvaluationTests(SimpleTestCase):
    """The offline evaluation (python manage.py evaluate_flyer_parsing) runs without the model or a database."""

    def test_every_offline_case_passes(self):
        from apps.flyers.evaluation import run_evaluation

        report = run_evaluation(include_images=False)  # the image cases have their own tests above
        failing = [row['id'] for row in report['rows'] if not row['passed']]
        self.assertEqual(failing, [])
        self.assertEqual(report['summary']['crashes'], 0)

    def test_the_command_compares_with_the_saved_baseline_and_changes_nothing(self):
        from django.core.management import call_command

        from apps.flyers.evaluation import BASELINE_FILE, CASES_FILE

        before = (CASES_FILE.read_bytes(), BASELINE_FILE.read_bytes())
        output = io.StringIO()
        with mock.patch('apps.flyers.extraction.urllib.request.urlopen') as urlopen:
            call_command('evaluate_flyer_parsing', '--no-images', stdout=output)
        urlopen.assert_not_called()
        self.assertIn('Compared with the baseline', output.getvalue())
        self.assertEqual((CASES_FILE.read_bytes(), BASELINE_FILE.read_bytes()), before)
