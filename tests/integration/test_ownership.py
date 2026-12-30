"""kubefix must not touch a cluster that only looks like its own."""

import json
import subprocess

import pytest

from kubefix import images
from tests.integration.conftest import run_kubefix

NAME = 'kubefix-decoy'


def docker(*args):
    done = subprocess.run(
        ['docker', *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def decoy():
    identity = docker(
        'run',
        '--detach',
        '--name',
        f'{NAME}-control-plane',
        '--label',
        f'io.x-k8s.kind.cluster={NAME}',
        '--network',
        'none',
        '--entrypoint',
        'sleep',
        images.NODE,
        'infinity',
    ).splitlines()[-1]
    yield identity
    docker('rm', '--force', identity)


def test_a_decoy_is_refused(decoy, tmp_path):
    before = json.loads(docker('inspect', decoy))[0]
    assert before['State']['Running']
    for command in (('start', 'orders-timeout'), ('reset', '--all')):
        done = run_kubefix(
            *command,
            KUBEFIX_CLUSTER_NAME=NAME,
            KUBEFIX_HOME=str(tmp_path / 'home'),
        )
        assert done.returncode == 3
        assert 'no record that kubefix created it' in done.stderr
        assert done.stdout == ''
    after = json.loads(docker('inspect', decoy))[0]
    assert after['Id'] == before['Id'] == decoy
    assert after['State'] == before['State']
