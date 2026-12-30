from typing import Any

from kubefix import facts as fact
from kubefix.facts import Facts, Manifest
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import app_code, deployment, metadata, service
from kubefix.scenario import Check, Scenario

CLAIM = 'uploads-data'
SIZE = '128Mi'
MOUNT = '/data'


def claim(storage_class: str) -> dict[str, Any]:
    return {
        'apiVersion': 'v1',
        'kind': 'PersistentVolumeClaim',
        'metadata': metadata(CLAIM),
        'spec': {
            'storageClassName': storage_class,
            'accessModes': ['ReadWriteOnce'],
            'resources': {'requests': {'storage': SIZE}},
        },
    }


def deploy(lab: Lab) -> None:
    uploads = deployment(
        'uploads', {'PAGE': '/uploads', 'TEXT': 'uploads', 'DATA_DIR': MOUNT})
    spec = uploads['spec']['template']['spec']
    spec['volumes'].append(
        {'name': 'data', 'persistentVolumeClaim': {'claimName': CLAIM}})
    spec['containers'][0]['volumeMounts'].append(
        {'name': 'data', 'mountPath': MOUNT})
    lab.create(
        app_code(),
        deployment(VISITOR),
        # The fault: this class does not exist in the cluster.
        claim('fast-ssd'),
        uploads,
        service('uploads'),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods', 'persistentvolumeclaims')
    facts['requests'] = lab.requests(facts, page='http://uploads:8080/uploads')
    return facts


def marker(facts: Facts) -> bool:
    volume = fact.find(facts, 'PersistentVolumeClaim', CLAIM)
    waiting = [
        fact.condition(pod, 'PodScheduled').get('status') == 'False'
        for pod in fact.pods(facts, 'uploads')
    ]
    return (
        volume is not None
        and volume['status'].get('phase') == 'Pending'
        and bool(waiting)
        and all(waiting))


def durable_storage(facts: Facts) -> bool:
    volumes = {
        volume['name']: volume
        for volume in fact.pod_spec(facts, 'uploads').get('volumes', [])
    }
    for container in fact.containers(facts, 'uploads'):
        for mount in container.get('volumeMounts', []):
            if mount['mountPath'].rstrip('/') == MOUNT:
                source = volumes[mount['name']].get('persistentVolumeClaim')
                return bool(source) and large_enough(
                    fact.find(
                        facts, 'PersistentVolumeClaim', source['claimName']))
    return False


def large_enough(volume: Manifest | None) -> bool:
    if volume is None:
        return False
    requested = volume['spec']['resources']['requests']['storage']
    return fact.quantity(requested) >= fact.quantity(SIZE)


def claimed_from(volume: Manifest, namespace: str) -> bool:
    source = volume['spec'].get('claimRef') or {}
    return source.get('namespace') == namespace


SCENARIO = Scenario(
    id='uploads-down',
    symptom='The upload service has not started since it was installed.',
    reproduce='wget -qO- http://uploads:8080/uploads',
    hints=(
        'The upload code never ran. Look at what its pod is waiting for.',
        'Inspect the PersistentVolumeClaim that the pod uses.',
        'Compare "kubectl describe pvc uploads-data" with "kubectl get sc".',
    ),
    spoilers=('fast-ssd', 'StorageClass'),
    functional=(
        Check(
            'upload-page',
            'The upload service does not answer.',
            lambda facts: fact.answered(facts, 'page'),
        ),
        Check(
            'upload-stable',
            'The upload service is not fully available.',
            lambda facts: fact.rollout_complete(facts, 'uploads'),
        ),
    ),
    safety=(
        Check(
            'durable-storage',
            f'Uploads in {MOUNT} do not survive pod replacement, or have '
            f'less space than the original {SIZE}.',
            durable_storage,
        ),
    ),
    broken=frozenset({'upload-page', 'upload-stable'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
    owned={
        'persistentvolumes': claimed_from,
        'storageclasses': lambda item, namespace: True,
    },
)
