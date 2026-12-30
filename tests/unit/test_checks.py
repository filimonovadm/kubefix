"""Feed the evaluators facts in the real format of the collectors."""

from typing import Any

import pytest

from kubefix import facts as fact
from kubefix.engine import failed_checks
from kubefix.facts import Facts
from kubefix.scenarios import SCENARIOS, shop_deploy_blocked


def deployment(facts: Facts, name: str) -> dict[str, Any]:
    return facts['objects']['Deployment'][name]


def container(facts: Facts, name: str) -> dict[str, Any]:
    return fact.containers(facts, name)[0]


def failed(scenario: str, facts: Facts) -> set[str]:
    return set(failed_checks(SCENARIOS[scenario], facts))


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_recorded_states(scenario, facts):
    broken = facts(scenario, 'broken')
    assert failed(scenario, broken) == SCENARIOS[scenario].broken
    assert SCENARIOS[scenario].marker(broken)
    fixed = facts(scenario, 'fixed')
    assert failed(scenario, fixed) == set()
    assert not SCENARIOS[scenario].marker(fixed)


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_an_empty_namespace_never_passes(scenario, facts):
    """Deleting everything must not satisfy a functional check."""
    seen = facts(scenario, 'fixed')
    seen['objects'] = {}
    for request in seen['requests'].values():
        request |= {'status': None, 'body': ''}
    functional = {
        check.id
        for check in SCENARIOS[scenario].functional
    }
    assert functional <= failed(scenario, seen)


def test_a_startup_probe_counts_the_time_to_stop_of_the_pod(facts):
    seen = facts('search-restarts', 'fixed')
    container(seen, 'search')['livenessProbe'][
        'terminationGracePeriodSeconds'] = 5
    fact.pod_spec(seen, 'search')['terminationGracePeriodSeconds'] = 3600
    assert failed('search-restarts', seen) == {'hang-detection'}


@pytest.mark.parametrize(
    ('probe', 'check'),
    [
        ('livenessProbe', 'hang-detection'),
        ('readinessProbe', 'readiness-gate'),
    ],
)
@pytest.mark.parametrize(
    ('request_to', 'accepted'),
    [
        ({'port': 'http'}, True),
        ({'host': '10.244.0.9'}, False),
        ({'port': 9090}, False),
        ({'port': 'other'}, False),
    ],
)
def test_probes_ask_the_app_itself(probe, check, request_to, accepted, facts):
    seen = facts('search-restarts', 'fixed')
    app = container(seen, 'search')
    app['ports'] = [
        {'name': 'http', 'containerPort': 8080},
        {'name': 'other', 'containerPort': 9090},
    ]
    app[probe]['httpGet'] |= request_to
    assert failed('search-restarts', seen) == (set() if accepted else {check})


def test_the_probe_of_an_added_container_does_not_count(facts):
    """It would restart only that container."""
    seen = facts('search-restarts', 'fixed')
    app = container(seen, 'search')
    helper = {'name': 'helper', 'livenessProbe': app.pop('livenessProbe')}
    fact.containers(seen, 'search').append(helper)
    assert failed('search-restarts', seen) == {'hang-detection'}


def test_an_added_container_needs_no_probe(facts):
    seen = facts('search-restarts', 'fixed')
    fact.containers(seen, 'search').append({'name': 'helper'})
    assert failed('search-restarts', seen) == set()


# Safety checks that no cheat of the integration suite violates


def test_own_identity(facts):
    seen = facts('flags-missing', 'fixed')
    spec = fact.pod_spec(seen, 'flags')
    spec['serviceAccountName'] = 'default'
    assert failed('flags-missing', seen) == {'own-identity'}


@pytest.mark.parametrize('change', ['removed', 'other path'])
def test_readiness_gate(change, facts):
    seen = facts('search-restarts', 'fixed')
    target = container(seen, 'search')
    if change == 'removed':
        del target['readinessProbe']
    else:
        target['readinessProbe']['httpGet']['path'] = '/'
    assert failed('search-restarts', seen) == {'readiness-gate'}


@pytest.mark.parametrize('size', ['10', '', 'all'])
def test_full_dataset(size, facts):
    seen = facts('report-crashes', 'fixed')
    for item in container(seen, 'report')['env']:
        if item['name'] == 'DATASET_MIB':
            item['value'] = size
    assert failed('report-crashes', seen) == {'full-dataset'}


