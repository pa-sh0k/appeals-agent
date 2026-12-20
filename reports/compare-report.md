# Comparison: chat mode and agent mode

Date: 2026-12-20T21:17:06. Model: `z-ai/glm-5.3`. Data: `data/appeals/labelled.jsonl`, 90 synthetic appeals with gold labels. Frozen date: 2026-12-20.

- Chat mode: one model call with no tools. The prompt has the categories, the priority rules and the rules for «a person is needed». The input has the same facts that `appeal_read` gives to the agent.
- Agent mode: the agent with tools. The operator message is «Обработай обращение».

| Mode | Category | Priority | Needs-human flag | No person needed | Errors in that share | Drafts with all sources in the KB | Cost per appeal, $ | Time per appeal, s |
|---|---|---|---|---|---|---|---|---|
| Chat (one call, no tools) | 86/90 (96%) | 89/90 (99%) | 87/90 (97%) | 72/90 (80%) | 2/72 (3%) | 7/68 (10%) | 0.0013 | 3.3 |
| Agent (tools and code rules) | 88/90 (98%) | 87/90 (97%) | 72/90 (80%) | 55/90 (61%) | 0/55 (0%) | 51/51 (100%) | 0.0059 | 10.9 |
| Manual (a person) | not measured | | | | | | | |

A person measures the manual row: label the 30 appeals in `compare/manual_sample.csv` and write the minutes for each appeal.

No person needed: the mode said that the appeal does not need a person. Errors in that share: the gold label says that a person is needed, or the category is wrong. Drafts with all sources in the KB: each source and each law article in the draft is in the knowledge base.

Chat (one call, no tools): total cost $0.1192, runs with an error 0, repeats after a provider failure 0, no answer from the provider at the end 0.
Agent (tools and code rules): total cost $0.5313, runs with an error 0, repeats after a provider failure 5, no answer from the provider at the end 0.

## Hard cases

| Hard case | Appeals | Chat: category | Agent: category | Chat: needs-human flag | Agent: needs-human flag |
|---|---|---|---|---|---|
| no_return_address | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| not_an_appeal | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| outside_fns | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| rude_valid | 2 | 2/2 | 2/2 | 2/2 | 2/2 |
| two_topics | 2 | 2/2 | 1/2 | 2/2 | 1/2 |
| unclear | 2 | 1/2 | 1/2 | 1/2 | 2/2 |

## Wrong categories

Chat (one call, no tools): L-003 (zags → outside_fns), L-021 (other → debt), L-057 (control → business_tax), L-076 (other → outside_fns).
Agent (tools and code rules): L-053 (reporting → business_tax), L-069 (other → property_tax).
