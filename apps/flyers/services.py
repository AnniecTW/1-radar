"""Upload a flyer, read it, and connect the result to the event the host publishes."""
import logging
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone

from apps.ai import moderation

from .extraction import (
    ExtractionError,
    FlyerImageError,
    build_form_values,
    call_vision_model,
    model_id,
    parse_answer,
    prepare_image,
)
from .models import FlyerUpload

logger = logging.getLogger(__name__)
ALLOWED_CONTENT_TYPES = {'image/jpeg', 'image/png', 'image/webp'}
# Form fields compared at publish time for the "drafts published with ≤ 2 fields edited" metric.
TRACKED_FIELDS = (
    'host', 'title', 'description', 'date', 'start_time', 'end_time', 'venue', 'location_text',
    'interests', 'kind', 'price_text', 'external_url',
)


class FlyerUploadError(Exception):
    """A problem the host can fix, shown on the upload page."""


def daily_limit():
    return getattr(settings, 'FLYER_DAILY_LIMIT', 10)


def uploads_left_today(user):
    since = timezone.now() - timedelta(hours=24)
    used = FlyerUpload.objects.filter(uploaded_by=user, created_at__gte=since).count()
    return max(0, daily_limit() - used)


def max_bytes():
    return getattr(settings, 'FLYER_MAX_BYTES', 10 * 1024 * 1024)