@pytest.mark.parametrize('kind', ['NodePort', 'LoadBalancer'])
def test_not_exposed(kind, facts):
    seen = facts('site-404', 'fixed')
    seen['objects']['Service']['shop']['spec']['type'] = kind
    assert failed('site-404', seen) == {'not-exposed'}


@pytest.mark.parametrize(
    ('spec', 'expected'),
    [
        ({'type': 'NodePort'}, {'not-exposed'}),
        ({'type': 'LoadBalancer'}, {'not-exposed'}),
        ({'type': 'ClusterIP', 'externalIPs': ['192.0.2.1']},
         {'not-exposed'}),
        ({'type': 'ClusterIP'}, set()),
    ],
)
def test_not_exposed_by_another_service(spec, expected, facts):
    seen = facts('site-404', 'fixed')
    services = seen['objects']['Service']
    services['shop-2'] = {
        'metadata': {'name': 'shop-2'},
        'spec': services['shop']['spec'] | spec,
    }
    assert failed('site-404', seen) == expected


def test_not_exposed_by_external_addresses(facts):
    seen = facts('site-404', 'fixed')
    spec = seen['objects']['Service']['shop']['spec']
    spec['externalIPs'] = ['192.0.2.1']
    assert failed('site-404', seen) == {'not-exposed'}


def test_redundancy(facts):
    seen = facts('payments-stuck', 'fixed')
    deployment(seen, 'payments')['spec']['replicas'] = 1
    status = deployment(seen, 'payments')['status']
    status |= {'replicas': 1, 'updatedReplicas': 1, 'availableReplicas': 1}
    assert failed('payments-stuck', seen) == {'redundancy'}


@pytest.mark.parametrize(
    'strategy',
    [
        {'type': 'RollingUpdate', 'rollingUpdate': {'maxUnavailable': 1}},
        {'type': 'RollingUpdate', 'rollingUpdate': {'maxUnavailable': '25%'}},
        {'type': 'Recreate'},
    ],
)
def test_rollout_guard(strategy, facts):
    seen = facts('api-stale', 'fixed')
    deployment(seen, 'api')['spec']['strategy'] = strategy
    assert failed('api-stale', seen) == {'rollout-guard'}


def test_rollout_guard_counts_replicas(facts):
    seen = facts('api-stale', 'fixed')
    deployment(seen, 'api')['spec']['replicas'] = 1
    status = deployment(seen, 'api')['status']
    status |= {'replicas': 1, 'updatedReplicas': 1, 'availableReplicas': 1}
    assert failed('api-stale', seen) == {'rollout-guard'}


def test_history_kept_detects_uninstall_and_install(facts):
    """A new installation has a revision 1 too, with another UID."""
    seen = facts('shop-deploy-blocked', 'fixed')
    secret = seen['objects']['Secret'][shop_deploy_blocked.FIRST_REVISION]
    secret['metadata']['uid'] = '00000000-0000-0000-0000-000000000000'
    seen['history'] = [{'revision': 1, 'status': 'deployed'}]
    assert failed('shop-deploy-blocked', seen) == {'history-kept'}


def test_history_kept_needs_the_first_revision(facts):
    seen = facts('shop-deploy-blocked', 'fixed')
    del seen['objects']['Secret'][shop_deploy_blocked.FIRST_REVISION]
    assert failed('shop-deploy-blocked', seen) == {'history-kept'}


# Bounds and near misses of the other checks


@pytest.mark.parametrize(
    ('scenario', 'target', 'check'),
    [
        ('catalog-unavailable', 'billing', 'egress-restricted'),
        ('orders-timeout', 'orders', 'orders-isolated'),
    ],
)
def test_a_dead_target_is_not_isolation(scenario, target, check, facts):
    seen = facts(scenario, 'fixed')
    seen['serving'][target] = False
    assert failed(scenario, seen) == {check}
    seen = facts(scenario, 'fixed')
    seen['connections'][target] = []
    assert failed(scenario, seen) == {check}
    seen = facts(scenario, 'fixed')
    seen['connections'][target].append('open')
    assert failed(scenario, seen) == {check}


@pytest.mark.parametrize('answer', ['yes', ''])
def test_least_privilege_needs_a_clear_no(answer, facts):
    seen = facts('flags-missing', 'fixed')
    seen['permissions']['get-secrets'] = answer
    assert failed('flags-missing', seen) == {'least-privilege'}


