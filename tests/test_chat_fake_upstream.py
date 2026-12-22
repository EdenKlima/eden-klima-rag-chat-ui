"""End-to-end check against a fake agent (local mock, no network, dummy credentials).

The mock echoes the messages it received so the tests can assert exactly what the
agent would see: spelling hints, brand context, lookup block.
"""

import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402

RECEIVED = []
SOURCE_CHUNKS = ["Der Sensor ist defekt.\n\n", "**Quellen:**\n", "- samsung_dvm_service", "_manual.pdf, Seite 45\n"]
mock = FastAPI()


@mock.post("/api/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    RECEIVED.append(body)
    if body.get("stream") and "quellenprobe" in body["messages"][-1]["content"]:
        lines = [f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in SOURCE_CHUNKS]
        return StreamingResponse(iter(lines + ["data: [DONE]\n\n"]), media_type="text/event-stream")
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


# --- sources are not shown to users (22.12.2026) --------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "Text.\nQuelle: Technisches Handbuch Samsung",
        "Text.\n\n**Quellen:**\n- Handbuch A, S. 3\n- Handbuch B",
        "Text. (Quelle: Servicehandbuch (Toshiba), S. 12)",
        "Text.\n- Quelle: datei.pdf\n",
    ],
)
def test_strip_sources(raw):
    assert main.strip_sources(raw) == "Text."


def test_strip_sources_keeps_ordinary_text():
    text = "Die Stromquelle prüfen.\nWasser aus der Quelle: nein."
    assert main.strip_sources(text) == text


def test_response_carries_no_source_names(client):
    sent, data = ask(client, "Was bedeutet der Fehler E101?", brand="samsung")
    assert "sources" not in data
    assert data["has_sources"] is True
    assert "Nenne in der Antwort keine Quellen" in sent


def test_known_brand_is_not_asked_again():
    assert "welche Marke, " not in main.build_context_block("toshiba")
    assert "welche Marke, " in main.build_context_block(None)


def test_strip_sources_variants():
    for raw in (
        "Antwort.\n\nQuellen:\n\n- handbuch.pdf\n- b.md",
        "Antwort.\n\n## Quellen\n- DVM Service Manual, Seite 3",
        "Antwort.\n\nSources:\n1. x.pdf",
        "Antwort.\n\n**Source:** installation manual page 4",
        "Antwort.\n\n_Quelle: Bedienungsanleitung_",
    ):
        out = main.strip_sources(raw)
        assert out == "Antwort.", (raw, out)
    assert "a.pdf" not in main.strip_sources("Das steht so. Quelle: a.pdf")
    assert "x.pdf" not in main.strip_sources("Laut samsung_dvm.pdf ist das ein Sensorfehler.")
    kept = "Mögliche Ursachen:\n- Quelle: Feuchtigkeit am Sensor"
    assert main.strip_sources(kept) == kept


def test_split_samsung_code_is_joined():
    for raw in ("E1 01", "E1, 01", "Fehler E1 01", "Mein Gerät zeigt E1 und dann 01"):
        assert "E101" in main.join_split_codes(raw), raw
    for raw in ("E101", "E1 25 m² Raum", "Raum mit 35 m²"):
        assert main.join_split_codes(raw) == raw


def test_referral_does_not_ask_for_a_known_brand():
    no_info = main.NO_INFO_MARKERS[0] + "."
    assert "Marke" not in main.ensure_referral(no_info, "samsung").split("\n\n")[-1]
    assert "Marke" in main.ensure_referral(no_info)


def test_ordinary_sentences_are_not_turned_into_codes():
    for raw in (
        "Gebäude E2, 15 Innengeräte: wie oft warten?",
        "Fehler E1 30 min nach dem Einschalten",
        "Display zeigt E1, 10 Sekunden später geht es aus",
        "Top E4 22 qm Wohnung, welche Leistung?",
        "Fehler E1 und 12 Tage später E2",
        "Stiege 3 E1 12",
    ):
        assert main.join_split_codes(raw) == raw, raw


def test_repair_text_survives_the_source_filter():
    steps = "Ursache.\n\nQuellen:\n- a.pdf\n\n1. Gerät ausschalten\n2. Neu starten"
    assert "Neu starten" in main.strip_sources(steps) and "a.pdf" not in main.strip_sources(steps)
    for kept in (
        "**Quellen:**\n- Lüfter\n- Kompressor",
        "Das Brummen kommt vom Außengerät (Quelle: Verdichter oder Lüfter).",
        "- Quelle: Kondensat an der linken Seite 2 cm über der Wanne",
        "https://www.samsung.com/at/support/ac-wifi-kit.pdf",
    ):
        assert main.strip_sources(kept) == kept, kept
    for raw in (
        "Ja.\nQuelle: Samsung DVM S Technical Data Book",
        "Ja.\n**Quelle:** Samsung Troubleshooting Guide TDB-DVM",
        "Ja.\n| Quelle | samsung DVM Handbuch |",
        "Ja.\nQuellen:\n- Samsung Servicehandbuch\n  Kapitel 4, Seite 12",
    ):
        assert main.strip_sources(raw) == "Ja.", (raw, main.strip_sources(raw))


def test_streaming_releases_only_whole_lines():
    buffer, shown, muted = "", "", False
    for chunk in ("Defekt.\n\n", "**Quellen:**\n", "- samsung_dvm", "_manual.pdf, Seite 45\n"):
        emit, buffer = main.release_lines(buffer + chunk)
        muted = muted or any(main.is_citation(x) for x in emit.split("\n"))
        shown += "" if muted else emit
    assert shown == "Defekt.\n\n"


def test_stream_never_sends_a_source_name():
    chunks = ["Der Sensor ist defekt.\n\n", "**Quellen:**\n", "- samsung_dvm_service", "_manual.pdf, Seite 45\n"]
    buffer, pending, shown, muted = "", "", "", False
    for chunk in chunks:
        emit, buffer = main.split_streamable(buffer + chunk)
        ready, pending = main.release_lines(pending + emit)
        muted = muted or any(main.is_citation(x) for x in ready.split("\n"))
        shown += "" if muted else ready
    assert "samsung" not in shown and "Sensor" in shown
    assert main.strip_sources("".join(chunks)) == "Der Sensor ist defekt."


def test_stream_endpoint_never_sends_a_source_name(client):
    body = client.post("/api/chat/stream", json={"message": "quellenprobe"}).text
    assert "Der Sensor ist defekt." in body
    assert "samsung_dvm" not in body and "Quellen" not in body, body
