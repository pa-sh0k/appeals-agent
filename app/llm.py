import time
from concurrent.futures import ThreadPoolExecutor

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

RETRY_PAUSES_S = (0, 1)


class LLMError(Exception):
    pass


def _clean(text) -> str:
    """Text that SQLite and JSON can store: no lone surrogates."""
    return str(text or "").encode("utf-8", "replace").decode("utf-8")


def _reply(data: dict, model: str) -> dict:
    """Read the reply of the chat completions API. A reply in a wrong form raises an exception."""
    message = data["choices"][0]["message"]
    usage = data.get("usage") or {}
    calls = message.get("tool_calls") or []
    return {
        "content": _clean(message.get("content")),
        "tool_calls": [
            {"id": c["id"], "name": c["function"]["name"], "arguments": _clean(c["function"]["arguments"]) or "{}"}
            for c in calls
        ],
        "reasoning": _clean(message.get("reasoning") or message.get("reasoning_content")),
        "tokens_in": usage.get("prompt_tokens") or 0,
        "tokens_out": usage.get("completion_tokens") or 0,
        "cost_usd": float(usage.get("cost") or 0),
        "model": data.get("model") or model,
    }


def make_model(settings):
    """Return model(messages, tools, timeout_s) -> reply dict. It raises LLMError when all providers fail."""
    providers = [(settings.llm_base_url, settings.llm_api_key, settings.llm_model, settings.llm_extra_body)]
    if settings.llm_fallback_base_url and settings.llm_fallback_model:
        providers.append((settings.llm_fallback_base_url, settings.llm_fallback_api_key, settings.llm_fallback_model,
                          settings.llm_fallback_extra_body))
    clients = [(OpenAI(base_url=url, api_key=key or "none", max_retries=0), url, name, body)
               for url, key, name, body in providers]

    def model(messages, tools, timeout_s=None):
        # timeout_s is the time for all attempts. Each attempt has at most settings.model_timeout_s.
        deadline = time.monotonic() + (timeout_s or settings.model_timeout_s)
        error = "no time left for the model call"
        attempts = 0
        for number, (client, url, name, body) in enumerate(clients, 1):
            # LLM_EXTRA_BODY goes into the request body. OpenRouter adds the cost in USD to the usage block on request.
            extra = {**body, **({"usage": {"include": True}} if "openrouter" in url else {})}
            for pause in RETRY_PAUSES_S:
                left = deadline - time.monotonic() - pause
                if left <= 0.5:
                    break
                time.sleep(pause)
                limit = min(left, settings.model_timeout_s)
                attempts += 1
                # The HTTP timeout limits each read, not the whole reply. The pool limits the whole call.
                pool = ThreadPoolExecutor(max_workers=1)
                try:
                    response = pool.submit(
                        client.chat.completions.create,
                        model=name,
                        messages=messages,
                        tools=tools or None,
                        temperature=0,
                        timeout=limit,
                        extra_body=extra or None,
                    ).result(timeout=limit)
                    data = response.model_dump()
                    if not data.get("choices"):
                        error = f"{name}: empty response"
                        continue
                    return _reply(data, name)
                except APIStatusError as e:
                    error = f"{name}: HTTP {e.status_code}"
                    if e.status_code not in (408, 409, 429) and e.status_code < 500:
                        break
                except (APITimeoutError, TimeoutError):
                    error = f"{name}: timeout"
                    if number < len(clients):
                        break  # A provider that hangs once will likely hang again: go to the fallback.
                    # No fallback provider is left: try the same provider again if time is left.
                except APIConnectionError as e:
                    error = f"{name}: {type(e).__name__}"
                except Exception as e:
                    # A body that is not JSON or a reply in a wrong form.
                    error = f"{name}: bad response ({type(e).__name__})"
                finally:
                    pool.shutdown(wait=False)
        raise LLMError(f"{error}; attempts: {attempts}")

    return model
