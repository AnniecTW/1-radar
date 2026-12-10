from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

MIN_RATING, MAX_RATING = 1, 5
MAX_COMMENT_LENGTH = 500


class EventReview(models.Model):
    """One attendee's star rating and optional comment on an event that has ended. One per person per event;
    saving again edits it."""
    id = models.BigAutoField(primary_key=True)
    event = models.ForeignKey('events.Event', on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='event_reviews')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(MIN_RATING), MaxValueValidator(MAX_RATING)])
    comment = models.TextField(max_length=MAX_COMMENT_LENGTH, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['event', 'user'], name='unique_event_review'),
            models.CheckConstraint(condition=Q(rating__gte=MIN_RATING, rating__lte=MAX_RATING),
                                   name='event_review_rating_range'),
        ]

    def __str__(self):
        return f'{self.user} rated {self.event} {self.rating}/5'
