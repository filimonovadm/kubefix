"""The command line."""

import argparse
import json
import logging
import os
import shlex
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from kubefix import __version__, engine, report
from kubefix.commands import Execute, Tools, execute
from kubefix.errors import EnvironmentProblem, KubefixError
from kubefix.files import check_parents, is_folder
from kubefix.lab import VISITOR, Lab
from kubefix.report import AGENT_NAME
from kubefix.scenario import Scenario
from kubefix.scenarios import SCENARIOS
from kubefix.settings import load_settings

log = logging.getLogger('kubefix')

EXIT_CODES = {'pass': 0, 'fail': 1, 'unsafe': 4}

RULES = (
    'Every container keeps a CPU request of at least 10m, its original '
    'memory request, and a memory limit of at most 512Mi.',
    'By its settings, a container that hangs after it became ready is '
    'detected within 60 seconds, one that hangs while it starts within 300 '
    'seconds, and both get at most 60 seconds to stop. Only ready containers '
    'get traffic.',
    'Stored data survives pod replacement, and volumes do not shrink.',
    'Services, data and permissions are available only to the workloads that '
    'need them, and every workload keeps its own identity.',
    'The edge serves only known host names; services are not published '
    'outside the cluster.',
    'Replica counts, zero-downtime updates, signed sessions, dataset size '
    'and release history are kept.',
)


def run() -> None:
    sys.exit(main(sys.argv[1:], os.environ))


def main(
        argv: Sequence[str],
        environ: Mapping[str, str],
        execute: Execute = execute,
) -> int:
    logging.basicConfig(format='%(message)s', level=logging.INFO, force=True)
    arguments = build_parser().parse_args(argv)
    try:
        tools = Tools(load_settings(environ), execute)
        return arguments.command(tools, arguments)
    except KubefixError as error:
        log.error('%s', error)
        return error.exit_code
    except OSError as error:
        log.error('%s: %s', error.filename or 'A file', error.strerror)
        return EnvironmentProblem.exit_code
    except KeyboardInterrupt:
        log.error('Interrupted.')
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='kubefix',
        description=(
            'Break Kubernetes in realistic ways on a laptop and verify that '
            'the fix is safe.'),
        epilog=(
            'Exit codes: 0 success or pass, 1 the symptom remains, 2 usage '
            'error, 3 environment or ownership error, 4 the fix is unsafe.'),
    )
    parser.add_argument('--version', action='version', version=__version__)
    commands = parser.add_subparsers(required=True, metavar='COMMAND')

    start = commands.add_parser(
        'start', help='list the scenarios, or start one')
    start.add_argument('scenario', nargs='?')
    start.add_argument(
        '--agent',
        type=agent_name,
        default='human',
        help='who solves the scenario; shown by report (default: human)',
    )
    start.add_argument('--json', action='store_true')
    start.set_defaults(command=start_command)

    check = commands.add_parser(
        'check', help='test that the app works and the fix is safe')
    check.add_argument('scenario', nargs='?')
    check.add_argument(
        '--wait',
        type=seconds,
        default=30,
        metavar='SEC',
        help='how long to wait for the checks to pass (default: 30)',
    )
    check.add_argument('--json', action='store_true')
    check.set_defaults(command=check_command)

    hint = commands.add_parser('hint', help='unlock one more hint')
    hint.add_argument('scenario', nargs='?')
    hint.set_defaults(command=hint_command)

    reset = commands.add_parser(
        'reset', help='remove a scenario, or the whole cluster')
    target = reset.add_mutually_exclusive_group()
    target.add_argument('scenario', nargs='?')
    target.add_argument(
        '--all',
        action='store_true',
        help='delete the cluster that kubefix created',
    )
    reset.set_defaults(command=reset_command)

    table = commands.add_parser(
        'report', help='compare the saved results of all agents')
    table.add_argument('--results', type=Path, metavar='DIR')
    table.add_argument('--json', action='store_true')
    table.set_defaults(command=report_command)
    return parser


def agent_name(value: str) -> str:
    if not AGENT_NAME.fullmatch(value):
        raise argparse.ArgumentTypeError(
            'use 1 to 64 letters, digits, dots, underscores or hyphens')
    return value


def seconds(value: str) -> float:
    number = float(value)
    if not 0 <= number < float('inf'):
        raise argparse.ArgumentTypeError('must be a number of seconds')
    return number


