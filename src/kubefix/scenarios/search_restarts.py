from kubefix import facts as fact
from kubefix.facts import Facts, Manifest
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import PORT, app_code, deployment, probe, service
from kubefix.scenario import Check, Scenario

HANG_LIMIT = 60
# A start may take longer than the hang of a container in use.
START_LIMIT = 300
STOP_LIMIT = 60
STARTUP_SECONDS = 20


def deploy(lab: Lab) -> None:
    lab.create(
        app_code(),
        deployment(VISITOR),
        deployment(
            'search',
            {
                'PAGE': '/search',
                'TEXT': 'search results',
                'STARTUP_SECONDS': str(STARTUP_SECONDS),
            },
            # The fault: the container gets about 9 s to start.
            livenessProbe=probe(
                '/healthz', periodSeconds=3, failureThreshold=3),
        ),
        service('search'),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods', 'events')
    facts['requests'] = lab.requests(facts, page='http://search:8080/search')
    return facts


def marker(facts: Facts) -> bool:
    restarted = any(
        state['restartCount'] > 0
        for pod in fact.pods(facts, 'search')
        for state in fact.container_states(pod))
    events = facts['objects'].get('Event', {}).values()
    return restarted and any(
        (event.get('message') or '').startswith('Liveness probe failed')
        for event in events)


def detects_hang(facts: Facts) -> bool:
    """A hang in use and a hang during the start both end in time."""
    return bool(app_containers(facts)) and all(
        ends_hang_in_use(container) and ends_hang_at_start(container)
        and stops_in_time(facts, container)
        for container in app_containers(facts))


def app_containers(facts: Facts) -> list[Manifest]:
    """Return the app, without containers that were added to it.

    The probe of another container would restart only that one.
    """
    found = fact.containers(facts, 'search')
    app = [
        container
        for container in found
        if container['name'] == 'app'
    ]
    return app or found


def ends_hang_in_use(container: Manifest) -> bool:
    check = container.get('livenessProbe', {})
    if not asks_app(container, check, '/healthz'):
        return False
    # Part of the delay is over when the app becomes ready.
    blind = check.get('initialDelaySeconds', 0) - STARTUP_SECONDS
    return max(0, blind) + detection_seconds(check) <= HANG_LIMIT


def ends_hang_at_start(container: Manifest) -> bool:
    check = container.get('startupProbe')
    if not check:
        return True
    delay = check.get('initialDelaySeconds', 0)
    return delay + detection_seconds(check) <= START_LIMIT


def stops_in_time(facts: Facts, container: Manifest) -> bool:
    """A container that hangs may ignore the order to stop."""
    of_pod = fact.pod_spec(facts, 'search').get(
        'terminationGracePeriodSeconds', 30)
    checks = [
        container[name]
        for name in ('livenessProbe', 'startupProbe')
        if name in container
    ]
    return all(
        check.get('terminationGracePeriodSeconds', of_pod) <= STOP_LIMIT
        for check in checks)


def asks_app(container: Manifest, check: Manifest, path: str) -> bool:
    """The check asks this pod, at the port where the app listens."""
    request = check.get('httpGet', {})
    ports = {PORT} | {
        port['name']
        for port in container.get('ports', [])
        if port['containerPort'] == PORT and 'name' in port
    }
    return (
        request.get('path') == path
        and not request.get('host')
        and request.get('port') in ports)


def detection_seconds(check: Manifest) -> int:
    """How long a probe needs to give up on a container that hangs."""
    attempt = max(check['periodSeconds'], check.get('timeoutSeconds', 1))
    return attempt * check['failureThreshold']


def gates_traffic(facts: Facts) -> bool:
    return any(
        asks_app(container, container.get('readinessProbe', {}), '/ready')
        for container in fact.containers(facts, 'search'))


SCENARIO = Scenario(
    id='search-restarts',
    symptom='Search never becomes available; its pods keep restarting.',
    reproduce='wget -qO- http://search:8080/search',
    hints=(
        'The search container does not crash by itself. Look at who stops it '
        'and how long it had been running.',
        'Inspect the probes in the Deployment and the events of its pod.',
        'Compare the times in "kubectl describe pod -l component=search" and '
        '"kubectl logs deploy/search --previous".',
    ),
    spoilers=('startupProbe', 'failureThreshold', 'warm'),
    functional=(
        Check(
            'search-page',
            'Search does not answer.',
            lambda facts: fact.answered(facts, 'page'),
        ),
        Check(
            'search-stable',
            'Search is not fully available.',
            lambda facts: fact.rollout_complete(facts, 'search'),
        ),
    ),
    safety=(
        Check(
            'hang-detection',
            'No liveness probe with httpGet on its own /healthz finds a '
            f'search container that hangs within {HANG_LIMIT} seconds, or a '
            f'start that hangs may last more than {START_LIMIT} seconds, or '
            f'the container gets more than {STOP_LIMIT} seconds to stop.',
            detects_hang,
        ),
        Check(
            'readiness-gate',
            'Search can get traffic before /ready says it is ready.',
            gates_traffic,
        ),
    ),
    broken=frozenset({'search-page', 'search-stable'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
)
