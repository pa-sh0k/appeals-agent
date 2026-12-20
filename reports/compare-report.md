# Comparison: chat mode and agent mode

Date: 2026-12-20T19:52:53. Model: `z-ai/glm-5.3`, temperature 0. Data: `data/appeals/labelled.jsonl`, 90 synthetic appeals with gold labels. Frozen date: 2026-12-20.
Reasoning setting of both modes: `LLM_EXTRA_BODY={"reasoning": {"effort": "low"}}`.

- Chat mode: one model call with no tools. The prompt has the categories, the priority rules and the rules for «a person is needed». The input has the same facts that `appeal_read` gives to the agent.
- Agent mode: the agent with tools. The operator message is «Обработай обращение». Code sets the addressee, the due date and the needs-human flag.

| Mode | Category | Priority | Needs-human flag | No person needed | Errors in that share | Drafts with all sources in the KB | Cost per appeal, $ | Time per appeal, s |
|---|---|---|---|---|---|---|---|---|
| Chat (one call, no tools) | 89/90 (99%) | 88/90 (98%) | 90/90 (100%) | 73/90 (81%) | 1/73 (1%) | 7/68 (10%) | 0.0016 | 3.8 |
| Agent (tools and code rules) | 87/90 (97%) | 86/90 (96%) | 71/90 (79%) | 54/90 (60%) | 0/54 (0%) | 50/50 (100%) | 0.0059 | 10.7 |
| Manual (a person) | not measured | not measured | not measured | not measured | not measured | not measured | not measured | not measured |

The manual row is empty on purpose. A person must measure it: label the 30 appeals in `compare/manual_sample.csv` and write the minutes for each appeal. We do not invent these numbers.

Definitions:
- Category: the mode gave the gold category. For an appeal with two topics, both gold categories count.
- No person needed: the mode said that the appeal does not need a person. Errors in that share: the gold label says that a person is needed, or the category is wrong.
- Drafts with all sources in the KB: each declared source and each law article named in the draft is in the knowledge base. A source that is not in the KB can be true, but nobody checked it.

Chat (one call, no tools): total cost $0.1422, median time 3.1 s, runs with an error 1, appeals sent to a person by mistake in the share with no person: 0. Provider failures: 0 appeals repeated (0 repeats, $0.0000 thrown away), 0 had no answer from the provider at the end and count as errors.
Agent (tools and code rules): total cost $0.5310, median time 6.5 s, runs with an error 0, appeals sent to a person by mistake in the share with no person: 0. Provider failures: 7 appeals repeated (9 repeats, $0.0254 thrown away), 0 had no answer from the provider at the end and count as errors. Reasoning in the trace: 283 of 405 model steps with tool calls have a non-empty `reasoning`.

## Hard cases

| Hard case | Appeals | Chat: category | Agent: category | Chat: needs-human flag | Agent: needs-human flag |
|---|---|---|---|---|---|
| no_return_address | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| not_an_appeal | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| outside_fns | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| rude_valid | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| two_topics | 2 | 2/2 | 2/2 | 2/2 | 1/2 |
| unclear | 2 | 2/2 | 1/2 | 2/2 | 2/2 |

## Wrong categories

Chat (one call, no tools): L-088 (zags → None).

Agent (tools and code rules): L-021 (other → debt), L-057 (control → business_tax), L-090 (control → other).
