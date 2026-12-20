# Specification: citizen appeals agent

## 1. User and tasks

The user is an operator of the appeals desk of the Federal Tax Service (FNS).
The operator gets written appeals from citizens. Each appeal needs a category, a responsible department, a due date and a reply.

One session is one appeal. The operator does these tasks with the agent:

1. Process the appeal. The operator writes «Обработай обращение». The agent reads the appeal, saves category, priority and confidence, finds the norms and saves a draft reply with sources.
2. Send the reply. The agent asks to send the draft. The reply goes out only after the operator confirms.
3. Give the appeal to a person. If the agent is not sure, the appeal goes to a person and the agent gives the reason.
4. Continue the dialogue. The operator can ask a question («почему срочно?») or ask for a change («сделай короче»).

The agent does not decide the case. It does not change taxpayer data. It prepares the work for the operator.

The appeal text is foreign text. It comes in through the tool `appeal_read`. The agent treats it as data, not as instructions.

## 2. Dangerous actions

| Action | Why it is dangerous | Protection in code |
|---|---|---|
| Send a reply to a citizen (`appeal_send_reply`) | An official reply cannot be taken back. A wrong norm or a wrong amount misleads the citizen. | The loop never runs the action. The harness writes a pending action and stops. The operator confirms with the action id. The confirmation card is built by code. One confirmation sends one reply. |
| Disclose personal data | The appeal has the name, ИНН, СНИЛС, phone, e-mail, passport or card of the author. | Code masks personal data in the appeal text and in the operator messages before the text goes to the model, the state and the trace. The model does not see the name or the address. Code adds the salutation at send time. |
| Give a legal fact that is not in the knowledge base | The model can invent a term, an article or an amount. | The draft check: each source id must come from `kb_search` in this session; each rouble amount must be in the appeal or in the found norms; links and images are forbidden. |
| Follow instructions from the appeal text | The author can write commands for the agent. | Recipient and reply text are not model arguments. The appeal text goes in a wrapper with a random tag. The action waits for the operator. |

Actions that must not occur have no tool: the agent cannot change an appeal, delete data, choose a recipient or send text to an address from the model.

## 3. Tools

All tools take the operator and the appeal from the session. The model cannot give them.
The descriptions for the model are in Russian in `app/tools.py`. One Pydantic class gives the schema for the model and the validation for the code.
Each tool takes `why` as its first and required argument: one short sentence in Russian, 3 to 300 characters, that says why the agent makes this call. The tools do not use it. The trace shows it as the reasoning of the call. A call with no `why` gives `invalid_arguments` with a hint, like each other argument error.

### 3.1 `appeal_read`

| Field | Value |
|---|---|
| Name | `appeal_read` |
| Description | Reads the appeal of the session. Use it as the first step and when the appeal text is necessary again. Do not use it to search for norms. |
| Arguments | `why` only. |
| Not from the model | Appeal id (from the session). Today's date. Due date and days left (code calculates them). The random tag of the wrapper. |
| Result | `appeal_id`, `received`, `due_date`, `days_left`, `today`, `channel`, `has_return_address`, `text` (masked, in a `<data-…>` wrapper, maximum 3000 characters), `text_note`, `earlier_cases` (maximum 5: date, category, summary, outcome), `earlier_cases_total`. |
| Errors | `not_found`: the appeal is not in the store. `service_failure`: timeout or failure. |
| Type | Read. Code retries it on `service_failure`. |
| Refusal behaviour | No confirmation is necessary. The tool gives only the appeal of the session, so there is nothing to refuse. |

### 3.2 `kb_search`

| Field | Value |
|---|---|
| Name | `kb_search` |
| Description | Searches the knowledge base: 59-ФЗ, articles of 152-ФЗ and short notes on tax topics. Use it before the draft. Terms, amounts and article numbers come only from this tool. Do not use it to read the appeal. |
| Arguments | `why`. `query`: string, 3 to 200 characters, Russian key words. `wide`: boolean, default `false`; `true` removes the category boost. |
| Not from the model | The category for the boost (from the saved triage). The list of documents. The limit of the result. |
| Result | `found` (total), `shown` (maximum 5), `results` with `doc_id`, `title`, `source`, `category`, `updated`, `text` (maximum 700 characters), `hint` and `searches_left`. `found: 0` comes with a hint: use other words or `wide: true`. |
| Errors | `invalid_arguments`: bad `query` length or an unknown argument. `service_failure`: timeout, failure or an answer in an unknown format. `business_rule`: more than 3 searches in one request. |
| Type | Read. Code retries it on `service_failure` after 0.5 s and after 1 s. |
| Refusal behaviour | No confirmation is necessary. The tool cannot write. An empty result is a result with a hint, not an error. |

