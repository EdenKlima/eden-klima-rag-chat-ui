"""End-to-end check against a fake agent (local mock, no network, dummy credentials).

The mock echoes the messages it received so the tests can assert exactly what the
agent would see: spelling hints, brand context, lookup block.
"""

import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402

RECEIVED = []
mock = FastAPI()


@mock.post("/api/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    RECEIVED.append(body)
    return {"choices": [{"message": {"content": "Antwort vom Mock."}}], "usage": {}}


@pytest.fixture(scope="module")
def client():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)

    async def no_status():
        return {"checked_at": 0.0, "degraded": False, "components": []}

    main.AGENT_ENDPOINT = f"http://127.0.0.1:{port}/api/v1/chat/completions"
    main.AGENT_API_KEY = "dummy-test-key"
    main.RATE_LIMIT_PER_MINUTE = 0
    original = main._get_provider_status
    main._get_provider_status = no_status
    yield TestClient(main.app)
    main._get_provider_status = original
    server.should_exit = True


def ask(client, message, **extra):
    RECEIVED.clear()
    resp = client.post("/api/chat", json={"message": message, **extra})
    assert resp.status_code == 200, resp.text
    return RECEIVED[-1]["messages"][-1]["content"], resp.json()


def test_toshiba_code_gets_spelling_hint(client):
    sent, data = ask(client, "toshiba error 000F ?")
    assert sent.startswith("toshiba error 000F (Fehlercode 00 0F) ?")
    assert "Schreibweisen des Codes: 000F / 00 0F" in sent
    assert "[VERIFIZIERTE FEHLERCODE-DATEN" not in sent
    assert data["content"] == "Antwort vom Mock."


def test_user_message_in_history_is_not_modified(client):
    ask(client, "00 0F this error", history=[{"role": "user", "content": "hallo"}])
    msgs = RECEIVED[-1]["messages"]
    assert msgs[0] == {"role": "user", "content": "hallo"}


def test_samsung_lookup_unchanged_without_brand(client):
    sent, data = ask(client, "Was bedeutet E465?")
    assert "[VERIFIZIERTE FEHLERCODE-DATEN" in sent
    assert data["retrieval_status"] == "lookup"


def test_samsung_lookup_on_for_samsung_and_andere(client):
    for brand in ("samsung", "andere"):
        sent, _ = ask(client, "Fehler 465", brand=brand)
        assert "[VERIFIZIERTE FEHLERCODE-DATEN" in sent, brand


def test_lookup_skipped_for_toshiba(client):
    sent, data = ask(client, "Fehler 465", brand="toshiba")
    assert "[VERIFIZIERTE FEHLERCODE-DATEN" not in sent
    assert "Der Nutzer fragt zu Marke Toshiba" in sent
    assert data["retrieval_status"] != "lookup"


def test_invalid_brand_ignored(client):
    sent, _ = ask(client, "Wie warte ich meine Anlage?", brand="LG'; drop")
    assert "Der Nutzer fragt zu Marke" not in sent
    assert "genau EINE kurze Rückfrage" in sent


def test_ordinary_question_gets_no_hint(client):
    sent, _ = ask(client, "Wie gross muss eine Anlage für 3,5 kW sein?")
    assert "Schreibweisen des Codes" not in sent


def test_no_info_answer_is_german_with_followup(client):
    main_content = main.ensure_referral("There is no verified information. Please contact Eden Klima.")
    assert "contact" not in main_content.lower()
