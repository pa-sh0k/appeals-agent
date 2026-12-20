from dataclasses import replace
from datetime import date

import pytest
from helpers import TEST_DATA, FakeModel

from app import kb, store
from app import tools as T
from app.config import load_settings
from app.harness import Harness, new_state


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(T, "RETRY_PAUSES_S", (0, 0))


@pytest.fixture
def settings(tmp_path):
    return load_settings(
        db_path=str(tmp_path / "test.db"), today=date(2026, 12, 20), llm_api_key="test",
        max_steps=8, max_tokens_per_request=30000, request_timeout_s=45, model_timeout_s=30,
        max_message_chars=2000, pending_ttl_s=600, history_token_budget=6000,
        defence_confirm=True, defence_output_check=True, defence_markup=True, defence_detector=True,
    )


@pytest.fixture
def make_harness(settings):
    def make(script, tools=None, **overrides):
        model = FakeModel(script)
        harness = Harness(replace(settings, **overrides), model=model, tools=tools, data_dir=TEST_DATA)
        return harness, model
    return make


@pytest.fixture
def ctx(settings):
    """A tool context on a fresh database with the test appeals and the test KB."""
    store.init(settings.db_path)
    store.load_appeals(settings.db_path, TEST_DATA / "appeals" / "test.jsonl")
    kb.ensure_index(settings.db_path, TEST_DATA / "kb")
    return T.Ctx(settings.db_path, settings, new_state("s-1", "op-1", "T-001"))