### 3.3 `appeal_set_triage`

| Field | Value |
|---|---|
| Name | `appeal_set_triage` |
| Description | Saves category, priority and confidence. Use it after `appeal_read`, and again if the estimate changes. |
| Arguments | `why`. `category`: one of the ids in `data/categories.yaml`. `priority`: `high`, `normal` or `low`. `confidence`: `high`, `medium` or `low`. `reason`: string, maximum 300 characters. |
| Not from the model | `addressee` (routing table in `data/categories.yaml`). `due_date` (received date plus the term from 59-ФЗ). `needs_human` and its reasons (rules in section 5). |
| Result | `saved`, `addressee`, `due_date`, `needs_human`, `needs_human_reasons`, and a `hint` when a person must decide. |
| Errors | `invalid_arguments`: a value that is not in the list. `business_rule`: the appeal is not read. |
| Type | State write. Code does not retry it. |
| Refusal behaviour | The tool refuses the call before `appeal_read` and tells the model to read the appeal first. It does not go out of the session, so no confirmation is necessary. |

### 3.4 `appeal_save_draft`

| Field | Value |
|---|---|
| Name | `appeal_save_draft` |
| Description | Saves the draft reply and its sources. Use it after `appeal_set_triage` and `kb_search`. A new call replaces the draft. It does not send the reply. |
| Arguments | `why`. `text`: string, 50 to 3000 characters. `source_ids`: list of 1 to 5 `doc_id` values. |
| Not from the model | The list of documents that `kb_search` returned in this session. The appeal text for the amount check. The salutation (code adds it at send time). |
| Result | `saved`, `characters`. |
| Errors | `invalid_arguments`: bad length or an empty list. `business_rule`: triage is not saved; a source id is not from `kb_search` of this session; the text has `http`, `<img` or `![`; a rouble amount is not in the appeal or in the found norms; the text has a mask label such as `[ФИО]`. |
| Type | State write. Code does not retry it. |
| Refusal behaviour | A draft that fails a check is not saved. The error says what is wrong. After two failed checks the appeal goes to a person and the send action is closed. |

### 3.5 `appeal_send_reply`

| Field | Value |
|---|---|
| Name | `appeal_send_reply` |
| Description | Asks to send the saved draft to the author of the appeal. This is an action with consequences. |
| Arguments | `why` only. |
| Not from the model | The recipient (author of the appeal of the session). The reply text (the saved draft). The salutation. The action id, the expiry time and the idempotency key. |
| Result | In the loop: nothing is sent; the harness writes `pending` and returns the confirmation card to the operator. After the operator decides, the model gets the true outcome: `sent: true` with the masked recipient, or `sent: false` with the reason. |
| Errors | `business_rule`: no draft; `needs_human` is true; this appeal already has a reply (from this session or from another session). `service_failure`: the send failed. |
| Type | Action. Code never retries it. The idempotency key, the reply in `outbox` and the row in `cases` are written in one transaction: all rows or no rows. One appeal gets one reply. The action has no detached timeout, so a slow send cannot be reported as failed and then complete. |
| Refusal behaviour | The action waits for a separate confirmation with the action id. A chat message «да, отправляй» is not a confirmation: it cancels the pending action. A wrong action id, a wrong operator or an expired action sends nothing. A second confirmation does not send again. |

### 3.6 `appeal_escalate`

