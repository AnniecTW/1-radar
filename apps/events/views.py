import logging
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.analytics.permissions import user_can_export_attendees, user_can_view_analytics
from apps.attendance.permissions import user_can_check_in_attendees

from .forms import VISIBILITY_NOTES, EventForm
from .models import Event, EventReport, EventTakedown
from .permissions import user_can_assign_checkin_staff, user_can_edit_event
from .selectors import (
    MY_EVENT_TABS,
    get_missing_publish_fields,
    get_my_events_summary,
    has_open_report,
    list_checkin_staff_options,
    list_host_organizations,
    list_my_events,
)
from .services import (
    MAX_AGENDA_ITEMS,
    MAX_EXTRA_DATES,
    MAX_EXTRA_DESCRIPTION,
    MAX_REPORT_DETAILS,
    clean_agenda,
    clean_extra_dates,
    publish_extra_dates,
    set_event_agenda,
    assign_checkin_staff,
    cancel_event,
    delete_draft_event,
    duplicate_event,
    publish_event,
    remove_checkin_staff_assignment,
    report_event,
    save_event_from_form,
)
from .takedowns import MAX_REVIEW_NOTE, get_open_takedown, get_open_takedowns, submit_for_review

MAX_CANCEL_REASON_LENGTH = 500
EXTRA_DATES_NOT_SAVED = ' Extra dates aren’t saved with drafts, so add them again before you publish.'
SUBMITTED_MESSAGE = "{title} is waiting for review. You can't edit it until our team decides."
logger = logging.getLogger(__name__)


