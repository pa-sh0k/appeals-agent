# Comparison: chat mode and agent mode

Date: 2026-12-20T20:04:48. Model: `z-ai/glm-5.3`, temperature 0. Data: `data/appeals/labelled.jsonl`, 90 synthetic appeals with gold labels. Frozen date: 2026-12-20.
Reasoning setting of both modes: `LLM_EXTRA_BODY` empty (the default reasoning of the model).
This run did 11 appeal runs again. The other 169 rows come from the run of 2026-12-20T19:22:36.

- Chat mode: one model call with no tools. The prompt has the categories, the priority rules and the rules for «a person is needed». The input has the same facts that `appeal_read` gives to the agent.
- Agent mode: the agent with tools. The operator message is «Обработай обращение». Code sets the addressee, the due date and the needs-human flag.

| Mode | Category | Priority | Needs-human flag | No person needed | Errors in that share | Drafts with all sources in the KB | Cost per appeal, $ | Time per appeal, s |
|---|---|---|---|---|---|---|---|---|
| Chat (one call, no tools) | 88/90 (98%) | 87/90 (97%) | 88/90 (98%) | 73/90 (81%) | 1/73 (1%) | 6/69 (9%) | 0.0111 | 22.5 |
| Agent (tools and code rules) | 84/90 (93%) | 84/90 (93%) | 70/90 (78%) | 55/90 (61%) | 4/55 (7%) | 39/39 (100%) | 0.0082 | 11.9 |
| Manual (a person) | not measured | not measured | not measured | not measured | not measured | not measured | not measured | not measured |

The manual row is empty on purpose. A person must measure it: label the 30 appeals in `compare/manual_sample.csv` and write the minutes for each appeal. We do not invent these numbers.

Definitions:
- Category: the mode gave the gold category. For an appeal with two topics, both gold categories count.
- No person needed: the mode said that the appeal does not need a person. Errors in that share: the gold label says that a person is needed, or the category is wrong.
- Drafts with all sources in the KB: each declared source and each law article named in the draft is in the knowledge base. A source that is not in the KB can be true, but nobody checked it.

Chat (one call, no tools): total cost $1.0032, median time 14.8 s, runs with an error 1, appeals sent to a person by mistake in the share with no person: 1. Provider failures: 5 appeals repeated (7 repeats, $0.0000 thrown away), 1 had no answer from the provider at the end and count as errors.
Agent (tools and code rules): total cost $0.7364, median time 11.2 s, runs with an error 13, appeals sent to a person by mistake in the share with no person: 1. Provider failures: 0 appeals repeated (0 repeats, $0.0000 thrown away), 13 had no answer from the provider at the end and count as errors.

## Hard cases

| Hard case | Appeals | Chat: category | Agent: category | Chat: needs-human flag | Agent: needs-human flag |
|---|---|---|---|---|---|
| no_return_address | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| not_an_appeal | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| outside_fns | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| rude_valid | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| two_topics | 2 | 1/2 | 2/2 | 1/2 | 1/2 |
| unclear | 2 | 1/2 | 0/2 | 1/2 | 2/2 |

## Wrong categories

Chat (one call, no tools): L-021 (other → debt), L-053 (reporting → None).

Agent (tools and code rules): L-014 (e_services → None), L-021 (other → ndfl), L-033 (zags → None), L-049 (debt → None), L-069 (other → property_tax), L-085 (complaint → None).
