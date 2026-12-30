"""A fake Docker host with at most one kind cluster on it."""

import json
from pathlib import Path
from typing import Any

from kubefix.commands import Completed, CommandTimeout, Tools
from kubefix.settings import load_settings

LABEL = 'io.x-k8s.kind.cluster'
BASELINE = {
    'namespaces': ['default', 'kube-system'],
    'clusterroles': ['cluster-admin'],
    'clusterrolebindings': ['cluster-admin'],
    'ingressclasses': [],
    'persistentvolumes': [],
    'storageclasses': ['standard'],
}


def container(
        name: str,
        label: str | None,
        identity: str = 'a' * 64,
        running: bool = True,
) -> dict[str, Any]:
    return {
        'Id': identity,
        'Name': f'/{name}',
        'Config': {'Labels': {LABEL: label} if label else None},
        'State': {'Running': running},
    }


class FakeHost:
    """Answers the commands of kubefix and remembers them."""

    def __init__(self) -> None:
        self.containers: list[dict[str, Any]] = []
        self.objects: dict[str, dict[str, dict[str, Any]]] = {}
        self.calls: list[list[str]] = []
        self.docker_error = ''
        self.kind_error = ''
        self.kind_hangs = False
        self.api_error = ''
        # What "kubectl config view" prints: as YAML and parsed.
        self.config_view = ('', {})

    def __call__(
            self,
            argv: list[str],
            environ: dict[str, str],
            stdin: str = '',
            timeout: float = 60,
    ) -> Completed:
        self.calls.append(argv)
        handler = {
            'docker': self.docker,
            'kind': self.kind,
            'kubectl': self.kubectl,
        }[argv[0]]
        return handler(argv[1:], stdin)

    def docker(self, args: list[str], stdin: str) -> Completed:
        if self.docker_error:
            return Completed(1, stderr=self.docker_error)
        if args[0] == 'ps':
            condition = args[args.index('--filter') + 1]
            found = [
                item['Id']
                for item in self.containers
                if matches(item, condition)
            ]
            return Completed(0, '\n'.join(found))
        assert args[0] == 'inspect', f'docker must only read: {args}'
        found = [
            item
            for item in self.containers
            if item['Id'] in args
        ]
        return Completed(0, json.dumps(found))

    def kind(self, args: list[str], stdin: str) -> Completed:
        name = args[args.index('--name') + 1]
        kubeconfig = Path(args[args.index('--kubeconfig') + 1])
        if args[:2] == ['delete', 'cluster']:
            self.containers = [
                item
                for item in self.containers
                if (item['Config']['Labels'] or {}).get(LABEL) != name
            ]
            kubeconfig.write_text('kind: Config\n')
            return Completed(0)
        assert args[:2] == ['create', 'cluster']
        if self.kind_hangs:
            raise CommandTimeout('kind did not finish within 300 s.')
        if self.kind_error:
            return Completed(1, stderr=self.kind_error)
        self.containers.append(container(f'{name}-control-plane', name))
        kubeconfig.parent.mkdir(parents=True, exist_ok=True)
        kubeconfig.write_text(f'current-context: kind-{name}\n')
        self.objects = {
            kind: {
                item: {'metadata': {'name': item}}
                for item in names
            }
            for kind, names in BASELINE.items()
        }
        return Completed(0)

    def kubectl(self, args: list[str], stdin: str) -> Completed:
        if args[4] == 'config':
            text, parsed = self.config_view
            return Completed(0, json.dumps(parsed) if 'json' in args else text)
        if self.api_error:
            return Completed(1, stderr=self.api_error)
        args = args[4:]
        if args[0] == '-n':
            args = args[2:]
        if args[0] == 'version':
            version = {'serverVersion': {'gitVersion': 'v1.37.0'}}
            return Completed(0, json.dumps(version))
        if args[0] == 'get' and args[1] in self.objects:
            items = list(self.objects[args[1]].values())
            return Completed(0, json.dumps({'items': items}))
        if args[0] == 'delete':
            kind = 'namespaces' if args[1] == 'namespace' else args[1]
            for name in args[2:]:
                self.objects[kind].pop(name, None)
        if args[0] == 'create':
            for item in json.loads(stdin)['items']:
                if item['kind'] == 'Namespace':
                    self.add('namespaces', item['metadata']['name'])
        return Completed(0)

    def add(self, kind: str, name: str, **fields: Any) -> None:
        self.objects[kind][name] = {'metadata': {'name': name}} | fields

    def called(self, *words: str) -> list[list[str]]:
        """Return the calls that contain all the words in this order."""
        return [
            call
            for call in self.calls
            if [
                word
                for word in call
                if word in words
            ] == list(words)
        ]


def matches(item: dict[str, Any], condition: str) -> bool:
    kind, _, value = condition.partition('=')
    if kind == 'name':
        return item['Name'] == '/' + value.removeprefix('^/?').rstrip('$')
    name, _, expected = value.partition('=')
    return (item['Config']['Labels'] or {}).get(name) == expected


def environment(home: Path, **extra: str) -> dict[str, str]:
    return {'PATH': '/usr/bin', 'KUBEFIX_HOME': str(home)} | extra


def make_tools(home: Path, host: FakeHost, **extra: str) -> Tools:
    return Tools(load_settings(environment(home, **extra)), host)