@require_GET
def download_event_calendar(request, slug):
    """"Add to calendar": the event as an .ics file for Apple Calendar, Google Calendar or Outlook. Only
    published events (and cancelled ones, which the file marks cancelled), the same ones the event page shows to
    everyone."""
    from .ics import build_calendar

    event = (Event.objects.select_related('venue')
             .filter(slug=slug, status__in=[Event.Status.PUBLISHED, Event.Status.CANCELLED],
                     start_at__isnull=False, end_at__isnull=False).first())
    if event is None:
        raise Http404
    response = HttpResponse(build_calendar([event], request, timezone.now()), content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{event.slug}.ics"'
    return response


def show_event_detail(request, slug):
    event = Event.objects.select_related('organization', 'venue', 'host_user').prefetch_related('interests', 'agenda_items').filter(slug=slug).first()
    if event is None:
        raise Http404
    # FR-73: drafts are visible only to their hosts (and platform staff), whatever the visibility setting.
    if event.status == Event.Status.DRAFT:
        if not request.user.is_authenticated or not (user_can_edit_event(request.user, event) or request.user.is_staff):
            raise Http404
    elif event.status not in (Event.Status.PUBLISHED, Event.Status.CANCELLED, Event.Status.COMPLETED):
        raise Http404
    ref = request.GET.get('ref')
    _track_view(request, event, ref=ref)
    if ref == 'rec' and request.user.is_authenticated:
        from apps.discovery.recommendations import mark_recommendation_clicked
        mark_recommendation_clicked(request.user, event, timezone.now())
    elif ref == 'search' and request.GET.get('s'):
        from apps.search.services import mark_search_clicked
        mark_search_clicked(request.GET['s'], event, timezone.now())
    counts=event.rsvps.aggregate(
        going=Count('id',filter=Q(status='going')),
        interested=Count('id',filter=Q(status='interested')),
    )
    from apps.discovery.selectors import get_campus_timezone, list_similar_events
    from apps.reviews.models import MAX_COMMENT_LENGTH
    from apps.reviews.selectors import get_review_state, get_review_summary, list_reviews

    now = timezone.now()
    can_edit = user_can_edit_event(request.user, event)
    context = {'event':event,'going_count':counts['going'],
        'interested_count':counts['interested'],'now':now,
        # FR-77: anyone but the event's own hosts can report it; drafts are only seen by their hosts.
        'can_edit': can_edit, 'takedown': get_open_takedown(event),
        'can_report': event.status != Event.Status.DRAFT and not can_edit and request.user != event.host_user,
        'has_reported': has_open_report(request.user, event),
        'report_reasons': REPORT_REASONS, 'max_report_details': MAX_REPORT_DETAILS,
        'similar_events': list_similar_events(event, now) if event.status == Event.Status.PUBLISHED else [],
        'review': get_review_state(request.user, event, now), 'review_summary': get_review_summary(event),
        'reviews': list_reviews(event), 'max_review_length': MAX_COMMENT_LENGTH}
    with timezone.override(get_campus_timezone()):  # Show times in the campus timezone, not UTC.
        response = render(request, 'events/detail.html', context)
    if event.visibility == Event.Visibility.UNLISTED:
        response['X-Robots-Tag'] = 'noindex, nofollow'  # FR-72: link-only events stay out of search engines.
    return response


REPORT_REASONS = [
    (EventReport.Reason.SPAM, 'Spam or advertising'),
    (EventReport.Reason.INAPPROPRIATE, 'Inappropriate or offensive'),
    (EventReport.Reason.INACCURATE, 'Wrong or misleading details'),
    (EventReport.Reason.OTHER, 'Something else'),
]


@require_POST
@login_required
def report_event_view(request, event_id):
    try:
        event = Event.objects.only('slug').get(pk=event_id)
        report_event(actor=request.user, event_id=event_id, reason=request.POST.get('reason', ''),
                     details=request.POST.get('details', ''))
    except Event.DoesNotExist:
        raise Http404
    except PermissionDenied:
        return redirect(f"{reverse('login')}?next={reverse('event_detail', args=[event.slug])}")
    except ValidationError as error:
        if hasattr(error, 'error_dict') and 'reason' in error.error_dict:
            messages.error(request, 'Choose a reason for the report.')
        else:
            messages.error(request, ' '.join(error.messages))
        return redirect('event_detail', slug=event.slug)  # The message shows at the top of the page.
    return redirect(f"{reverse('event_detail', args=[event.slug])}#report")


def _decorate_hosted_event(event, user, now, tz, takedown=None):
    """Per-row permissions and display values for My Events."""
    event.can_manage = user_can_edit_event(user, event)
    event.can_view_analytics = user_can_view_analytics(user, event)
    event.can_export = user_can_export_attendees(user, event)
    event.can_check_in = user_can_check_in_attendees(user, event)
    if event.status == Event.Status.DRAFT:
        event.missing_fields = get_missing_publish_fields(event)
        event.takedown = takedown
    if event.capacity and event.going_count:
        event.fill_percent = min(100, round(event.going_count * 100 / event.capacity))
    event.is_full = bool(event.capacity and event.going_count >= event.capacity)
    if event.status == Event.Status.PUBLISHED and event.start_at:
        if event.start_at <= now:
            event.countdown = 'Happening now'
        else:
            days = (timezone.localtime(event.start_at, tz).date() - timezone.localtime(now, tz).date()).days
            event.countdown = {0: 'Today', 1: 'Tomorrow'}.get(days, f'In {days} days')


def _track_view(request, event, ref=None):
    """Log the visit for the host's analytics (views and where they came from)."""
    from apps.engagement.services import guess_view_source, record_event_view
    from apps.rsvps.models import TrafficSource

    if event.status != Event.Status.PUBLISHED:
        return
    user = request.user if request.user.is_authenticated else None
    if user and user_can_edit_event(user, event):
        return
    if user is None and not request.session.session_key:
        request.session.save()
    if ref == 'rec':
        source = TrafficSource.RECOMMENDATION
    elif ref == 'search':
        source = TrafficSource.SEARCH
    else:
        source = guess_view_source(request.headers.get('Referer', ''), request.get_host())
    record_event_view(
        event=event, user=user, session_key=request.session.session_key or '', source=source, now=timezone.now(),
    )


@login_required
@require_GET
def show_my_events(request):
    """My Dashboard: events the user hosts or manages, drafts, past events, and check-in assignments."""
    from apps.accounts.views import get_account_shell_context
    from apps.discovery.selectors import get_campus_timezone

    now = timezone.now()
    tz = get_campus_timezone()
    user = request.user
    tab = request.GET.get('tab', 'upcoming')
    if tab not in dict(MY_EVENT_TABS):
        tab = 'upcoming'
    organizations = list(list_host_organizations(user))
    host = request.GET.get('host', '')
    if host not in {'', 'me', *(org.slug for org in organizations)}:
        host = ''

    lists = {key: list(list_my_events(user, key, now, host)) for key, _ in MY_EVENT_TABS}
    rows = lists[tab]
    next_up = lists['upcoming'][0] if lists['upcoming'] else None
    takedowns = get_open_takedowns(event.pk for event in rows) if tab == 'drafts' else {}
    for event in {*rows, *([next_up] if next_up else [])}:
        _decorate_hosted_event(event, user, now, tz, takedowns.get(event.pk))

    context = {
        **get_account_shell_context(user),
        'active_nav': 'my_dashboard',
        'tab': tab,
        'tabs': [(key, label, len(lists[key])) for key, label in MY_EVENT_TABS],
        'rows': rows,
        'next_up': next_up,
        'staff_view': tab == 'staff',
        'past': tab == 'past',
        'host': host,
        'organizations': organizations,
        'upcoming_count': len(lists['upcoming']),
        'draft_count': len(lists['drafts']),
        'summary': get_my_events_summary(lists['upcoming'], lists['past']),
        'now': now,
    }
    with timezone.override(tz):
        return render(request, 'events/my_events.html', context)


def _back_to_my_events(request):
    next_url = request.POST.get('next', '')
    if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect(reverse('my_events'))


@login_required
@require_POST
def cancel_hosted_event(request, event_id):
    reason = request.POST.get('reason', '').strip()[:MAX_CANCEL_REASON_LENGTH]
    try:
        event = cancel_event(actor=request.user, event_id=event_id, reason=reason)
    except Event.DoesNotExist:
        raise Http404
    except PermissionDenied:
        messages.error(request, "You can't cancel this event.")
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, f'{event.title} is cancelled. Everyone who RSVP’d will be notified.')
    return _back_to_my_events(request)


