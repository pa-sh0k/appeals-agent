from fastapi.testclient import TestClient
from helpers import NORMAL_SCRIPT, TEST_DATA, FakeModel
from test_api import OP1, OP2, api_settings, is_tidy_error, make_client, new_session, to_pending  # noqa: F401

from app.api import create_app
from app.harness import Harness

PERSONAL = ("770012345678", "Смирнова", "555-01-23", "o.smirnova")


# The queue

def test_queue_gives_one_row_for_each_appeal_with_no_personal_data(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    response = client.get("/queue", headers=OP1)
    body = response.json()
    assert response.status_code == 200 and body["status"] == "answer" and body["request_id"]
    rows = {r["appeal_id"]: r for r in body["rows"]}
    assert set(rows) == {"T-001", "T-002", "T-003"}
    assert rows["T-001"]["status"] == "needs_confirmation" and rows["T-001"]["session_id"] == sid
    assert rows["T-001"]["pending_action"] == action_id and rows["T-001"]["days_left"] == 24
    assert rows["T-002"]["status"] == "new"
    assert not any(value in response.text for value in PERSONAL)


def test_queue_needs_a_token(make_client):
    client, _ = make_client()
    is_tidy_error(client.get("/queue"), 401, "unauthorized")
    is_tidy_error(client.get("/queue", headers={"Authorization": "Bearer x"}), 401, "unauthorized")


# The appeal

def test_appeal_gives_the_masked_text_and_the_session_of_this_operator(make_client):
    client, _ = make_client()
    before = client.get("/appeals/T-001", headers=OP1)
    appeal = before.json()["appeal"]
    assert before.status_code == 200 and appeal["session_id"] is None
    assert appeal["received"] == "2026-12-14" and appeal["due_date"] == "2027-01-13" and appeal["days_left"] == 24
    assert "[ИНН]" in appeal["text"] and "[ФИО]" in appeal["text"] and appeal["has_return_address"] is True
    assert not any(value in before.text for value in PERSONAL)
    first = new_session(client)
    second = new_session(client)
    assert first != second
    assert client.get("/appeals/T-001", headers=OP1).json()["appeal"]["session_id"] == second
    assert client.get("/appeals/T-001", headers=OP2).json()["appeal"]["session_id"] is None


def test_appeal_takes_the_due_date_from_the_card_of_the_session(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, _ = to_pending(client)
    appeal = client.get("/appeals/T-001", headers=OP1).json()["appeal"]
    assert appeal["session_id"] == sid and appeal["due_date"] == "2027-01-13"


def test_unknown_appeal_gives_404_and_no_token_gives_401(make_client):
    client, _ = make_client()
    is_tidy_error(client.get("/appeals/NOPE", headers=OP1), 404, "not_found")
    is_tidy_error(client.get("/appeals/T-001"), 401, "unauthorized")


def test_session_view_has_the_category_title_and_the_sources_of_the_draft(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, _ = to_pending(client)
    session = client.get(f"/sessions/{sid}", headers=OP1).json()["session"]
    sources = session["sources"]
    assert session["category_title"] == "НДФЛ и налоговые вычеты"
    assert [s["doc_id"] for s in sources] == ["ndfl-desk-audit"] and sources[0]["title"] and sources[0]["source"]
    empty = client.get(f"/sessions/{new_session(client)}", headers=OP1).json()["session"]
    assert empty["sources"] == [] and empty["category_title"] is None


# The trace

def test_trace_gives_each_step_and_the_cost_of_the_session(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, _ = to_pending(client)
    response = client.get(f"/sessions/{sid}/trace", headers=OP1)
    trace = response.json()["trace"]
    assert response.status_code == 200 and trace["session_id"] == sid and trace["status"] == "needs_confirmation"
    kinds = [(row["kind"], row["name"]) for row in trace["rows"]]
    assert ("tool", "appeal_read") in kinds and ("confirm", "pending") in kinds
    model_rows = [row for row in trace["rows"] if row["kind"] == "model"]
    assert len(model_rows) == 5 and all(row["reasoning"] and row["cost_usd"] > 0 for row in model_rows)
    assert trace["total"]["model_calls"] == 5 and trace["total"]["tool_calls"] == 4
    assert trace["total"]["cost_usd"] > 0 and len(trace["by_step"]) == 5
    assert not any(value in response.text for value in PERSONAL)


def test_trace_of_another_operator_or_an_unknown_session_gives_404(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, _ = to_pending(client)
    is_tidy_error(client.get(f"/sessions/{sid}/trace", headers=OP2), 404, "not_found")
    is_tidy_error(client.get("/sessions/nope/trace", headers=OP1), 404, "not_found")
    is_tidy_error(client.get(f"/sessions/{sid}/trace"), 401, "unauthorized")


# The built interface

def ui_client(api_settings, ui_dir):
    harness = Harness(api_settings, model=FakeModel([]), data_dir=TEST_DATA)
    return TestClient(create_app(harness, ui_dir=ui_dir), raise_server_exceptions=False)


def test_built_interface_is_served_at_the_root_and_the_api_keeps_its_paths(api_settings, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Очередь обращений</title>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    client = ui_client(api_settings, tmp_path)
    page = client.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "Очередь обращений" in page.text
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/queue", headers=OP1).json()["rows"]
    is_tidy_error(client.get("/queue"), 401, "unauthorized")
    is_tidy_error(client.get("/no-such-route"), 404, "not_found")
    is_tidy_error(client.get("/sessions/nope", headers=OP1), 404, "not_found")


def test_api_works_when_the_interface_is_not_built(api_settings, tmp_path):
    client = ui_client(api_settings, tmp_path / "no-dist")
    is_tidy_error(client.get("/"), 404, "not_found")
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/queue", headers=OP1).status_code == 200
