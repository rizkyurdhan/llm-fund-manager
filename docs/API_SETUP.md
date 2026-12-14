# Phase 2 API Setup Guide

Status: **Setup guide only (Proposed / Unimplemented live connectors).** Phase 1 runs fully offline on synthetic fixtures without any API keys. Configure `.env` using this guide when preparing for Phase 2 live read-only connectors.

## Step 0 — Create Local `.env`

```bash
cp .env.example .env
```

`.env` is gitignored. Never commit real API keys, tokens, account IDs, or passwords to Git, prompts, logs, or Docker images.

## 1. LLM Provider API

Configure `LLMConfig.from_env` (defined in `src/llm.py`) in `.env`:

- `LLM_PROVIDER`: provider identifier (for example `openai`, `anthropic`, `gemini`, or `openai_compatible` for routers like OpenRouter or a self-hosted router)
- `LLM_MODEL`: target model name
- `LLM_API_KEY`: secret key from your provider or router
- `LLM_BASE_URL`: optional base URL when using an OpenAI-compatible router (leave empty for default direct endpoints)
- `LLM_TIMEOUT_SECONDS`: request timeout in seconds (defaults to `30`)

Before any state is passed to an LLM client, `redact_for_llm()` in `src/llm.py` strips sensitive keys (`account_id`, `api_key`, `token`, `secret`, `tax_id`, `telegram_user_id`, etc.).

## 2. Reliable News & Market Data APIs (Free-Tier Starter Stack)

All fetched news, filings, and macro series are stored as **untrusted evidence** with publication timestamps and URLs:

1. **SEC EDGAR (Free, no API key)**
   - Used for official 10-K/10-Q/8-K filings and US ETF disclosures.
   - Set a descriptive `User-Agent` header in `.env`:
     ```text
     SEC_EDGAR_USER_AGENT=llm-fund-manager contact@example.com
     ```
2. **FRED API (Free)**
   - Used for US interest rates, CPI/inflation, Treasury yields, and macro indicators.
   - Register at `fred.stlouisfed.org`, open **My Account -> API Keys**, and set `FRED_API_KEY` in `.env`.
3. **Finnhub (Free tier)**
   - Used for ticker-tagged company news, earnings dates, and reference quotes.
   - Register at `finnhub.io`, copy your Dashboard API key, and set `FINNHUB_API_KEY` in `.env`.
4. **Tavily (Optional, free tier)**
   - Used for on-demand cited web research when filing/news feeds lack context.
   - Register at `tavily.com` and set `TAVILY_API_KEY` in `.env`.

## 3. IBKR API (Paper + Read-Only First)

IBKR does not use a static REST API key for trading; it connects locally through **IB Gateway** and `ib_async`. Follow [IBKR_SETUP.md](IBKR_SETUP.md) to:

- Enable your Paper Trading account in IBKR Client Portal.
- Configure macOS IB Gateway on `127.0.0.1:4002` with **Enable ActiveX and Socket Clients** checked, **Read-Only API** checked initially, and **Allow connections from localhost only** checked.
- Keep `.env` defaults: `IBKR_HOST=127.0.0.1`, `IBKR_PORT=4002`, `IBKR_CLIENT_ID=1`, `IBKR_MODE=paper`, `IBKR_READONLY=true`.

## 4. `AI_Finance_automation` / ERPNext Read-Only Context

Keep `llm-fund-manager` credential-isolated from `AI_Finance_automation`'s ERPNext write keys:

- **Option A (Local read-only export):** set `AI_FINANCE_AUTOMATION_EXPORT_DIR` to the host directory containing validated household cash/balance JSON exports.
- **Option B (Dedicated read-only ERPNext API user):** create a separate read-only ERPNext user/role and set `ERPNEXT_READONLY_URL`, `ERPNEXT_READONLY_API_KEY`, and `ERPNEXT_READONLY_API_SECRET`. Never reuse `AI_Finance_automation` write credentials here.

## 5. Dedicated Finance Hermes Bot / Telegram (Phase 3 Preview)

When wiring Phase 3 human approvals:

- Create a separate bot via `@BotFather` for your Finance Hermes Agent profile.
- Restrict access to your numeric ID (`TELEGRAM_ALLOWED_USER_ID`, never committed to Git).
- Configure `HERMES_WEBHOOK_URL` and `HERMES_WEBHOOK_SECRET` so LangGraph `interrupt()` notifications are signed and verified.

Note: Phase 2 live adapters for these APIs are **Proposed / unimplemented** today; configuring `.env` prepares your environment without changing offline Phase 1 checks.