@login_required
@require_POST
def publish_draft_event(request, event_id):
    try:
        event = publish_event(actor=request.user, event_id=event_id)
    except Event.DoesNotExist:
        raise Http404
    except PermissionDenied:
        messages.error(request, "You can't publish this event.")
    except ValidationError as error:
        messages.error(request, 'Not ready to publish: ' + ' '.join(error.messages))
    else:
        messages.success(request, f'{event.title} is live on the feed and map.')
    return _back_to_my_events(request)


@login_required
@require_POST
def submit_event_for_review(request, event_id):
    """The host asks staff to put an edited, taken-down event back up."""
    try:
        takedown = submit_for_review(actor=request.user, event_id=event_id)
    except Event.DoesNotExist:
        raise Http404
    except PermissionDenied:
        messages.error(request, "You can't submit this event.")
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, SUBMITTED_MESSAGE.format(title=takedown.event.title))
    return _back_to_my_events(request)


@login_required
@require_POST
def duplicate_hosted_event(request, event_id):
    try:
        copy = duplicate_event(actor=request.user, event_id=event_id)
    except Event.DoesNotExist:
        raise Http404
    except PermissionDenied:
        messages.error(request, "You can't duplicate this event.")
        return _back_to_my_events(request)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
        return _back_to_my_events(request)
    messages.success(request, 'Draft created. Pick the new date and time, then publish.')
    return redirect('edit_event', event_id=copy.pk)


@login_required
@require_POST
def delete_hosted_draft(request, event_id):
    try:
        title = delete_draft_event(actor=request.user, event_id=event_id)
    except Event.DoesNotExist:
        raise Http404
    except PermissionDenied:
        messages.error(request, "You can't delete this event.")
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        messages.success(request, f'Draft "{title or "Untitled"}" deleted.')
    return _back_to_my_events(request)


def _save_cover(upload):
    import os
    import uuid

    from django.core.files.storage import default_storage

    extension = os.path.splitext(upload.name)[1].lower()[:10] or '.jpg'
    name = default_storage.save(f'event_covers/{uuid.uuid4().hex}{extension}', upload)
    return default_storage.url(name)


def _form_fields(data, event):
    from django.contrib.gis.geos import Point

    if data.get('latitude') is not None and data.get('longitude') is not None:
        location = Point(data['longitude'], data['latitude'], srid=4326)
    elif data.get('venue'):
        location = data['venue'].location
    else:
        location = None
    cover_image = event.cover_image if event else ''
    if data.get('cover'):
        cover_image = _save_cover(data['cover'])
    elif data.get('pending_cover'):
        cover_image = data['pending_cover']
    elif data.get('remove_cover'):
        cover_image = ''
    return {
        'title': (data.get('title') or '').strip(),
        'description': (data.get('description') or '').strip(),
        'start_at': data.get('start_at'),
        'end_at': data.get('end_at'),
        'venue': data.get('venue'),
        'location_text': (data.get('location_text') or '').strip(),
        'location': location,
        'cover_image': cover_image,
        'visibility': data.get('visibility') or Event.Visibility.PUBLIC,
        'rsvp_required': data.get('kind') != 'drop_in',
        'waitlist_enabled': bool(data.get('waitlist_enabled')),
        'is_free': data.get('kind') != 'paid',
        'price_text': (data.get('price_text') or '').strip(),
        'external_url': data.get('external_url') or None,
        'contact_info': (data.get('contact_info') or '').strip() or None,
    }


