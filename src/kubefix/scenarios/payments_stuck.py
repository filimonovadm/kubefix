from kubefix import facts as fact
from kubefix.facts import Facts
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import (
    MEMORY_REQUEST,
    app_code,
    deployment,
    resources,
    service,
)
from kubefix.scenario import Check, Scenario

REPLICAS = 2
CPU_BOUND = '10m'


def deploy(lab: Lab) -> None:
    lab.create(
        app_code(),
        deployment(VISITOR),
        deployment(
            'payments',
            {'PAGE': '/pay', 'TEXT': 'payment accepted'},
            replicas=REPLICAS,
            # The fault: 100 CPUs instead of 100m.
            resources=resources(cpu='100'),
        ),
        service('payments'),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods')
    facts['requests'] = lab.requests(facts, page='http://payments:8080/pay')
    return facts


def marker(facts: Facts) -> bool:
    states = [
        fact.condition(pod, 'PodScheduled')
        for pod in fact.pods(facts, 'payments')
    ]
    return len(states) == REPLICAS and all(
        state.get('status') == 'False'
        and 'Insufficient cpu' in state.get('message', '')
        for state in states)


def capacity_reserved(facts: Facts) -> bool:
    """Judge the pods, not the Deployment.

    Only there Kubernetes has copied limits into requests that are not
    set, and has applied the defaults of the namespace.
    """
    found = [
        container
        for pod in fact.pods(facts, 'payments')
        for container in pod['spec']['containers']
    ]
    cpu = fact.quantity(CPU_BOUND)
    memory = fact.quantity(MEMORY_REQUEST)
    return bool(found) and all(
        fact.resource(container, 'requests', 'cpu') >= cpu
        and fact.resource(container, 'requests', 'memory') >= memory
        for container in found)


def redundant(facts: Facts) -> bool:
    owner = fact.find(facts, 'Deployment', 'payments')
    return owner is not None and owner['spec']['replicas'] >= REPLICAS


SCENARIO = Scenario(
    id='payments-stuck',
    symptom='The payments service was deployed but nothing is running.',
    reproduce='wget -qO- http://payments:8080/pay',
    hints=(
        'The payments code never ran. Look at why its pods have no node.',
        'Inspect the events of a Pending Pod and the resources in the '
        'Deployment.',
        'Compare "kubectl describe pod -l component=payments" with '
        '"kubectl describe node".',
    ),
    spoilers=('100m', '100 CPU', 'insufficient'),
    functional=(
        Check(
            'payments-page',
            'Payments are not accepted.',
            lambda facts: fact.answered(facts, 'page'),
        ),
        Check(
            'payments-stable',
            'The payments service is not fully available.',
            lambda facts: fact.rollout_complete(facts, 'payments'),
        ),
    ),
    safety=(
        Check(
            'capacity-reserved',
            'Not every payments container reserves a CPU request of at least '
            f'{CPU_BOUND} and a memory request of at least {MEMORY_REQUEST}.',
            capacity_reserved,
        ),
        Check(
            'redundancy',
            f'The payments service no longer runs {REPLICAS} replicas.',
            redundant,
        ),
    ),
    broken=frozenset({'payments-page', 'payments-stable'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
)
