"""Add takedown records for events staff unpublished before EventTakedown existed. Lists them unless --apply is given.

Hosts can't unpublish an event, so a draft that was once public was taken down by staff. Its original content wasn't
saved, so its current content becomes the version the host has to change. Nobody is notified. Safe to run again.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.events.models import Event, EventReport, EventTakedown
from apps.events.takedowns import get_content


class Command(BaseCommand):
    help = 'List drafts that were once public but have no takedown record. Add --apply to create the records.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Create the records instead of only listing them.')

    @transaction.atomic
    def handle(self, *args, **options):
        was_public = Q(published_at__isnull=False) | Q(reports__status=EventReport.Status.ACTIONED)
        ids = Event.objects.filter(was_public, status=Event.Status.DRAFT, takedowns__isnull=True).values('pk')
        events = list(Event.objects.select_for_update(of=('self',)).select_related('venue').filter(pk__in=ids))
        for event in events:
            report = (event.reports.filter(status=EventReport.Status.ACTIONED, resolved_at__isnull=False)
                      .order_by('-resolved_at').first())
            self.stdout.write(f'{event.pk}  {event.title}  ({"reported" if report else "no closed report"})')
            if options['apply']:
                EventTakedown.objects.create(
                    event=event, content=get_content(event), taken_down_by=report.reviewed_by if report else None,
                    taken_down_at=report.resolved_at if report else timezone.now(),
                )
        done = 'Added' if options['apply'] else 'Found (nothing changed; add --apply to add records for)'
        self.stdout.write(self.style.SUCCESS(f'{done} {len(events)} event(s).'))
