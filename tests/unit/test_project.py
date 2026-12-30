"""Pins and promises that a review could miss."""

import re
import tomllib
from pathlib import Path

import pytest

from kubefix import images
from kubefix.manifests import HERE, app_code, deployment
from kubefix.scenarios import SCENARIOS
from scripts.lint import lint_python, text_files
from tests.integration.changes import CHANGES
from tests.integration.test_scenarios import ORDER

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / '.github' / 'workflows' / 'ci.yml'
IMAGE = re.compile(r'^\s*image: *(\S+)$', re.MULTILINE)
DIGEST = re.compile(r'[a-z/]+:v?[0-9][a-z0-9.-]*@sha256:[0-9a-f]{64}')


def test_every_image_is_pinned():
    for image in (images.NODE, images.PYTHON, images.TRAEFIK):
        assert DIGEST.fullmatch(image)
    chart = (HERE / 'charts' / 'shop' / 'values.yaml').read_text()
    assert IMAGE.findall(chart) == [images.PYTHON]
    edge = (HERE / 'static' / 'edge.yaml').read_text()
    assert IMAGE.findall(edge) == [images.TRAEFIK]
    container = deployment('web')['spec']['template']['spec']['containers'][0]
    assert container['image'] == images.PYTHON


def test_the_app_handles_sigterm_before_any_other_work():
    code = app_code()['data']['server.py']
    assert code.index('signal.signal(') < code.index('import hashlib')


def test_the_integration_suite_plays_all_scenarios():
    assert set(ORDER) == set(SCENARIOS) == set(CHANGES)
    proofs = 3 * len(CHANGES) + sum(
        changes.alternative is not None
        for changes in CHANGES.values())
    assert proofs == 34


def test_the_workflow_is_strict():
    text = WORKFLOW.read_text()
    actions = re.findall(r'uses: *(\S+)', text)
    assert actions
    for action in actions:
        assert re.fullmatch(r'[\w./-]+@[0-9a-f]{40}', action)
    for word in ('continue-on-error', 'retry', 'rerun', '--deselect', 'if: f'):
        assert word not in text
    for command in (
        'uv sync --locked',
        'uv run python scripts/lint.py',
        'uv run pytest tests/unit',
        'uv run pytest tests/integration -n 6',
    ):
        assert command in text
    assert 'contents: read' in text


def test_the_project_has_no_runtime_dependencies():
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    assert project['project']['dependencies'] == []
    names = [
        re.match(r'[a-z-]+', item)[0]
        for item in project['dependency-groups']['dev']
    ]
    assert names == ['pytest', 'pytest-xdist']
    assert project['tool'].keys() == {'pytest'}


def test_public_files_are_in_english():
    for path in text_files():
        assert not re.search('[\u0400-\u04ff]', path.read_text()), path


@pytest.mark.parametrize(
    ('source', 'message'),
    [
        ('x = "a"\n', 'single quotes'),
        ('import os\n', 'not used'),
        (f'x = {'1' * 80}\n', 'line has'),
        (f'# {'a' * 75}\n', 'comment ends'),
        (f'"""{'a' * 72}"""\n', 'line has'),
        ("log.info(f'{x}')\n", 'as arguments'),
        ("x = '\\d'\n", 'invalid escape'),
        ('x = (\n', 'was never closed'),
        ('x = [row for row in y]\n', 'one part'),
        ('x = [a for a in y if a]\n', 'one part'),
        ('x = {a: b for a, b in y}\n', 'one part'),
        ('x = [a for b in y for a in b]\n', 'one part'),
        ('x = [\n    row for row in y\n]\n', 'one part'),
        ('x = [row\n    for row in y\n]\n', 'one part'),
        ('x = [\n    row\n    for row in y if row\n]\n', 'one part'),
        ('x = {\n    a: 1\n    for b in y for a in b\n}\n', 'one part'),
        ("x = f'{[row for row in y]}'\n", 'one part'),
    ],
)
def test_lint_finds(source, message):
    [(_, problem)] = lint_python(source)
    assert message in problem


@pytest.mark.parametrize(
    'source',
    [
        '"""A docstring."""\n',
        'x = "it\'s"\n',
        "import os\n\nprint(os.name, f'{1}')\n",
        "log.info('Loaded %s', 1)\n",
        'x = [a for a in y]\n',
        'x = {a: 1 for a in y}\n',
        'x = sum(a for a in y)\n',
        'x = [\n    row\n    for row in y\n    if (\n        row)\n]\n',
        'x = any(\n    (a, b)\n    for a, b in y)\n',
        'x = {\n    a: [b for b in a]\n    for a in y\n}\n',
    ],
)
def test_lint_accepts(source):
    assert lint_python(source) == []