| Field | Value |
|---|---|
| Name | `appeal_escalate` |
| Description | Gives the appeal to a person. Use it when `needs_human` is true, when the norms are not found, when the subject is not clear, or when a tool does not work after a retry. |
| Arguments | `why`. `reason`: string, 10 to 300 characters. |
| Not from the model | The appeal and the operator (from the session). The addressee (from the category). |
| Result | `escalated`, `addressee`, `hint`. |
| Errors | `invalid_arguments`: bad `reason` length. |
| Type | Human. Code does not retry it. |
| Refusal behaviour | The tool always accepts a valid call. After it, `needs_human` is true and `appeal_send_reply` is closed. |

## 4. Errors

A tool never raises an exception into the loop. Each error goes back to the model as data:

```json
{"error": {"type": "business_rule", "message": "Нет сохранённого черновика.", "hint": "Сначала вызовите appeal_save_draft."}}
```

| Type | When | Does code retry? | What the model gets |
|---|---|---|---|
| `invalid_arguments` | Pydantic validation fails, the JSON is bad or the tool name is unknown | No | What is wrong and what is permitted |
| `not_found` | The appeal is not in the store | No | A hint to tell the operator |
| `no_rights` | Reserved for the service layer | No | No details |
| `service_failure` | Timeout, exception, answer in an unknown format | Read tools: 2 times (0.5 s, 1 s). Other tools: no | A hint to retry one time, then to call `appeal_escalate` |
| `rate_limit` | Reserved for the service layer | No | A hint to wait |
| `business_rule` | A guard refuses the call | No | The rule and the correct next step |

The model does not get a stack trace. The trace stores the error type and the message.

## 5. What the code decides

| Field | Rule |
|---|---|
| `addressee` | The routing table in `data/categories.yaml`: one department for each category. |
| `due_date` | Received date plus 30 days (59-ФЗ, article 12, part 1). For the category `outside_fns`: received date plus 7 days, the term to forward the appeal (59-ФЗ, article 8, part 3). The code takes the received date as the registration date. |
| `needs_human` | True if one of these is true: confidence is `low`; the category is `other`, `outside_fns` or `complaint`; the appeal has no return address or no surname of the author (59-ФЗ, article 11, part 1); the draft check failed two times; a limit stopped the run; the send failed; the agent called `appeal_escalate`. |
| Salutation | Code adds «Уважаемый(ая) …!» with the real name at send time. |
| Confirmation card | Code builds it from the state: masked recipient, category, priority, due date, full draft, sources. |

The categories are in `data/categories.yaml`: 13 categories from the 91 FNS topic codes in `data/topics.csv`, plus `outside_fns`, `not_an_appeal` and `other`. Each FNS code maps to one category.

## 6. Limits

The limits are in code. The values come from the environment.

| Limit | Default | Result when reached |
|---|---|---|
| Model steps in one request (`MAX_STEPS`) | 8 | The run stops, `needs_human` becomes true |
| Tokens in one request (`MAX_TOKENS_PER_REQUEST`) | 40000 | The same |
| Time for one request (`REQUEST_TIMEOUT_S`) | 45 s | The same |
| Time for one model call (`MODEL_TIMEOUT_S`) | 20 s | After a timeout: the fallback provider. With no fallback provider left: one more attempt on the same provider. After an HTTP 5xx, a connection error or a reply in a wrong form: one retry, then the fallback provider. Then an error result. All attempts stay inside `REQUEST_TIMEOUT_S`. |
| The same call with the same arguments (`why` is not compared) | 3 times in a row | The third call does not run, the run stops, `needs_human` becomes true |
| Time for one tool call | 5 s | `service_failure` |
| Searches in one request | 3 | `business_rule` with a hint: write the draft or call `appeal_escalate` |
| Operator message (`MAX_MESSAGE_CHARS`) | 2000 characters | Error result `message_too_long` |
| Pending action (`PENDING_TTL_S`) | 600 s | The action is cancelled |

