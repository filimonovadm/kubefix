"""What a scenario is made of."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from kubefix.facts import Facts, Manifest
from kubefix.lab import Lab


@dataclass(frozen=True)
class Check:
    """A question to the facts and the message for a negative answer."""

    id: str
    message: str
    passed: Callable[[Facts], bool]


@dataclass(frozen=True, kw_only=True)
class Scenario:
    id: str
    symptom: str
    # A command that shows the symptom, run in the visitor pod.
    reproduce: str
    # Where to look, which kind of object, which command.
    hints: tuple[str, str, str]
    # Phrases that would give the cause or the fix away.
    spoilers: tuple[str, ...]
    functional: tuple[Check, ...]
    safety: tuple[Check, ...]
    # Ids of the checks that fail while the scenario is broken.
    broken: frozenset[str]
    deploy: Callable[[Lab], None]
    collect: Callable[[Lab], Facts]
    # Proves that the intended fault is what breaks the app.
    marker: Callable[[Facts], bool]
    # UIDs that a later check needs.
    record: Callable[[Facts], dict[str, Any]] = lambda facts: {}
    deploy_command: Callable[[Lab], str] | None = None
    # Owned besides the namespace. A rule gets an object and the
    # namespace, and objects from before the first start are kept.
    extra_namespaces: tuple[str, ...] = ()
    owned: Mapping[str, Callable[[Manifest, str], bool]] = field(
        default_factory=dict)

    @property
    def namespace(self) -> str:
        return f'kubefix-{self.id}'

    @property
    def checks(self) -> tuple[Check, ...]:
        return self.functional + self.safety
