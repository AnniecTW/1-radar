"""My Week pages: the preferences form, the week calendar, and its add, remove, fill and export actions."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.discovery.selectors import get_campus_timezone
from apps.events.ics import build_calendar
from apps.rsvps.models import RSVP

from .forms import PlannerPreferenceForm
from .services import (
    PLANNED, add_to_plan, addable_event, build_week, fill_open_spots, get_preference, interest_names,
    remove_from_plan, save_preference,
)
from .week import BLOCK_LABELS, BLOCKS, DAY_NAMES, DAYS, calendar_hours, free_hours, lay_out_lanes

HOUR_HEIGHT = 48  # Pixels per hour on the calendar.
POPOVER_HEIGHT = 230  # Room kept below the selected event's popover, so it stays inside the calendar.
SHOWN_SUGGESTIONS = 7  # "More for you" cards shown before Load more.
KIND_LABELS = {'host': 'Hosting', 'going': 'Going', 'waitlisted': 'Waitlisted', 'planned': 'In my plan'}


def _shell(user) -> dict:
    from apps.accounts.views import get_account_shell_context
    return {**get_account_shell_context(user), 'active_nav': 'my_week'}


def _titles(events) -> str:
    return ' and '.join(event.title for event in events)


def _hours_text(value: float) -> str:
    return f'{value:.1f}'.rstrip('0').rstrip('.')


@login_required
@require_http_methods(['GET', 'POST'])
def edit_planner_preferences(request):
    preference = get_preference(request.user)
    if request.method == 'POST':
        form = PlannerPreferenceForm(request.POST)
        if form.is_valid():
            _, created = save_preference(request.user, **form.cleaned_data)
            if created:
                # The first time, build the week right away so the calendar isn't empty.
                added = fill_open_spots(request.user, timezone.now(), get_preference(request.user))
                messages.success(request, f'Your week is ready. We added {len(added)} event'
                                          f'{"" if len(added) == 1 else "s"} you can change.' if added
                                 else 'Your preferences are saved. No events fit your free time this week yet.')
            else:
                messages.success(request, 'Your preferences are saved. Use Fill open spots to add events that fit.')
            return redirect('my_week')
        chosen = set(request.POST.getlist('free_slots'))
    else:
        initial = {'events_per_week': preference.events_per_week, 'hours_per_week': preference.hours_per_week} \
            if preference else {'events_per_week': 4, 'hours_per_week': 10}
        form = PlannerPreferenceForm(initial=initial)
        chosen = set(preference.free_slots) if preference else set()

    blocks = [{
        'label': BLOCK_LABELS[block][0], 'hours': BLOCK_LABELS[block][1],
        'cells': [{'key': f'{day}_{block}', 'day': DAY_NAMES[index], 'on': f'{day}_{block}' in chosen}
                  for index, day in enumerate(DAYS)],
    } for block in BLOCKS]
    context = {
        **_shell(request.user), 'form': form, 'is_new': preference is None, 'days': DAY_NAMES, 'blocks': blocks,
        'interests': interest_names(request.user),
        'events_value': form['events_per_week'].value(), 'hours_value': form['hours_per_week'].value(),
    }
    return render(request, 'planner/preferences.html', context)


def _offset(request) -> int:
    """0 for this week, 1 for next week, from ?week=next (or a form's week field)."""
    return 1 if (request.GET.get('week') or request.POST.get('week')) == 'next' else 0


def _calendar_days(plan, selected_id, tz) -> tuple[list, list, int]:
    """Each day's column: its free time and event blocks, placed in pixels. Also returns the hour labels and
    the column height."""
    events = [(entry.event.start_at, entry.event.end_at) for entry in plan.calendar]
    first, last = calendar_hours(events, tz)
    height = (last - first) * HOUR_HEIGHT

    def offset(moment):
        local = moment.astimezone(tz)
        return (local.hour + local.minute / 60 - first) * HOUR_HEIGHT

    ranges = free_hours(plan.preference.free_slots)
    days = []
    for weekday, day in enumerate(plan.week.days):
        entries = [entry for entry in plan.calendar if entry.event.start_at.astimezone(tz).date() == day]
        lanes = lay_out_lanes(entries, lambda entry: entry.event.start_at, lambda entry: entry.event.end_at)
        blocks = []
        for entry in entries:
            lane, count = lanes[id(entry)]
            top = max(offset(entry.event.start_at), 0)
            end = height if entry.event.end_at.astimezone(tz).date() != day else offset(entry.event.end_at)
            blocks.append({
                'entry': entry, 'kind_label': KIND_LABELS[entry.kind], 'selected': entry.event.pk == selected_id,
                'top': round(top + 1), 'height': max(round(end - top - 2), 18),
                'left': round(lane * 100 / count, 3), 'width': round(100 / count, 3),
            })
        days.append({
            'name': DAY_NAMES[weekday], 'date': day,
            'free': [{'top': (low - first) * HOUR_HEIGHT, 'height': (high - low) * HOUR_HEIGHT}
                     for low, high in ranges[weekday] if high > first and low < last],
            'blocks': blocks,
        })
    hours = [{'label': (hour % 12 or 12), 'suffix': 'AM' if hour < 12 else 'PM', 'top': index * HOUR_HEIGHT}
             for index, hour in enumerate(range(first, last))]
    return days, hours, height


@login_required
@require_GET
@never_cache
def show_week(request):
    preference = get_preference(request.user)
    if preference is None:
        return redirect('my_week_preferences')
    tz = get_campus_timezone()
    now = timezone.now()
    offset = _offset(request)
    plan = build_week(request.user, now, preference, offset)
    selected_id = request.GET.get('event', '')
    selected = next((entry for entry in plan.calendar if str(entry.event.pk) == selected_id), None)
    days, hours, height = _calendar_days(plan, selected.event.pk if selected else None, tz)
    # Every event's details are in the page, hidden until its block is clicked (planner.js), so opening one
    # needs no reload. ?event= still opens one when the page loads, which also covers browsers without JavaScript.
    planned = [entry.event.pk for entry in plan.calendar if entry.kind == PLANNED]
    # One query for every planned event: whether the user already marked it Interested.
    interested_ids = set(RSVP.objects.filter(user=request.user, event_id__in=planned, status=RSVP.Status.INTERESTED)
                         .values_list('event_id', flat=True)) if planned else set()
    for index, day in enumerate(days):
        for block in day['blocks']:
            block['popover'] = _popover(block, index, height, interested_ids)

    for entry in plan.suggestions:
        entry.overlap_text = f'Overlaps {_titles(entry.overlaps_with)}' if entry.overlaps_with else ''
    hour_total = plan.hour_total
    context = {
        **_shell(request.user), 'plan': plan, 'days': days, 'hours': hours, 'calendar_height': height,
        'week_end': plan.week.days[-1], 'selected': selected,
        'event_count': plan.event_count, 'hour_total': _hours_text(hour_total),
        'over_events': plan.event_count > preference.events_per_week,
        'over_hours': hour_total > preference.hours_per_week,
        'next_week': offset == 1, 'week_param': 'next' if offset else '',
        'close_url': reverse('my_week') + ('?week=next' if offset else ''),
        'cards': _suggestion_cards(plan.suggestions),
    }
    with timezone.override(tz):
        return render(request, 'planner/week.html', context)


def _popover(block, day_index, height, interested_ids) -> dict:
    """One calendar event's details: beside the event, to the right on Monday to Thursday and to the left on
    the weekend side, kept inside the calendar."""
    entry = block['entry']
    warnings = []
    if entry.overlaps_with:
        warnings.append(f'Overlaps {_titles(entry.overlaps_with)}. You can keep both.')
    if not entry.fits:
        warnings.append('Outside your free time.')
    return {
        'side': 'right' if day_index < 4 else 'left', 'top': max(0, min(block['top'], height - POPOVER_HEIGHT)),
        'warnings': warnings, 'is_planned': entry.kind == PLANNED, 'interested': entry.event.pk in interested_ids,
    }


def _suggestion_cards(suggestions) -> list[dict]:
    """More for you, in order: the first SHOWN_SUGGESTIONS show and the rest wait for Load more. A card that starts
    the "Fits your free time" or "Outside your free time" group carries the group's heading."""
    cards = []
    for index, entry in enumerate(suggestions):
        starts_group = index == 0 or suggestions[index - 1].fits != entry.fits
        heading = ('Fits your free time' if entry.fits else 'Outside your free time') if starts_group else ''
        cards.append({'entry': entry, 'heading': heading, 'extra': index >= SHOWN_SUGGESTIONS})
    return cards


def _back_to_week(offset=0, event_id=None):
    params = (['week=next'] if offset else []) + ([f'event={event_id}'] if event_id else [])
    url = reverse('my_week') + ('?' + '&'.join(params) if params else '')
    return redirect(url + ('#selected' if event_id else ''))


@login_required
@require_POST
def fill_week(request):
    preference = get_preference(request.user)
    if preference is None:
        return redirect('my_week_preferences')
    offset = _offset(request)
    added = fill_open_spots(request.user, timezone.now(), preference, offset)
    if added:
        messages.success(request, f'Added {_titles(added)}.')
    else:
        messages.info(request, 'No open spots to fill. Your week is at its goal, or nothing else fits your free time.')
    return _back_to_week(offset)


@login_required
@require_POST
def add_event(request, event_id):
    event = addable_event(request.user, timezone.now(), event_id)
    if event is None:
        messages.error(request, 'That event can’t be added. It may have started, moved to another week or been '
                                'cancelled.')
        return _back_to_week(_offset(request))
    add_to_plan(request.user, event)
    messages.success(request, f'{event.title} is in your plan. Open the event to RSVP.')
    return _back_to_week(_offset(request), event.pk)


@login_required
@require_POST
def remove_event(request, event_id):
    event = remove_from_plan(request.user, event_id)
    if event is None:
        raise Http404
    messages.success(request, f'{event.title} was removed. Fill open spots won’t add it back, but you can add it '
                              'again from More for you.')
    return _back_to_week(_offset(request))


@login_required
@require_GET
def export_week(request):
    preference = get_preference(request.user)
    if preference is None:
        return redirect('my_week_preferences')
    now = timezone.now()
    plan = build_week(request.user, now, preference, _offset(request))
    body = build_calendar([entry.event for entry in plan.calendar], request, now, name='My Week on Radar')
    response = HttpResponse(body, content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="radar-week-{plan.week.monday.isoformat()}.ics"'
    return response

