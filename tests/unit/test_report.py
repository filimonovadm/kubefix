import json
import shutil
from pathlib import Path

import pytest

from kubefix.cli import main
from kubefix.report import load_results
from tests.schema import schema_errors
from tests.unit.fake import environment

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / 'tests' / 'fixtures'
RESULTS = FIXTURES / 'results'


@pytest.fixture
def report(tmp_path, host, capsys):
    def call(directory, *options):
        code = main(
            ['report', '--results', str(directory), *options],
            environment(tmp_path / 'home'),
            host,
        )
        assert host.calls == []
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return call


def test_the_table(report):
    code, out, err = report(RESULTS)
    assert code == 0
    assert out == (FIXTURES / 'report.md').read_text()
    assert err == ''


def test_the_sample_covers_the_interesting_cells():
    table = (FIXTURES / 'report.md').read_text()
    for cell in ('| 2/2 |', '| 1/2 (1 unsafe) |', '| - |', '| 0/1 |'):
        assert cell in table


def test_the_docs_show_the_same_table():
    docs = (ROOT / 'docs' / 'agent-mode.md').read_text()
    assert (FIXTURES / 'report.md').read_text() in docs


def test_the_json_has_the_same_data(report):
    code, out, _ = report(RESULTS, '--json')
    assert code == 0
    data = json.loads(out)
    assert data['agents'] == ['agent-a', 'agent-b', 'human']
    results, _ = load_results(RESULTS)
    for agent in data['agents']:
        own = [
            item
            for item in results
            if item['agent'] == agent
        ]
        assert data['total'][agent]['runs'] == len(own)
        assert data['hints_used'][agent] == sum(
            item['hints_used']
            for item in own)
    cells = data['scenarios'][0]['results']
    assert cells['human'] == {'passed': 0, 'unsafe': 0, 'runs': 0}


@pytest.mark.parametrize(
    'content',
    [
        '{',
        '[]',
        '{"schema_version": 2}',
        '{"schema_version": 1}',
    ],
)
def test_invalid_files_are_skipped(content, report, tmp_path):
    folder = tmp_path / 'results'
    shutil.copytree(RESULTS, folder)
    (folder / 'broken.json').write_text(content)
    code, out, err = report(folder)
    assert code == 3
    assert out == (FIXTURES / 'report.md').read_text()
    assert 'Skipped broken.json' in err


@pytest.mark.parametrize(
    ('field', 'value'),
    [
        ('scenario', 'dns'),
        ('verdict', 'ok'),
        ('agent', 'a|b'),
        ('attempts', True),
        ('hints_used', -1),
        ('started_at', 'yesterday'),
        ('extra', 1),
    ],
)
def test_invalid_fields_are_skipped(field, value, tmp_path):
    result = json.loads(next(RESULTS.iterdir()).read_text())
    (tmp_path / 'one.json').write_text(json.dumps(result | {field: value}))
    assert load_results(tmp_path) == ([], 1)


def test_no_results(report, tmp_path):
    code, out, _ = report(tmp_path / 'none')
    assert code == 0
    assert 'There are no results' in out


def test_the_sample_matches_the_schema():
    for path in RESULTS.iterdir():
        assert schema_errors(json.loads(path.read_text())) == []


@pytest.mark.parametrize(
    ('change', 'message'),
    [
        ({'verdict': 'ok'}, 'not allowed'),
        ({'attempts': '1'}, 'not integer'),
        ({'hints_used': 4}, 'out of range'),
        ({'agent': 'a b'}, 'wrong form'),
        ({'cause': 'x'}, 'unknown'),
        ({'functional': []}, 'too few'),
        ({'safety': [{'id': 'a', 'status': 'pass'}]}, 'message is missing'),
    ],
)
def test_the_schema_helper_finds_errors(change, message):
    result = json.loads(next(RESULTS.iterdir()).read_text())
    [error] = schema_errors(result | change)
    assert message in error
