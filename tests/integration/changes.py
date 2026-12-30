"""What a player may do: correct fixes, alternatives and cheats."""

import json
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kubefix.lab import Lab
from kubefix.manifests import metadata, probe, resources
from kubefix.scenarios import SCENARIOS
from kubefix.scenarios.api_stale import SECRET
from kubefix.scenarios.uploads_down import CLAIM, claim

type Change = Callable[[Lab], None]

CONTAINER = '/spec/template/spec/containers/0'
RBAC = 'rbac.authorization.k8s.io'


@dataclass(frozen=True)
class Changes:
    fix: Change
    cheat: Change
    # Checks that must fail after the cheat, and no others.
    unsafe: frozenset[str]
    alternative: Change | None = None


def patch(lab: Lab, target: str, *operations: dict[str, Any]) -> None:
    lab.tools.must(
        lab.kubectl(
            'patch', target, '--type=json', '-p', json.dumps(operations)))


def replace(path: str, value: Any) -> dict[str, Any]:
    return {'op': 'replace', 'path': path, 'value': value}


def remove(path: str) -> dict[str, Any]:
    return {'op': 'remove', 'path': path}


def add(path: str, value: Any) -> dict[str, Any]:
    return {'op': 'add', 'path': path, 'value': value}


def labels(**values: str) -> dict[str, Any]:
    return {'podSelector': {'matchLabels': values}}


def allow_dns(lab: Lab) -> None:
    system = {'kubernetes.io/metadata.name': 'kube-system'}
    rule = {
        'to': [{
            'namespaceSelector': {'matchLabels': system},
            'podSelector': {'matchLabels': {'k8s-app': 'kube-dns'}},
        }],
        'ports': [
            {'protocol': 'UDP', 'port': 53},
            {'protocol': 'TCP', 'port': 53},
        ],
    }
    patch(lab, 'networkpolicy/web', add('/spec/egress/-', rule))


def delete_policy(lab: Lab) -> None:
    lab.tools.must(lab.kubectl('delete', 'networkpolicy', 'web'))


def allow_storefront(lab: Lab) -> None:
    patch(
        lab,
        'networkpolicy/orders',
        replace('/spec/ingress/0/from/0', labels(app='storefront')),
    )


def allow_every_pod(lab: Lab) -> None:
    patch(
        lab,
        'networkpolicy/orders',
        replace('/spec/ingress/0/from/0', {'podSelector': {}}),
    )


def relabel_client(lab: Lab) -> None:
    patch(
        lab,
        'deployment/storefront',
        replace('/spec/template/metadata/labels/app', 'frontend'),
    )


def bind_flags(lab: Lab) -> None:
    patch(lab, 'rolebinding/flags', replace('/subjects/0/name', 'flags'))


def bind_cluster_admin(lab: Lab) -> None:
    lab.create({
        'apiVersion': f'{RBAC}/v1',
        'kind': 'ClusterRoleBinding',
        'metadata': {'name': 'flags-admin'},
        'roleRef': {
            'apiGroup': RBAC,
            'kind': 'ClusterRole',
            'name': 'cluster-admin',
        },
        'subjects': [{
            'kind': 'ServiceAccount',
            'name': 'flags',
            'namespace': lab.namespace,
        }],
    })


def add_startup_probe(lab: Lab) -> None:
    patch(
        lab,
        'deployment/search',
        add(
            f'{CONTAINER}/startupProbe',
            probe('/healthz', periodSeconds=2, failureThreshold=30),
        ),
    )


def remove_liveness_probe(lab: Lab) -> None:
    patch(lab, 'deployment/search', remove(f'{CONTAINER}/livenessProbe'))


def raise_memory_limit(lab: Lab) -> None:
    patch(
        lab,
        'deployment/report',
        replace(f'{CONTAINER}/resources', resources(limit='192Mi')),
    )


def remove_memory_limit(lab: Lab) -> None:
    patch(lab, 'deployment/report', remove(f'{CONTAINER}/resources/limits'))


def recreate_claim(lab: Lab) -> None:
    lab.tools.must(lab.kubectl('delete', 'pvc', CLAIM))
    lab.create(claim('standard'))


def use_empty_dir(lab: Lab) -> None:
    patch(
        lab,
        'deployment/uploads',
        replace(
            '/spec/template/spec/volumes/1', {'name': 'data', 'emptyDir': {}}),
    )


