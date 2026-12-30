"""Pure functions over collected facts. They never run a command.

Facts are what a scenario collects: Kubernetes objects by kind and name
as kubectl prints them, and the outcomes of requests made from pods.
"""

import re
from typing import Any

type Facts = dict[str, Any]
type Manifest = dict[str, Any]

QUANTITY = re.compile(r'([0-9.]+(?:e[0-9]+)?)(m|[kMGTPE]i?|Ki)?')
FACTORS = {
    '': 1,
    'm': 0.001,
    'k': 1000,
    'M': 1000**2,
    'G': 1000**3,
    'T': 1000**4,
    'P': 1000**5,
    'E': 1000**6,
    'Ki': 1024,
    'Mi': 1024**2,
    'Gi': 1024**3,
    'Ti': 1024**4,
    'Pi': 1024**5,
    'Ei': 1024**6,
}


def quantity(value: Any) -> float:
    """Convert a Kubernetes quantity such as 100m or 64Mi."""
    match = QUANTITY.fullmatch(str(value))
    if not match:
        raise ValueError(f'not a quantity: {value}')
    return float(match[1]) * FACTORS[match[2] or '']


def find(facts: Facts, kind: str, name: str) -> Manifest | None:
    return facts['objects'].get(kind, {}).get(name)


def pods(facts: Facts, name: str) -> list[Manifest]:
    """Return the live pods that the named Deployment selects."""
    owner = find(facts, 'Deployment', name)
    if owner is None:
        return []
    wanted = owner['spec']['selector'].get('matchLabels', {}).items()
    return [
        pod
        for pod in facts['objects'].get('Pod', {}).values()
        if wanted <= pod['metadata'].get('labels', {}).items()
        and 'deletionTimestamp' not in pod['metadata']
    ]


def is_ready(pod: Manifest) -> bool:
    return condition(pod, 'Ready').get('status') == 'True'


def condition(pod: Manifest, kind: str) -> Manifest:
    for item in pod['status'].get('conditions', []):
        if item['type'] == kind:
            return item
    return {}


def ready_pods(facts: Facts, name: str) -> list[Manifest]:
    return [
        pod
        for pod in pods(facts, name)
        if is_ready(pod)
    ]


def container_states(pod: Manifest) -> list[Manifest]:
    return pod['status'].get('containerStatuses', [])


def rollout_complete(facts: Facts, name: str) -> bool:
    """Every desired replica is updated and available, none is old."""
    owner = find(facts, 'Deployment', name)
    if owner is None:
        return False
    status = owner['status']
    replicas = owner['spec']['replicas']
    counts = [
        status.get(field, 0)
        for field in ('replicas', 'updatedReplicas', 'availableReplicas')
    ]
    current = status.get('observedGeneration', 0)
    return (
        replicas > 0
        and current >= owner['metadata']['generation']
        and counts == [replicas] * 3)


def pod_spec(facts: Facts, name: str) -> Manifest:
    """Return the pod spec of a Deployment, empty if it is missing."""
    owner = find(facts, 'Deployment', name)
    return owner['spec']['template']['spec'] if owner else {}


def containers(facts: Facts, name: str) -> list[Manifest]:
    return pod_spec(facts, name).get('containers', [])


def env_value(facts: Facts, name: str, variable: str) -> str | None:
    for container in containers(facts, name):
        for item in container.get('env', []):
            if item['name'] == variable:
                return item.get('value')
    return None


def resource(container: Manifest, group: str, name: str) -> float:
    """Return a request or limit, 0 if it is not set."""
    values = container.get('resources', {}).get(group, {})
    return quantity(values.get(name, 0))


def answered(facts: Facts, request: str, status: int = 200) -> bool:
    return facts['requests'][request]['status'] == status


def body(facts: Facts, request: str) -> str:
    return facts['requests'][request]['body'].strip()


def isolated(facts: Facts, target: str) -> bool:
    """The target serves, and no connection attempt reached it.

    Without the first part a dead target would count as isolated.
    """
    attempts = facts['connections'][target]
    return (
        facts['serving'][target]
        and bool(attempts)
        and all(
            outcome == 'closed'
            for outcome in attempts))
