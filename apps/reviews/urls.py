from django.urls import path

from . import views

urlpatterns = [
    path('events/<uuid:event_id>/review/', views.review_event, name='review_event'),
]
