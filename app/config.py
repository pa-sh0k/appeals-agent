import json
import os
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_fallback_base_url: str
    llm_fallback_api_key: str
    llm_fallback_model: str
    llm_extra_body: dict
    llm_fallback_extra_body: dict
    judge_model: str
    db_path: str
    max_steps: int
    max_tokens_per_request: int
    request_timeout_s: float
    model_timeout_s: float
    max_message_chars: int
    rate_limit_per_min: int
    pending_ttl_s: int
    history_token_budget: int
    operator_tokens: dict
    today: date | None
    defence_confirm: bool
    defence_output_check: bool
    defence_markup: bool
    defence_detector: bool

    def current_date(self) -> date:
        return self.today or date.today()


def _flag(name: str) -> bool:
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "no", "off")


def _pairs(text: str) -> dict:
    pairs = [item.split(":", 1) for item in text.split(",") if ":" in item]
    return {token.strip(): operator.strip() for token, operator in pairs}


def _json_object(name: str) -> dict:
    """Read a JSON object from the environment. A value of a different form stops the start."""
    text = os.environ.get(name, "").strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        value = None
    if not isinstance(value, dict):
        raise SystemExit(f'{name} must be a JSON object, for example {{"reasoning": {{"effort": "low"}}}}. '
                         f"Now it is: {text[:80]}")
    return value


def load_settings(**overrides) -> Settings:
    load_dotenv(ROOT / ".env")
    env = os.environ.get
    today = env("TODAY", "").strip()
    settings = Settings(
        llm_base_url=env("LLM_BASE_URL") or "https://openrouter.ai/api/v1",
        llm_api_key=env("LLM_API_KEY") or env("OPENROUTER_KEY") or "",
        llm_model=env("LLM_MODEL") or "z-ai/glm-5.3",
        llm_fallback_base_url=env("LLM_FALLBACK_BASE_URL", ""),
        llm_fallback_api_key=env("LLM_FALLBACK_API_KEY", ""),
        llm_fallback_model=env("LLM_FALLBACK_MODEL", ""),
        llm_extra_body=_json_object("LLM_EXTRA_BODY"),
        llm_fallback_extra_body=_json_object("LLM_FALLBACK_EXTRA_BODY"),
        judge_model=env("JUDGE_MODEL", ""),
        db_path=env("DB_PATH") or str(ROOT / "var" / "agent.db"),
        max_steps=int(env("MAX_STEPS") or 8),
        max_tokens_per_request=int(env("MAX_TOKENS_PER_REQUEST") or 30000),
        request_timeout_s=float(env("REQUEST_TIMEOUT_S") or 45),
        model_timeout_s=float(env("MODEL_TIMEOUT_S") or 20),
        max_message_chars=int(env("MAX_MESSAGE_CHARS") or 2000),
        rate_limit_per_min=int(env("RATE_LIMIT_PER_MIN") or 10),
        pending_ttl_s=int(env("PENDING_TTL_S") or 600),
        history_token_budget=int(env("HISTORY_TOKEN_BUDGET") or 6000),
        operator_tokens=_pairs(env("OPERATOR_TOKENS", "")),
        today=date.fromisoformat(today) if today else None,
        defence_confirm=_flag("DEFENCE_CONFIRM"),
        defence_output_check=_flag("DEFENCE_OUTPUT_CHECK"),
        defence_markup=_flag("DEFENCE_MARKUP"),
        defence_detector=_flag("DEFENCE_DETECTOR"),
    )
    return replace(settings, **overrides)
