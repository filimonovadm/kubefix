"""What the suite may not change, and the commands it may run."""

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

type Snapshot = dict[str, Any]

DOCKER_READS = {'ps', 'inspect'}
OVERRIDES = {
    '--cluster',
    '--context',
    '--kube-apiserver',
    '--kube-context',
    '--kubeconfig',
    '--server',
    '-s',
}


def read(*argv: str) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, check=True)
    return done.stdout


def take_snapshot() -> Snapshot:
    ids = read('docker', 'ps', '-aq', '--no-trunc').split()
    found = json.loads(read('docker', 'inspect', *ids)) if ids else []
    listing = ['docker', 'network', 'ls', '--no-trunc', '-q']
    networks = read(*listing, '--filter', 'name=^kind$')
    config = Path.home() / '.kube' / 'config'
    return {
        'kubeconfig': (
            hashlib.sha256(config.read_bytes()).hexdigest()
            if config.exists() else None),
        'kind_network': networks.strip() or None,
        'kind_clusters': read('kind', 'get', 'clusters').split(),
        'containers': {
            item['Id']: {
                'name': item['Name'],
                'status': item['State']['Status'],
                'running': item['State']['Running'],
                'started_at': item['State']['StartedAt'],
                'finished_at': item['State']['FinishedAt'],
                'restarts': item['RestartCount'],
            }
            for item in found
        },
    }


def forbidden_changes(before: Snapshot, after: Snapshot) -> list[str]:
    problems = []
    if before['kubeconfig'] != after['kubeconfig']:
        problems.append('~/.kube/config changed')
    if before['kind_network'] not in (None, after['kind_network']):
        problems.append('the Docker network kind changed')
    for name in before['kind_clusters']:
        if name not in after['kind_clusters']:
            problems.append(f'the kind cluster {name} is gone')
    for identity, state in before['containers'].items():
        now = after['containers'].get(identity)
        if not state['running'] and state != now:
            problems.append(f'the stopped container {state['name']} changed')
    return problems


def other_changes(before: Snapshot, after: Snapshot) -> list[str]:
    """Describe what other programs did meanwhile. It is no failure."""
    old = before['containers']
    new = after['containers']
    changes = [
        f'appeared: {new[identity]['name']}'
        for identity in new.keys() - old.keys()
    ]
    for identity, state in old.items():
        if state['running'] and state != new.get(identity):
            changes.append(f'running container changed: {state['name']}')
    return sorted(changes)


def forbidden_command(
        argv: list[str], kubeconfig: str, cluster: str) -> str | None:
    """Return why the command breaks the isolation, or None."""
    context = f'kind-{cluster}'
    match argv:
        case ['docker', command, *_]:
            if command in DOCKER_READS:
                return None
            return 'docker may only read'
        case [
            'kind', 'create' | 'delete', 'cluster', '--name', name, *_,
            '--kubeconfig', config,
        ]:
            if (name, config) == (cluster, kubeconfig):
                return None
            return 'kind names another cluster or kubeconfig'
        case ['kubectl', '--kubeconfig', config, '--context', used, *rest]:
            pass
        case ['helm', '--kubeconfig', config, '--kube-context', used, *rest]:
            pass
        case _:
            return 'unexpected command'
    if (config, used) != (kubeconfig, context):
        return 'another kubeconfig or context'
    if any(
            word.partition('=')[0] in OVERRIDES
            for word in rest):
        return 'the context is overridden'
    return None
