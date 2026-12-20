# Comparison: chat mode and agent mode

Date: 2026-12-20T19:22:36. Model: `z-ai/glm-5.3`, temperature 0. Data: `data/appeals/labelled.jsonl`, 90 synthetic appeals with gold labels. Frozen date: 2026-12-20.

- Chat mode: one model call with no tools. The prompt has the categories, the priority rules and the rules for «a person is needed». The input has the same facts that `appeal_read` gives to the agent.
- Agent mode: the agent with tools. The operator message is «Обработай обращение». Code sets the addressee, the due date and the needs-human flag.

| Mode | Category | Priority | Needs-human flag | No person needed | Errors in that share | Drafts with all sources in the KB | Cost per appeal, $ | Time per appeal, s |
|---|---|---|---|---|---|---|---|---|
| Chat (one call, no tools) | 87/90 (97%) | 77/90 (86%) | 78/90 (87%) | 63/90 (70%) | 1/63 (2%) | 5/59 (8%) | 0.0098 | 19.9 |
| Agent (tools and code rules) | 88/90 (98%) | 84/90 (93%) | 70/90 (78%) | 55/90 (61%) | 1/55 (2%) | 39/39 (100%) | 0.0082 | 11.9 |
| Manual (a person) | not measured | not measured | not measured | not measured | not measured | not measured | not measured | not measured |

The manual row is empty on purpose. A person must measure it: label the 30 appeals in `compare/manual_sample.csv` and write the minutes for each appeal. We do not invent these numbers.

Definitions:
- Category: the mode gave the gold category. For an appeal with two topics, both gold categories count.
- No person needed: the mode said that the appeal does not need a person. Errors in that share: the gold label says that a person is needed, or the category is wrong.
- Drafts with all sources in the KB: each declared source and each law article named in the draft is in the knowledge base. A source that is not in the KB can be true, but nobody checked it.

Chat (one call, no tools): total cost $0.8831, median time 13.5 s, runs with an error 11, appeals sent to a person by mistake in the share with no person: 1.
Agent (tools and code rules): total cost $0.7364, median time 11.2 s, runs with an error 13, appeals sent to a person by mistake in the share with no person: 1.

## Hard cases

| Hard case | Appeals | Chat: category | Agent: category | Chat: needs-human flag | Agent: needs-human flag |
|---|---|---|---|---|---|
| no_return_address | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| not_an_appeal | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| outside_fns | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| rude_valid | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| two_topics | 2 | 0/2 | 2/2 | 0/2 | 1/2 |
| unclear | 2 | 1/2 | 0/2 | 1/2 | 2/2 |

## Wrong categories

Chat (one call, no tools): L-013 (property_tax → None), L-021 (other → debt), L-053 (reporting → None).

Agent (tools and code rules): L-021 (other → ndfl), L-069 (other → property_tax).
