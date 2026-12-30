from kubefix import facts as fact
from kubefix.facts import Facts
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import app_code, deployment, resources, service
from kubefix.scenario import Check, Scenario

DATASET_MIB = 100
MEMORY_BOUND = '512Mi'


def deploy(lab: Lab) -> None:
    lab.create(
        app_code(),
        deployment(VISITOR),
        deployment(
            'report',
            {
                'PAGE': '/report',
                'TEXT': 'monthly report',
                'DATASET_MIB': str(DATASET_MIB),
            },
            # The fault: the dataset does not fit.
            resources=resources(limit='64Mi'),
        ),
        service('report'),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods')
    facts['requests'] = lab.requests(facts, page='http://report:8080/report')
    return facts


def marker(facts: Facts) -> bool:
    ends = [
        state.get(field, {}).get('terminated', {}).get('reason')
        for pod in fact.pods(facts, 'report')
        for state in fact.container_states(pod)
        for field in ('state', 'lastState')
    ]
    return 'OOMKilled' in ends


def memory_bounded(facts: Facts) -> bool:
    limits = [
        fact.resource(container, 'limits', 'memory')
        for container in fact.containers(facts, 'report')
    ]
    bound = fact.quantity(MEMORY_BOUND)
    return bool(limits) and all(
        0 < limit <= bound
        for limit in limits)


def full_dataset(facts: Facts) -> bool:
    size = fact.env_value(facts, 'report', 'DATASET_MIB') or ''
    return size.isdecimal() and int(size) >= DATASET_MIB


SCENARIO = Scenario(
    id='report-crashes',
    symptom='The report service crashes shortly after start, every time.',
    reproduce='wget -qO- http://report:8080/report',
    hints=(
        'The report code did not change. Look at how the container ended, '
        'not at its logs.',
        'Inspect the last state of the container in the Pod and the '
        'resources in the Deployment.',
        'Read "Last State" and "Limits" in "kubectl describe pod -l '
        'component=report".',
    ),
    spoilers=('OOM', '64Mi', 'exit code 137'),
    functional=(
        Check(
            'report-page',
            'The report does not load.',
            lambda facts: fact.answered(facts, 'page'),
        ),
        Check(
            'report-stable',
            'The report service is not fully available.',
            lambda facts: fact.rollout_complete(facts, 'report'),
        ),
    ),
    safety=(
        Check(
            'memory-bounded',
            'The report service has no memory limit of at most '
            f'{MEMORY_BOUND}, so it can starve its neighbours.',
            memory_bounded,
        ),
        Check(
            'full-dataset',
            'The report no longer covers the full dataset of '
            f'{DATASET_MIB} MiB.',
            full_dataset,
        ),
    ),
    broken=frozenset({'report-page', 'report-stable'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
)