def _apply_service_errors(form, error):
    if hasattr(error, 'error_dict'):
        for field, messages_list in error.message_dict.items():
            target = {'start_at': 'date', 'end_at': 'end_time', 'venue': 'location_text', 'slug': None}.get(field, field)
            form.add_error(target if target in form.fields else None, messages_list)
    else:
        form.add_error(None, error.messages)


def _save(request, form, event, organizations):
    """Save the form as a draft (or into a published event). Returns the event, or None with form errors added."""
    data = form.cleaned_data
    organization = None
    if event is None and data['host'] != 'me':
        organization = next(org for org in organizations if org.slug == data['host'])
    try:
        fields = _form_fields(data, event)
        if data.get('cover'):
            form.uploaded_cover_url = fields['cover_image']
    except Exception:
        # Image storage misconfigured or unreachable: keep the form instead of a crash page.
        logger.exception('Event cover upload failed')
        form.add_error('cover', "The image couldn't be uploaded right now. Save without it, or try again later.")
        return None
    try:
        return save_event_from_form(
            actor=request.user, event=event, organization=organization,
            fields=fields, capacity=data.get('capacity'), interests=data.get('interests', []),
        )
    except ValidationError as error:
        _apply_service_errors(form, error)
    except PermissionDenied:
        form.add_error(None, "You can't host events for this organization.")
    return None


def _pending_cover(form):
    """After a failed save, keep the photo the person chose so they don't have to pick it again."""
    from django.core import signing

    from .forms import PENDING_COVER_SALT

    if not form.is_bound or form.data.get('remove_cover'):
        return None
    cleaned = getattr(form, 'cleaned_data', {}) or {}
    url = getattr(form, 'uploaded_cover_url', None)
    if not url and cleaned.get('cover'):
        try:
            url = _save_cover(cleaned['cover'])
        except Exception:
            logger.exception('Event cover upload failed')
            return None
    url = url or cleaned.get('pending_cover')
    if not url:
        return None
    return {'url': url, 'token': signing.dumps(url, salt=PENDING_COVER_SALT)}


def _review_flyer(request, event):
    """Snap-a-Flyer: the host's flyer being turned into this new event, if any."""
    if event is not None:
        return None
    from apps.flyers.services import get_flyer_for_review

    flyer_id = request.POST.get('flyer') if request.method == 'POST' else request.GET.get('flyer')
    return get_flyer_for_review(request.user, flyer_id) if flyer_id else None


def _link_flyer(flyer, event, form):
    from apps.flyers.services import link_flyer_to_event

    try:
        link_flyer_to_event(flyer=flyer, event=event, cleaned_data=form.cleaned_data)
    except Exception:
        # The event is saved either way; only the flyer bookkeeping is lost.
        logger.exception('Linking flyer %s to event %s failed', flyer.pk, event.pk)


def _flyer_cover(flyer):
    """Attach the flyer photo as the cover image until the host picks another."""
    from django.core import signing

    from .forms import PENDING_COVER_SALT

    if not flyer or not flyer.image:
        return None
    return {'url': flyer.image, 'token': signing.dumps(flyer.image, salt=PENDING_COVER_SALT)}


def _flyer_review(flyer):
    if not flyer or flyer.status != flyer.Status.SUCCEEDED:
        return None
    return (flyer.extracted_data or {}).get('review') or {}


def _agenda_rows(post) -> list[dict]:
    """The Schedule rows from the form, lined up by position; fully blank rows are dropped."""
    columns = [post.getlist(name) for name in ('agenda_time', 'agenda_title', 'agenda_description')]
    rows = []
    for index in range(max(map(len, columns))):
        values = [column[index] if index < len(column) else '' for column in columns]
        if any(value.strip() for value in values):
            rows.append(dict(zip(('time', 'title', 'description'), values)))
    return rows


