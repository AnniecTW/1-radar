from django.contrib import admin
from django.contrib.gis.admin import GISModelAdmin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import Event, EventInterest, EventReport, EventTakedown
from .moderation import review_reported_events, unpublish_events


class EventInterestInline(admin.TabularInline):
    model = EventInterest
    extra = 0


@admin.register(Event)
class EventAdmin(GISModelAdmin):
    list_display = ('title', 'organization', 'start_at', 'status', 'deleted_at', 'visibility', 'capacity',
                    'popularity_score')
    list_filter = ('status', 'visibility', 'source', 'is_free', ('deleted_at', admin.EmptyFieldListFilter))
    search_fields = ('title', 'description', 'location_text')
    date_hierarchy = 'start_at'
    exclude = ('embedding', 'search_vector')
    inlines = [EventInterestInline]
    readonly_fields = tuple(field.name for field in Event._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='Unpublish selected events')
    def unpublish_events(self, request, queryset):
        result = unpublish_events(actor=request.user, event_ids=queryset.values_list('pk', flat=True))
        self.message_user(request, f"Unpublished {result['events']} event(s), closed {result['reports']} report(s).")

    actions = [unpublish_events]

    def has_change_permission(self, request, obj=None):
        return request.method == 'POST' or super().has_change_permission(request, obj)


@admin.register(EventReport)
class EventReportAdmin(admin.ModelAdmin):
    """FR-49: platform admins review reports, then dismiss them, unpublish the event or suspend its host."""
    list_display = ('event', 'reason', 'short_details', 'status', 'reports_on_event', 'reported_by', 'created_at')
    list_filter = ('status', 'reason')
    list_select_related = ('event', 'reported_by')
    search_fields = ('event__title', 'details')
    date_hierarchy = 'created_at'
    readonly_fields = ('event_page', 'event', 'reported_by', 'reason', 'details', 'created_at', 'reviewed_by',
                       'resolved_at', 'event_host')
    fields = ('event_page', 'event_host', 'reason', 'details', 'reported_by', 'created_at', 'status', 'reviewed_by',
              'resolved_at')
    actions = ['dismiss_reports', 'unpublish_reported_events', 'suspend_event_hosts']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False  # Reports are the record of what happened.

    @admin.display(description='Details')
    def short_details(self, report):
        return (report.details[:80] + '…') if len(report.details) > 80 else report.details

    @admin.display(description='Open reports on event')
    def reports_on_event(self, report):
        return EventReport.objects.filter(event_id=report.event_id, status=EventReport.Status.OPEN).count()

    @admin.display(description='Event page')
    def event_page(self, report):
        url = reverse('event_detail', args=[report.event.slug])
        return format_html('<a href="{}" target="_blank" rel="noopener">{}</a> ({})', url, report.event.title,
                           report.event.get_status_display())

    @admin.display(description='Host')
    def event_host(self, report):
        event = report.event
        organization = f' for {event.organization.name}' if event.organization_id else ''
        state = '' if event.host_user.is_active else ' (suspended)'
        return f'{event.host_user.email}{organization}{state}'

    def save_model(self, request, report, form, change):
        if 'status' in form.changed_data:
            self._mark(report, request.user, report.status)
        super().save_model(request, report, form, change)

    @staticmethod
    def _mark(report, admin_user, status):
        report.status = status
        report.reviewed_by = admin_user
        report.resolved_at = None if status == EventReport.Status.OPEN else timezone.now()

    def _review(self, request, queryset, decision):
        """Same rules as the staff panel: every open report on the selected reports' events is closed."""
        result = review_reported_events(actor=request.user, event_ids=queryset.values_list('event_id', flat=True),
                                        decision=decision)
        self.message_user(request, f"Closed {result['reports']} report(s), unpublished {result['events']} event(s), "
                                   f"suspended {result['hosts']} host(s).")

    @admin.action(description='Dismiss: nothing wrong with the event')
    def dismiss_reports(self, request, queryset):
        self._review(request, queryset, 'dismiss')

    @admin.action(description='Unpublish the reported events')
    def unpublish_reported_events(self, request, queryset):
        self._review(request, queryset, 'unpublish')

    @admin.action(description="Suspend the reported events' hosts and unpublish those events")
    def suspend_event_hosts(self, request, queryset):
        self._review(request, queryset, 'suspend')


@admin.register(EventTakedown)
class EventTakedownAdmin(admin.ModelAdmin):
    """Read-only history. Edited events are reviewed on the staff panel's Reports tab."""
    list_display = ('event', 'status', 'taken_down_by', 'taken_down_at', 'reviewed_by', 'reviewed_at')
    list_filter = ('status',)
    list_select_related = ('event', 'taken_down_by', 'reviewed_by')
    search_fields = ('event__title',)
    date_hierarchy = 'taken_down_at'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
