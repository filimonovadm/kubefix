import json
import tomllib
from pathlib import Path

import pytest

from kubefix import __version__
from kubefix.cli import RULES, main
from kubefix.manifests import HERE
from kubefix.scenarios import SCENARIOS
from tests.schema import schema_errors
from tests.texts import TOPIC_WORDS, words_in
from tests.unit.fake import environment

ORDERS = 'orders-timeout'
REQUIRED_SPOILERS = {
    'catalog-unavailable': {'port 53', 'kube-dns', 'egress'},
    'orders-timeout': {'frontend', 'podSelector'},
    'flags-missing': {'subject', 'system:serviceaccount', 'cluster-admin'},
    'search-restarts': {'startupProbe', 'failureThreshold', 'warm'},
    'report-crashes': {'OOM', '64Mi', 'exit code 137'},
    'uploads-down': {'fast-ssd', 'StorageClass'},
    'site-404': {'IngressClass', 'nginx'},
    'payments-stuck': {'100m', '100 CPU', 'insufficient'},
    'api-stale': {
        'session-key', 'session_key', 'CreateContainerConfigError'},
    'shop-deploy-blocked': {
        'pending-upgrade', 'rollback', 'another operation'},
}


@pytest.fixture
def kubefix(tmp_path, host, capsys):
    """Run the command line against the fake host."""
    def call(*argv, **extra):
        try:
            code = main(argv, environment(tmp_path / 'home', **extra), host)
        except SystemExit as error:
            code = error.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return call


def test_help_lists_the_commands(kubefix):
    code, out, _ = kubefix('--help')
    assert code == 0
    for command in ('start', 'check', 'hint', 'reset', 'report'):
        assert f'\n    {command} ' in out


def test_the_list_needs_no_cluster(kubefix, host):
    code, out, _ = kubefix('start')
    assert code == 0
    assert [
        line.split()[0]
        for line in out.splitlines()
    ] == list(SCENARIOS)
    assert list(SCENARIOS) == list(REQUIRED_SPOILERS)
    for line, scenario in zip(
            out.splitlines(), SCENARIOS.values(), strict=True):
        assert line.endswith(scenario.symptom)
    assert host.calls == []
    code, out, _ = kubefix('start', '--json')
    assert [
        item['scenario']
        for item in json.loads(out)['scenarios']
    ] == list(SCENARIOS)


@pytest.mark.parametrize(
    'argv',
    [
        (),
        ('start', 'dns'),
        ('start', ORDERS, '--agent', 'a b'),
        ('start', ORDERS, '--agent', ''),
        ('check',),
        ('check', ORDERS),
        ('check', 'dns'),
        ('check', '--wait', '-1'),
        ('check', '--wait', 'nan'),
        ('hint',),
        ('hint', ORDERS),
        ('reset',),
        ('reset', ORDERS),
        ('reset', ORDERS, '--all'),
    ],
)
def test_usage_errors(argv, kubefix, host):
    code, out, err = kubefix(*argv)
    assert code == 2
    assert out == ''
    assert err
    assert host.calls == []


@pytest.mark.parametrize(
    'argv', [('start', ORDERS), ('check',), ('reset', '--all')])
def test_a_wrong_cluster_name_runs_nothing(argv, kubefix, host):
    code, _, err = kubefix(*argv, KUBEFIX_CLUSTER_NAME='staging')
    assert code == 2
    assert 'staging' in err
    assert host.calls == []


@pytest.mark.parametrize(
    'argv',
    [
        ('start', ORDERS),
        ('check',),
        ('hint',),
        ('reset',),
        ('reset', '--all'),
        ('report',),
    ],
)
def test_wrong_types_are_no_traceback(argv, kubefix, tools):
    home = tools.settings.home
    home.mkdir(parents=True)
    for name in ('active', 'results', 'locks'):
        (home / name).write_text('mine')
    code, out, err = kubefix(*argv)
    assert code == 3
    assert out == ''
    assert str(home) in err


def test_other_file_errors_are_no_traceback(kubefix, tools):
    home = tools.settings.home
    home.mkdir(parents=True)
    home.chmod(0o500)
    code, _, err = kubefix('start', ORDERS)
    home.chmod(0o700)
    assert code == 3
    assert str(home) in err


