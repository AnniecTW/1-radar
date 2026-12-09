from datetime import datetime

from django.core.exceptions import PermissionDenied, ValidationError

from apps.ai import moderation
from apps.events.models import Event

from .models import MAX_COMMENT_LENGTH, MAX_RATING, MIN_RATING, EventReview
from .selectors import get_review_state

CAN_WRITE = ('can_review', 'reviewed')


def save_review(*, user, event: Event, rating, comment: str, now: datetime, went: bool = False) -> EventReview:
    """Create or edit this person's review. Raises PermissionDenied if they can't review the event, and
    ValidationError for a bad rating, a long comment or text that content moderation blocks."""
    state = get_review_state(user, event, now)
    if state['state'] not in CAN_WRITE:
        raise PermissionDenied('Only people who went can review this event, after it ends.')
    if state.get('confirm_went') and not went:
        raise ValidationError('Tick "I went to this event" to post a review.')
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        rating = 0
    if not MIN_RATING <= rating <= MAX_RATING:
        raise ValidationError('Choose a rating from 1 to 5 stars.')
    comment = (comment or '').strip()
    if len(comment) > MAX_COMMENT_LENGTH:
        raise ValidationError(f'Keep the comment under {MAX_COMMENT_LENGTH} characters.')
    # Like event descriptions: blocked text is refused; if Azure can't be reached, the text goes through.
    verdict = moderation.check_text(comment)
    if verdict.blocked:
        raise ValidationError(moderation.blocked_message(verdict, 'review'))
    review, _ = EventReview.objects.update_or_create(
        event=event, user=user, defaults={'rating': rating, 'comment': comment})
    return review


def delete_review(*, user, event: Event) -> bool:
    return EventReview.objects.filter(event=event, user=user).delete()[0] > 0
