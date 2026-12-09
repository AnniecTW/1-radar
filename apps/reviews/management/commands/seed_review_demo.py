"""Add demo reviews to events that already ended (from seed_profile_demo and the host demo), so My Events,
host analytics, event pages and the home carousel have ratings to show.

  python manage.py seed_review_demo --confirm          # add or refresh (safe to re-run)
  python manage.py seed_review_demo --remove --confirm # delete the reviewer accounts and everything they did

It never moves an event's dates. Reviewers follow the review rules: for RSVP events they RSVP Going and
are checked in; for drop-in events they mark Interested (one says "I went" without an RSVP, which campus
members may do). Removing the reviewer accounts removes their RSVPs, check-ins and reviews.
"""
import random
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Profile, User
from apps.attendance.models import CheckIn
from apps.events.models import Event
from apps.reviews.models import EventReview
from apps.rsvps.models import RSVP, TrafficSource

REVIEWER_EMAIL = 'review-demo-{number}@demo.example.edu'
REVIEWER_NAMES = ['Hannah Ortiz', 'Kevin Zhao', 'Priya Shah', 'Daniel Kim', 'Leila Ahmadi', 'Tyler Reed',
                  'Mei Tanaka', 'Samuel Okafor']

# Event slug -> (rating, comment) pairs. Events left out keep their "No reviews yet" placeholder.
REVIEWS = {
    'demo-build-with-llms': [
        (5, 'This workshop was amazing. Super beginner friendly and the mentors were really helpful.'),
        (4, 'Well organized and hands-on. The examples covered both the basics and real use cases.'),
        (5, 'Great atmosphere. I met people to build a side project with.'),
        (5, ''),
        (4, 'Learned a ton. Would love a part two on deploying what we built.'),
        (3, 'Good content, but it ran 20 minutes over.'),
    ],
    'demo-food-truck-social': [
        (5, 'So many trucks and the lines moved fast. The tacos were the best.'),
        (4, 'Fun vibe on the Quad. A few more tables would help.'),
        (4, ''),
    ],
    'demo-resume-review': [
        (5, 'The advisor rewrote my bullet points with me. My resume is so much stronger now.'),
        (4, 'Helpful and quick. Bring a printed copy, it makes it easier.'),
        (4, 'Got good feedback on my project section.'),
        (3, 'Useful, but I waited about 30 minutes.'),
    ],
    'demo-python-study-jam': [
        (5, 'Quiet room, good snacks, and someone helped me debug my recursion homework.'),
        (4, 'Nice way to get through a problem set with other people.'),
        (4, ''),
    ],
    'demo-creek-cleanup': [
        (5, 'We filled 12 bags. Gloves and grabbers were provided, very well run.'),
        (4, 'Good group and nice weather. Wear boots, it gets muddy.'),
    ],
    'robot-night': [
        (5, 'Watching the robots battle was so much fun. Come early for a good spot.'),
        (4, 'Cool demos from the robotics club. Wish it lasted longer.'),
        (4, 'Great for meeting people into hardware.'),
    ],
    'demo-open-mic-fall': [
        (5, 'Such a supportive crowd. I performed for the first time and felt welcome.'),
        (5, 'Talented people and a cozy room.'),
        (4, 'Loved it. The sign-up list filled up quickly, so arrive early.'),
        (4, ''),
    ],
    'demo-park-cleanup': [
        (4, 'Satisfying morning. Coffee afterwards was a nice touch.'),
    ],
}


class Command(BaseCommand):
    help = 'Add demo reviews (with check-ins) to past demo events (requires --confirm). Use --remove to undo.'

    def add_arguments(self, parser):
        parser.add_argument('--confirm', action='store_true', help='Confirm writing to the configured database.')
        parser.add_argument('--remove', action='store_true', help='Delete the reviewer accounts and their activity.')

    def handle(self, *args, **options):
        if not options['confirm']:
            raise CommandError('This writes to the configured database. Re-run with --confirm.')
        with transaction.atomic():
            if options['remove']:
                removed = User.objects.filter(email__startswith='review-demo-', email__endswith='@demo.example.edu').delete()[0]
                self.stdout.write(self.style.SUCCESS(f'Removed {removed} records.'))
            else:
                self.seed()

    def seed(self):
        rng = random.Random(490)
        reviewers = [self.get_reviewer(number, name) for number, name in enumerate(REVIEWER_NAMES, 1)]
        added = 0
        for slug, reviews in REVIEWS.items():
            event = Event.objects.filter(slug=slug, deleted_at__isnull=True).first()
            if event is None or event.end_at is None or event.status != Event.Status.PUBLISHED:
                self.stdout.write(self.style.WARNING(f'Skipped {slug}: not found or not published.'))
                continue
            if event.end_at > timezone.now():
                self.stdout.write(self.style.WARNING(f'Skipped {slug}: it hasn\'t ended yet.'))
                continue
            people = reviewers[:len(reviews)]
            if event.rsvp_required and event.capacity is not None:
                going = RSVP.objects.filter(event=event, status=RSVP.Status.GOING).exclude(user__in=people).count()
                if going + len(people) > event.capacity:
                    self.stdout.write(self.style.WARNING(f'Skipped {slug}: not enough capacity for the reviewers.'))
                    continue
            for index, (person, (rating, comment)) in enumerate(zip(people, reviews)):
                self.record_attendance(event, person, rng, drop_in_without_rsvp=index == len(people) - 1)
                review, _ = EventReview.objects.update_or_create(
                    event=event, user=person, defaults={'rating': rating, 'comment': comment})
                EventReview.objects.filter(pk=review.pk).update(
                    created_at=event.end_at + timedelta(hours=rng.randint(1, 48)))
                added += 1
        self.stdout.write(self.style.SUCCESS(f'Saved {added} reviews on {len(REVIEWS)} events.'))

    def get_reviewer(self, number: int, name: str) -> User:
        email = REVIEWER_EMAIL.format(number=number)
        user, created = User.objects.get_or_create(
            email=email, defaults={'username': email.split('@')[0], 'is_email_verified': True,
                                   'is_campus_verified': True, 'onboarding_completed': True})
        if created:
            user.set_unusable_password()  # demo accounts nobody can sign in to
            user.save(update_fields=['password'])
        first, last = name.split()
        User.objects.filter(pk=user.pk).update(first_name=first, last_name=last)
        Profile.objects.update_or_create(user=user, defaults={'display_name': name})
        return user

    def record_attendance(self, event: Event, user: User, rng: random.Random, drop_in_without_rsvp: bool) -> None:
        if event.rsvp_required:
            RSVP.objects.update_or_create(
                event=event, user=user, defaults={'status': RSVP.Status.GOING, 'source': TrafficSource.DIRECT})
            checkin, _ = CheckIn.objects.get_or_create(
                event=event, user=user, defaults={'method': CheckIn.Method.HOST_SCAN, 'checked_in_by': event.host_user})
            CheckIn.objects.filter(pk=checkin.pk).update(
                checked_in_at=event.start_at + timedelta(minutes=rng.randint(0, 30)))
        elif not drop_in_without_rsvp:
            RSVP.objects.update_or_create(
                event=event, user=user, defaults={'status': RSVP.Status.INTERESTED, 'source': TrafficSource.DIRECT})
