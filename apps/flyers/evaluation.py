"""Offline evaluation of Snap-a-Flyer's parsing code (no vision model, no network, no database).

Every case in eval_data/parsing_cases.json gives an input and the expected (target) result: a time range,
a date, a model answer, a whole answer turned into form values, or an image. The vision model is never
called: answers are either real Moondream answers recorded on Nov 15 2026 or hand-written inputs, so the
same cases give the same scores on every run. This measures the code after the model, not how well the
model reads flyers (that needs live calls on real flyers and is evaluated separately).

A review flag is derived from the confidence the same way build_form_values does it:
0 → "missing" (red), below 0.8 → "check" (amber), otherwise "ok".
"""
import importlib.util
import io
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

EVAL_DATA = Path(__file__).resolve().parent / 'eval_data'
CASES_FILE = EVAL_DATA / 'parsing_cases.json'
BASELINE_FILE = EVAL_DATA / 'parsing_baseline.json'

VENUES = [
    SimpleNamespace(pk=1, name='Siebel Center for Computer Science', aliases=[], building_code=None, location=None),
    SimpleNamespace(pk=2, name='Siebel Center for Design', aliases=[], building_code=None, location=None),
    SimpleNamespace(pk=3, name='Activities and Recreation Center (ARC)', aliases=[], building_code=None, location=None),
    SimpleNamespace(pk=4, name='Illini Union', aliases=['The Union'], building_code=None, location=None),
    SimpleNamespace(pk=5, name='State Farm Center', aliases=[], building_code=None, location=None),
]
INTERESTS = [SimpleNamespace(pk=i, name=name, slug=name.lower()) for i, name in enumerate(
    ['Tech', 'Career', 'Food', 'Music', 'Sports'], start=1)] + [SimpleNamespace(pk=9, name='Activism', slug='activism')]
HANDLED_ERRORS = {'ExtractionError', 'FlyerImageError'}


