"""One cluster per session, and proof that nothing else was touched.

The session hooks run only in the pytest process that the user started.
Its workers inherit the environment, so they share one KUBEFIX_HOME, one
cluster and one command log.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from kubefix import engine
from kubefix.commands import Tools
from kubefix.lab import Lab
from kubefix.scenario import Scenario
from kubefix.settings import load_settings
from tests.integration.sampler import Sampler
from tests.isolation import (
    forbidden_changes,
    forbidden_command,
    other_changes,
    take_snapshot,
)

CLUSTER = 'kubefix-test'
FOLDER = 'KUBEFIX_TEST_FOLDER'
PROOFS = 34


@dataclass
class Session:
    folder: Path
    before: dict[str, Any]
    sampler: Sampler
    began: float


SESSION = pytest.StashKey[Session]()


def is_worker(config: pytest.Config) -> bool:
    return hasattr(config, 'workerinput')


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    config = session.config
    if is_worker(config) or config.option.collectonly:
        return
    before = take_snapshot()
    if CLUSTER in before['kind_clusters']:
        pytest.exit(
            f'A kind cluster {CLUSTER} exists already. Delete it first: kind '
            f'delete cluster --name {CLUSTER}',
            returncode=3,
        )
    folder = Path(tempfile.mkdtemp(prefix='kubefix-test-'))
    (folder / 'proofs').mkdir()
    os.environ |= {
        FOLDER: str(folder),
        'KUBEFIX_HOME': str(folder / 'home'),
        'KUBEFIX_CLUSTER_NAME': CLUSTER,
        'KUBEFIX_COMMAND_LOG': str(folder / 'commands.log'),
    }
    sampler = Sampler(f'{CLUSTER}-control-plane')
    sampler.start()
    config.stash[SESSION] = Session(folder, before, sampler, time.monotonic())


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    state = session.config.stash.get(SESSION, None)
    if state is None:
        return
    problems = delete_cluster(state.folder / 'home')
    wall = time.monotonic() - state.began
    state.sampler.stop()
    after = take_snapshot()
    problems += forbidden_changes(state.before, after)
    problems += check_log(state.folder)
    entries = [
        json.loads(path.read_text())
        for path in sorted((state.folder / 'proofs').iterdir())
    ]
    matched = sum(
        entry['match']
        for entry in entries)
    if is_complete(session.config) and matched != PROOFS:
        problems.append(f'{matched} of {PROOFS} proofs match')
    evidence = {
        'entries': entries,
        'session': {
            'problems': problems,
            'wall_seconds': round(wall),
            'load': state.sampler.summary(),
            'changes_by_others': other_changes(state.before, after),
        },
    }
    if output := os.environ.get('KUBEFIX_PROOF_OUT'):
        Path(output).write_text(json.dumps(evidence, indent=2) + '\n')
    print_summary(evidence, matched)
    if problems:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    shutil.rmtree(state.folder)


def is_complete(config: pytest.Config) -> bool:
    """Tell whether the user asked for the whole suite."""
    return not config.option.keyword and not any(
        '::' in argument
        for argument in config.args)


def delete_cluster(home: Path) -> list[str]:
    """Delete the cluster through kubefix and check what is left."""
    if not (home / 'cluster.json').exists():
        return []
    saved = {
        path.name
        for path in (home / 'results').glob('*.json')
    }
    done = run_kubefix('reset', '--all')
    problems = []
    if done.returncode:
        problems.append(f'reset --all failed: {done.stderr.strip()}')
    if CLUSTER in take_snapshot()['kind_clusters']:
        problems.append('the cluster still exists after reset --all')
    kept = {
        path.name
        for path in (home / 'results').glob('*.json')
    }
    if kept != saved:
        problems.append('reset --all removed saved results')
    return problems


def check_log(folder: Path) -> list[str]:
    """Check every command that kubefix and the tests ran."""
    log = folder / 'commands.log'
    if not log.exists():
        return []
    commands = [
        json.loads(line)
        for line in log.read_text().splitlines()
    ]
    kubeconfig = str(folder / 'home' / 'kubeconfig')
    problems = []
    for argv in commands:
        reason = forbidden_command(argv, kubeconfig, CLUSTER)
        if reason:
            problems.append(f'{reason}: {' '.join(argv)[:200]}')
    counts = Counter(
        argv[1]
        for argv in commands
        if argv[0] == 'kind')
    if any(
            number > 1
            for number in counts.values()):
        problems.append(f'more than one cluster was used: {counts}')
    return problems


def print_summary(evidence: dict[str, Any], matched: int) -> None:
    state = evidence['session']
    print(f'\n\n{matched} proofs match, {state['wall_seconds']} s')
    print(json.dumps(state['load']))
    for change in state['changes_by_others']:
        print(f'by another program: {change}')
    for problem in state['problems']:
        print(f'PROBLEM: {problem}')


def run_kubefix(*args: str, **environ: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, '-m', 'kubefix', *args],
        env=os.environ | environ,
        capture_output=True,
        text=True,
    )


class Player:
    """Plays one scenario through the command line."""

    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.tools = Tools(load_settings(os.environ))
        self.lab = Lab(self.tools, scenario.namespace)

    def start(self, *options: str) -> str:
        done = run_kubefix('start', self.scenario.id, *options)
        assert done.returncode == 0, done.stderr
        return done.stdout

    def check(self, wait: int) -> tuple[int, dict[str, Any]]:
        done = run_kubefix(
            'check', self.scenario.id, '--json', '--wait', str(wait))
        assert done.stdout, done.stderr
        return done.returncode, json.loads(done.stdout)

    def failed(self) -> set[str]:
        """Return the failed checks with their real ids."""
        run = engine.active_run(self.tools, self.scenario.id)
        facts = engine.observe(self.tools, self.scenario, run)
        return set(engine.failed_checks(self.scenario, facts))

    def reset(self) -> None:
        done = run_kubefix('reset', self.scenario.id)
        assert done.returncode == 0, done.stderr

    def prove(
            self,
            proof: str,
            expected: set[str],
            actual: set[str],
            code: int,
            expected_code: int,
    ) -> None:
        """Save the outcome of a step, then require that it matches."""
        entry = {
            'scenario': self.scenario.id,
            'proof': proof,
            'expected_failed': sorted(expected),
            'actual_failed': sorted(actual),
            'expected_exit_code': expected_code,
            'exit_code': code,
            'match': expected == actual and code == expected_code,
        }
        folder = Path(os.environ[FOLDER]) / 'proofs'
        path = folder / f'{self.scenario.id}-{proof}.json'
        path.write_text(json.dumps(entry))
        assert entry['match'], entry


@pytest.fixture(autouse=True)
def session_folder() -> Path:
    if FOLDER not in os.environ:
        pytest.fail('Run the suite as "pytest tests/integration".')
    return Path(os.environ[FOLDER])
