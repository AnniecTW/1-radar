from django import forms

from .models import MAX_EVENTS_PER_WEEK, MAX_HOURS_PER_WEEK, MIN_EVENTS_PER_WEEK, MIN_HOURS_PER_WEEK
from .week import SLOT_KEYS, clean_free_slots


class PlannerPreferenceForm(forms.Form):
    free_slots = forms.MultipleChoiceField(choices=[(key, key) for key in SLOT_KEYS], required=False)
    events_per_week = forms.IntegerField(min_value=MIN_EVENTS_PER_WEEK, max_value=MAX_EVENTS_PER_WEEK)
    hours_per_week = forms.IntegerField(min_value=MIN_HOURS_PER_WEEK, max_value=MAX_HOURS_PER_WEEK)

    def clean_free_slots(self):
        slots = clean_free_slots(self.cleaned_data['free_slots'])
        if not slots:
            raise forms.ValidationError('Pick at least one time you’re usually free.')
        return slots
