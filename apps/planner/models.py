from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

MIN_EVENTS_PER_WEEK, MAX_EVENTS_PER_WEEK = 1, 10
MIN_HOURS_PER_WEEK, MAX_HOURS_PER_WEEK = 1, 30


class PlannerPreference(models.Model):
    """What My Week plans around: when the user is usually free and how much they want to go to each week."""
    id = models.BigAutoField(primary_key=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='planner_preference')
    # Free parts of the week, as day_block keys such as "mon_evening" (7 days x morning/afternoon/evening).
    free_slots = models.JSONField(default=list, blank=True)
    events_per_week = models.PositiveSmallIntegerField(
        default=4, validators=[MinValueValidator(MIN_EVENTS_PER_WEEK), MaxValueValidator(MAX_EVENTS_PER_WEEK)])
    hours_per_week = models.PositiveSmallIntegerField(
        default=10, validators=[MinValueValidator(MIN_HOURS_PER_WEEK), MaxValueValidator(MAX_HOURS_PER_WEEK)])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(events_per_week__gte=MIN_EVENTS_PER_WEEK, events_per_week__lte=MAX_EVENTS_PER_WEEK),
                name='planner_events_per_week_range'),
            models.CheckConstraint(
                condition=Q(hours_per_week__gte=MIN_HOURS_PER_WEEK, hours_per_week__lte=MAX_HOURS_PER_WEEK),
                name='planner_hours_per_week_range'),
        ]

    def __str__(self):
        return f'Planner preferences for {self.user}'


class PlanItem(models.Model):
    """An event the user planned, or removed so "Fill open spots" won't add it back. Events the user hosts
    or RSVP'd to aren't stored here: My Week reads them live. The week comes from the event's start time."""
    class Status(models.TextChoices):
        PLANNED = 'planned'
        REMOVED = 'removed'

    class AddedBy(models.TextChoices):
        AUTO = 'auto'
        USER = 'user'

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='plan_items')
    event = models.ForeignKey('events.Event', on_delete=models.CASCADE, related_name='plan_items')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    added_by = models.CharField(max_length=20, choices=AddedBy.choices, default=AddedBy.USER)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'event'], name='unique_plan_item')]

    def __str__(self):
        return f'{self.user} → {self.event} ({self.status})'
