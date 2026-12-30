import json
import subprocess
import sys
import time

import pytest

from kubefix.commands import CommandTimeout, Tools, execute
from kubefix.errors import EnvironmentProblem
from kubefix.settings import load_settings
from tests.unit.fake import environment


def record_calls(home, **extra):
    calls = []

    def fake(argv, environ, stdin='', timeout=60):
        calls.append((argv, environ))

    return Tools(load_settings(environment(home, **extra)), fake), calls


def test_every_tool_gets_the_dedicated_cluster(tmp_path):
    tools, calls = record_calls(tmp_path, KUBEFIX_CLUSTER_NAME='kubefix-test')
    tools.kubectl('get', 'pods')
    tools.helm('list')
    tools.kind('delete', 'cluster')
    config = str(tmp_path / 'kubeconfig')
    context = 'kind-kubefix-test'
    assert [
        argv
        for argv, _ in calls
    ] == [
        [
            'kubectl', '--kubeconfig', config, '--context', context, 'get',
            'pods',
        ],
        ['helm', '--kubeconfig', config, '--kube-context', context, 'list'],
        ['kind', 'delete', 'cluster', '--kubeconfig', config],
    ]


def test_inherited_settings_are_dropped(tmp_path):
    tools, calls = record_calls(
        tmp_path,
        KUBECONFIG='/other',
        HELM_KUBECONTEXT='production',
        HELM_KUBEAPISERVER='https://production',
        KIND_CLUSTER_NAME='staging',
        KIND_EXPERIMENTAL_PROVIDER='podman',
        LANG='C',
    )
    tools.kubectl('version')
    _, environ = calls[0]
    assert environ['LANG'] == 'C'
    assert not {
        'KUBECONFIG',
        'HELM_KUBECONTEXT',
        'HELM_KUBEAPISERVER',
        'KIND_CLUSTER_NAME',
        'KIND_EXPERIMENTAL_PROVIDER',
    } & environ.keys()
    for name in (
        'KUBECACHEDIR',
        'HELM_CACHE_HOME',
        'HELM_CONFIG_HOME',
        'HELM_DATA_HOME',
    ):
        assert environ[name].startswith(str(tmp_path))


def test_the_log_is_off_by_default(tmp_path):
    tools, _ = record_calls(tmp_path / 'home')
    tools.kubectl('get', 'pods')
    assert list(tmp_path.iterdir()) == []


def test_parallel_processes_share_one_log(tmp_path):
    log = tmp_path / 'commands.log'
    script = (
        'import os\n'
        'from kubefix.commands import Completed, Tools\n'
        'from kubefix.settings import load_settings\n'
        'tools = Tools(load_settings(os.environ), lambda *a, **k: None)\n'
        'for _ in range(200):\n'
        "    tools.kubectl('get', 'x' * 5000)\n")
    environ = environment(
        tmp_path, KUBEFIX_COMMAND_LOG=str(log), PYTHONPATH=':'.join(sys.path))
    processes = [
        subprocess.Popen([sys.executable, '-c', script], env=environ)
        for _ in range(4)
    ]
    assert [
        process.wait()
        for process in processes
    ] == [0] * 4
    lines = [
        json.loads(line)
        for line in log.read_text().splitlines()
    ]
    assert len(lines) == 800
    assert all(
        line[-1] == 'x' * 5000
        for line in lines)


def test_a_missing_program(tmp_path):
    with pytest.raises(EnvironmentProblem, match='kubefix-none was not found'):
        execute(['kubefix-none'], {'PATH': str(tmp_path)})


def test_a_timeout_kills_the_whole_group():
    began = time.monotonic()
    with pytest.raises(CommandTimeout):
        execute(
            ['sh', '-c', 'sleep 30 & sleep 30'],
            {'PATH': '/usr/bin:/bin'},
            timeout=0.3,
        )
    assert time.monotonic() - began < 10
