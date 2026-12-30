"""Where kubefix keeps its files and which cluster it may use."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from kubefix.errors import UsageError

CLUSTER_NAME = re.compile(r'kubefix(-[a-z0-9]+)?')
# Folders in KUBEFIX_HOME where kubectl and helm write.
TOOL_FOLDERS = {
    'KUBECACHEDIR': 'cache/kubectl',
    'HELM_CACHE_HOME': 'cache/helm',
    'HELM_CONFIG_HOME': 'helm/config',
    'HELM_DATA_HOME': 'helm/data',
}


@dataclass(frozen=True)
class Settings:
    home: Path
    cluster: str
    environ: Mapping[str, str]
    command_log: Path | None = None

    @property
    def context(self) -> str:
        return f'kind-{self.cluster}'

    @property
    def node(self) -> str:
        return f'{self.cluster}-control-plane'

    @property
    def kubeconfig(self) -> Path:
        return self.home / 'kubeconfig'

    @property
    def cluster_file(self) -> Path:
        return self.home / 'cluster.json'

    @property
    def active(self) -> Path:
        return self.home / 'active'

    @property
    def results(self) -> Path:
        return self.home / 'results'

    @property
    def charts(self) -> Path:
        return self.home / 'charts'

    @property
    def last_error(self) -> Path:
        return self.home / 'last-error.txt'

    @property
    def tool_folders(self) -> dict[str, Path]:
        return {
            variable: self.home / folder
            for variable, folder in TOOL_FOLDERS.items()
        }


def load_settings(environ: Mapping[str, str]) -> Settings:
    cluster = environ.get('KUBEFIX_CLUSTER_NAME') or 'kubefix'
    if not CLUSTER_NAME.fullmatch(cluster):
        raise UsageError(
            f'KUBEFIX_CLUSTER_NAME is {cluster!r}. It must be "kubefix" or '
            '"kubefix-" followed by lowercase letters and digits.')
    home = environ.get('KUBEFIX_HOME')
    log = environ.get('KUBEFIX_COMMAND_LOG')
    return Settings(
        home=Path(home).absolute() if home else Path.home() / '.kubefix',
        cluster=cluster,
        environ=dict(environ),
        command_log=Path(log).absolute() if log else None,
    )
