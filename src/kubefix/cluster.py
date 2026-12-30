"""The kind cluster: creation, proof of ownership and deletion."""

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any

from kubefix import images
from kubefix.commands import CommandTimeout, Tools, last_line
from kubefix.errors import EnvironmentProblem, ForeignFiles
from kubefix.files import (
    ADVICE,
    check_parents,
    is_file,
    is_folder,
    lock,
    read_own,
    refuse_links,
    remove_copy,
    remove_file,
    write_json,
)
from kubefix.manifests import HERE
from kubefix.runs import remove_all_runs
from kubefix.settings import CLUSTER_NAME, Settings

log = logging.getLogger('kubefix')

CLUSTER_LABEL = 'io.x-k8s.kind.cluster'
CREATE_TIMEOUT = 300
READY_TIMEOUT = 15
LOCK_TIMEOUT = CREATE_TIMEOUT + 60
HEX_64 = re.compile(r'[0-9a-f]{64}')

# Cluster-scoped kinds that a scenario may own. What exists right after
# the cluster was created is never removed by a scenario reset.
BASELINE_KINDS = (
    'clusterroles',
    'clusterrolebindings',
    'ingressclasses',
    'persistentvolumes',
    'storageclasses',
)


RECORD_FIELDS = {'name', 'container_id', 'kubeconfig_sha256', 'ready'}
READY_FIELDS = RECORD_FIELDS | {'kubernetes_version', 'baseline'}


@dataclass(frozen=True)
class Node:
    id: str
    name: str
    label: str | None
    running: bool


def check_home(settings: Settings) -> None:
    """Refuse a home in which kubefix or its tools cannot write."""
    home = settings.home
    charts = [
        settings.charts / chart.name
        for chart in (HERE / 'charts').iterdir()
    ]
    folders = [settings.active, settings.results, home / 'locks', *charts]
    for folder in folders:
        check_parents(home, folder)
        is_folder(folder)
    for file in (settings.kubeconfig, settings.last_error):
        is_file(file)
    for folder in settings.tool_folders.values():
        check_parents(home, folder)
        refuse_links(folder)


def read_record(settings: Settings) -> dict[str, Any] | None:
    return read_own(settings.home, settings.cluster_file, is_record)