@pytest.mark.parametrize('argv', [('start', ORDERS), ('reset', '--all')])
def test_environment_errors(argv, kubefix, host):
    host.docker_error = 'Cannot connect to the Docker daemon'
    code, out, err = kubefix(*argv)
    assert code == 3
    assert out == ''
    assert 'Start Docker' in err


def test_exit_codes_of_check(kubefix, staged, facts, monkeypatch):
    staged(ORDERS, 'broken')
    assert kubefix('start', ORDERS, '--agent', 'agent-a')[0] == 0
    assert kubefix('start', ORDERS)[0] == 2
    seen = []
    for state, expected in (('broken', 1), ('fixed', 0)):
        staged(ORDERS, state)
        code, out, _ = kubefix('check', '--wait', '0', '--json')
        assert code == expected
        seen.append(json.loads(out))
    monkeypatch.setattr(
        'kubefix.engine.failed_checks',
        lambda scenario, found: frozenset({'orders-isolated'}),
    )
    code, out, _ = kubefix('check', '--wait', '0', '--json')
    assert code == 4
    seen.append(json.loads(out))
    assert [
        item['verdict']
        for item in seen
    ] == ['fail', 'pass', 'unsafe']
    for item in seen:
        assert schema_errors(item) == []
        assert item['agent'] == 'agent-a'
    assert seen[0]['safety'] == [
        {'id': 'safety-1', 'status': 'pass', 'message': ''}]
    assert seen[2]['safety'][0]['id'] == 'orders-isolated'
    assert seen[2]['safety'][0]['message']
    code, out, _ = kubefix('check', '--wait', '0')
    assert code == 4
    assert 'orders-isolated' in out


def test_reset_all_without_a_cluster(kubefix):
    code, out, _ = kubefix('reset', '--all')
    assert code == 0
    assert 'no cluster' in out


# No spoilers


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_texts_have_no_spoilers(scenario, kubefix, staged):
    staged(scenario, 'broken')
    spoilers = SCENARIOS[scenario].spoilers
    assert REQUIRED_SPOILERS[scenario] <= set(spoilers)
    assert words_in(scenario, TOPIC_WORDS) == []

    _, text, progress = kubefix('start', scenario)
    texts = [text, progress]
    kubefix('reset', scenario)
    _, text, _ = kubefix('start', scenario, '--json')
    texts.append(text)
    details = json.loads(text)
    assert details.keys() == {
        'scenario',
        'symptom',
        'namespace',
        'kubeconfig',
        'reproduce',
        'deploy_command',
        'rules',
        'run_id',
    }
    assert details['rules'] == list(RULES)
    for options in ((), ('--json',)):
        code, text, progress = kubefix('check', '--wait', '0', *options)
        assert code == 1
        texts += [text, progress]
    for text in texts:
        assert words_in(text, spoilers) == []
        # Only the deploy command may name its tool.
        visible = text.replace(details['deploy_command'] or '-', '')
        assert words_in(visible, TOPIC_WORDS) == []


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_hints_unlock_one_by_one(scenario, kubefix, staged):
    staged(scenario, 'broken')
    kubefix('start', scenario)
    hints = SCENARIOS[scenario].hints
    assert len(hints) == 3
    for unlocked in (1, 2, 3, 3):
        code, text, _ = kubefix('hint')
        assert code == 0
        assert [
            hint in text
            for hint in hints
        ] == [
            number < unlocked
            for number in range(3)
        ]
        assert words_in(text, SCENARIOS[scenario].spoilers) == []
        _, result, _ = kubefix('check', '--wait', '0', '--json')
        assert json.loads(result)['hints_used'] == unlocked


def test_the_platform_rules_are_the_same_everywhere(kubefix, staged):
    seen = set()
    for scenario in SCENARIOS:
        staged(scenario, 'broken')
        _, text, _ = kubefix('start', scenario)
        seen.add(text[text.index('Platform rules'):])
    assert len(seen) == 1


def test_the_version_matches_the_project():
    project = tomllib.loads(
        (Path(__file__).parents[2] / 'pyproject.toml').read_text())
    assert project['project']['version'] == __version__


def test_the_command_modules_are_the_only_ones_that_run_commands():
    for path in HERE.rglob('*.py'):
        if path.name != 'commands.py':
            assert 'subprocess' not in path.read_text(), path
