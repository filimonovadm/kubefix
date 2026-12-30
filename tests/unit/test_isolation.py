import copy

import pytest

from tests.isolation import forbidden_changes, forbidden_command, other_changes

CONFIG = '/home/kubeconfig'
KUBECTL = ['kubectl', '--kubeconfig', CONFIG, '--context']
HELM = ['helm', '--kubeconfig', CONFIG, '--kube-context']
KIND = ['--kubeconfig', CONFIG]


@pytest.mark.parametrize(
    'argv',
    [
        ['docker', 'ps', '-a'],
        ['docker', 'inspect', 'abc'],
        ['kind', 'create', 'cluster', '--name', 'kubefix-test', *KIND],
        ['kind', 'delete', 'cluster', '--name', 'kubefix-test', *KIND],
        [*KUBECTL, 'kind-kubefix-test', 'delete', 'namespace', 'a'],
        [*KUBECTL, 'kind-kubefix-test', 'apply', '--server-side'],
        [*HELM, 'kind-kubefix-test', 'list'],
    ],
)
def test_allowed_commands(argv):
    assert forbidden_command(argv, CONFIG, 'kubefix-test') is None


@pytest.mark.parametrize(
    'argv',
    [
        ['docker', 'rm', 'abc'],
        ['docker', 'start', 'abc'],
        ['docker', 'network', 'rm', 'kind'],
        ['kind', 'delete', 'cluster', '--name', 'staging', *KIND],
        ['kind', 'delete', 'cluster', '--name', 'kubefix-test'],
        ['kind', 'delete', 'clusters', '--all', *KIND],
        ['kubectl', 'get', 'pods'],
        [*KUBECTL, 'kind-staging', 'get', 'pods'],
        [*KUBECTL, 'kind-kubefix-test', 'get', 'pods', '--context=other'],
        [*KUBECTL, 'kind-kubefix-test', 'get', 'pods', '--server', 'x'],
        [*HELM, 'kind-staging', 'list'],
        ['helm', 'list'],
        ['sh', '-c', 'true'],
    ],
)
def test_forbidden_commands(argv):
    assert forbidden_command(argv, CONFIG, 'kubefix-test')


def snapshot():
    def state(name, running):
        return {
            'name': name,
            'status': 'running' if running else 'exited',
            'running': running,
            'started_at': 'a',
            'finished_at': 'b',
            'restarts': 0,
        }

    return {
        'kubeconfig': 'x',
        'kind_network': 'n',
        'kind_clusters': ['staging'],
        'containers': {
            '1': state('/stopped', False),
            '2': state('/busy', True),
        },
    }


def test_other_programs_may_work_meanwhile():
    before = snapshot()
    after = copy.deepcopy(before)
    after['containers']['3'] = after['containers'].pop('2')
    after['kind_clusters'].append('new')
    assert forbidden_changes(before, after) == []
    assert other_changes(before, after) == [
        'appeared: /busy', 'running container changed: /busy']


def test_forbidden_changes_are_found():
    before = snapshot()
    after = copy.deepcopy(before)
    after['kubeconfig'] = 'y'
    after['kind_network'] = 'm'
    after['kind_clusters'] = []
    after['containers']['1']['started_at'] = 'now'
    assert len(forbidden_changes(before, after)) == 4
    del after['containers']['1']
    assert len(forbidden_changes(before, after)) == 4
