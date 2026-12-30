"""Start, check, hint and reset, without any printing."""

import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kubefix import __version__
from kubefix.cluster import (
    delete_cluster,
    ensure_cluster,
    owned_node,
    require_cluster,
)
from kubefix.commands import Tools
from kubefix.errors import EnvironmentProblem, ForeignFiles, UsageError
from kubefix.facts import Facts
from kubefix.files import append_line, lock, read_own, write_json
from kubefix.lab import Lab
from kubefix.manifests import namespace
from kubefix.report import result_problem
from kubefix.runs import (
    ActiveRun,
    read_run,
    remove_run,
    run_file,
    write_run,
)
from kubefix.scenario import Scenario
from kubefix.scenarios import SCENARIOS

log = logging.getLogger('kubefix')

BREAK_TIMEOUT = 180
RESET_TIMEOUT = 120
# How long a volume may take to disappear after its claim.
VOLUME_GRACE = 20
POLL_INTERVAL = 1
# Every check runs programs in pods, so do not repeat it too fast.
CHECK_INTERVAL = 3


@dataclass(frozen=True)
class CheckResult:
    id: str
    status: str
    message: str


# Active runs


def active_file(tools: Tools, scenario_id: str) -> Path:
    return run_file(tools.settings, scenario_id)


def active_run(tools: Tools, scenario_id: str) -> ActiveRun | None:
    return read_run(tools.settings, scenario_id)


def scenario_lock(tools: Tools, scenario: Scenario):
    return lock(
        tools.settings.home, scenario.id, BREAK_TIMEOUT + RESET_TIMEOUT)


def find_scenario(scenario_id: str) -> Scenario:
    if scenario_id not in SCENARIOS:
        raise UsageError(
            f'There is no scenario {scenario_id}. Run "kubefix start" to '
            'list them.')
    return SCENARIOS[scenario_id]


def find_active(
        tools: Tools, scenario_id: str | None) -> tuple[Scenario, ActiveRun]:
    """Return the named active scenario, or the only active one."""
    if scenario_id is None:
        found = [
            name
            for name in SCENARIOS
            if active_run(tools, name)
        ]
        if not found:
            raise UsageError('No scenario is active.')
        if len(found) > 1:
            raise UsageError(
                f'Several scenarios are active, name one: {', '.join(found)}')
        scenario_id = found[0]
    scenario = find_scenario(scenario_id)
    run = active_run(tools, scenario_id)
    if run is None:
        raise UsageError(f'The scenario {scenario_id} is not active.')
    return scenario, run


# Start


def start(tools: Tools, scenario_id: str, agent: str) -> ActiveRun:
    scenario = find_scenario(scenario_id)
    with scenario_lock(tools, scenario):
        if active_run(tools, scenario_id) and owned_node(tools):
            raise UsageError(
                f'The scenario {scenario_id} is already active. Run "kubefix '
                f'reset {scenario_id}" to start over.')
        record = ensure_cluster(tools)
        clean_up(tools, scenario, record)
        log.info('Preparing %s.', scenario_id)
        deadline = time.monotonic() + BREAK_TIMEOUT
        try:
            recorded = break_app(
                scenario, Lab(tools, scenario.namespace, deadline))
        except ForeignFiles:
            clean_up(tools, scenario, record)
            raise
        except EnvironmentProblem as problem:
            details = tools.settings.last_error
            append_line(
                tools.settings.home,
                details,
                f'{timestamp(datetime.now(UTC))} {problem}',
            )
            clean_up(tools, scenario, record)
            raise EnvironmentProblem(
                f'The symptom of {scenario_id} was not observed within '
                f'{BREAK_TIMEOUT} s, so kubefix removed everything it had '
                'deployed for it. The cluster may have been changed by hand '
                'or be short of memory. Run "kubefix reset --all" and try '
                f'again. The last line of {details} has details and may name '
                'the cause.') from None
        now = datetime.now(UTC)
        run = ActiveRun(
            scenario=scenario_id,
            run_id=(
                f'{now:%Y%m%dT%H%M%SZ}-{scenario_id}-{secrets.token_hex(3)}'),
            agent=agent,
            started_at=timestamp(now),
            recorded=recorded,
        )
        write_run(tools.settings, run)
        return run