def load_extraction(path=None):
    """The extraction module to evaluate: Radar's own, or another copy of extraction.py (e.g. an older commit)."""
    if path is None:
        from apps.flyers import extraction
        return extraction
    spec = importlib.util.spec_from_file_location('flyer_extraction_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _flag(confidence):
    return 'missing' if not confidence else ('check' if confidence < 0.8 else 'ok')


def _hhmm(value):
    return value.strftime('%H:%M') if value else None


def _outcome(exc):
    name = type(exc).__name__
    return name if name in HANDLED_ERRORS else f'CRASH:{name}'


def _image(spec):
    """Build the test image in memory. The oversized ones are 1-bit PNGs: a few KB on disk, huge once decoded."""
    from PIL import Image

    if spec['make'] == 'bytes':
        return io.BytesIO(b'%PDF-1.7 not an image')
    size, buffer = tuple(spec['size']), io.BytesIO()
    if spec['make'] == 'jpeg':
        Image.new('RGB', size, (200, 120, 40)).save(buffer, 'JPEG', quality=90)
    elif spec['make'] == 'png_rgba':
        Image.new('RGBA', size, (10, 20, 30, 128)).save(buffer, 'PNG')
    elif spec['make'] == 'png_rgb':
        Image.new('RGB', size, 'white').save(buffer, 'PNG')
    elif spec['make'] == 'gif':
        Image.new('P', size).save(buffer, 'GIF')
    elif spec['make'] == 'png_1bit':
        Image.new('1', size, 0).save(buffer, 'PNG')
    else:
        raise ValueError(f"Unknown image kind {spec['make']!r}")
    buffer.seek(0)
    return buffer


def _row(case, kind, shown_input, expected, actual, values_ok, flags_ok, crash):
    return {
        'id': case['id'], 'kind': kind, 'group': case['group'], 'input': shown_input,
        'expected': expected, 'actual': actual, 'values_ok': values_ok, 'flags_ok': flags_ok, 'crash': crash,
        'passed': all(values_ok) and all(flags_ok) and not crash,
    }


def evaluate(cases, extraction, include_images=True):
    """Run every case and return one row per case."""
    reference_day = date.fromisoformat(cases['reference_today'])
    rows = []

    for case in cases['time']:
        crash, actual = None, None
        try:
            start, end, start_conf, end_conf = extraction.parse_flyer_times(case['start'], case['end'])
            actual = [_hhmm(start), _hhmm(end), _flag(start_conf) if start else 'missing',
                      _flag(end_conf) if end else 'missing']
        except Exception as exc:  # recorded as a crash in the report, never swallowed silently
            crash = _outcome(exc)
        expected = case['expect']
        rows.append(_row(case, 'time', f"{case['start']!r} / {case['end']!r}", expected, actual or crash,
                         [bool(actual) and actual[i] == expected[i] for i in (0, 1)],
                         [bool(actual) and actual[i] == expected[i] for i in (2, 3)], crash))

    for case in cases['date']:
        today = date.fromisoformat(case.get('today', cases['reference_today']))
        crash, actual = None, None
        try:
            day, confidence = extraction.parse_flyer_date(case['text'], today)
            actual = [day.isoformat() if day else None, _flag(confidence) if day else 'missing']
        except Exception as exc:
            crash = _outcome(exc)
        expected = case['expect']
        rows.append(_row(case, 'date', f"{case['text']!r} (today {today})", expected, actual or crash,
                         [bool(actual) and actual[0] == expected[0]], [bool(actual) and actual[1] == expected[1]], crash))

    for case in cases['answer']:
        try:
            extraction.parse_answer(case['text'])
            got = 'parsed'
        except Exception as exc:
            got = _outcome(exc)
        rows.append(_row(case, 'answer', case['text'][:40].replace('\n', ' '), case['expect'], got,
                         [got == case['expect']], [], got if got.startswith('CRASH') else None))

    for case in cases['form']:
        today = date.fromisoformat(case.get('today', cases['reference_today']))
        crash, values, review = None, {}, {}
        try:
            values, _, review = extraction.build_form_values(
                extraction.parse_answer(case['answer']), today=today, interests=INTERESTS, venues=VENUES,
                organizations=[],
            )
        except Exception as exc:
            crash = _outcome(exc)
        actual, values_ok, flags_ok = {}, [], []
        for field, (expected_value, expected_flag) in case['expect'].items():
            got_value, got_flag = values.get(field), review.get(field, 'ok')
            actual[field] = [got_value, got_flag]
            values_ok.append(not crash and got_value == expected_value)
            if expected_flag is not None:
                flags_ok.append(not crash and got_flag == expected_flag)
        rows.append(_row(case, 'form', case['id'], case['expect'], crash or actual, values_ok, flags_ok, crash))

    if include_images:
        for case in cases['image']:
            try:
                output = extraction.prepare_image(_image(case))
                from PIL import Image
                got = 'ok' if max(Image.open(io.BytesIO(output)).size) <= 1600 else 'too big'
            except Exception as exc:
                got = _outcome(exc)
            rows.append(_row(case, 'image', f"{case['make']} {case.get('size', '')}".strip(), case['expect'], got,
                             [got == case['expect']], [], got if got.startswith('CRASH') else None))
    return rows


def summarize(rows):
    values = [ok for row in rows for ok in row['values_ok']]
    flags = [ok for row in rows for ok in row['flags_ok']]
    groups = {}
    for row in rows:
        passed, total = groups.get(row['group'], (0, 0))
        groups[row['group']] = (passed + row['passed'], total + 1)
    return {
        'cases': len(rows),
        'passed': sum(row['passed'] for row in rows),
        'values_correct': [sum(values), len(values)],
        'flags_correct': [sum(flags), len(flags)],
        'crashes': sum(bool(row['crash']) for row in rows),
        'groups': {group: list(counts) for group, counts in groups.items()},
    }


def run_evaluation(extraction_file=None, include_images=True):
    cases = json.loads(CASES_FILE.read_text())
    rows = evaluate(cases, load_extraction(extraction_file), include_images=include_images)
    return {'summary': summarize(rows), 'rows': rows}


def compare(rows, baseline_rows):
    """Cases that started passing and cases that stopped passing, by id."""
    before = {row['id']: row['passed'] for row in baseline_rows}
    fixed = [row['id'] for row in rows if row['passed'] and before.get(row['id']) is False]
    regressed = [row['id'] for row in rows if not row['passed'] and before.get(row['id'])]
    return fixed, regressed
