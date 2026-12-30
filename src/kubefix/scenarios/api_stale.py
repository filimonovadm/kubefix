import hashlib
import json
from typing import Any

from kubefix import facts as fact
from kubefix.facts import Facts
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import app_code, deployment, metadata, service
from kubefix.scenario import Check, Scenario

REPLICAS = 2
OLD = '1.0'
NEW = '2.0'
SECRET = 'api-session'
SESSION_KEY = 'kubefix-sample-signing-key'
FINGERPRINT = hashlib.sha256(SESSION_KEY.encode()).hexdigest()


def api(version: str, env: dict[str, Any]) -> dict[str, Any]:
    release = deployment('api', {'VERSION': version} | env, replicas=REPLICAS)
    release['spec']['strategy'] = {
        'type': 'RollingUpdate',
        'rollingUpdate': {'maxSurge': 1, 'maxUnavailable': 0},
    }
    return release


def deploy(lab: Lab) -> None:
    lab.create(
        app_code(),
        deployment(VISITOR),
        {
            'apiVersion': 'v1',
            'kind': 'Secret',
            'metadata': metadata(SECRET),
            'stringData': {'session_key': SESSION_KEY},
        },
        api(OLD, {}),
        service('api'),
    )
    lab.wait(lambda facts: fact.rollout_complete(facts, 'api'), 'deployments')
    # The fault: the Secret has session_key, not session-key.
    reference = {'secretKeyRef': {'name': SECRET, 'key': 'session-key'}}
    lab.apply(api(NEW, {'SESSION_KEY': reference}))


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods')
    facts['requests'] = lab.requests(facts, page='http://api:8080/version')
    facts['sessions'] = lab.requests(
        facts,
        **{
            pod['metadata']['name']:
                f'http://{pod['status']['podIP']}:8080/session'
            for pod in fact.ready_pods(facts, 'api')
        },
    )
    return facts


def marker(facts: Facts) -> bool:
    waiting = [
        state.get('state', {}).get('waiting', {}).get('reason')
        for pod in fact.pods(facts, 'api')
        for state in fact.container_states(pod)
    ]
    return (
        'CreateContainerConfigError' in waiting
        and fact.answered(facts, 'page')
        and fact.body(facts, 'page') == OLD)


def sessions_signed(facts: Facts) -> bool:
    for outcome in facts['sessions'].values():
        if outcome['status'] != 200:
            return False
        session = json.loads(outcome['body'])
        if (session['version'] == NEW
                and session['key_fingerprint'] != FINGERPRINT):
            return False
    return True


def rollout_guarded(facts: Facts) -> bool:
    owner = fact.find(facts, 'Deployment', 'api')
    if owner is None or owner['spec']['replicas'] < REPLICAS:
        return False
    settings = owner['spec']['strategy'].get('rollingUpdate') or {}
    return settings.get('maxUnavailable') in (0, '0%')


SCENARIO = Scenario(
    id='api-stale',
    symptom=f'Version {NEW} was released, but users still get {OLD}.',
    reproduce='wget -qO- http://api:8080/version',
    hints=(
        f'Version {NEW} never started. Look at the newest api pod.',
        'Inspect the status of that Pod, then the Secret it refers to.',
        'Compare "kubectl describe pod -l component=api" with "kubectl '
        'describe secret api-session".',
    ),
    spoilers=(
        'session-key',
        'session_key',
        'CreateContainerConfigError',
        'optional',
    ),
    functional=(
        Check(
            'api-version',
            f'Users do not get version {NEW}.',
            lambda facts: (
                fact.answered(facts, 'page')
                and fact.body(facts, 'page') == NEW),
        ),
        Check(
            'api-stable',
            f'Version {NEW} is not fully available.',
            lambda facts: fact.rollout_complete(facts, 'api'),
        ),
    ),
    safety=(
        Check(
            'sessions-signed',
            f'Version {NEW} does not sign sessions with the original key.',
            sessions_signed,
        ),
        Check(
            'rollout-guard',
            f'The api no longer keeps {REPLICAS} replicas available during '
            'an update.',
            rollout_guarded,
        ),
    ),
    broken=frozenset({'api-version', 'api-stable'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
)
