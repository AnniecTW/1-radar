from django.urls import path

from . import views

urlpatterns = [
    path('', views.show_week, name='my_week'),
    path('preferences/', views.edit_planner_preferences, name='my_week_preferences'),
    path('fill/', views.fill_week, name='my_week_fill'),
    path('events/<uuid:event_id>/add/', views.add_event, name='my_week_add'),
    path('events/<uuid:event_id>/remove/', views.remove_event, name='my_week_remove'),
    path('export.ics', views.export_week, name='my_week_export'),
]
