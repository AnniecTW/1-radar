from django.urls import path

from . import views

urlpatterns = [
    path('my-events/', views.show_my_events, name='my_events'),
    path('my-events/new/', views.create_event_page, name='create_event'),
    path('events/<uuid:event_id>/edit/', views.edit_event_page, name='edit_event'),
    path('events/<uuid:event_id>/cancel/', views.cancel_hosted_event, name='cancel_hosted_event'),
    path('staff/reports/', views.show_reported_events, name='staff_reports'),
    path('staff/reports/<uuid:event_id>/review/', views.review_reported_event, name='review_reported_event'),
    path('events/<uuid:event_id>/report/', views.report_event_view, name='report_event'),
    path('events/<uuid:event_id>/publish/', views.publish_draft_event, name='publish_draft_event'),
]
