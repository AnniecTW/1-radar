from django.contrib import admin

from .models import EventReview


@admin.register(EventReview)
class EventReviewAdmin(admin.ModelAdmin):
    list_display = ('event', 'user', 'rating', 'created_at')
    list_filter = ('rating',)
    search_fields = ('event__title', 'user__email', 'comment')
    raw_id_fields = ('event', 'user')
