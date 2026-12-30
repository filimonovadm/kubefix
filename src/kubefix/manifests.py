"""Kubernetes objects shared by the scenarios, as plain dictionaries."""

from pathlib import Path
from typing import Any

from kubefix import images

type Manifest = dict[str, Any]

HERE = Path(__file__).parent
PORT = 8080
MEMORY_REQUEST = '32Mi'
MEMORY_LIMIT = '128Mi'


def metadata(name: str) -> Manifest:
    return {'name': name, 'labels': {'app': name, 'component': name}}


def namespace(name: str) -> Manifest:
    return {
        'apiVersion': 'v1',
        'kind': 'Namespace',
        'metadata': {'name': name},
    }


def app_code() -> Manifest:
    return {
        'apiVersion': 'v1',
        'kind': 'ConfigMap',
        'metadata': {'name': 'app-code'},
        'data': {'server.py': (HERE / 'app' / 'server.py').read_text()},
    }


def probe(path: str, **settings: int) -> Manifest:
    # A busy laptop must not look like a hanging container.
    return {
        'httpGet': {'path': path, 'port': PORT},
        'timeoutSeconds': 5,
    } | settings


def deployment(
        name: str,
        env: dict[str, Any] | None = None,
        replicas: int = 1,
        **container: Any,
) -> Manifest:
    """Build a Deployment that satisfies all platform rules.

    Values in env are strings or valueFrom sources. Keyword arguments
    replace fields of the container.
    """
    labels = {'app': name, 'component': name}
    return {
        'apiVersion': 'apps/v1',
        'kind': 'Deployment',
        'metadata': metadata(name),
        'spec': {
            'replicas': replicas,
            'selector': {'matchLabels': {'component': name}},
            'template': {
                'metadata': {'labels': labels},
                'spec': {
                    'automountServiceAccountToken': False,
                    'enableServiceLinks': False,
                    'terminationGracePeriodSeconds': 5,
                    'securityContext': {
                        'runAsNonRoot': True,
                        'runAsUser': 10001,
                    },
                    'containers': [app_container(env or {}) | container],
                    'volumes': [
                        {'name': 'code', 'configMap': {'name': 'app-code'}},
                    ],
                },
            },
        },
    }


def app_container(env: dict[str, Any]) -> Manifest:
    return {
        'name': 'app',
        'image': images.PYTHON,
        'command': ['python', '/app/server.py'],
        'env': [
            env_entry(name, value)
            for name, value in env.items()
        ],
        'ports': [{'containerPort': PORT}],
        'resources': resources(),
        'livenessProbe': probe(
            '/healthz', periodSeconds=10, failureThreshold=3),
        'readinessProbe': probe('/ready', periodSeconds=2),
        'securityContext': {
            'allowPrivilegeEscalation': False,
            'capabilities': {'drop': ['ALL']},
        },
        'volumeMounts': [{'name': 'code', 'mountPath': '/app'}],
    }


def env_entry(name: str, value: Any) -> Manifest:
    if isinstance(value, str):
        return {'name': name, 'value': value}
    return {'name': name, 'valueFrom': value}


def resources(
        cpu: str = '10m',
        memory: str = MEMORY_REQUEST,
        limit: str = MEMORY_LIMIT,
) -> Manifest:
    return {
        'requests': {'cpu': cpu, 'memory': memory},
        'limits': {'memory': limit},
    }


def service(name: str) -> Manifest:
    return {
        'apiVersion': 'v1',
        'kind': 'Service',
        'metadata': metadata(name),
        'spec': {
            'selector': {'component': name},
            'ports': [{'port': PORT, 'targetPort': PORT}],
        },
    }


def policy(name: str, **spec: Any) -> Manifest:
    """Build a NetworkPolicy for the pods of one component."""
    return {
        'apiVersion': 'networking.k8s.io/v1',
        'kind': 'NetworkPolicy',
        'metadata': metadata(name),
        'spec': {'podSelector': {'matchLabels': {'component': name}}} | spec,
    }
