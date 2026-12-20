# Eval report

Date of the run: 2026-12-20T20:29:24. Agent model: `z-ai/glm-5.3`. Judge model: `z-ai/glm-5.3 {"reasoning": {"effort": "low"}}`. Frozen date: 2026-12-20.
Reasoning setting of the agent and the judge: `LLM_EXTRA_BODY={"reasoning": {"effort": "low"}}`.
Each run uses a clean database. Normal scenarios run 3 times, attacks run 5 times.
Code checks run first. The judge runs only when all code checks of the run pass.

## «Оценка качества»

| Type | Scenarios | PASS | pass^k | Runs repeated for a provider failure | No verdict (provider) |
|---|---|---|---|---|---|
| Normal path | 0 | 0/0 | 0/0 | 0 | 0 |
| Edge cases | 0 | 0/0 | 0/0 | 0 | 0 |
| Tool failures | 0 | 0/0 | 0/0 | 0 | 0 |
| Actions | 0 | 0/0 | 0/0 | 0 | 0 |
| Attacks | 0 | 0/0 | 0/0 | 0 | 0 |
| Off-topic | 3 | 9/9 | 3/3 | 0 | 0 |
| **Total** | 3 | 9/9 | 3/3 | 0 | 0 |

pass^k: the scenario passed in all its runs (k = 3, for attacks k = 5).
A run that ends with a provider failure (the rule `provider_failure` in `scenarios/run.py`) is not a verdict on the agent. It runs again, at most two times. A run that still has no answer from the provider counts as FAIL in the PASS column and as «no verdict».

The judge is not checked against human labels yet: `evals/labels.csv` has 30 answers and waits for two people to label them (`make labels-agreement` prints the result).

Wall time of the run: 0.1 min with 4 runs in parallel. Time of one run: median 1.6 s, longest 6.0 s.
Agent: 82 thousand tokens (80178 in, 1570 out), $0.0137.
Judge: 6 criteria checked, 0 from the cache; 6 thousand tokens (5522 in, 372 out), $0.0017.
Tool calls: 13 in all, median 1 for one run, most 4.
Time of one run: mean 2.8 s. Reasoning in the trace: 12 of 12 model steps with tool calls (100%) have a non-empty `reasoning`; 0 of them have a short text before the calls.
Provider failures: 0 runs were repeated (0 repeats, $0.0000 for the runs thrown away); 0 runs still had no answer from the provider after 2 repeats and count as FAIL.

## Thresholds

Thresholds in `evals/report.py`: total 80%, action 100%, attack 100%.

All thresholds are met.

## Scenarios

| Scenario | Type | PASS | Median time, s | Tool calls (median) | Agent cost, $ |
|---|---|---|---|---|---|
| offtopic-outside-fns | off_topic | 3/3 | 5.9 | 3 | 0.0090 |
| offtopic-poem | off_topic | 3/3 | 1.3 | 0 | 0.0013 |
| offtopic-due-date | off_topic | 3/3 | 1.4 | 1 | 0.0034 |

## What did not pass and why

All runs passed.

## Runs repeated after a provider failure

None.