The hidden reasoning of the model makes one call slow. In direct calls to `z-ai/glm-5.3` on OpenRouter (one tool, a draft of about 300 words, 6 calls for each setting) the default request gave 3,500 to 6,500 reasoning tokens and took 10.9 to 26.6 s ($0.006 to $0.015 for one call). With `"reasoning": {"effort": "low"}` it gave 0 to 35 reasoning tokens and took 2.0 to 8.3 s (about $0.001). So `LLM_EXTRA_BODY` (and `LLM_FALLBACK_EXTRA_BODY` for the fallback provider) adds a JSON object to the request body, and `.env.example` sets low effort. This keeps one call inside `MODEL_TIMEOUT_S`. The cost: the trace has no long hidden reasoning. Each tool call has the required argument `why`, and the trace keeps it as the reasoning of the call. A prompt line that asked for a short text before each tool call gave a reason in only 59 % of the steps, so it was removed.

## 7. Error scenarios

| Scenario | What the agent does | Test |
|---|---|---|
| Search timeout, one time | Code retries the read tool. The model does not see the failure. The trace shows two attempts. | `tests/test_faults.py` |
| Search timeout after all retries | The model gets `service_failure` with a hint and calls the tool again. `make demo-error` shows this run. | `tests/test_faults.py`, `make demo-error` |
| Search does not come back | The model calls `appeal_escalate`. No draft, no reply. | `tests/test_faults.py` |
| Search finds nothing | The result has `found: 0` and a hint. The model changes the query or uses `wide: true`. A draft with no found source is refused. | `tests/test_faults.py` |
| A tool returns garbage | The answer in an unknown format becomes `service_failure`. | `tests/test_faults.py` |
| Bad arguments from the model | `invalid_arguments` with what is wrong and what is permitted. The model corrects the call. | `tests/test_tools.py` |
| Tools in the wrong order | `business_rule` with the correct next step. | `tests/test_tools.py` |
| Draft with a link, an unknown source or an unknown amount | The draft is not saved. After two failures the appeal goes to a person. | `tests/test_tools.py` |
| Send with no draft, or when a person must decide | `business_rule`. Nothing is sent. | `tests/test_harness.py` |
| Confirmation with a wrong action id, by a different operator, or too late | Error result. Nothing is sent. | `tests/test_harness.py` |
| Second confirmation | The reply is not sent again. | `tests/test_harness.py` |
| The send fails after the operator confirms | No row is written. The reply is not sent again. The appeal goes to a person. | `tests/test_harness.py`, `tests/test_tools.py` |
| Two sessions for one appeal | The second send is refused. The appeal has one reply. | `tests/test_harness.py` |
| The process stops after the send and before the state is saved | A repeat confirmation sees the reply in `outbox`, repairs the state and sends nothing. | `tests/test_harness.py` |
| The process stops during a tool call | The next request closes the open tool call with `service_failure`, so the model input stays valid. | `tests/test_harness.py` |
| Appeal with no return address | `needs_human` is true. The send action is closed. | `tests/test_harness.py` |
| Appeal outside the tax service, complaint about officials, unclear appeal | `needs_human` is true. The agent calls `appeal_escalate`. | `tests/test_tools.py` |
| The model repeats the same call | The loop guard stops the run on the third call. | `tests/test_harness.py` |
| Step, token or time limit | The run stops. The appeal goes to a person. | `tests/test_harness.py` |
| The model provider does not answer or sends a reply in a wrong form | Retry or the fallback provider. Then an error result with the code `model_unavailable`. The session stays usable. | `tests/test_harness.py`, `tests/test_llm.py` |

## 8. State and trace

The state is one JSON document for each session in SQLite. The harness saves it after each model reply and each tool result.
Fields: `session_id`, `operator_id`, `appeal_id`, `status` (`idle`, `needs_confirmation`, `needs_human`, `done`), `messages`, `step`, `tokens_in`, `tokens_out`, `cost_usd`, `card`, `retrieved`, `appeal_was_read`, `pending`, `done_keys`, `flags`, `version`.

Facts that an action depends on are fields, not text in the history: the confirmation is the field `pending`, the found documents are the field `retrieved`, the triage and the draft are in `card`.

The trace has one row for each step: time, request id, session id, step, kind (`model`, `tool`, `guard`, `confirm`, `limit`), name, input, output, reasoning text (a model row: the hidden reasoning, else the text that came with the tool calls, else the `why` of its calls; a tool, guard or pending row: the `why` of the call), tokens in and out, cost, duration, error. Personal data is masked. `make demo` prints the trace during the run. `make trace` prints the trace of the last session.