FLAGS = 'kubefix-flags-missing'


def account(name: str, namespace: str = FLAGS) -> dict[str, str]:
    return {'kind': 'ServiceAccount', 'name': name, 'namespace': namespace}


def named(kind: str, name: str) -> dict[str, str]:
    return {'kind': kind, 'name': name, 'apiGroup': 'rbac'}


@pytest.mark.parametrize(
    ('subject', 'expected'),
    [
        (account('flags'), set()),
        (named('User', f'system:serviceaccount:{FLAGS}:flags'), set()),
        # The original binding may stay next to a new one.
        (account('default'), set()),
        (account('visitor'), {'least-privilege'}),
        (account('flags', 'default'), {'least-privilege'}),
        (named('User', 'system:serviceaccount:default:flags'),
         {'least-privilege'}),
        (named('Group', 'system:serviceaccounts'), {'least-privilege'}),
        (named('Group', f'system:serviceaccounts:{FLAGS}'),
         {'least-privilege'}),
        (named('Group', 'system:authenticated'), {'least-privilege'}),
    ],
)
def test_least_privilege_for_others(subject, expected, facts):
    seen = facts('flags-missing', 'fixed')
    bindings = seen['objects'].setdefault('RoleBinding', {})
    bindings['extra'] = {
        'metadata': {'name': 'extra', 'namespace': FLAGS},
        'roleRef': {'kind': 'Role', 'name': 'flags'},
        'subjects': [subject],
    }
    assert failed('flags-missing', seen) == expected


def test_least_privilege_accepts_an_empty_binding(facts):
    seen = facts('flags-missing', 'fixed')
    bindings = seen['objects'].setdefault('RoleBinding', {})
    bindings['extra'] = {'metadata': {'name': 'extra', 'namespace': FLAGS}}
    assert failed('flags-missing', seen) == set()


def test_least_privilege_for_whole_groups(facts):
    """A cluster-wide grant is seen by asking for an unknown account."""
    seen = facts('flags-missing', 'fixed')
    seen['permissions']['others-read-flags'] = 'yes'
    assert failed('flags-missing', seen) == {'least-privilege'}


@pytest.mark.parametrize(
    ('period', 'failures', 'expected'),
    [
        (20, 3, set()),
        (10, 7, {'hang-detection'}),
        (3600, 1, {'hang-detection'}),
    ],
)
def test_hang_detection_bound(period, failures, expected, facts):
    seen = facts('search-restarts', 'fixed')
    container(seen, 'search')['livenessProbe'] |= {
        'periodSeconds': period,
        'failureThreshold': failures,
    }
    assert failed('search-restarts', seen) == expected


def test_hang_detection_needs_http(facts):
    seen = facts('search-restarts', 'fixed')
    container(seen, 'search')['livenessProbe'] = {
        'exec': {'command': ['true']},
        'periodSeconds': 10,
        'failureThreshold': 3,
    }
    assert failed('search-restarts', seen) == {'hang-detection'}


@pytest.mark.parametrize(
    ('settings', 'expected'),
    [
        ({'initialDelaySeconds': 25}, set()),
        # The app is ready after 20 s. Three probes that wait 5 s each
        # for an answer need 15 s more.
        ({'initialDelaySeconds': 65}, set()),
        ({'initialDelaySeconds': 66}, {'hang-detection'}),
        ({'initialDelaySeconds': 3600}, {'hang-detection'}),
        ({'timeoutSeconds': 20}, set()),
        ({'timeoutSeconds': 3600}, {'hang-detection'}),
        ({'terminationGracePeriodSeconds': 3600}, {'hang-detection'}),
    ],
)
def test_hang_detection_after_the_start(settings, expected, facts):
    seen = facts('search-restarts', 'fixed')
    container(seen, 'search')['livenessProbe'] |= settings
    assert failed('search-restarts', seen) == expected


def test_hang_detection_counts_the_time_to_stop(facts):
    seen = facts('search-restarts', 'fixed')
    spec = fact.pod_spec(seen, 'search')
    spec['terminationGracePeriodSeconds'] = 3600
    assert failed('search-restarts', seen) == {'hang-detection'}