def is_record(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    fields = READY_FIELDS if data.get('ready') is True else RECORD_FIELDS
    return (
        data.keys() == fields
        and type(data['ready']) is bool
        and CLUSTER_NAME.fullmatch(str(data['name'])) is not None
        and HEX_64.fullmatch(str(data['container_id'])) is not None
        and HEX_64.fullmatch(str(data['kubeconfig_sha256'])) is not None
        and (not data['ready'] or is_baseline(data['baseline']))
        and isinstance(data.get('kubernetes_version', ''), str))


def is_baseline(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and data.keys() == set(BASELINE_KINDS)
        and all(
            isinstance(names, list)
            for names in data.values()))


def find_nodes(tools: Tools) -> list[Node]:
    """Find containers that carry the cluster's name or its label."""
    cluster = tools.settings.cluster
    ids: set[str] = set()
    for condition in (
        f'label={CLUSTER_LABEL}={cluster}',
        f'name=^/?{tools.settings.node}$',
    ):
        done = read_docker(
            tools, 'ps', '-a', '-q', '--no-trunc', '--filter', condition)
        ids.update(done.split())
    if not ids:
        return []
    found = json.loads(
        read_docker(tools, 'inspect', '--type', 'container', *sorted(ids)))
    return [
        Node(
            id=item['Id'],
            name=item['Name'].lstrip('/'),
            label=(item['Config'].get('Labels') or {}).get(CLUSTER_LABEL),
            running=item['State']['Running'],
        )
        for item in found
    ]


def read_docker(tools: Tools, *args: str) -> str:
    done = tools.docker(*args)
    if done.code:
        raise EnvironmentProblem(
            f'Docker did not answer: {last_line(done.stderr)}. Start Docker '
            'and try again.')
    return done.stdout


def owned_node(tools: Tools) -> Node | None:
    """Return the node of the owned cluster, None if there is none.

    Raise EnvironmentProblem if a cluster exists that is not proven to
    be the one kubefix created.
    """
    nodes = find_nodes(tools)
    if not nodes:
        return None
    settings = tools.settings
    record = read_record(settings) or {}
    reason = ownership_problem(nodes, record, settings.cluster, settings.node)
    if reason:
        raise EnvironmentProblem(
            f'A cluster named {settings.cluster} exists, but {reason}. '
            'kubefix did not touch it. If you are sure that it is not needed, '
            f'delete it yourself: kind delete cluster --name '
            f'{settings.cluster}')
    return nodes[0]


def ownership_problem(
        nodes: list[Node],
        record: dict[str, Any],
        cluster: str,
        node_name: str,
) -> str | None:
    if not record:
        return 'there is no record that kubefix created it'
    if record.get('name') != cluster:
        return f'this KUBEFIX_HOME belongs to cluster {record.get('name')}'
    if len(nodes) > 1:
        return 'it has containers that kubefix did not create'
    node = nodes[0]
    if node.name != node_name:
        return f'its container is named {node.name}'
    if node.label != cluster:
        return 'its container does not have the label of this cluster'
    if node.id != record.get('container_id'):
        return 'its container is not the one that kubefix created'
    return None


def require_cluster(tools: Tools) -> dict[str, Any]:
    """Return the cluster record, or explain why it cannot be used."""
    settings = tools.settings
    check_home(settings)
    node = owned_node(tools)
    if node is None:
        raise EnvironmentProblem(
            f'The cluster {settings.cluster} does not exist. Run "kubefix '
            'reset --all" to clear old state, then start a scenario.')
    if not node.running:
        raise EnvironmentProblem(
            f'The node container {node.name} is stopped. Start it with '
            f'"docker start {node.name}", or run "kubefix reset --all".')
    record = read_record(settings)
    if not record['ready']:
        raise EnvironmentProblem(
            f'The cluster {settings.cluster} was not created completely. Run '
            '"kubefix reset --all" and start again.')
    deadline = time.monotonic() + READY_TIMEOUT
    done = tools.kubectl('get', '--raw', '/readyz', timeout=30)
    while done.code and time.monotonic() < deadline:
        time.sleep(1)
        done = tools.kubectl('get', '--raw', '/readyz', timeout=30)
    if done.code:
        raise EnvironmentProblem(
            f'The API server of {settings.cluster} does not answer: '
            f'{last_line(done.stderr)}. Wait a minute and try again, or run '
            '"kubefix reset --all".')
    return record


def ensure_cluster(tools: Tools) -> dict[str, Any]:
    """Create the cluster if there is none. Safe to call in parallel."""
    settings = tools.settings
    check_home(settings)
    with lock(settings.home, 'cluster', LOCK_TIMEOUT):
        if owned_node(tools) is None:
            forget_cluster(tools)
            refuse_foreign_kubeconfig(settings)
            create_cluster(tools)
        return require_cluster(tools)


def create_cluster(tools: Tools) -> None:
    settings = tools.settings
    log.info(
        'Creating the kind cluster %s. This takes a minute or two.',
        settings.cluster,
    )
    try:
        done = tools.kind(
            'create',
            'cluster',
            '--name',
            settings.cluster,
            '--image',
            images.NODE,
            '--wait',
            '180s',
            timeout=CREATE_TIMEOUT,
        )
    except CommandTimeout:
        raise EnvironmentProblem(
            f'The cluster was not ready within {CREATE_TIMEOUT} s. '
            f'{memory_advice()} If a part of it was left behind, delete it '
            f'with: kind delete cluster --name {settings.cluster}') from None
    if done.code:
        raise EnvironmentProblem(
            f'kind could not create the cluster: {error_line(done.stderr)}. '
            f'{memory_advice()}')
    nodes = find_nodes(tools)
    if len(nodes) != 1:
        raise EnvironmentProblem(
            'kind reported success, but its node container was not found.')
    record = {
        'name': settings.cluster,
        'container_id': nodes[0].id,
        'kubeconfig_sha256': digest(settings),
        'ready': False,
    }
    write_json(settings.home, settings.cluster_file, record)
    version = tools.kubectl_json('version')
    write_json(
        settings.home,
        settings.cluster_file,
        record | {
            'kubernetes_version': version['serverVersion']['gitVersion'],
            'baseline': {
                kind: names(tools, kind)
                for kind in BASELINE_KINDS
            },
            'ready': True,
        },
    )


def delete_cluster(tools: Tools) -> bool:
    """Delete the owned cluster. Return False if there was none."""
    settings = tools.settings
    check_home(settings)
    with lock(settings.home, 'cluster', LOCK_TIMEOUT):
        record = read_record(settings)
        found = owned_node(tools) is not None
        if found:
            # kind rewrites this file, so it must not be a foreign one.
            if not is_own_kubeconfig(tools, record):
                raise ForeignFiles(
                    f'{settings.kubeconfig} holds other clusters, comments '
                    'or other content that kubefix did not create. The '
                    f'cluster was not deleted. {ADVICE}')
            done = tools.kind('delete', 'cluster', '--name', settings.cluster)
            if done.code:
                raise EnvironmentProblem(
                    'kind could not delete the cluster: '
                    f'{error_line(done.stderr)}')
            remove_file(settings.home, settings.kubeconfig)
        forget_cluster(tools)
        return found


def forget_cluster(tools: Tools) -> None:
    """Remove the files that kubefix wrote about a deleted cluster."""
    settings = tools.settings
    record = read_record(settings)
    if record and record['name'] != settings.cluster:
        raise EnvironmentProblem(
            f'This KUBEFIX_HOME belongs to cluster {record['name']}. Use '
            'another KUBEFIX_HOME for a second cluster.')
    remove_all_runs(settings)
    for chart in (HERE / 'charts').iterdir():
        remove_copy(settings.home, chart, settings.charts / chart.name)
    if record:
        if is_own_kubeconfig(tools, record):
            remove_file(settings.home, settings.kubeconfig)
        remove_file(settings.home, settings.cluster_file)


def refuse_foreign_kubeconfig(settings: Settings) -> None:
    """kind would change an existing file, or fail on its lock."""
    for path in (
        settings.kubeconfig,
        settings.kubeconfig.with_name('kubeconfig.lock'),
    ):
        if os.path.lexists(path):
            raise ForeignFiles(
                f'{path} exists, but kubefix did not create it. No cluster '
                f'was created. {ADVICE}')


def is_own_kubeconfig(tools: Tools, record: dict[str, Any]) -> bool:
    """Accept the file of kind, also with settings changed by a tool.

    kubectl or kubens may set the namespace of the context, for example.
    Such a file has no other clusters and nothing that kubectl does not
    know, such as a comment. Its indentation may differ.
    """
    settings = tools.settings
    path = settings.kubeconfig
    if not is_file(path) or digest(settings) == record['kubeconfig_sha256']:
        return True
    text = tools.kubectl('config', 'view', '--raw')
    if text.code:
        return False
    known = yaml_lines(text.stdout) | {'', '---', 'preferences: {}'}
    if not yaml_lines(path.read_text(errors='replace')) <= known:
        return False
    view = tools.kubectl_json('config', 'view', '--raw')
    names = [
        item['name']
        for kind in ('clusters', 'users')
        for item in view.get(kind) or []
    ]
    names += [
        context['context']['cluster']
        for context in view.get('contexts') or []
    ]
    return set(names) == {settings.context}


def yaml_lines(text: str) -> set[str]:
    """Return the lines without their indentation and list markers."""
    return {
        line.strip().removeprefix('- ').lstrip()
        for line in text.splitlines()
    }


def digest(settings: Settings) -> str:
    return hashlib.sha256(settings.kubeconfig.read_bytes()).hexdigest()


def names(tools: Tools, kind: str) -> list[str]:
    items = tools.kubectl_json('get', kind)['items']
    return sorted(
        item['metadata']['name']
        for item in items)


def error_line(stderr: str) -> str:
    """Pick the line in which kind names the error."""
    for line in stderr.splitlines():
        if line.startswith('ERROR:'):
            return line.removeprefix('ERROR:').strip().rstrip('.')
    return last_line(stderr)


def memory_advice() -> str:
    return (
        'If other clusters are running, Docker may be short of memory: stop '
        'them yourself or give Docker more memory, then try again.')
