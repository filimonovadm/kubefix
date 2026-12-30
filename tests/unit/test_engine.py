import pytest

from kubefix import engine
from kubefix.commands import Completed
from kubefix.errors import EnvironmentProblem, UsageError
from kubefix.files import read_json
from kubefix.scenarios import SCENARIOS

ORDERS = 'orders-timeout'


def test_start_records_an_active_run(tools, host, staged):
    staged(ORDERS, 'broken')
    run = engine.start(tools, ORDERS, 'agent-a')
    assert engine.active_run(tools, ORDERS) == run
    assert run.agent == 'agent-a'
    assert f'kubefix-{ORDERS}' in host.objects['namespaces']
    with pytest.raises(UsageError, match='already active'):
        engine.start(tools, ORDERS, 'agent-a')


def test_the_active_run_does_not_describe_the_cause(tools, staged):
    staged('shop-deploy-blocked', 'broken')
    engine.start(tools, 'shop-deploy-blocked', 'human')
    path = engine.active_file(tools, 'shop-deploy-blocked')
    assert read_json(path).keys() == {
        'scenario',
        'run_id',
        'agent',
        'started_at',
        'attempts',
        'hints_used',
        'recorded',
    }
    assert read_json(path)['recorded'].keys() == {'first-revision'}


@pytest.mark.parametrize('state', ['fixed', 'unproven'])
def test_start_gives_up(state, tools, host, staged, short_limit):
    """Neither a working app nor an unproven cause is a success."""
    if state == 'fixed':
        staged(ORDERS, 'fixed')
    else:
        staged(ORDERS, 'broken', marker=lambda facts: False)
    with pytest.raises(EnvironmentProblem, match='reset --all') as error:
        engine.start(tools, ORDERS, 'human')
    assert error.value.exit_code == 3
    assert 'removed everything' in str(error.value)
    assert engine.active_run(tools, ORDERS) is None
    assert f'kubefix-{ORDERS}' not in host.objects['namespaces']
    assert host.containers, 'the cluster is kept'


def test_start_gives_up_when_a_deployment_fails(
        tools, host, staged, short_limit):
    def refuse(lab):
        lab.tools.must(Completed(1, stderr='networkpolicies are invalid'))

    staged(ORDERS, 'broken', deploy=refuse)
    with pytest.raises(EnvironmentProblem) as error:
        engine.start(tools, ORDERS, 'human')
    assert 'networkpolicies' not in str(error.value)
    details = tools.settings.home / 'last-error.txt'
    assert 'networkpolicies are invalid' in details.read_text()


def test_start_removes_leftovers_of_a_killed_run(tools, host, staged):
    staged('uploads-down', 'broken')
    engine.start(tools, 'uploads-down', 'human')
    engine.active_file(tools, 'uploads-down').unlink()
    host.add('storageclasses', 'fast-ssd')
    host.calls.clear()
    engine.start(tools, 'uploads-down', 'human')
    assert host.called('delete', 'namespace', 'kubefix-uploads-down')
    assert 'fast-ssd' not in host.objects['storageclasses']


def test_reset_removes_only_what_the_scenario_owns(tools, host, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    host.add('storageclasses', 'fast-ssd')
    host.add('ingressclasses', 'nginx')
    host.add('namespaces', 'kubefix-uploads-down')
    engine.reset(tools, ORDERS)
    assert f'kubefix-{ORDERS}' not in host.objects['namespaces']
    assert 'kubefix-uploads-down' in host.objects['namespaces']
    assert 'fast-ssd' in host.objects['storageclasses']
    assert 'nginx' in host.objects['ingressclasses']
    assert engine.active_run(tools, ORDERS) is None


def test_reset_of_uploads_keeps_the_baseline(
        tools, host, staged, monkeypatch):
    # Do not wait for a provisioner that does not exist here.
    monkeypatch.setattr(engine, 'VOLUME_GRACE', 0)
    staged('uploads-down', 'broken')
    engine.start(tools, 'uploads-down', 'human')
    host.add('storageclasses', 'fast-ssd')
    host.add(
        'persistentvolumes',
        'mine',
        spec={'claimRef': {'namespace': 'kubefix-uploads-down'}},
    )
    host.add(
        'persistentvolumes', 'other', spec={'claimRef': {'namespace': 'x'}})
    engine.reset(tools, None)
    assert list(host.objects['storageclasses']) == ['standard']
    assert list(host.objects['persistentvolumes']) == ['other']


def test_reset_of_flags_removes_its_bindings(tools, host, staged):
    staged('flags-missing', 'broken')
    engine.start(tools, 'flags-missing', 'human')
    for name, namespace in (('a', 'kubefix-flags-missing'), ('b', 'other')):
        host.add(
            'clusterrolebindings', name, subjects=[{'namespace': namespace}])
    host.add('clusterrolebindings', 'c')
    engine.reset(tools, 'flags-missing')
    assert list(host.objects['clusterrolebindings']) == [
        'cluster-admin', 'b', 'c']


def test_reset_all_keeps_the_results(tools, host, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    document = engine.check(tools, None, 0)
    assert engine.reset_all(tools)
    assert host.containers == []
    assert engine.active_run(tools, ORDERS) is None
    saved = tools.settings.results / f'{document['run_id']}.json'
    assert read_json(saved) == document
    assert not engine.reset_all(tools)


def test_check_counts_attempts_and_replaces_the_result(tools, staged, facts):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    assert engine.check(tools, ORDERS, 0)['verdict'] == 'fail'
    staged(ORDERS, 'fixed')
    document = engine.check(tools, ORDERS, 0)
    assert document['verdict'] == 'pass'
    assert document['attempts'] == 2
    assert len(list(tools.settings.results.iterdir())) == 1


def test_check_polls_until_the_checks_pass(tools, staged, monkeypatch):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    answers = [{'order-history'}, {'orders-isolated'}, set()]
    monkeypatch.setattr(
        engine,
        'failed_checks',
        lambda scenario, facts: frozenset(answers.pop(0)),
    )
    assert engine.check(tools, ORDERS, 60)['verdict'] == 'pass'
    assert answers == []


def test_check_survives_a_busy_api_server(tools, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    staged(ORDERS, 'fixed')
    answer = SCENARIOS[ORDERS].collect
    calls = []

    def collect(lab):
        calls.append(lab)
        if len(calls) == 1:
            raise EnvironmentProblem('etcd is slow')
        return answer(lab)

    staged(ORDERS, 'fixed', collect=collect)
    assert engine.check(tools, ORDERS, 60)['verdict'] == 'pass'
    calls.clear()
    with pytest.raises(EnvironmentProblem, match='etcd is slow'):
        engine.check(tools, ORDERS, 0)


def test_check_without_a_cluster_saves_nothing(tools, host, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    host.api_error = 'connection refused'
    with pytest.raises(EnvironmentProblem):
        engine.check(tools, ORDERS, 0)
    assert not tools.settings.results.exists()
    assert engine.active_run(tools, ORDERS).attempts == 0


def test_the_only_active_scenario_is_the_default(tools, staged):
    with pytest.raises(UsageError, match='No scenario is active'):
        engine.check(tools, None, 0)
    staged(ORDERS, 'broken')
    staged('api-stale', 'broken')
    engine.start(tools, ORDERS, 'human')
    assert engine.unlock_hint(tools, None)[0].id == ORDERS
    engine.start(tools, 'api-stale', 'human')
    with pytest.raises(UsageError, match=f'{ORDERS}, api-stale'):
        engine.reset(tools, None)