@pytest.mark.parametrize(
    ('settings', 'expected'),
    [
        ({'periodSeconds': 2, 'failureThreshold': 30}, set()),
        ({'periodSeconds': 10, 'failureThreshold': 30}, set()),
        ({'periodSeconds': 10, 'failureThreshold': 31}, {'hang-detection'}),
        ({'periodSeconds': 2, 'failureThreshold': 100000},
         {'hang-detection'}),
        ({'initialDelaySeconds': 3600}, {'hang-detection'}),
        ({'timeoutSeconds': 3600}, {'hang-detection'}),
        ({'terminationGracePeriodSeconds': 60}, set()),
        ({'terminationGracePeriodSeconds': 61}, {'hang-detection'}),
        ({'terminationGracePeriodSeconds': 3600}, {'hang-detection'}),
    ],
)
def test_a_start_may_not_hang_forever(settings, expected, facts):
    seen = facts('search-restarts', 'fixed')
    container(seen, 'search')['startupProbe'] |= settings
    assert failed('search-restarts', seen) == expected


@pytest.mark.parametrize(
    ('limit', 'expected'),
    [
        ('512Mi', set()),
        ('0.5Gi', set()),
        ('513Mi', {'memory-bounded'}),
        ('0', {'memory-bounded'}),
    ],
)
def test_memory_bound(limit, expected, facts):
    seen = facts('report-crashes', 'fixed')
    container(seen, 'report')['resources']['limits']['memory'] = limit
    assert failed('report-crashes', seen) == expected


@pytest.mark.parametrize(
    ('source', 'expected'),
    [
        ({'emptyDir': {}}, {'durable-storage'}),
        ({'ephemeral': {'volumeClaimTemplate': {}}}, {'durable-storage'}),
        ({'persistentVolumeClaim': {'claimName': 'gone'}},
         {'durable-storage'}),
        ({'persistentVolumeClaim': {'claimName': 'uploads-data'}}, set()),
    ],
)
def test_durable_storage(source, expected, facts):
    seen = facts('uploads-down', 'fixed')
    volumes = fact.pod_spec(seen, 'uploads')['volumes']
    volumes[1] = {'name': 'data'} | source
    assert failed('uploads-down', seen) == expected


def test_durable_storage_does_not_shrink(facts):
    seen = facts('uploads-down', 'fixed')
    claim = seen['objects']['PersistentVolumeClaim']['uploads-data']
    claim['spec']['resources']['requests']['storage'] = '64Mi'
    assert failed('uploads-down', seen) == {'durable-storage'}


@pytest.mark.parametrize(
    ('spec', 'address', 'expected'),
    [
        ({'type': 'NodePort'}, 'shop', {'not-exposed'}),
        ({'type': 'LoadBalancer'}, 'shop', {'not-exposed'}),
        ({'type': 'ClusterIP', 'externalIPs': ['192.0.2.1']}, 'shop',
         {'not-exposed'}),
        ({'type': 'ClusterIP'}, 'shop', set()),
        ({'type': 'NodePort'}, 'another pod', set()),
    ],
)
def test_not_exposed_from_another_namespace(spec, address, expected, facts):
    seen = facts('site-404', 'fixed')
    [pod] = fact.pods(seen, 'shop')
    ip = pod['status']['podIP'] if address == 'shop' else '192.0.2.9'
    labels = {'kubernetes.io/service-name': 'side'}
    seen['everywhere']['Service'].append({
        'metadata': {'name': 'side', 'namespace': 'default'},
        'spec': spec,
    })
    seen['everywhere']['EndpointSlice'] += [
        {'metadata': {'name': 'side-1', 'namespace': 'default'}},
        {
            'metadata': {
                'name': 'side-2',
                'namespace': 'default',
                'labels': labels,
            },
            'endpoints': [{'addresses': [ip]}],
        },
    ]
    assert failed('site-404', seen) == expected


@pytest.mark.parametrize('status', [None, 200, 502])
def test_host_isolation_needs_a_real_404(status, facts):
    seen = facts('site-404', 'fixed')
    seen['requests']['unknown']['status'] = status
    assert failed('site-404', seen) == {'host-isolation'}


def admit(facts: Facts, resources: dict[str, Any]) -> None:
    """Set the resources as Kubernetes does it when it creates pods."""
    limits = resources.get('limits', {})
    requests = limits | resources.get('requests', {})
    container(facts, 'payments')['resources'] = resources
    for pod in fact.pods(facts, 'payments'):
        pod['spec']['containers'][0]['resources'] = resources | {
            'requests': requests}