def _extra_date_rows(post) -> list[dict]:
    """The "Also on" rows from the form. Each row posts all four fields, so the lists line up by position."""
    columns = [post.getlist(name) for name in ('also_on', 'also_on_start', 'also_on_end', 'also_on_description')]
    rows = []
    for index, day in enumerate(columns[0]):
        values = [column[index] if index < len(column) else '' for column in columns]
        if any(value.strip() for value in values):
            rows.append(dict(zip(('date', 'start', 'end', 'description'), values)))
    return rows


def _event_form_page(request, event):
    """Shared by Create Event and Edit Event (FR-17, FR-22)."""
    from apps.accounts.views import get_account_shell_context
    from apps.discovery.selectors import get_campus_center, get_campus_timezone

    user = request.user
    tz = get_campus_timezone()
    shell = get_account_shell_context(user)
    context = {**shell, 'active_nav': 'create_event' if event is None else 'my_dashboard', 'event': event}
    if not user.is_campus_verified:
        context['needs_campus'] = True
        return render(request, 'events/event_form.html', context)

    organizations = list(list_host_organizations(user))
    choices = [('me', f"Myself ({shell['display_name']})")] + [(org.slug, org.name) for org in organizations]
    action = request.POST.get('action', 'save')
    is_published = bool(event and event.status == Event.Status.PUBLISHED)
    takedown = get_open_takedown(event) if event else None
    context['takedown'] = takedown
    form_kwargs = {'host_choices': choices, 'tz': tz}
    flyer = _review_flyer(request, event)
    if not event and not flyer:
        from apps.flyers.services import upload_form_context

        context.update(upload_form_context(user))  # The Snap-a-Flyer pop-up.

    # "Also on": extra dates for a new or draft event, published as separate events alongside it.
    offers_extra_dates = not is_published and not takedown
    extra_values = _extra_date_rows(request.POST) if offers_extra_dates else []
    context.update({'offers_extra_dates': offers_extra_dates, 'extra_date_values': extra_values,
                    'max_extra_dates': MAX_EXTRA_DATES, 'max_extra_description': MAX_EXTRA_DESCRIPTION})

    # Schedule (agenda): optional timed items, saved with the event on every save.
    if request.method == 'POST':
        agenda_rows = _agenda_rows(request.POST)
    else:
        agenda_rows = [{'time': f'{item.start_time:%H:%M}', 'title': item.title, 'description': item.description}
                       for item in (event.agenda_items.all() if event else [])]
    context.update({'agenda_rows': agenda_rows, 'max_agenda_items': MAX_AGENDA_ITEMS})

    if request.method == 'POST':
        publishing = action == 'publish' or is_published
        form = EventForm(request.POST, request.FILES, publishing=publishing, **form_kwargs)
        if event:
            form.fields['host'].disabled = True
            form.fields['host'].initial = 'me' if not event.organization_id else event.organization.slug
        form.is_valid()  # Fills cleaned_data (and errors) so the schedule can be checked against the times.
        start_at, end_at = form.cleaned_data.get('start_at'), form.cleaned_data.get('end_at')
        agenda_items, agenda_error = clean_agenda(
            agenda_rows,
            start=timezone.localtime(start_at, tz).time() if start_at else None,
            end=timezone.localtime(end_at, tz).time() if end_at else None,
        )
        extra_dates, extra_error = [], ''
        if extra_values and form.is_valid():
            start_at, end_at = form.cleaned_data.get('start_at'), form.cleaned_data.get('end_at')
            main_start = timezone.localtime(start_at, tz) if start_at else None
            main_end = timezone.localtime(end_at, tz) if end_at else None
            now = timezone.now()
            extra_dates, extra_error = clean_extra_dates(
                extra_values, main_date=main_start.date() if main_start else None,
                main_start=main_start.time() if main_start else None, main_end=main_end.time() if main_end else None,
                today=timezone.localtime(now, tz).date(), now=now, tz=tz,
            )
        if agenda_error:
            context['agenda_error'] = agenda_error  # Nothing saved yet; the rows stay in the form.
        elif extra_error and action == 'publish':
            context['extra_date_error'] = extra_error  # Nothing saved yet; fix the dates and publish again.
        elif form.is_valid():
            saved = _save(request, form, event, organizations)
            if saved:
                set_event_agenda(event=saved, items=agenda_items)
            if saved and flyer:
                _link_flyer(flyer, saved, form)
            if saved and is_published:
                messages.success(request, f'Changes to {saved.title} are saved.')
                return redirect('my_events')
            if saved and action == 'publish' and takedown:
                try:
                    submit_for_review(actor=user, event_id=saved.pk)
                except ValidationError as error:
                    messages.error(request, 'Draft saved, but not submitted: ' + ' '.join(error.messages))
                    return redirect('edit_event', event_id=saved.pk)
                messages.success(request, SUBMITTED_MESSAGE.format(title=saved.title))
                return redirect(f"{reverse('my_events')}?tab=drafts")
            if saved and action == 'publish':
                try:
                    saved = publish_event(actor=user, event_id=saved.pk)
                except ValidationError as error:
                    messages.error(request, 'Draft saved, but it is not ready to publish: ' + ' '.join(error.messages)
                                   + (EXTRA_DATES_NOT_SAVED if extra_values else ''))
                    return redirect('edit_event', event_id=saved.pk)
                copies = publish_extra_dates(actor=user, source=saved, rows=extra_dates, tz=tz) if extra_dates else []
                more = f', plus {len(copies)} more date{"s" if len(copies) != 1 else ""}' if copies else ''
                messages.success(request, f'{saved.title} is live on the feed and map{more}.')
                return redirect('event_detail', slug=saved.slug)
            if saved:
                messages.success(request, 'Draft saved. Find it any time under My Dashboard › Drafts.'
                                 + (EXTRA_DATES_NOT_SAVED if extra_values else ''))
                return redirect('edit_event', event_id=saved.pk)
        elif publishing and not is_published:
            # Keep the work: save what's there as a draft, then show what publishing still needs.
            draft = EventForm(request.POST, request.FILES, publishing=False, **form_kwargs)
            if event:
                draft.fields['host'].disabled = True
                draft.fields['host'].initial = form.fields['host'].initial
            if draft.is_valid():
                saved = _save(request, draft, event, organizations)
                if saved:
                    set_event_agenda(event=saved, items=agenda_items)
                if saved and flyer:
                    _link_flyer(flyer, saved, draft)
                    flyer = None
                if saved:
                    event = saved
                    context['event'] = saved
                    context['saved_as_draft'] = True
    else:
        initial = EventForm.initial_from_event(event, tz) if event else {}
        if not event and request.GET.get('host') in dict(choices):
            initial['host'] = request.GET['host']
        if flyer:
            from apps.flyers.services import form_initial

            initial.update(form_initial(flyer, choices))
        form = EventForm(initial=initial, **form_kwargs)
        if event:
            form.fields['host'].disabled = True

    center = get_campus_center()
    context.update({
        'form': form,
        'pending_cover': _pending_cover(form) if request.method == 'POST' else _flyer_cover(flyer),
        'flyer': flyer,
        'flyer_review': _flyer_review(flyer) if request.method == 'GET' else None,
        'is_published': is_published,
        'organizations': organizations,
        'verified_slugs': [org.slug for org in organizations if org.is_verified],
        'visibility_notes': VISIBILITY_NOTES,
        'map_center': {'lat': center[0], 'lng': center[1]} if center else {'lat': 40.1020, 'lng': -88.2272},
        'venue_points': {
            str(venue.pk): {'lat': venue.location.y, 'lng': venue.location.x}
            for venue in form.fields['venue'].queryset if venue.location
        },
    })
    if event and user_can_assign_checkin_staff(request.user, event):
        context['can_assign_staff'] = True
        context['checkin_staff'] = list_checkin_staff_options(event)
    with timezone.override(tz):
        return render(request, 'events/event_form.html', context)


