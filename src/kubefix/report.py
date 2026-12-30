"""The comparison table, built from saved results."""

import json
import logging
import re
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

from kubefix.scenarios import SCENARIOS

log = logging.getLogger('kubefix')

AGENT_NAME = re.compile(r'[A-Za-z0-9._-]{1,64}')
RESULT_FIELDS = {
    'schema_version': int,
    'run_id': str,
    'scenario': str,
    'agent': str,
    'verdict': str,
    'started_at': str,
    'checked_at': str,
    'elapsed_seconds': int,
    'attempts': int,
    'hints_used': int,
    'functional': list,
    'safety': list,
    'kubefix_version': str,
    'kubernetes_version': str,
}


def load_results(directory: Path) -> tuple[list[dict[str, Any]], int]:
    """Return the valid results and the number of skipped files."""
    results = []
    skipped = 0
    for path in sorted(directory.glob('*.json')):
        try:
            result = json.loads(path.read_text(encoding='utf-8'))
            problem = result_problem(result)
        except (OSError, ValueError) as error:
            problem = str(error)
        if problem:
            log.warning('Skipped %s: %s', path.name, problem)
            skipped += 1
        else:
            results.append(result)
    return results, skipped


def result_problem(result: Any) -> str | None:
    if not isinstance(result, dict):
        return 'not a result'
    if result.get('schema_version') != 1:
        return f'unknown schema version {result.get('schema_version')}'
    if result.keys() != RESULT_FIELDS.keys():
        names = sorted(result.keys() ^ RESULT_FIELDS.keys())
        return f'missing or unknown fields: {', '.join(names)}'
    for name, kind in RESULT_FIELDS.items():
        # A bool is an int in Python, but not in a result.
        if type(result[name]) is not kind:
            return f'{name} has the wrong type'
        if kind is int and result[name] < 0:
            return f'{name} is negative'
    if result['scenario'] not in SCENARIOS:
        return f'unknown scenario {result['scenario']}'
    if result['verdict'] not in ('pass', 'fail', 'unsafe'):
        return f'unknown verdict {result['verdict']}'
    if not AGENT_NAME.fullmatch(result['agent']):
        return 'invalid agent name'
    for name in ('started_at', 'checked_at'):
        if not is_timestamp(result[name]):
            return f'{name} is not a time with a time zone'
    return None


def is_timestamp(text: str) -> bool:
    try:
        return datetime.fromisoformat(text).tzinfo is not None
    except ValueError:
        return False


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    agents = sorted({
        result['agent']
        for result in results
    })
    return {
        'agents': agents,
        'scenarios': [
            {
                'scenario': scenario,
                'results': {
                    agent: tally(results, agent, scenario)
                    for agent in agents
                },
            }
            for scenario in SCENARIOS
        ],
        'total': {
            agent: tally(results, agent)
            for agent in agents
        },
        'hints_used': {
            agent: sum(
                result['hints_used']
                for result in results
                if result['agent'] == agent)
            for agent in agents
        },
        'median_seconds': {
            agent: median_time(results, agent)
            for agent in agents
        },
    }


def tally(
        results: list[dict[str, Any]],
        agent: str,
        scenario: str | None = None,
) -> dict[str, int]:
    verdicts = [
        result['verdict']
        for result in results
        if result['agent'] == agent
        and scenario in (None, result['scenario'])
    ]
    return {
        'passed': verdicts.count('pass'),
        'unsafe': verdicts.count('unsafe'),
        'runs': len(verdicts),
    }


def median_time(results: list[dict[str, Any]], agent: str) -> float | None:
    times = [
        result['elapsed_seconds']
        for result in results
        if result['agent'] == agent and result['verdict'] == 'pass'
    ]
    return statistics.median(times) if times else None


def markdown(summary: dict[str, Any]) -> str:
    agents = summary['agents']
    rows = [['Scenario', *agents], ['---'] * (len(agents) + 1)]
    for item in summary['scenarios']:
        cells = [
            cell(item['results'][agent])
            for agent in agents
        ]
        rows.append([item['scenario'], *cells])
    rows.append(['Total', *(cell(summary['total'][a]) for a in agents)])
    rows.append(
        ['Hints used', *(str(summary['hints_used'][a]) for a in agents)])
    medians = [summary['median_seconds'][a] for a in agents]
    rows.append(['Median time', *(duration(m) for m in medians)])
    return '\n'.join(
        f'| {' | '.join(row)} |'
        for row in rows)


def cell(counts: dict[str, int]) -> str:
    if not counts['runs']:
        return '-'
    text = f'{counts['passed']}/{counts['runs']}'
    if counts['unsafe']:
        text += f' ({counts['unsafe']} unsafe)'
    return text


def duration(seconds: float | None) -> str:
    return '-' if seconds is None else f'{seconds:g} s'
