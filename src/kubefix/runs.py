"""Records of active runs in KUBEFIX_HOME."""

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kubefix.errors import EnvironmentProblem
from kubefix.files import check_parents, read_own, remove_file, write_json
from kubefix.report import is_timestamp
from kubefix.settings import Settings

RUN_ID = re.compile(r'[0-9]{8}T[0-9]{6}Z-(.+)-[0-9a-f]{6}')
TYPES = {
    'scenario': str,
    'run_id': str,
    'agent': str,
    'started_at': str,
    'attempts': int,
    'hints_used': int,
    'recorded': dict,
}


@dataclass(frozen=True)
class ActiveRun:
    """An active scenario. It must not describe the cause."""

    scenario: str
    run_id: str
    agent: str
    started_at: str
    attempts: int = 0
    hints_used: int = 0
    recorded: dict[str, Any] = field(default_factory=dict)


def run_file(settings: Settings, scenario_id: str) -> Path:
    return settings.active / f'{scenario_id}.json'


def read_run(settings: Settings, scenario_id: str) -> ActiveRun | None:
    data = read_own(
        settings.home,
        run_file(settings, scenario_id),
        is_run_of(scenario_id),
    )
    return ActiveRun(**data) if data else None


def write_run(settings: Settings, run: ActiveRun) -> None:
    """Replace the record. An existing one must be a complete record."""
    read_run(settings, run.scenario)
    write_json(settings.home, run_file(settings, run.scenario), asdict(run))


def remove_run(settings: Settings, scenario_id: str) -> None:
    if read_run(settings, scenario_id):
        remove_file(settings.home, run_file(settings, scenario_id))


def remove_all_runs(settings: Settings) -> None:
    """Remove all records and leave the files of the user."""
    check_parents(settings.home, settings.active / 'file')
    for path in settings.active.glob('*.json'):
        try:
            remove_run(settings, path.stem)
        except EnvironmentProblem:
            continue


def is_run_of(scenario_id: str) -> Callable[[Any], bool]:
    def is_complete(data: Any) -> bool:
        if not isinstance(data, dict) or data.keys() != TYPES.keys():
            return False
        if any(
                type(data[name]) is not kind
                for name, kind in TYPES.items()):
            return False
        if not is_timestamp(data['started_at']):
            return False
        match = RUN_ID.fullmatch(data['run_id'])
        return bool(match) and match[1] == data['scenario'] == scenario_id

    return is_complete
