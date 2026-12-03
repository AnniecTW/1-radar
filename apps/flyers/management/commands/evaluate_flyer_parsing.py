"""Score Snap-a-Flyer's parsing code on fixed cases (apps/flyers/eval_data/parsing_cases.json).

Offline and deterministic: no vision model call, no network, nothing read from or written to the database.
It measures the code that turns the model's answer into form values (dates, times, review flags) and the
image checks, not how well the model reads real flyers.

    python manage.py evaluate_flyer_parsing                  # score the current code, compare with the baseline
    python manage.py evaluate_flyer_parsing --cases          # also list every case
    python manage.py evaluate_flyer_parsing --extraction-file old/extraction.py --save-baseline --label 9965d0e
"""
import json

from django.core.management.base import BaseCommand, CommandError

from apps.flyers.evaluation import BASELINE_FILE, compare, run_evaluation


def _share(pair):
    right, total = pair
    return f'{right}/{total} ({100 * right / total:.0f}%)' if total else '–'


class Command(BaseCommand):
    help = 'Score the Snap-a-Flyer parsing code on fixed offline cases (no model calls, no database).'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--extraction-file', help='Evaluate this copy of extraction.py instead of the current one.')
        parser.add_argument('--save-baseline', action='store_true',
                            help=f'Save the results as the baseline ({BASELINE_FILE.name}).')
        parser.add_argument('--label', default='', help='A label saved with --save-baseline, e.g. a commit id.')
        parser.add_argument('--no-images', action='store_true', help='Skip the image cases (they take a few seconds).')
        parser.add_argument('--cases', action='store_true', help='List every case, not only the failures.')

    def handle(self, *args, **options):
        report = run_evaluation(options['extraction_file'], include_images=not options['no_images'])
        out, summary = self.stdout.write, report['summary']
        out(f"{summary['cases']} offline parsing cases (no model calls)\n")
        out(f"Cases passed           {_share([summary['passed'], summary['cases']])}")
        out(f"Field values correct   {_share(summary['values_correct'])}")
        out(f"Review flags correct   {_share(summary['flags_correct'])}")
        out(f"Unhandled crashes      {_share([summary['crashes'], summary['cases']])}\n")
        for group, pair in summary['groups'].items():
            out(f'  {group:<16}{_share(pair)}')

        rows = report['rows'] if options['cases'] else [row for row in report['rows'] if not row['passed']]
        if rows:
            out('\nAll cases:' if options['cases'] else '\nFailing cases:')
        for row in rows:
            mark = 'pass' if row['passed'] else 'FAIL'
            out(f"  {mark} {row['id']:<4} {row['input'][:44]:<44} expected {row['expected']}  got {row['actual']}")

        if options['save_baseline']:
            if not options['label']:
                raise CommandError('Give the baseline a --label, such as the commit it was measured on.')
            BASELINE_FILE.write_text(json.dumps({'label': options['label'], **report}, indent=1) + '\n')
            out(f'\nSaved as the baseline ({options["label"]}).')
        elif BASELINE_FILE.exists():
            baseline = json.loads(BASELINE_FILE.read_text())
            fixed, regressed = compare(report['rows'], baseline['rows'])
            before = baseline['summary']
            out(f"\nCompared with the baseline ({baseline['label']}): "
                f"{before['passed']}/{before['cases']} → {summary['passed']}/{summary['cases']} cases passed, "
                f"{before['crashes']} → {summary['crashes']} crashes")
            out(f"  Now passing: {', '.join(fixed) or 'none'}")
            out(f"  No longer passing: {', '.join(regressed) or 'none'}")