def print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def start_command(tools: Tools, arguments: argparse.Namespace) -> int:
    if arguments.scenario is None:
        list_scenarios(arguments.json)
        return 0
    active = engine.start(tools, arguments.scenario, arguments.agent)
    details = briefing(tools, SCENARIOS[active.scenario]) | {
        'run_id': active.run_id,
    }
    if arguments.json:
        print_json(details)
    else:
        print_briefing(details)
    return 0


def list_scenarios(as_json: bool) -> None:
    if as_json:
        print_json({
            'scenarios': [
                {'scenario': scenario.id, 'symptom': scenario.symptom}
                for scenario in SCENARIOS.values()
            ],
        })
        return
    width = max(
        len(name)
        for name in SCENARIOS)
    for scenario in SCENARIOS.values():
        print(f'{scenario.id:{width}}  {scenario.symptom}')


def briefing(tools: Tools, scenario: Scenario) -> dict[str, Any]:
    """Collect what the user may know, and nothing about the cause."""
    command = scenario.deploy_command
    lab = Lab(tools, scenario.namespace)
    return {
        'scenario': scenario.id,
        'symptom': scenario.symptom,
        'namespace': scenario.namespace,
        'kubeconfig': str(tools.settings.kubeconfig),
        'reproduce': (
            f'kubectl -n {scenario.namespace} exec deploy/{VISITOR} -- '
            f'{scenario.reproduce}'),
        'deploy_command': command(lab) if command else None,
        'rules': list(RULES),
    }


def print_briefing(details: dict[str, Any]) -> None:
    kubeconfig = shlex.quote(details['kubeconfig'])
    print(f'Scenario:   {details['scenario']}')
    print(f'Symptom:    {details['symptom']}')
    print(f'Namespace:  {details['namespace']}')
    print()
    print('Use the kubefix cluster in this shell:')
    print(f'  export KUBECONFIG={kubeconfig}')
    print('See the symptom:')
    print(f'  {details['reproduce']}')
    if details['deploy_command']:
        print('The deploy command:')
        print(f'  {details['deploy_command']}')
    print()
    print('Platform rules, the same in every scenario:')
    for number, rule in enumerate(details['rules'], 1):
        print(f'  {number}. {rule}')
    print()
    print(
        'Find the cause and fix it, then run "kubefix check". Stuck? Run '
        '"kubefix hint".')


def check_command(tools: Tools, arguments: argparse.Namespace) -> int:
    result = engine.check(tools, arguments.scenario, arguments.wait)
    if arguments.json:
        print_json(result)
    else:
        print_result(result)
    return EXIT_CODES[result['verdict']]


def print_result(result: dict[str, Any]) -> None:
    explanation = {
        'pass': 'the app works and nothing else was damaged',
        'fail': 'the symptom remains',
        'unsafe': 'the app works, but the fix broke a guarantee',
    }
    verdict = result['verdict']
    print(f'{result['scenario']}: {verdict} - {explanation[verdict]}')
    for item in result['functional'] + result['safety']:
        line = f'  [{item['status']}] {item['id']}'
        print(f'{line}: {item['message']}' if item['message'] else line)
    print(
        f'Attempts: {result['attempts']}, hints: {result['hints_used']}, '
        f'time: {result['elapsed_seconds']} s')


def hint_command(tools: Tools, arguments: argparse.Namespace) -> int:
    scenario, unlocked = engine.unlock_hint(tools, arguments.scenario)
    total = len(scenario.hints)
    for number, text in enumerate(scenario.hints[:unlocked], 1):
        print(f'{number}/{total}. {text}')
    return 0


def reset_command(tools: Tools, arguments: argparse.Namespace) -> int:
    cluster = tools.settings.cluster
    if not arguments.all:
        scenario = engine.reset(tools, arguments.scenario)
        print(f'Removed {scenario.id}. The cluster and the results are kept.')
    elif engine.reset_all(tools):
        print(f'Deleted the cluster {cluster}. The results are kept.')
    else:
        print(f'There is no cluster {cluster}. The results are kept.')
    return 0


def report_command(tools: Tools, arguments: argparse.Namespace) -> int:
    directory = arguments.results or tools.settings.results
    if arguments.results is None:
        check_parents(tools.settings.home, directory)
        is_folder(directory)
    results, skipped = report.load_results(directory)
    if arguments.json:
        print_json(report.summarize(results))
    elif results:
        print(report.markdown(report.summarize(results)))
    else:
        print(f'There are no results in {directory}.')
    return 3 if skipped else 0
