from django.urls import path

from . import views

urlpatterns = [
    path('events/<uuid:event_id>/check-in/', views.show_checkin_mode, name='checkin_mode'),
    path('events/<uuid:event_id>/check-in/scan/', views.scan_ticket, name='checkin_scan'),
    path('events/<uuid:event_id>/check-in/manual/', views.check_in_manually, name='checkin_manual'),
]
