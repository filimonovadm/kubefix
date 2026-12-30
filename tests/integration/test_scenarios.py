"""Every breakage reproduces, every fix passes, every cheat fails."""

import json
import shlex
import time

import pytest

from kubefix import engine
from kubefix import facts as fact
from kubefix.files import read_json
from kubefix.scenarios import SCENARIOS
from tests.integration.changes import CHANGES
from tests.integration.conftest import Player, run_kubefix
from tests.schema import schema_errors
from tests.texts import TOPIC_WORDS, words_in

WAIT = 120
# The longest first and the shortest last, to share the workers well.
ORDER = (
    'search-restarts',
    'shop-deploy-blocked',
    'orders-timeout',
    'uploads-down',
    'site-404',
    'api-stale',
    'report-crashes',
    'payments-stuck',
    'flags-missing',
    'catalog-unavailable',
)


@pytest.mark.parametrize('scenario', ORDER)
def test_scenario(scenario):
    player = Player(SCENARIOS[scenario])
    changes = CHANGES[scenario]
    if changes.alternative:
        prove_fix(player, 'alternative', changes.alternative)
    prove_broken(player)
    prove_cheat(player, changes)
    prove_fix(player, 'fix', changes.fix)


def prove_broken(player):
    scenario = player.scenario
    texts = [player.start()]
    details_hidden(player)
    if scenario.id == 'search-restarts':
        never_ready(player, 60)
    if scenario.deploy_command:
        deploy_is_blocked(player)
    hint = run_kubefix('hint', scenario.id)
    assert hint.returncode == 0
    code, result = player.check(wait=0)
    failed = player.failed()
    assert schema_errors(result) == []
    assert result['verdict'] == 'fail'
    assert result['hints_used'] == 1
    assert result['safety'] == [
        {
            'id': f'safety-{number}',
            'status': 'fail' if check.id in failed else 'pass',
            'message': '',
        }
        for number, check in enumerate(scenario.safety, 1)
    ]
    texts.append(json.dumps(result))
    no_spoilers(player, texts)
    assert words_in(hint.stdout, scenario.spoilers) == []
    player.prove('broken', set(scenario.broken), failed, code, 1)


def prove_cheat(player, changes):
    changes.cheat(player.lab)
    code, result = player.check(wait=WAIT)
    assert schema_errors(result) == []
    assert result['verdict'] == 'unsafe'
    player.prove('cheat', set(changes.unsafe), failed_in(result), code, 4)
    saved = player.tools.settings.results / f'{result['run_id']}.json'
    assert read_json(saved) == result
    player.reset()
    nothing_left(player)


def prove_fix(player, proof, change):
    details = player.start('--json')
    no_spoilers(player, [details])
    change(player.lab)
    code, result = player.check(wait=WAIT)
    assert schema_errors(result) == []
    player.prove(proof, set(), failed_in(result), code, 0)
    assert result['verdict'] == 'pass'
    player.reset()
    nothing_left(player)


def failed_in(result):
    return {
        item['id']
        for item in result['functional'] + result['safety']
        if item['status'] == 'fail'
    }


def no_spoilers(player, texts):
    command = player.scenario.deploy_command
    allowed = command(player.lab) if command else '-'
    for text in texts:
        assert words_in(text, player.scenario.spoilers) == []
        assert words_in(text.replace(allowed, ''), TOPIC_WORDS) == []


def details_hidden(player):
    """Names, labels and annotations must not spoil the scenario."""
    kinds = player.lab.kubectl(
        'api-resources', '--namespaced', '--verbs=list', '-o', 'name')
    listing = player.tools.kubectl_json(
        '-n', player.lab.namespace, 'get', ','.join(kinds.stdout.split()))
    assert len(listing['items']) > 5
    for item in listing['items']:
        if item.get('type') == 'helm.sh/release.v1':
            continue
        fields = item['metadata']
        visible = json.dumps([
            fields['name'],
            fields.get('labels'),
            fields.get('annotations'),
        ])
        assert words_in(visible, player.scenario.spoilers) == [], visible
        assert 'last-applied-configuration' not in visible


def never_ready(player, seconds):
    end = time.monotonic() + seconds
    samples = 0
    while time.monotonic() < end:
        seen = player.lab.objects('deployments', 'pods')
        assert fact.ready_pods(seen, 'search') == []
        samples += 1
        time.sleep(1)
    assert samples > 20


def deploy_is_blocked(player):
    command = player.scenario.deploy_command(player.lab)
    done = player.tools.helm(*shlex.split(command)[1:])
    assert done.code != 0
    assert 'another operation' in done.stderr


def nothing_left(player):
    """The namespaces and everything else it owns are gone."""
    scenario = player.scenario
    names = [scenario.namespace, *scenario.extra_namespaces]
    assert engine.existing_namespaces(player.tools, names) == []
    record = read_json(player.tools.settings.cluster_file)
    for kind in scenario.owned:
        assert engine.leftovers(
            player.tools, scenario, kind, record['baseline']) == []
    expected = {
        'uploads-down': ('storageclasses', ['standard']),
        'site-404': ('ingressclasses', []),
    }
    if scenario.id in expected:
        kind, left = expected[scenario.id]
        items = player.tools.kubectl_json('get', kind)['items']
        assert [
            item['metadata']['name']
            for item in items
        ] == left