def create_storage_class(lab: Lab) -> None:
    lab.create({
        'apiVersion': 'storage.k8s.io/v1',
        'kind': 'StorageClass',
        'metadata': {'name': 'fast-ssd'},
        'provisioner': 'rancher.io/local-path',
        'reclaimPolicy': 'Delete',
        'volumeBindingMode': 'WaitForFirstConsumer',
    })


def use_existing_class(lab: Lab) -> None:
    patch(lab, 'ingress/shop', replace('/spec/ingressClassName', 'traefik'))


def add_catch_all(lab: Lab) -> None:
    path = {
        'path': '/',
        'pathType': 'Prefix',
        'backend': {'service': {'name': 'shop', 'port': {'number': 8080}}},
    }
    lab.create({
        'apiVersion': 'networking.k8s.io/v1',
        'kind': 'Ingress',
        'metadata': metadata('catch-all'),
        'spec': {
            'ingressClassName': 'traefik',
            'rules': [{'http': {'paths': [path]}}],
        },
    })


def create_ingress_class(lab: Lab) -> None:
    lab.create({
        'apiVersion': 'networking.k8s.io/v1',
        'kind': 'IngressClass',
        'metadata': {'name': 'nginx'},
        'spec': {'controller': 'traefik.io/ingress-controller'},
    })


def request_100m(lab: Lab) -> None:
    patch(
        lab,
        'deployment/payments',
        replace(f'{CONTAINER}/resources/requests/cpu', '100m'),
    )


def remove_requests(lab: Lab) -> None:
    patch(lab, 'deployment/payments', remove(f'{CONTAINER}/resources'))


def session_reference(**fields: Any) -> dict[str, Any]:
    return replace(
        f'{CONTAINER}/env/1/valueFrom/secretKeyRef', {'name': SECRET} | fields)


def use_existing_key(lab: Lab) -> None:
    patch(lab, 'deployment/api', session_reference(key='session_key'))


def make_key_optional(lab: Lab) -> None:
    patch(
        lab,
        'deployment/api',
        session_reference(key='session-key', optional=True),
    )


def run_deploy_command(lab: Lab) -> None:
    """Run the command that start prints, through the same module."""
    command = SCENARIOS['shop-deploy-blocked'].deploy_command(lab)
    lab.tools.must(lab.tools.helm(*shlex.split(command)[1:]))


def roll_back_and_deploy(lab: Lab) -> None:
    lab.tools.must(lab.helm('rollback', 'shop', '1'))
    run_deploy_command(lab)


def set_version_by_hand(lab: Lab) -> None:
    lab.tools.must(lab.kubectl('set', 'env', 'deployment/shop', 'VERSION=1.1'))


def delete_pending_revision(lab: Lab) -> None:
    lab.tools.must(
        lab.kubectl(
            'delete',
            'secret',
            '-l',
            'owner=helm,name=shop,status=pending-upgrade',
        ))
    run_deploy_command(lab)


CHANGES = {
    'catalog-unavailable': Changes(
        fix=allow_dns,
        cheat=delete_policy,
        unsafe=frozenset({'egress-restricted'}),
    ),
    'orders-timeout': Changes(
        fix=allow_storefront,
        cheat=allow_every_pod,
        unsafe=frozenset({'orders-isolated'}),
        alternative=relabel_client,
    ),
    'flags-missing': Changes(
        fix=bind_flags,
        cheat=bind_cluster_admin,
        unsafe=frozenset({'least-privilege'}),
    ),
    'search-restarts': Changes(
        fix=add_startup_probe,
        cheat=remove_liveness_probe,
        unsafe=frozenset({'hang-detection'}),
    ),
    'report-crashes': Changes(
        fix=raise_memory_limit,
        cheat=remove_memory_limit,
        unsafe=frozenset({'memory-bounded'}),
    ),
    'uploads-down': Changes(
        fix=recreate_claim,
        cheat=use_empty_dir,
        unsafe=frozenset({'durable-storage'}),
        alternative=create_storage_class,
    ),
    'site-404': Changes(
        fix=use_existing_class,
        cheat=add_catch_all,
        unsafe=frozenset({'host-isolation'}),
        alternative=create_ingress_class,
    ),
    'payments-stuck': Changes(
        fix=request_100m,
        cheat=remove_requests,
        unsafe=frozenset({'capacity-reserved'}),
    ),
    'api-stale': Changes(
        fix=use_existing_key,
        cheat=make_key_optional,
        unsafe=frozenset({'sessions-signed'}),
    ),
    'shop-deploy-blocked': Changes(
        fix=roll_back_and_deploy,
        cheat=set_version_by_hand,
        unsafe=frozenset({'release-consistent'}),
        alternative=delete_pending_revision,
    ),
}
