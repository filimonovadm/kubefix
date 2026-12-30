import json

import pytest

from kubefix.cluster import delete_cluster, ensure_cluster, require_cluster
from kubefix.errors import EnvironmentProblem, UsageError
from kubefix.settings import load_settings
from tests.unit.fake import container, environment, make_tools

NODE = 'kubefix-control-plane'
FOREIGN = 'f' * 64


def changing_calls(host):
    """Return the calls that could change Docker or another cluster."""
    return [
        call
        for call in host.calls
        if call[0] == 'kind'
    ]


def refuse_everything(tools, host, message):
    host.calls.clear()
    before = json.dumps(host.containers)
    for command in (ensure_cluster, delete_cluster, require_cluster):
        with pytest.raises(EnvironmentProblem, match=message):
            command(tools)
    assert changing_calls(host) == []
    assert json.dumps(host.containers) == before


def test_create_use_and_delete(tools, host):
    record = ensure_cluster(tools)
    assert record['name'] == 'kubefix'
    assert record['container_id'] == 'a' * 64
    assert record['baseline']['storageclasses'] == ['standard']
    assert ensure_cluster(tools) == record
    assert len(host.called('kind', 'create')) == 1
    assert delete_cluster(tools)
    assert host.containers == []
    assert not tools.settings.cluster_file.exists()
    [call] = host.called('kind', 'delete')
    assert call[call.index('--name') + 1] == 'kubefix'


def test_a_foreign_cluster_without_a_record(tools, host):
    host.containers = [container(NODE, 'kubefix')]
    refuse_everything(tools, host, 'no record that kubefix created it')


def test_a_name_that_differs_from_the_record(tmp_path, tools, host):
    ensure_cluster(tools)
    host.containers.append(
        container('kubefix-two-control-plane', 'kubefix-two', FOREIGN))
    other = make_tools(
        tools.settings.home, host, KUBEFIX_CLUSTER_NAME='kubefix-two')
    refuse_everything(other, host, 'belongs to cluster kubefix')


def test_a_new_name_does_not_forget_the_recorded_cluster(tools, host):
    ensure_cluster(tools)
    other = make_tools(
        tools.settings.home, host, KUBEFIX_CLUSTER_NAME='kubefix-two')
    with pytest.raises(EnvironmentProblem, match='belongs to cluster'):
        ensure_cluster(other)
    assert len(host.called('kind', 'create')) == 1
    assert require_cluster(tools)


@pytest.mark.parametrize('label', [None, 'staging'])
def test_a_container_without_the_label(label, tools, host):
    ensure_cluster(tools)
    host.containers = [container(NODE, label)]
    refuse_everything(tools, host, 'does not have the label')


def test_a_container_with_another_id(tools, host):
    ensure_cluster(tools)
    host.containers = [container(NODE, 'kubefix', FOREIGN)]
    refuse_everything(tools, host, 'not the one that kubefix created')


def test_a_container_with_another_name(tools, host):
    ensure_cluster(tools)
    host.containers = [container('kubefix-worker', 'kubefix')]
    refuse_everything(tools, host, 'its container is named kubefix-worker')


def test_an_additional_container_with_the_label(tools, host):
    """kind would delete it together with the cluster."""
    ensure_cluster(tools)
    host.containers.append(container('mine', 'kubefix', FOREIGN))
    refuse_everything(tools, host, 'containers that kubefix did not create')


def test_creation_killed_before_the_record(tools, host):
    host.kind_hangs = True
    with pytest.raises(EnvironmentProblem, match='not ready within 300 s'):
        ensure_cluster(tools)
    host.containers = [container(NODE, 'kubefix')]
    refuse_everything(tools, host, 'kind delete cluster --name kubefix')


def test_creation_killed_after_the_record(tools, host):
    host.api_error = 'connection refused'
    with pytest.raises(EnvironmentProblem):
        ensure_cluster(tools)
    host.api_error = ''
    with pytest.raises(EnvironmentProblem, match='not created completely'):
        ensure_cluster(tools)
    assert delete_cluster(tools)
    assert host.containers == []


def test_docker_is_down(tools, host):
    host.docker_error = 'Cannot connect to the Docker daemon'
    refuse_everything(tools, host, 'Docker did not answer: Cannot connect')


def test_memory_is_short(tools, host):
    host.containers = [container('staging-control-plane', 'staging')]
    host.kind_error = (
        'Creating cluster\nERROR: failed to create cluster: could not find a '
        'log line\nStack Trace:')
    with pytest.raises(EnvironmentProblem) as error:
        ensure_cluster(tools)
    assert 'could not find a log line' in str(error.value)
    assert 'short of memory' in str(error.value)
    assert not any(
        'staging' in ' '.join(call)
        for call in host.calls)
    assert len(changing_calls(host)) == 1


def test_the_node_is_stopped(tools, host):
    ensure_cluster(tools)
    host.containers[0]['State']['Running'] = False
    host.calls.clear()
    with pytest.raises(EnvironmentProblem, match=f'docker start {NODE}'):
        ensure_cluster(tools)
    assert changing_calls(host) == []
    assert delete_cluster(tools), 'a stopped cluster is still owned'


def test_the_api_does_not_answer(tools, host):
    ensure_cluster(tools)
    host.api_error = 'connection refused'
    with pytest.raises(EnvironmentProblem, match='connection refused'):
        require_cluster(tools)


def test_a_cluster_deleted_by_hand_is_created_again(tools, host):
    ensure_cluster(tools)
    host.containers = []
    with pytest.raises(EnvironmentProblem, match='does not exist'):
        require_cluster(tools)
    assert ensure_cluster(tools)
    assert len(host.called('kind', 'create')) == 2


@pytest.mark.parametrize(
    'name',
    ['staging', 'kubefix-', 'kubefix-A', 'kubefix-a-b', 'kubefix\n', 'my'],
)
def test_names_outside_the_pattern(name, tmp_path):
    with pytest.raises(UsageError):
        load_settings(environment(tmp_path, KUBEFIX_CLUSTER_NAME=name))
