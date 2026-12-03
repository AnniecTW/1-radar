"""Check images and text with Azure AI Content Safety and print the verdicts. Saves nothing.

Needs AZURE_CONTENT_SAFETY_ENDPOINT and AZURE_CONTENT_SAFETY_KEY. Each image or text is one Azure call:

    python manage.py check_content_safety "../Demo flyers/flyer-boba-build-night.png" --text "Boba & Build Night"
"""
from django.core.management.base import BaseCommand, CommandError

from apps.ai import moderation


class Command(BaseCommand):
    help = 'Check images and text with Azure AI Content Safety and print the verdicts (saves nothing).'

    def add_arguments(self, parser):
        parser.add_argument('paths', nargs='*', help='Image files to check.')
        parser.add_argument('--text', action='append', default=[], help='Text to check (repeatable).')

    def handle(self, *args, **options):
        if not moderation.is_enabled():
            raise CommandError('Content Safety is not configured: set AZURE_CONTENT_SAFETY_ENDPOINT and '
                               'AZURE_CONTENT_SAFETY_KEY for this command.')
        if not options['paths'] and not options['text']:
            raise CommandError('Give at least one image path or --text.')
        for path in options['paths']:
            try:
                with open(path, 'rb') as handle:
                    verdict = moderation.check_image(handle.read())
            except OSError as exc:
                raise CommandError(f"Can't open {path}: {exc}") from None
            self._show(path, verdict)
        for text in options['text']:
            self._show(f'text: {text[:60]}', moderation.check_text(text))

    def _show(self, label, verdict):
        detail = f" ({', '.join(verdict.categories)})" if verdict.categories else ''
        style = self.style.ERROR if verdict.blocked else (self.style.WARNING if verdict.unavailable else str)
        self.stdout.write(f'{label}: ' + style(f'{verdict.status}{detail}'))
