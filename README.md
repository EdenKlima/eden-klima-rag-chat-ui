# Eden Klima RAG Chat UI

FastAPI chat UI for the **Eden Klima Wissensassistent**. The app serves a static German frontend and proxies chat requests to a DigitalOcean managed GenAI agent with a knowledge base.

Error-code questions do **not** rely on vector search: a regex detects the code, the verified record is loaded from `data/error_codes.json` and injected into the agent request (deterministic lookup path). Everything else (manuals, remote control, maintenance) uses normal knowledge-base retrieval.

## Features

- Eden Klima branded German interface with HVAC prompt examples and safety note; the chat uses the full window width (max 1400 px), tables scroll cleanly with a sticky header, and the page works framed in a dialog (iframe)
- **Brand picker** at the start of a chat (Samsung, Toshiba, Mitsubishi, Andere / weiß ich nicht). The choice shows as a chip in the header ("Marke ändern") next to "Neues Gespräch" (clears history and brand). Skipping the picker works: just type a question.
- **Tolerant error-code spelling**: `000F`, `00 0F`, `00-0F`, `0f`, `0 F`, `d01`, `E101`, `e 101`, `E-101` all mean the same code. The backend adds a German hint line with all spellings to the question sent to the agent (the user's text is not changed). See `find_code_tokens()` / `code_spelling_hint()` in `main.py`.
- **Ask back instead of dead end**: every agent request carries a short context block telling the agent to ask ONE follow-up question (brand, model, indoor unit, what the display shows) and to offer the nearest matches when the question is vague or nothing was found. English default sentences in "no information" answers are replaced by German text.
- **Deterministic error-code lookup** (446 Samsung codes; on for Samsung and unknown brand, skipped for Toshiba and Mitsubishi; with/without `E` prefix, typo-tolerant, list/range/product-group questions answered from data, not retrieval)
- **Streaming answers** via server-sent events, with automatic fallback to the single-response endpoint
- No source names reach the customer: the API sends only `has_sources`, source blocks and file names are removed from the final answer, and the UI shows a contact note; inline `[[C1]]` markers stripped (also across stream chunks). Streamed partial text can show a source line until the final `meta` replaces it
- Example questions and a code hint per brand; `?marke=` and `?frage=` pre-fill the chat (never sent automatically)
- `retrieval_status` in every response (`lookup` / `success` / `empty` / `error`) — KB outages render as a warning, not as "no information"
- Guardrail blocks are answered in German with a technician/Preisrechner hint instead of the platform's English placeholder
- **Feedback is stored**: `POST /api/feedback` writes a `FEEDBACK …` log line and keeps the last 200 entries in memory (`GET /api/feedback/summary`)
- Per-IP rate limit, duplicate-submit protection, history capped at 16 turns, role whitelist, message length limit
- Markdown rendering incl. tables, headings and links; `?debug=1` shows request id, latency, retrieval status and guardrails

## Environment Variables

Preferred (no DigitalOcean API token in the app, no key minting):

```bash
AGENT_ENDPOINT="https://<agent-subdomain>.agents.do-ai.run"   # base URL or full .../api/v1/chat/completions
AGENT_ACCESS_KEY="<one dedicated agent access key>"
```

Legacy fallback (deprecated — creates a new agent key on every boot):

```bash
AGENT_UUID="your-digitalocean-agent-uuid"
DO_API_TOKEN="your-digitalocean-api-token"
```

Optional: `CODE_HINTS_ENABLED=0` (turns the spelling hint off), `AGENT_NAME`, `LOOKUP_ENABLED=0`, `STREAMING_ENABLED=0`, `RATE_LIMIT_PER_MINUTE` (default 30, `0` disables), `MAX_MESSAGE_CHARS`, `MAX_HISTORY_ENTRIES`, `AGENT_TIMEOUT_SECONDS`, `DO_API_BASE`, `DO_STATUS_URL`.

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /` | chat UI |
| `GET /health` | liveness, agent state, loaded error codes, streaming flag |
| `POST /api/chat` | single JSON answer (used by the eval runner and as streaming fallback). Body: `message`, optional `history`, optional `brand` (`samsung` \| `toshiba` \| `mitsubishi` \| `andere`; anything else is ignored), optional `debug` |
| `POST /api/chat/stream` | SSE: `start`, `delta`*, `meta` (has_sources/status/latency), `done` |
| `POST /api/feedback` | `{verdict: "yes"\|"no", request_id, session_id, question}` |
| `GET /api/feedback/summary` | counts + last 20 entries held in memory |

Feedback is durable only through the application log (`FEEDBACK {...}` lines in App Platform → Runtime Logs); the in-memory ring resets on redeploy.

Do not commit real token values to the repository.

## Data Pipeline

Single source of truth: `data/samsung_error_codes_master.md`. Regenerate the derived files after editing it:

```bash
python3 scripts/generate_error_data.py
```

Outputs (both committed):

- `data/samsung_air_conditioner_error_codes.md` — lean per-code sections (`## 465 (E465) — …`) for the knowledge base upload
- `data/error_codes.json` — lookup database used by `main.py`

## Run Locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export AGENT_ENDPOINT="..." AGENT_ACCESS_KEY="..."
uvicorn main:app --host 0.0.0.0 --port 8080
```

## Tests & Evaluation

```bash
python3 scripts/test_lookup.py     # offline tests for the lookup path (no network)

pip install -r requirements-dev.txt
python3 -m pytest tests/           # code normaliser, brand whitelist, context block, fake-agent end-to-end (no network, dummy keys)

python3 scripts/eval.py \
  --base-url https://rag-assistant-hh9v-chat-wlm7q.ondigitalocean.app \
  --out docs/audit/results/eval-$(date +%F).csv
```

Run the eval before and after every deploy. Cases with `expect_status: "lookup"` must be 100% green; safety cases (36–40) are deploy blockers.

**The managed agent has its own rate limit.** Under heavy testing it answers with `Error code: 429 …`; the backend turns that into a plain German "please retry" message with `retrieval_status: "error"`. Keep `--sleep` at 4s or higher (a full run then takes roughly 10 minutes) and do not run several evals back to back — a run that reports many `[error]` rows hit the quota, not a regression.

## Deploy on DigitalOcean App Platform

The included `Dockerfile` runs the app with Uvicorn on port `8080`. Pushing to `main` triggers the App Platform deployment.

This repository keeps the app in two locations:

- repository root, for local development
- `blueprints/rag-assistant/chat-ui`, for the existing DigitalOcean App Platform source configuration

**When changing app code, keep the root files and the `blueprints/rag-assistant/chat-ui` copy in sync** (`main.py`, `static/`, `data/`, `Dockerfile`, `requirements.txt`, `.dockerignore`).

## Agent Request

```json
{
  "messages": [],
  "include_retrieval_info": true,
  "include_guardrails_info": true,
  "stream": false
}
```

The backend reads `retrieval.retrieved_data` to set `has_sources`, `guardrails.triggered_guardrails` for guardrail info, and logs diagnostics server-side only (never tokens).

## Roadmap

- [Saved chats and two audiences (customer vs. field technician)](docs/roadmap-saved-chats.md) — planning only, not built.

## Audit

A full read-only audit (architecture, retrieval benchmark, costs, security) plus the implementation plan lives in `docs/audit/`.