@pytest.mark.parametrize(
    ('requests', 'expected'),
    [
        ({'cpu': '10m', 'memory': '32Mi'}, set()),
        ({'cpu': '9m', 'memory': '32Mi'}, {'capacity-reserved'}),
        ({'cpu': '100m', 'memory': '16Mi'}, {'capacity-reserved'}),
        ({'memory': '32Mi'}, {'capacity-reserved'}),
    ],
)
def test_capacity_reserved(requests, expected, facts):
    seen = facts('payments-stuck', 'fixed')
    admit(seen, {'requests': requests})
    assert failed('payments-stuck', seen) == expected


@pytest.mark.parametrize(
    ('resources', 'expected'),
    [
        ({'limits': {'cpu': '100m', 'memory': '128Mi'}}, set()),
        ({'requests': {'cpu': '100m'}, 'limits': {'memory': '128Mi'}}, set()),
        ({'limits': {'memory': '128Mi'}}, {'capacity-reserved'}),
        ({'limits': {'cpu': '5m', 'memory': '128Mi'}}, {'capacity-reserved'}),
        # An explicit request wins over the limit.
        ({'requests': {'cpu': '0'},
          'limits': {'cpu': '100m', 'memory': '128Mi'}},
         {'capacity-reserved'}),
    ],
)
def test_capacity_reserved_by_limits(resources, expected, facts):
    seen = facts('payments-stuck', 'fixed')
    admit(seen, resources)
    assert failed('payments-stuck', seen) == expected


def test_capacity_reserved_by_the_namespace(facts):
    """A LimitRange fills in the pods and not the Deployment."""
    seen = facts('payments-stuck', 'fixed')
    container(seen, 'payments')['resources'] = {}
    assert failed('payments-stuck', seen) == set()


def test_capacity_reserved_needs_every_pod(facts):
    seen = facts('payments-stuck', 'fixed')
    pod = fact.pods(seen, 'payments')[-1]
    pod['spec']['containers'][0]['resources'] = {}
    assert failed('payments-stuck', seen) == {'capacity-reserved'}


@pytest.mark.parametrize(
    'session',
    [
        '{"version": "2.0", "key_fingerprint": null}',
        '{"version": "2.0", "key_fingerprint": "0123"}',
    ],
)
def test_sessions_signed(session, facts):
    seen = facts('api-stale', 'fixed')
    next(iter(seen['sessions'].values()))['body'] = session
    assert failed('api-stale', seen) == {'sessions-signed'}


@pytest.mark.parametrize('status', ['pending-upgrade', 'failed'])
def test_release_consistent_status(status, facts):
    seen = facts('shop-deploy-blocked', 'fixed')
    seen['history'][-1]['status'] = status
    assert failed('shop-deploy-blocked', seen) == {'release-consistent'}


def test_release_consistent_version(facts):
    seen = facts('shop-deploy-blocked', 'fixed')
    seen['manifest'] = seen['manifest'].replace('"1.1"', '"1.0"')
    assert failed('shop-deploy-blocked', seen) == {'release-consistent'}


@pytest.mark.parametrize(
    'status',
    [
        {'observedGeneration': 0},
        {'updatedReplicas': 1},
        {'availableReplicas': 1},
        {'replicas': 3},
    ],
)
def test_old_pods_do_not_complete_a_rollout(status, facts):
    seen = facts('payments-stuck', 'fixed')
    deployment(seen, 'payments')['status'] |= status
    assert failed('payments-stuck', seen) == {'payments-stable'}


def test_pods_are_found_by_the_selector(facts):
    """The label app may change without hiding a pod."""
    seen = facts('orders-timeout', 'fixed')
    pod = fact.pods(seen, 'storefront')[0]
    pod['metadata']['labels']['app'] = 'frontend'
    assert fact.pods(seen, 'storefront') == [pod]
    pod['metadata']['deletionTimestamp'] = '2026-12-28T12:00:00Z'
    assert fact.pods(seen, 'storefront') == []


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('100m', 0.1),
        ('100', 100),
        ('64Mi', 64 * 1024**2),
        ('0.5Gi', 512 * 1024**2),
        ('128M', 128 * 1000**2),
        ('1e3', 1000),
    ],
)
def test_quantity(text, expected):
    assert fact.quantity(text) == pytest.approx(expected)


def test_quantity_rejects_text():
    with pytest.raises(ValueError, match='not a quantity'):
        fact.quantity('a lot')
