"""Content moderation with Azure AI Content Safety.

Images and text get a severity (0, 2, 4 or 6) for four categories: Hate, Sexual, Violence and SelfHarm.
Anything at or above CONTENT_SAFETY_BLOCK_SEVERITY is blocked.

The checks are skipped (status "off") until the CONTENT_SAFETY_ENDPOINT and CONTENT_SAFETY_KEY env vars are both
set, and always during `manage.py test`; tests turn them on with override_settings and mock urlopen. If Azure
can't be reached the status is "unavailable" and each caller decides: text is let through, images are not
attached. Logs never include the key or the content.
"""
import base64
import io
import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

API_VERSION = '2024-09-01'
CATEGORIES = ('Hate', 'Sexual', 'Violence', 'SelfHarm')
DESCRIPTIONS = {'Hate': 'hateful', 'Sexual': 'sexual', 'Violence': 'violent', 'SelfHarm': 'self-harm'}
# Azure's limits: images up to 4 MB and 50-7200 px a side; text is checked in pieces of at most 7,500 characters.
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MIN_IMAGE_SIDE, MAX_IMAGE_SIDE = 50, 7200
ACCEPTED_FORMATS = {'JPEG', 'PNG', 'GIF', 'BMP', 'TIFF', 'WEBP'}
CHECK_IMAGE_SIDE = 2048
MAX_TEXT_CHARS = 7500

ALLOWED, BLOCKED, UNAVAILABLE, OFF = 'allowed', 'blocked', 'unavailable', 'off'


@dataclass(frozen=True)
class Verdict:
    status: str
    categories: tuple = ()

    @property
    def blocked(self):
        return self.status == BLOCKED

    @property
    def unavailable(self):
        return self.status == UNAVAILABLE

    def describe(self):
        """'hateful', or 'hateful or violent'."""
        return ' or '.join(DESCRIPTIONS[category] for category in self.categories) or 'unsafe'


class _Unavailable(Exception):
    pass


def is_enabled():
    return bool(
        getattr(settings, 'CONTENT_SAFETY_ENABLED', True)
        and getattr(settings, 'AZURE_CONTENT_SAFETY_ENDPOINT', '')
        and getattr(settings, 'AZURE_CONTENT_SAFETY_KEY', '')
    )


def check_image(data):
    """Check image bytes (any format Pillow reads). Returns a Verdict."""
    if not is_enabled():
        return Verdict(OFF)
    try:
        prepared = _image_for_check(data)
        return _verdict(_analyze('image:analyze', {'image': {'content': base64.b64encode(prepared).decode()}}))
    except _Unavailable:
        return Verdict(UNAVAILABLE)


def check_upload(upload):
    """Check an uploaded image file and rewind it so it can still be saved."""
    if not is_enabled():
        return Verdict(OFF)
    upload.seek(0)
    data = upload.read()
    upload.seek(0)
    return check_image(data)


def validate_uploaded_image(upload):
    """For a form's clean_<field>(): refuse an image that is blocked, or that couldn't be checked."""
    verdict = check_upload(upload)
    if verdict.blocked:
        raise ValidationError(blocked_message(verdict, 'image') + ' Choose a different one.')
    if verdict.unavailable:
        raise ValidationError("We couldn't check this image right now. Try again in a minute, or save without it.")


def check_text(*parts):
    """Check one or more pieces of text together (empty pieces are skipped). Returns a Verdict."""
    if not is_enabled():
        return Verdict(OFF)
    text = '\n\n'.join(str(part).strip() for part in parts if part and str(part).strip())
    if not text:
        return Verdict(ALLOWED)
    blocked, unavailable = set(), False
    for start in range(0, len(text), MAX_TEXT_CHARS):
        try:
            verdict = _verdict(_analyze('text:analyze', {'text': text[start:start + MAX_TEXT_CHARS]}))
        except _Unavailable:
            unavailable = True
            continue
        blocked.update(verdict.categories)
    if blocked:
        return Verdict(BLOCKED, tuple(category for category in CATEGORIES if category in blocked))
    return Verdict(UNAVAILABLE) if unavailable else Verdict(ALLOWED)


def blocked_message(verdict, what):
    """E.g. "This image can't be used on Radar because it appears to contain sexual content."."""
    return f"This {what} can't be used on Radar because it appears to contain {verdict.describe()} content."


def _verdict(scores):
    threshold = getattr(settings, 'CONTENT_SAFETY_BLOCK_SEVERITY', 4)
    flagged = tuple(category for category in CATEGORIES if scores.get(category, 0) >= threshold)
    return Verdict(BLOCKED, flagged) if flagged else Verdict(ALLOWED)


def _image_for_check(data):
    """Send small, ordinary images as they are; shrink, enlarge or convert anything Azure wouldn't accept."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            fits = (image.format in ACCEPTED_FORMATS and len(data) <= MAX_IMAGE_BYTES
                    and min(width, height) >= MIN_IMAGE_SIDE and max(width, height) <= MAX_IMAGE_SIDE)
            if fits:
                return data
            image.seek(0)
            image = image.convert('RGBA')
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        logger.warning('Content Safety: could not read the image to check it')
        raise _Unavailable from None
    background = Image.new('RGB', image.size, 'white')
    background.paste(image, mask=image.split()[-1])
    background.thumbnail((CHECK_IMAGE_SIDE, CHECK_IMAGE_SIDE))
    if min(background.size) < MIN_IMAGE_SIDE:
        scale = MIN_IMAGE_SIDE / min(background.size)
        background = background.resize((round(background.width * scale), round(background.height * scale)))
    output = io.BytesIO()
    background.save(output, format='JPEG', quality=90)
    return output.getvalue()


def _analyze(operation, body):
    endpoint = settings.AZURE_CONTENT_SAFETY_ENDPOINT.rstrip('/')
    request = urllib.request.Request(
        f'{endpoint}/contentsafety/{operation}?api-version={API_VERSION}',
        data=json.dumps(body).encode(),
        headers={'Ocp-Apim-Subscription-Key': settings.AZURE_CONTENT_SAFETY_KEY, 'Content-Type': 'application/json'},
        method='POST',
    )
    timeout = getattr(settings, 'CONTENT_SAFETY_TIMEOUT', 5)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as error:
        logger.warning('Content Safety %s returned HTTP %s', operation, error.code)
        raise _Unavailable from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        logger.warning('Content Safety %s unavailable (%s)', operation, type(error).__name__)
        raise _Unavailable from None
    scores = {}
    for item in (payload.get('categoriesAnalysis') or []) if isinstance(payload, dict) else []:
        if isinstance(item, dict) and item.get('category') in CATEGORIES and isinstance(item.get('severity'), int):
            scores[item['category']] = item['severity']
    if not scores:
        logger.warning('Content Safety %s returned no category scores', operation)
        raise _Unavailable
    return scores
