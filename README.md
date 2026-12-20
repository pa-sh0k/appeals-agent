# Appeals agent

```
cp .env.example .env     # then write the provider key in LLM_API_KEY
make test                # unit tests and fault-injection tests, no network
make demo                # one appeal from start to end on the live model, with the trace
make demo-error          # the same appeal with a search timeout: the agent recovers
make chat                # terminal chat for an operator
```

The commands need `uv` and `make`. `uv` installs Python 3.12 and the packages on the first run.

## What it is

An agent for an operator of the appeals desk of the Federal Tax Service (FNS).
One session is one citizen appeal. The agent reads the appeal, saves category, priority and confidence, searches the norms and saves a draft reply with sources. Then it asks to send the reply. The reply goes out only after the operator confirms. If the agent is not sure, the appeal goes to a person.

[SPEC.md](SPEC.md) has the full specification: the user and the tasks, the dangerous actions, the error scenarios and the contract of each tool.

## Tools

| Tool | Type | What it does |
|---|---|---|
| `appeal_read` | read | Gives the appeal of the session with masked personal data |
| `kb_search` | read | Searches the laws and the notes |
| `appeal_set_triage` | state write | Saves category, priority and confidence; code sets addressee, due date and `needs_human` |
| `appeal_save_draft` | state write | Saves the draft reply; code checks sources, links and amounts |
| `appeal_send_reply` | action | Asks to send the reply; it waits for the operator |
| `appeal_escalate` | human | Gives the appeal to a person |

Each tool has a Pydantic schema, validation, a timeout and errors that go back to the model as data.
The operator and the appeal come from the session. The model cannot give them.

## The two demos

`make demo` runs appeal `A-001` (a question about a property tax deduction) against the live model.
`make demo-error` runs the same appeal, but the search tool gives a timeout three times.
Code retries the read tool two times. Then the model gets the error as data, reads the hint and calls the tool again.

The trace is printed during the run. Each row shows the step, the kind (`model`, `tool`, `guard`, `confirm`, `limit`), the time, the tokens and the cost.
A model row shows the reasoning text and the tool calls with arguments. A tool row shows the arguments and the result.
At the end you see the confirmation card, the decision of the operator and the reply in the outbox.

Other commands:

```
uv run python -m app.cli appeals                      # list of the seed appeals
uv run python -m app.cli chat --appeal A-009          # chat on a different appeal
uv run python -m app.cli demo --appeal A-010 --full   # long texts in full
DB_PATH=var/demo.db make trace                        # trace of the last demo session
```

In the chat, the confirmation is a `y/n` question in the terminal.

## Config

All settings come from the environment or from `.env`. See `.env.example`.
To change the provider or the model, change `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. The code stays the same.
`LLM_FALLBACK_*` sets a second provider. The agent uses it when the first provider does not answer.
The limits (`MAX_STEPS`, `MAX_TOKENS_PER_REQUEST`, `REQUEST_TIMEOUT_S`, `MODEL_TIMEOUT_S`) are in code, not in the prompt.

## Layout

```
app/config.py    settings from the environment
app/llm.py       model client: timeout, retries, fallback provider, tokens and cost
app/store.py     SQLite: sessions, appeals, cases, trace, outbox, idempotency keys
app/pii.py       masking of personal data
app/kb.py        knowledge base index and search (FTS5 on stems)
app/tools.py     six tools: arguments, guards, errors as data, fault injection
app/checks.py    checks of the draft reply
app/context.py   build_context: the one function that builds the model input
app/harness.py   agent loop, limits, loop guard, pending action, confirm
app/cli.py       terminal chat that prints the trace
data/            FNS topic codes, categories, laws, notes, seed appeals
tests/           tests with a scripted model, no network
```

The harness has four methods: `create_session`, `handle_message`, `confirm` and `get_state`.
The model client and the tools are parameters. The tests give a scripted model and tools with injected faults.

## Data

All data is open or synthetic. There is no real personal data.

- `data/topics.csv`: topics of citizen appeals to the FNS, open data of the FNS, second quarter of 2026 (dataset `7707329152-inbox`, https://www.nalog.gov.ru/opendata/7707329152-inbox/).
- `data/categories.yaml`: 16 categories. Each of the 91 FNS topic codes maps to one category. Each category has a department.
- `data/kb/59-fz.md`: Federal Law No. 59-ФЗ, full text. `data/kb/152-fz.md`: ten articles of Federal Law No. 152-ФЗ. The source is the official portal `actual.pravo.gov.ru`. The edition is in the header of each file.
- `data/kb/notes/`: short notes on tax topics. Each note names its source.
- `data/appeals/seed.jsonl`: 13 synthetic appeals. The department names in the routing table are synthetic too.

## Not in this version

- There is no HTTP service. The harness is ready for it.
- The injection detector is not built. The other defence layers work: arguments from the state, confirmation, draft checks, the random-tag wrapper.
- There is no quality evaluation set.
- The search is full-text only. It does not know synonyms.
- The mask hides the name of the author. It does not hide the names of other persons in the appeal text.
- The mask finds Cyrillic names only. It can also hide a common word that starts like the name.
- Two requests to one session at the same time are not locked. The state has a `version` field for this. One appeal still gets one reply.