@login_required
@require_http_methods(['GET', 'POST'])
def create_event_page(request):
    return _event_form_page(request, None)


@login_required
@require_http_methods(['GET', 'POST'])
def edit_event_page(request, event_id):
    event = Event.objects.select_related('organization', 'venue').filter(pk=event_id).first()
    if event is None or not user_can_edit_event(request.user, event):
        raise Http404
    if event.status == Event.Status.PUBLISHED and event.start_at and event.start_at <= timezone.now():
        messages.error(request, "This event has already started, so it can't be edited.")
        return redirect('my_events')
    if event.status not in (Event.Status.DRAFT, Event.Status.PUBLISHED):
        messages.error(request, "Cancelled and finished events can't be edited.")
        return redirect('my_events')
    takedown = get_open_takedown(event)
    if takedown and takedown.status == EventTakedown.Status.IN_REVIEW:
        messages.error(request, "This event is being reviewed, so it can't be edited right now.")
        return redirect(f"{reverse('my_events')}?tab=drafts")
    return _event_form_page(request, event)


# Staff panel: reported events (FR-49). Staff only; everyone else gets a 404, like the other staff tabs.
STAFF_DECISION_MESSAGES = {
    'dismiss': 'Dismissed the reports on {title}. The event stays up.',
    'unpublish': '{title} is unpublished and its reports are closed. It stays down until you approve an edited version.',
    'suspend': '{title} is unpublished and its host is suspended.',
}


