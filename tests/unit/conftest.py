import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from kubefix import engine
from kubefix.commands import Tools
from kubefix.scenarios import SCENARIOS
from tests.unit.fake import FakeHost, make_tools

FACTS = Path(__file__).parent.parent / 'fixtures' / 'facts'

type LoadFacts = Callable[[str, str], dict[str, Any]]


@pytest.fixture(autouse=True)
def impatient(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not wait for a fake API server to recover."""
    monkeypatch.setattr('kubefix.cluster.READY_TIMEOUT', 0)


@pytest.fixture
def host() -> FakeHost:
    return FakeHost()


@pytest.fixture
def tools(tmp_path: Path, host: FakeHost) -> Tools:
    return make_tools(tmp_path / 'home', host)


@pytest.fixture
def facts() -> LoadFacts:
    """Load facts that the collector returned on a live cluster."""
    def load(scenario: str, state: str) -> dict[str, Any]:
        return json.loads((FACTS / f'{scenario}-{state}.json').read_text())

    return load


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('time.sleep', lambda seconds: None)


@pytest.fixture
def staged(
        monkeypatch: pytest.MonkeyPatch,
        facts: LoadFacts,
        no_sleep: None,
) -> Callable[..., None]:
    """Replace what a scenario sees with recorded facts."""
    def stage(scenario: str, state: str, **changes: Any) -> None:
        seen = facts(scenario, state)
        recorded = seen.pop('recorded')
        defaults = {
            'deploy': lambda lab: None,
            'collect': lambda lab: dict(seen),
            'record': lambda found: recorded,
        }
        monkeypatch.setitem(
            SCENARIOS,
            scenario,
            replace(SCENARIOS[scenario], **defaults | changes),
        )

    return stage


@pytest.fixture
def short_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, 'BREAK_TIMEOUT', 0.05)
