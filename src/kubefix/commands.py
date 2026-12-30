"""The only module that runs external commands, never in a shell."""

import json
import os
import signal
import subprocess
import textwrap
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from kubefix.errors import EnvironmentProblem
from kubefix.settings import Settings

DROPPED_PREFIXES = ('HELM_', 'KIND_EXPERIMENTAL_')
DROPPED_NAMES = {'KUBECONFIG', 'KIND_CLUSTER_NAME'}
MESSAGE_WIDTH = 300


@dataclass(frozen=True)
class Completed:
    code: int
    stdout: str = ''
    stderr: str = ''


class CommandTimeout(EnvironmentProblem):
    pass


type Execute = Callable[..., Completed]


def spawn(argv: list[str], environ: Mapping[str, str]) -> subprocess.Popen:
    """Start a command in its own process group."""
    try:
        return subprocess.Popen(
            argv,
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except FileNotFoundError:
        raise EnvironmentProblem(
            f'{argv[0]} was not found. Install it and try again.') from None


def kill(process: subprocess.Popen) -> None:
    """Send SIGKILL to the whole process group and collect it."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.communicate()


def execute(
        argv: list[str],
        environ: Mapping[str, str],
        stdin: str = '',
        timeout: float = 60,
) -> Completed:
    process = spawn(argv, environ)
    try:
        stdout, stderr = process.communicate(stdin, timeout)
    except subprocess.TimeoutExpired:
        kill(process)
        raise CommandTimeout(
            f'{argv[0]} did not finish within {timeout:.0f} s.') from None
    except BaseException:
        kill(process)
        raise
    return Completed(process.returncode, stdout, stderr)


class Tools:
    """docker, kind, kubectl and helm, bound to the kubefix cluster."""

    def __init__(self, settings: Settings, execute: Execute = execute):
        self.settings = settings
        self._execute = execute
        self._environ = clean_environment(settings)

    def docker(self, *args: str, timeout: float = 30) -> Completed:
        """Read from Docker. kubefix never changes Docker state here."""
        return self._run(['docker', *args], timeout=timeout)

    def kind(self, *args: str, timeout: float = 300) -> Completed:
        return self._run(
            ['kind', *args, '--kubeconfig', str(self.settings.kubeconfig)],
            timeout=timeout,
        )

    def kubectl(
            self,
            *args: str,
            stdin: str = '',
            timeout: float = 60,
    ) -> Completed:
        return self._run(
            [*self._kubectl_prefix(), *args], stdin=stdin, timeout=timeout)

    def helm(self, *args: str, timeout: float = 120) -> Completed:
        return self._run([*self._helm_prefix(), *args], timeout=timeout)

    def spawn_helm(self, *args: str) -> subprocess.Popen:
        argv = [*self._helm_prefix(), *args]
        self._log(argv)
        return spawn(argv, self._environ)

    def kubectl_json(self, *args: str, timeout: float = 60) -> Any:
        """Run a read that succeeds whenever the cluster answers."""
        done = self.must(self.kubectl(*args, '-o', 'json', timeout=timeout))
        return json.loads(done.stdout) if done.stdout.strip() else {}

    def must(self, done: Completed) -> Completed:
        if done.code:
            raise EnvironmentProblem(
                f'The cluster {self.settings.cluster} did not accept a '
                f'command: {last_line(done.stderr)}')
        return done

    def _kubectl_prefix(self) -> list[str]:
        return [
            'kubectl',
            '--kubeconfig',
            str(self.settings.kubeconfig),
            '--context',
            self.settings.context,
        ]

    def _helm_prefix(self) -> list[str]:
        return [
            'helm',
            '--kubeconfig',
            str(self.settings.kubeconfig),
            '--kube-context',
            self.settings.context,
        ]

    def _run(
            self,
            argv: list[str],
            stdin: str = '',
            timeout: float = 60,
    ) -> Completed:
        self._log(argv)
        return self._execute(
            argv, self._environ, stdin=stdin, timeout=max(timeout, 1))

    def _log(self, argv: list[str]) -> None:
        if self.settings.command_log is None:
            return
        # One O_APPEND write per line, so parallel processes do not mix.
        line = (json.dumps(argv) + '\n').encode()
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        descriptor = os.open(self.settings.command_log, flags, 0o600)
        try:
            os.write(descriptor, line)
        finally:
            os.close(descriptor)


def clean_environment(settings: Settings) -> dict[str, str]:
    environ = {
        name: value
        for name, value in settings.environ.items()
        if name not in DROPPED_NAMES and not name.startswith(DROPPED_PREFIXES)
    }
    folders = {
        variable: str(folder)
        for variable, folder in settings.tool_folders.items()
    }
    return environ | folders | {'KUBERC': 'off'}


def last_line(text: str) -> str:
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
    ]
    if not lines:
        return 'no details were given'
    return textwrap.shorten(lines[-1], MESSAGE_WIDTH, placeholder=' ...')
