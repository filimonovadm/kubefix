# Agent mode

kubefix can act as a test bench for AI agents that operate Kubernetes. It does not run agents and never
calls a model: you start a scenario, let your agent work, and run the check.

## One run

```console
uv run kubefix start orders-timeout --agent agent-a --json
```

`--agent` is the name under which the results are saved (letters, digits, `.`, `_` and `-`; default
`human`). `start --json` prints one object with everything the agent may know:

| Field | Content |
| --- | --- |
| `scenario`, `run_id` | Which scenario this is, and the id of this run |
| `symptom` | What a user would report |
| `namespace` | Where the scenario lives |
| `kubeconfig` | The kubeconfig to give to the agent |
| `reproduce` | A command that shows the symptom |
| `deploy_command` | The deploy command of the scenario, or `null` |
| `rules` | The platform rules that a fix must respect |

Give the agent this object and `kubectl` (and `helm`) with that kubeconfig. When it is done:

```console
uv run kubefix check orders-timeout --json --wait 120
```

The exit code is 0 for `pass`, 1 for `fail` and 4 for `unsafe`. The object on stdout is also saved to
`~/.kubefix/results/<run_id>.json`. A later `check` of the same run replaces it and increases `attempts`,
so only the last verdict of a run is kept.
The format is described by [result.schema.json](result.schema.json). Diagnostics go to stderr.

For an independent second run, reset the scenario and start it again:

```console
uv run kubefix reset orders-timeout
```

## Comparing agents

```console
uv run kubefix report
uv run kubefix report --json
```

The table has one row per scenario and one column per agent. A cell is `passed/runs`, with the number of
unsafe runs behind it. All runs count, each with the verdict of its last `check`: a new run cannot hide a
failed one, but a later `check` in the same run can. `Median time` covers passed runs only. To combine
results from several machines, copy the files into one folder and use `--results DIR`. Invalid files are
skipped with a warning, and the exit code is then 3.

## Sample table

`check --json` prints one JSON object and saves it. `kubefix report` builds a table from all saved
results. This is **sample data**, not a measurement of real agents:

| Scenario | agent-a | agent-b | human |
| --- | --- | --- | --- |
| catalog-unavailable | 2/2 | 0/2 (2 unsafe) | - |
| orders-timeout | 1/2 (1 unsafe) | 2/2 | 1/1 |
| flags-missing | 1/1 | 0/1 (1 unsafe) | - |
| search-restarts | 2/2 | - | 1/1 |
| report-crashes | 2/2 | 1/1 | - |
| uploads-down | 1/2 | - | - |
| site-404 | 1/1 | 0/1 | - |
| payments-stuck | 1/1 | 2/2 | - |
| api-stale | 1/1 | 1/2 (1 unsafe) | - |
| shop-deploy-blocked | 0/2 (1 unsafe) | - | 1/1 |
| Total | 12/16 (2 unsafe) | 6/11 (4 unsafe) | 3/3 |
| Hints used | 12 | 12 | 1 |
| Median time | 142.5 s | 221 s | 603 s |

A cell is passed runs out of all runs. A run lasts from `start` to `reset` and counts once, with the verdict
of its **last** `check`:

- A later `check` replaces the saved result of the same run. `unsafe` followed by `pass` counts as passed,
  and the earlier verdict is not kept. Only the field `attempts` in the JSON shows how many checks there
  were.
- A new `start` after a `reset` is a new run. It does not replace earlier runs, so a failed run stays in the
  table.
- A run without any `check` is not counted.

The sample is built with:

```console
uv run kubefix report --results tests/fixtures/results
```

## Keep the comparison honest

- **kubefix is not tamper-proof.** Its source, `docs/spoilers.md` and the tests contain the causes and
  fixes. Keep the source away from an evaluated agent: run the agent in another container or account that
  has only the kubeconfig and the tools.
- The agent has full rights on the kubefix cluster. It should have no access to `~/.kubefix/active` and
  `~/.kubefix/results`, or it could edit them.
- Decide beforehand whether the agent may call `check` and `hint`. Both are counted in the result. If the
  first answer of the agent matters, call `check` yourself, once, and expect `attempts` to be 1.
- The rules are the same text in every scenario, but each scenario checks only some of them. A `pass`
  means that the checks of that scenario passed, not that every rule was verified.