def upload_form_context(user):
    """What the Snap-a-Flyer upload form shows: reads left today and the size limit."""
    limit = max_bytes()
    return {'uploads_left': uploads_left_today(user), 'daily_limit': daily_limit(),
            'flyer_max_bytes': limit, 'flyer_max_mb': limit // (1024 * 1024)}


def _check_file(upload):
    limit = max_bytes()
    if upload.size > limit:
        raise FlyerUploadError(f'Choose an image under {limit // (1024 * 1024)} MB.')
    content_type = (getattr(upload, 'content_type', '') or '').split(';')[0].strip().lower()
    if content_type and content_type not in ALLOWED_CONTENT_TYPES:
        raise FlyerUploadError('Upload a JPG, PNG or WebP photo of the flyer.')


def _organizations_for(user):
    from apps.events.selectors import list_host_organizations

    return list(list_host_organizations(user))


def process_flyer(*, user, upload, today=None):
    """Check the flyer, store it, read it with the vision model, and return the FlyerUpload.

    Raises FlyerUploadError for problems the host can fix (file type, size, daily limit) and for flyers that
    content moderation blocks (the image, or the text read from it); a blocked flyer is not kept.
    A failed model call is not an error here: the FlyerUpload is marked failed and the host continues with
    the manual form, with the flyer attached as the cover image. If moderation is configured but can't be
    reached, the flyer is still read but its image is not stored or attached.
    """
    from apps.discovery.selectors import get_campus_timezone
    from apps.interests.models import Interest
    from apps.venues.models import Venue

    if not getattr(user, 'is_campus_verified', False):
        raise PermissionDenied('A verified campus member is required to host events.')
    if uploads_left_today(user) <= 0:
        raise FlyerUploadError(
            f"You've read {daily_limit()} flyers in the last 24 hours, the daily limit. "
            'Create this event with the form instead.'
        )
    _check_file(upload)
    try:
        jpeg = prepare_image(upload)
    except FlyerImageError as error:
        raise FlyerUploadError(str(error)) from None

    image_check = moderation.check_image(jpeg)
    if image_check.blocked:
        # Recorded so it counts toward the daily limit; the image itself is never stored.
        flyer = FlyerUpload.objects.create(uploaded_by=user, image='', model_name=model_id())
        _refuse(flyer, image_check, moderation.blocked_message(image_check, 'image'))

    stored_name, image_url = '', ''
    if not image_check.unavailable:
        try:
            stored_name = default_storage.save(f'flyers/{uuid.uuid4().hex}.jpg', ContentFile(jpeg))
            image_url = default_storage.url(stored_name)
        except Exception:
            logger.exception('Flyer image upload failed')
            raise FlyerUploadError("The image couldn't be saved right now. Try again, or use the form.") from None

    flyer = FlyerUpload.objects.create(
        uploaded_by=user, image=image_url, status=FlyerUpload.Status.PROCESSING, model_name=model_id(),
    )
    started = time.monotonic()
    answer = None
    text_check = None
    try:
        answer = call_vision_model(jpeg)
        raw = parse_answer(answer)
        text_check = moderation.check_text(raw['title'], raw['description'], raw['organizer'], raw['location'])
        tz = get_campus_timezone()
        values, confidence, review = build_form_values(
            raw,
            today=today or timezone.localtime(timezone.now(), tz).date(),
            interests=list(Interest.objects.filter(is_active=True)),
            venues=list(Venue.objects.filter(is_campus=True)),
            organizations=_organizations_for(user),
        )
    except ExtractionError as error:
        flyer.status = FlyerUpload.Status.FAILED
        flyer.error_message = str(error)
    else:
        flyer.status = FlyerUpload.Status.SUCCEEDED
        flyer.extracted_data = {'raw': raw, 'form': values, 'review': review}
        flyer.confidence = confidence
    flyer.raw_response = {'answer': answer} if answer is not None else None
    flyer.latency_ms = round((time.monotonic() - started) * 1000)
    flyer.processed_at = timezone.now()
    if text_check is not None and text_check.blocked:
        if stored_name:
            _delete_quietly(stored_name)
        flyer.image, flyer.extracted_data, flyer.confidence = '', None, None
        _refuse(flyer, text_check, moderation.blocked_message(text_check, "flyer's text"))
    flyer.save()
    logger.info('Flyer %s %s in %s ms', flyer.pk, flyer.status, flyer.latency_ms)
    return flyer


def _refuse(flyer, verdict, message):
    flyer.status = FlyerUpload.Status.FAILED
    flyer.error_message = f"Blocked by content moderation: {', '.join(verdict.categories)}"
    flyer.processed_at = flyer.processed_at or timezone.now()
    flyer.save()
    logger.warning('Flyer %s from user %s blocked by content moderation (%s)',
                   flyer.pk, flyer.uploaded_by_id, ', '.join(verdict.categories))
    raise FlyerUploadError(f'{message} Upload a photo of the event flyer, or create the event with the form.')


def _delete_quietly(name):
    try:
        default_storage.delete(name)
    except Exception:
        logger.exception('Could not delete blocked flyer image %s', name)


def get_flyer_for_review(user, flyer_id):
    """The host's own flyer that hasn't become an event yet, or None."""
    try:
        flyer_uuid = uuid.UUID(str(flyer_id))
    except (TypeError, ValueError):
        return None
    return FlyerUpload.objects.filter(pk=flyer_uuid, uploaded_by=user, event__isnull=True).first()


def form_initial(flyer, host_choices):
    """EventForm initial values from a successful extraction."""
    from datetime import date, time as dtime

    if flyer.status != FlyerUpload.Status.SUCCEEDED or not flyer.extracted_data:
        return {}
    values = dict(flyer.extracted_data.get('form') or {})
    if values.get('host') not in {value for value, _ in host_choices}:
        values['host'] = 'me'
    if values.get('date'):
        values['date'] = date.fromisoformat(values['date'])
    for key in ('start_time', 'end_time'):
        if values.get(key):
            values[key] = dtime.fromisoformat(values[key])
    return {key: value for key, value in values.items() if value not in (None, '', [])}


def _comparable(key, value):
    if key == 'interests':
        return sorted(getattr(item, 'pk', item) for item in (value or []))
    if key == 'venue':
        return getattr(value, 'pk', value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()[:5] if key.endswith('_time') else value.isoformat()
    return (value or '').strip() if isinstance(value, str) or value is None else value


def link_flyer_to_event(*, flyer, event, cleaned_data):
    """Mark the event as created from a flyer and record how many fields the host changed."""
    from apps.events.models import Event

    extracted = (flyer.extracted_data or {}).get('form') or {}
    edited = 0
    if flyer.status == FlyerUpload.Status.SUCCEEDED:
        for key in TRACKED_FIELDS:
            before = _comparable(key, extracted.get(key, 'me' if key == 'host' else None))
            after = _comparable(key, cleaned_data.get(key))
            if key == 'kind' and before is None:
                before = 'rsvp'
            if (before or None) != (after or None):
                edited += 1
    Event.objects.filter(pk=event.pk).update(source=Event.Source.FLYER_AI)
    event.source = Event.Source.FLYER_AI
    flyer.event = event
    flyer.organization = event.organization
    flyer.fields_edited_count = edited
    flyer.save(update_fields=['event', 'organization', 'fields_edited_count', 'updated_at'])
    return flyer
