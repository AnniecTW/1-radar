from django.urls import path

from . import views

urlpatterns = [
    path('my-events/', views.show_my_events, name='my_events'),
    path('my-events/new/', views.create_event_page, name='create_event'),
    path('events/<uuid:event_id>/edit/', views.edit_event_page, name='edit_event'),
    path('events/<uuid:event_id>/checkin-staff/', views.update_checkin_staff, name='update_checkin_staff'),
    path('events/<uuid:event_id>/cancel/', views.cancel_hosted_event, name='cancel_hosted_event'),
    path('events/<uuid:event_id>/duplicate/', views.duplicate_hosted_event, name='duplicate_hosted_event'),
    path('events/<uuid:event_id>/delete-draft/', views.delete_hosted_draft, name='delete_hosted_draft'),
    path('staff/reports/', views.show_reported_events, name='staff_reports'),
    path('staff/reports/<uuid:event_id>/review/', views.review_reported_event, name='review_reported_event'),
    path('staff/reports/edited/<int:takedown_id>/review/', views.review_edited_event, name='review_edited_event'),
    path('events/<uuid:event_id>/submit-for-review/', views.submit_event_for_review, name='submit_event_for_review'),
    path('events/<uuid:event_id>/report/', views.report_event_view, name='report_event'),
    path('events/<uuid:event_id>/publish/', views.publish_draft_event, name='publish_draft_event'),
]