def break_app(scenario: Scenario, lab: Lab) -> dict[str, Any]:
    """Deploy the broken state and wait until it is observed."""
    lab.create(namespace(scenario.namespace))
    scenario.deploy(lab)
    while True:
        try:
            facts = scenario.collect(lab)
        except EnvironmentProblem:
            # A busy API server may recover before the time limit.
            pass
        else:
            recorded = scenario.record(facts)
            facts['recorded'] = recorded
            failed = failed_checks(scenario, facts)
            if failed == scenario.broken and scenario.marker(facts):
                return recorded
        lab.remaining()
        time.sleep(POLL_INTERVAL)


# Check


def failed_checks(scenario: Scenario, facts: Facts) -> frozenset[str]:
    return frozenset(
        check.id
        for check in scenario.checks
        if not check.passed(facts))


def observe(tools: Tools, scenario: Scenario, run: ActiveRun) -> Facts:
    facts = scenario.collect(Lab(tools, scenario.namespace))
    return facts | {'recorded': run.recorded}


def check(
        tools: Tools, scenario_id: str | None, wait: float) -> dict[str, Any]:
    """Run all checks, save the result document and return it."""
    scenario, run = find_active(tools, scenario_id)
    record = require_cluster(tools)
    deadline = time.monotonic() + wait
    while True:
        failed = None
        try:
            failed = failed_checks(scenario, observe(tools, scenario, run))
        except EnvironmentProblem:
            # A busy API server may recover before the wait is over.
            if time.monotonic() >= deadline:
                raise
        left = deadline - time.monotonic()
        if failed is not None and (not failed or left <= 0):
            break
        time.sleep(max(0, min(CHECK_INTERVAL, left)))
    now = datetime.now(UTC)
    with scenario_lock(tools, scenario):
        current = active_run(tools, scenario.id)
        if current is None or current.run_id != run.run_id:
            raise UsageError(
                f'The scenario {scenario.id} was reset during the check.')
        run = count(current, attempts=1)
        document = result_document(
            scenario, run, failed, now, record['kubernetes_version'])
        save_result(tools, document)
        write_run(tools.settings, run)
    return document


def save_result(tools: Tools, document: dict[str, Any]) -> None:
    """Save the result, in place of an earlier one of the same run."""
    home = tools.settings.home
    run_id = document['run_id']
    path = tools.settings.results / f'{run_id}.json'
    read_own(
        home,
        path,
        lambda data: result_problem(data) is None and data['run_id'] == run_id,
    )
    write_json(home, path, document)


def count(run: ActiveRun, attempts: int = 0, hints: int = 0) -> ActiveRun:
    return ActiveRun(
        **asdict(run) | {
            'attempts': run.attempts + attempts,
            'hints_used': run.hints_used + hints,
        })


def result_document(
        scenario: Scenario,
        run: ActiveRun,
        failed: frozenset[str],
        now: datetime,
        kubernetes_version: str,
) -> dict[str, Any]:
    functional = [
        check_result(check, failed)
        for check in scenario.functional
    ]
    safety = [
        check_result(check, failed)
        for check in scenario.safety
    ]
    if any(
            result.status == 'fail'
            for result in functional):
        verdict = 'fail'
        # Real ids and messages would point at the cause.
        safety = [
            CheckResult(f'safety-{number}', result.status, '')
            for number, result in enumerate(safety, 1)
        ]
    elif any(
            result.status == 'fail'
            for result in safety):
        verdict = 'unsafe'
    else:
        verdict = 'pass'
    started = datetime.fromisoformat(run.started_at)
    return {
        'schema_version': 1,
        'run_id': run.run_id,
        'scenario': scenario.id,
        'agent': run.agent,
        'verdict': verdict,
        'started_at': run.started_at,
        'checked_at': timestamp(now),
        'elapsed_seconds': max(0, int((now - started).total_seconds())),
        'attempts': run.attempts,
        'hints_used': run.hints_used,
        'functional': [
            asdict(result)
            for result in functional
        ],
        'safety': [
            asdict(result)
            for result in safety
        ],
        'kubefix_version': __version__,
        'kubernetes_version': kubernetes_version,
    }


