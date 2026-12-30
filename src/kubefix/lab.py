"""Access to the live objects of one scenario."""

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kubefix import facts as fact
from kubefix.commands import CommandTimeout, Tools
from kubefix.facts import Facts, Manifest
from kubefix.files import copy_folder
from kubefix.manifests import HERE

VISITOR = 'visitor'
REQUEST_TIMEOUT = 12
CONNECT_TIMEOUT = 2

REQUEST_SCRIPT = '''
import concurrent.futures, json, sys, urllib.error, urllib.request

def fetch(item):
    name, (url, host) = item
    headers = {'Host': host} if host else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:
            status, body, error = reply.status, reply.read(), None
    except urllib.error.HTTPError as reply:
        status, body, error = reply.code, reply.read(), None
    except Exception as problem:
        status, body, error = None, b'', str(problem)
    text = body[:2000].decode('utf-8', 'replace')
    return name, {'status': status, 'body': text, 'error': error}

items = json.loads(sys.argv[1]).items()
with concurrent.futures.ThreadPoolExecutor() as pool:
    print(json.dumps(dict(pool.map(fetch, items))))
'''.replace('TIMEOUT', str(REQUEST_TIMEOUT))

CONNECT_SCRIPT = '''
import socket, sys

try:
    socket.create_connection((sys.argv[1], 8080), TIMEOUT).close()
    print('open')
except OSError:
    print('closed')
'''.replace('TIMEOUT', str(CONNECT_TIMEOUT))


class Lab:
    def __init__(
            self, tools: Tools, namespace: str, deadline: float | None = None):
        self.tools = tools
        self.namespace = namespace
        self._deadline = deadline

    def beside(self, namespace: str) -> 'Lab':
        """Return the same access to another namespace."""
        return Lab(self.tools, namespace, self._deadline)

    def create(self, *objects: Manifest) -> None:
        self._send(objects, 'create')

    def apply(self, *objects: Manifest) -> None:
        self._send(
            objects,
            'apply',
            '--server-side',
            '--force-conflicts',
            '--field-manager=kubefix',
        )

    def create_file(self, name: str) -> None:
        text = (HERE / 'static' / name).read_text()
        self.tools.must(
            self.tools.kubectl(
                'create', '-f', '-', stdin=text, timeout=self.remaining()))

    def _send(self, objects: tuple[Manifest, ...], *command: str) -> None:
        bundle = {'apiVersion': 'v1', 'kind': 'List', 'items': objects}
        self.tools.must(
            self.kubectl(*command, '-f', '-', stdin=json.dumps(bundle)))

    def kubectl(self, *args: str, stdin: str = ''):
        return self.tools.kubectl(
            '-n', self.namespace, *args, stdin=stdin, timeout=self.remaining())

    def helm(self, *args: str):
        return self.tools.helm(
            *args, '-n', self.namespace, timeout=self.remaining())

    def remaining(self, default: float = 60) -> float:
        if self._deadline is None:
            return default
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise CommandTimeout('The time limit was reached.')
        return min(default, left)

    def wait(self, reached: Callable[[Facts], bool], kinds: str) -> None:
        """Wait for a state on the way to the broken one."""
        while not reached(self.objects(kinds)):
            self.remaining()
            time.sleep(1)

    def objects(self, *kinds: str) -> Facts:
        """Read objects of the namespace, by kind and name."""
        found: dict[str, dict[str, Manifest]] = {}
        listing = self.tools.kubectl_json(
            '-n',
            self.namespace,
            'get',
            ','.join(kinds),
            timeout=self.remaining(),
        )
        for item in listing.get('items', []):
            if item['kind'] == 'Secret':
                # The checks need names and UIDs, never the content.
                item.pop('data', None)
            name = item['metadata']['name']
            found.setdefault(item['kind'], {})[name] = item
        return {'objects': found}

    def everywhere(self, *kinds: str) -> dict[str, list[Manifest]]:
        """Read objects of all namespaces, by kind."""
        found: dict[str, list[Manifest]] = {}
        listing = self.tools.kubectl_json(
            'get', ','.join(kinds), '-A', timeout=self.remaining())
        for item in listing.get('items', []):
            found.setdefault(item['kind'], []).append(item)
        return found

    def requests(self, facts: Facts, **targets: Any) -> dict[str, Manifest]:
        """Send HTTP requests from the visitor pod.

        A target is a URL, or a pair of a URL and a Host header.
        """
        if not targets:
            return {}
        plan = {
            name: target if isinstance(target, tuple) else (target, None)
            for name, target in targets.items()
        }
        output = self._python(facts, VISITOR, REQUEST_SCRIPT, json.dumps(plan))
        if output is None:
            missing = {'status': None, 'body': '', 'error': 'no visitor pod'}
            return dict.fromkeys(plan, missing)
        return json.loads(output)

    def connections(self, facts: Facts, source: str, target: str) -> list[str]:
        """Try TCP from the source to every ready pod of the target.

        The list is empty if there was nothing to try with.
        """
        outcomes = []
        for pod in fact.ready_pods(facts, target):
            address = pod['status']['podIP']
            output = self._python(facts, source, CONNECT_SCRIPT, address)
            if output is None:
                return []
            outcomes.append(output.strip())
        return outcomes

    def serving(self, facts: Facts, name: str) -> bool:
        """Ask a ready pod itself whether it serves."""
        output = self._python(
            facts,
            name,
            REQUEST_SCRIPT,
            json.dumps({'self': ('http://127.0.0.1:8080/healthz', None)}),
        )
        return output is not None and json.loads(
            output)['self']['status'] == 200

    def logs(self, facts: Facts, name: str) -> str:
        lines = [
            self.kubectl('logs', pod['metadata']['name'], '--tail=20').stdout
            for pod in fact.ready_pods(facts, name)
        ]
        return ''.join(lines)

    def _python(
            self,
            facts: Facts,
            deployment: str,
            script: str,
            argument: str,
    ) -> str | None:
        """Run a script in a ready pod, None if there was no way."""
        for pod in fact.ready_pods(facts, deployment):
            done = self.kubectl(
                'exec',
                pod['metadata']['name'],
                '--',
                'python',
                '-c',
                script,
                argument,
            )
            if done.code == 0:
                return done.stdout
        return None

    def install_chart(self, name: str) -> Path:
        """Copy a chart to the kubefix home and return its path."""
        target = self.chart(name)
        copy_folder(
            self.tools.settings.home, HERE / 'charts' / name, target)
        return target

    def chart(self, name: str) -> Path:
        return self.tools.settings.charts / name