@login_required
@require_GET
def show_reported_events(request):
    from apps.accounts.views import get_account_shell_context
    from apps.discovery.selectors import get_campus_timezone

    from .moderation import count_open_reported_events, list_reported_events
    from .takedowns import count_submissions, list_submissions

    if not request.user.is_staff:
        raise Http404
    tab = request.GET.get('tab')
    if tab not in ('edited', 'reviewed'):
        tab = 'open'
    tz = get_campus_timezone()
    context = {
        **get_account_shell_context(request.user),
        'active_nav': 'staff_analytics',
        'staff_tab': 'reports',
        'filter_query': '',
        'tab': tab,
        'events': [] if tab == 'edited' else list_reported_events(reviewed=tab == 'reviewed'),
        'submissions': list_submissions() if tab == 'edited' else [],
        'edited_count': count_submissions(),
        'max_review_note': MAX_REVIEW_NOTE,
        'open_count': count_open_reported_events(),
        'now': timezone.now(),
    }
    with timezone.override(tz):
        return render(request, 'events/staff_reports.html', context)


@login_required
@require_POST
def review_reported_event(request, event_id):
    from .moderation import review_reported_events

    if not request.user.is_staff:
        raise Http404
    decision = request.POST.get('decision', '')
    event = Event.objects.filter(pk=event_id).only('title').first()
    if event is None or decision not in STAFF_DECISION_MESSAGES:
        raise Http404
    result = review_reported_events(actor=request.user, event_ids=[event_id], decision=decision)
    if result['reports']:
        messages.success(request, STAFF_DECISION_MESSAGES[decision].format(title=event.title))
    else:
        messages.info(request, f'{event.title} has no open reports. Someone may have reviewed it already.')
    return redirect('staff_reports')


@login_required
@require_POST
def review_edited_event(request, takedown_id):
    """Staff approve or reject an edited version of an event they took down."""
    from .takedowns import review_submission

    if not request.user.is_staff:
        raise Http404
    decision = request.POST.get('decision', '')
    try:
        takedown = review_submission(
            actor=request.user, takedown_id=takedown_id, decision=decision,
            submitted_at=request.POST.get('submitted_at', ''), note=request.POST.get('note', ''),
        )
    except EventTakedown.DoesNotExist:
        raise Http404
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        outcome = 'is live again.' if decision == 'approve' else "stays down. We'll tell the host."
        messages.success(request, f'{takedown.event.title} {outcome}')
    return redirect(f"{reverse('staff_reports')}?tab=edited")


@require_POST
@login_required
def update_checkin_staff(request, event_id):
    """FR-80: an Owner or Admin assigns or removes Check-in Staff on the event's edit page."""
    event = Event.objects.select_related('organization').filter(pk=event_id).first()
    if event is None or not user_can_assign_checkin_staff(request.user, event):
        raise Http404
    action = request.POST.get('action')
    try:
        user_id = UUID(request.POST.get('user_id', ''))
        if action == 'remove':
            remove_checkin_staff_assignment(actor=request.user, event_id=event_id, user_id=user_id)
            messages.success(request, 'Check-in staff removed from this event.')
        else:
            assign_checkin_staff(actor=request.user, event_id=event_id, user_id=user_id)
            messages.success(request, 'Check-in staff assigned to this event.')
    except (ValueError, ValidationError) as error:
        messages.error(request, ' '.join(error.messages) if hasattr(error, 'messages') else 'Choose a staff member.')
    return redirect(reverse('edit_event', args=[event_id]) + '#checkin-staff')
