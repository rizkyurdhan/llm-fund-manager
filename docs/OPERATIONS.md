# Operations

## Local run

Zero-dependency baseline & Phase 1 guard checks (bare `python3`):

```bash
PYTHONPATH=. python3 tests/check_portfolio_snapshot.py
PYTHONPATH=. python3 tests/check_controls.py
PYTHONPATH=. python3 tests/check_phase1_guards.py
python3 -m compileall -q src tests
```

Phase 1 LangGraph checks (optional `[agents]` dependencies in a local `.venv/`):

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[agents]"
PYTHONPATH=. .venv/bin/python tests/check_phase1_minimal.py
PYTHONPATH=. .venv/bin/python tests/check_phase1_committee.py
```

## Docker run

```bash
mkdir -p data reports
LOCAL_UID=$(id -u) LOCAL_GID=$(id -g) docker compose build
LOCAL_UID=$(id -u) LOCAL_GID=$(id -g) docker compose run --rm fund-manager
```

The current container runs the deterministic snapshot and controls verification checks. It does not yet run a LangGraph worker, MCP server, or scheduler.

## Environment and IBKR configuration

- Copy `.env.example` to `.env` (gitignored) before configuring local Phase 1–3 integrations.
- Follow [IBKR_SETUP.md](IBKR_SETUP.md) to configure IB Gateway in **Paper Trading (`127.0.0.1:4002`) + Read-Only** mode first. Live IBKR order submission (`4001`) remains disabled until paper soak testing and explicit unlock criteria are met.

## Phased rollout

1. **Phase 0 (Complete):** Charter alignment, `docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `pyproject.toml`, `.env.example`, and deterministic baseline check suite.
2. **Phase 1 (Complete on Mocked Data):** Minimal vertical slice (`src/graph_minimal.py`) and 5-agent committee (`src/agents.py`, `src/graph_committee.py`) `StateGraph` workflows + `SqliteSaver` checkpointer + `src/controls.py` & `src/compliance.py` gate (`src/graph_nodes.py`) + `interrupt()` pause/resume + `src/paper_executor.py` stub on synthetic fixtures (`src/fixtures.py`) with pluggable `LLMClient` (`src/llm.py`).
3. **Phase 2 (Proposed):** Read-only connectors for News/Market APIs, IBKR Paper (`readonly=True`), `AI_Finance_automation` exports/ERPNext read-only, and live LLM provider adapter wiring.
4. **Phase 3 (Proposed):** `llm-fund-manager` MCP server + signed webhook connected to the dedicated Finance Hermes Bot on Telegram.
5. **Phase 4 (Proposed):** IBKR Paper order execution with idempotent `client_order_id` and persistent SQLite audit ledger, followed by explicit gating review before any live IBKR unlock.

## Private data

Keep these outside Git and outside the image:

- `PLANNING.md`
- `data/`
- `reports/`
- `.env` and provider credentials
- downloaded statements, exported account data, and SQLite checkpoints/ledgers

The Compose bind mounts are explicit. Do not replace them with broad host mounts.

## Backup

Docker images and Git are not financial-data backups. Maintain encrypted, versioned backups of private records (`PLANNING.md`, `data/`, `reports/`, SQLite audit logs) and document the backup date. Keep at least one copy off the primary computer.

## Recovery

1. Install Docker and Git on a replacement computer.
2. Clone the repository at the required commit.
3. Restore `PLANNING.md`, `data/`, `reports/`, and any secret-store entries (`.env`) from encrypted backup.
4. Create `data/` and `reports/` with appropriate ownership.
5. Build the image and run the container checks.
6. Compare a restored report or SQLite checksum with the last verified backup.
7. Re-authenticate external integrations (IB Gateway 2FA, Telegram/Hermes bot token, API keys) manually; never restore credentials into Git.

## Change control

Before a release or integration change, inspect `git status`, the full diff, staged diff, and recent history. Run the native baseline & Phase 1 checks (`.venv/bin/python` for `[agents]` tests), Docker check (when Docker is available), `compileall`, and whitespace validation (`git diff --check`). Never claim a check passed unless it ran.

## Incident handling

If an upstream export, news feed, or IBKR read is malformed, stale, or ambiguous: stop the run, preserve the failure, record the source and error, and do not substitute zero or submit orders. If credentials, webhook secrets, or account identifiers may have leaked, revoke or rotate them immediately, disable active connections, remove the exposure from future outputs, and record the incident privately.

## External systems

`AI_Finance_automation` (Drive and ERPNext writes) remains decoupled and read-only from `llm-fund-manager`'s perspective. Any IBKR order submission requires explicit per-proposal human approval (`human_approved=True`) after passing `src/controls.py`, starting strictly with IBKR Paper Trading.
