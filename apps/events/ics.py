"""iCalendar (.ics) files, which Apple Calendar, Google Calendar and Outlook can import (RFC 5545).

Times are written in UTC, so no time zone definitions are needed. Each event's UID is based on its ID, so
importing the same event again updates it instead of adding a copy.
"""
from datetime import datetime, timezone as dt_timezone

from django.urls import reverse

PRODUCT_ID = '-//Radar//Campus Events//EN'
DESCRIPTION_LIMIT = 500


def _escape(text: str) -> str:
    return (str(text).replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,')
            .replace('\r\n', '\\n').replace('\n', '\\n').replace('\r', '\\n'))


def _fold(line: str) -> str:
    """Lines may be at most 75 bytes; longer ones continue on the next line after a space."""
    out, current = [], b''
    for char in line:
        encoded = char.encode('utf-8')
        if len(current) + len(encoded) > (75 if not out else 74):
            out.append(current.decode('utf-8'))
            current = b''
        current += encoded
    out.append(current.decode('utf-8'))
    return '\r\n '.join(out)


def _utc(moment: datetime) -> str:
    return moment.astimezone(dt_timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _place(event) -> str:
    venue = event.venue
    parts = [venue.name] if venue else []
    if event.location_text:
        parts.append(event.location_text)
    if venue and getattr(venue, 'address', ''):
        parts.append(venue.address)
    return ', '.join(parts)


def _description(event, url: str) -> str:
    text = (event.description or '').strip()
    if len(text) > DESCRIPTION_LIMIT:
        text = text[:DESCRIPTION_LIMIT].rstrip() + '…'
    return f'{text}\n\nOn Radar: {url}' if text else f'On Radar: {url}'


def event_url(event, request) -> str:
    return request.build_absolute_uri(reverse('event_detail', args=[event.slug]))


def build_calendar(events, request, now: datetime, name: str = '') -> str:
    """One calendar file with a VEVENT for each event that has a slug and both times."""
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', f'PRODID:{PRODUCT_ID}', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH']
    if name:
        lines.append(f'X-WR-CALNAME:{_escape(name)}')
    host = request.get_host().split(':')[0] or 'radar'
    for event in events:
        if not (event.slug and event.start_at and event.end_at):
            continue
        url = event_url(event, request)
        lines += [
            'BEGIN:VEVENT',
            f'UID:{event.pk}@{host}',
            f'DTSTAMP:{_utc(now)}',
            f'DTSTART:{_utc(event.start_at)}',
            f'DTEND:{_utc(event.end_at)}',
            f'SUMMARY:{_escape(event.title)}',
            f'DESCRIPTION:{_escape(_description(event, url))}',
            f'URL:{url}',
        ]
        place = _place(event)
        if place:
            lines.append(f'LOCATION:{_escape(place)}')
        if event.status == event.Status.CANCELLED:
            lines.append('STATUS:CANCELLED')
        lines.append('END:VEVENT')
    lines.append('END:VCALENDAR')
    return '\r\n'.join(_fold(line) for line in lines) + '\r\n'