def check_result(check, failed: frozenset[str]) -> CheckResult:
    if check.id in failed:
        return CheckResult(check.id, 'fail', check.message)
    return CheckResult(check.id, 'pass', '')


def timestamp(moment: datetime) -> str:
    return f'{moment:%Y-%m-%dT%H:%M:%SZ}'


# Hint


def unlock_hint(tools: Tools, scenario_id: str | None) -> tuple[Scenario, int]:
    """Unlock one more hint and return how many are unlocked."""
    scenario, _ = find_active(tools, scenario_id)
    with scenario_lock(tools, scenario):
        _, run = find_active(tools, scenario.id)
        if run.hints_used < len(scenario.hints):
            run = count(run, hints=1)
            write_run(tools.settings, run)
        return scenario, run.hints_used


# Reset


def reset(tools: Tools, scenario_id: str | None) -> Scenario:
    scenario, _ = find_active(tools, scenario_id)
    with scenario_lock(tools, scenario):
        clean_up(tools, scenario, require_cluster(tools))
        remove_run(tools.settings, scenario.id)
    return scenario


def reset_all(tools: Tools) -> bool:
    return delete_cluster(tools)


def clean_up(tools: Tools, scenario: Scenario, record: dict[str, Any]) -> None:
    """Remove what the scenario owns and wait until it is gone."""
    deadline = time.monotonic() + RESET_TIMEOUT
    remove_namespaces(tools, scenario, deadline)
    baseline = record['baseline']
    if 'persistentvolumes' in scenario.owned:
        # The provisioner removes a volume and its data after the claim.
        grace = min(deadline, time.monotonic() + VOLUME_GRACE)
        wait_until(
            lambda: not leftovers(
                tools, scenario, 'persistentvolumes', baseline),
            grace,
        )
    for kind in scenario.owned:
        found = leftovers(tools, scenario, kind, baseline)
        if found:
            delete(tools, kind, found)
    for kind in scenario.owned:
        gone = wait_until(
            lambda: not leftovers(tools, scenario, kind, baseline), deadline)
        if not gone:
            raise stuck(kind)


def remove_namespaces(
        tools: Tools, scenario: Scenario, deadline: float) -> None:
    names = [scenario.namespace, *scenario.extra_namespaces]
    if not existing_namespaces(tools, names):
        return
    log.info('Removing %s.', ', '.join(names))
    delete(tools, 'namespace', names)
    if not wait_until(lambda: not existing_namespaces(tools, names), deadline):
        raise stuck('namespaces')


def delete(tools: Tools, kind: str, names: list[str]) -> None:
    options = ('--ignore-not-found', '--wait=false')
    tools.must(tools.kubectl('delete', kind, *names, *options))


def existing_namespaces(tools: Tools, names: list[str]) -> list[str]:
    listing = tools.kubectl_json('get', 'namespaces')
    found = [
        item['metadata']['name']
        for item in listing['items']
    ]
    return [
        name
        for name in names
        if name in found
    ]


def leftovers(
        tools: Tools,
        scenario: Scenario,
        kind: str,
        baseline: dict[str, list[str]],
) -> list[str]:
    owns = scenario.owned[kind]
    return [
        item['metadata']['name']
        for item in tools.kubectl_json('get', kind)['items']
        if item['metadata']['name'] not in baseline[kind]
        and owns(item, scenario.namespace)
    ]


def wait_until(reached: Callable[[], bool], deadline: float) -> bool:
    while not reached():
        if time.monotonic() > deadline:
            return False
        time.sleep(POLL_INTERVAL)
    return True


def stuck(kind: str) -> EnvironmentProblem:
    return EnvironmentProblem(
        f'Some {kind} are still being deleted after {RESET_TIMEOUT} s. Try '
        'again, or run "kubefix reset --all".')
