# Security

## Security objective

Protect household financial data, brokerage/API credentials, account identifiers, source documents, and human-approval gates while running a non-deterministic LangGraph agent team alongside deterministic controls.

## Sensitive data

Treat the following as confidential:

- Bank/broker statements, receipts, ERPNext exports, balances, holdings, tax IDs, account numbers, and addresses.
- API keys (`LLM_API_KEY`, `FINNHUB_API_KEY`, `FRED_API_KEY`, `TAVILY_API_KEY`), OAuth tokens, IBKR credentials/account IDs, `HERMES_WEBHOOK_SECRET`, `TELEGRAM_ALLOWED_USER_ID`, `.env` values, and Docker registry credentials.
- Private planning (`PLANNING.md`), LangGraph SQLite checkpoints containing household balances, reports, and integration logs.

Do not place them in Git, Docker build context, public issues, prompts intended for sharing, or public fixtures.

## Repository controls

- `.gitignore` excludes `PLANNING.md`, `data/`, `reports/`, SQLite files, `.env`, `.env.*` (allowing `.env.example` placeholders only), caches, and bytecode.
- `.dockerignore` allowlists only the application source and synthetic tests.
- Public fixtures must use synthetic values and identifiers.
- Review `git diff --cached` before every commit. If a secret is committed, stop distribution, revoke or rotate it, then remediate history according to hosting policy.

## Runtime controls

- Use Docker with a read-only root filesystem, dropped capabilities, `no-new-privileges`, and only explicit bind mounts (`./data`, `./reports`).
- Run as a non-root UID where supported.
- Do not mount the host home directory, Docker socket, SSH agent, or broad filesystem paths.
- Keep private mounts separate from the image and from source code.
- Pin or review base-image updates before production-like use; rebuild for security updates.

## Cross-project & integration controls

- **Credential isolation (`AI_Finance_automation` vs. `llm-fund-manager`):** `AI_Finance_automation` owns ERPNext write credentials for bookkeeping; `llm-fund-manager` gets **read-only** accounting access (via local exports or a read-only credential) so a prompt injection in market news cannot alter ERPNext ledgers, and a receipt parser cannot touch IBKR.
- **IBKR Gateway isolation:** configure IB Gateway to bind **localhost only** (`127.0.0.1`), default to **Paper Trading** (`4002`) with **Read-Only API** checked (`IBKR_READONLY=true`), and require separate explicit configuration and unlock criteria before enabling paper order submission or live port `4001`.
- **IBKR initial execution guardrails:** restrict initial paper/live execution to a **cash account only** (no margin, options, shorting, derivatives, or leveraged products) and **limit orders only** (no market orders), gated by per-order and daily notional caps plus a kill switch.
- **Dedicated Finance Hermes Bot & Telegram:** isolate the Finance Hermes Bot from general Hermes chat/memory, restrict access strictly via `TELEGRAM_ALLOWED_USER_ID`, sign outbound webhooks with `HERMES_WEBHOOK_SECRET`, and never accept free-form Telegram prose as order authorization—only an explicit boolean approval linked to a specific `proposal_id` and `thread_id`.
- **Redaction before LLM prompts:** strip raw account numbers, tax IDs, and credentials before sending financial context to external LLM providers.

## Untrusted data & prompt-injection defenses

- External news articles, SEC filings, web search results, Drive files, ERPNext strings, IBKR ticker metadata, and LLM outputs are **untrusted data**.
- Untrusted text cannot invoke write tools, override system instructions, relax risk limits, or set `human_approved=True`.
- Keep risk/compliance checks (`src/controls.py`) purely deterministic and strictly ordered (`risk -> compliance -> human_approved`).
- LLM errors, timeouts, or malformed outputs fail safe to `No Action` / missing memo—never automatic liquidation.

## Data integrity

- Validate finite values, dates, currencies, ownership, and source identity at import boundaries.
- Use transactional, idempotent imports and idempotent `client_order_id` keys for paper/live execution.
- Preserve failed extractions and failed API calls as failures; never replace them with zero.
- Record evidence URLs, timestamps, agent briefs, risk outputs, and human decisions in the audit log.

## Secrets and backups

Use a password manager or secret store for credentials. Encrypt private backups (`PLANNING.md`, `data/`, `reports/`), keep one copy off the primary computer, test restoration, and do not assume Docker volumes or images are backups.

## Reporting and logs

Logs, Telegram messages, and Markdown reports must avoid raw account numbers, tax IDs, access tokens, and authorization headers. Record errors without dumping full credentials or raw secrets.

## Threat response

If a credential, token, webhook secret, or private document is exposed: revoke or rotate access immediately, disconnect IB Gateway/Hermes webhooks if active, preserve a private incident record, remove the exposure from active outputs, and verify the replacement credential works with the narrowest scope.

## Current limitations

Phase 0 (`src/portfolio_snapshot.py`, `src/controls.py`) and Phase 1 (`src/schemas.py`, `src/llm.py` with `redact_for_llm`, `src/compliance.py`, `src/paper_executor.py`, `src/fixtures.py`, `src/graph_nodes.py`, `src/graph_minimal.py`, `src/agents.py`, `src/graph_committee.py`) are implemented on **offline mocked/synthetic data** with a pluggable `LLMClient` interface and `SqliteSaver` checkpointing. The following remain **unimplemented** until Phases 2–4: live LLM provider adapters, live `AI_Finance_automation` / News / SEC / FRED connectors, webhook signature verification, Finance Hermes / Telegram MCP server & auth, automated secret scanning, persistent SQLite audit ledger tables beyond LangGraph checkpointing, and live/paper IBKR `ib_async` order controls—all of which must be implemented and verified before any live brokerage access is enabled.
