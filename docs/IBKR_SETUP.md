# IBKR API Setup Guide

Status: **Setup guide only.** No live IBKR client or execution adapter is implemented in `src/` yet; start strictly in **Paper Trading + Read-Only API** mode.

## 1. Prerequisites

1. **IBKR Pro account:** API socket access requires an IBKR Pro account (non-US international accounts are Pro by default).
2. **Enable Paper Trading in Client Portal:**
   - Log in to the IBKR Client Portal web interface with your live credentials.
   - Navigate to **Settings -> Paper Trading Account** and enable/request it (initial activation can take up to 24 hours).
   - IBKR provides a **separate paper username and password**.
   - Optionally enable **Share real-time market data with paper account** on the same page; otherwise free delayed market data (`reqMarketDataType(3)`) works for initial verification.

## 2. Why IB Gateway + `ib_async`

| Track | Mechanism | Fit for `llm-fund-manager` |
| --- | --- | --- |
| **IB Gateway (TWS Socket API)** | Local TCP socket + `ib_async` | **Recommended.** Lightweight, headless-friendly, persistent connection, no periodic browser session re-auth. |
| **TWS (Trader Workstation)** | Desktop GUI + TCP socket | Heavier desktop app; useful for visual inspection, unnecessary overhead for automation. |
| **Client Portal Web API** | Local REST/WebSocket gateway | Requires manual browser login / periodic session re-authentication; stricter rate limits. |

## 3. Configure IB Gateway on macOS (Paper & Read-Only First)

1. Download and install **IB Gateway (Stable)** for macOS from Interactive Brokers (`Trading -> Platforms -> IB Gateway`).
2. Launch IB Gateway:
   - Toggle the login mode at the top from **Live Trading** to **Paper Trading**.
   - Log in with your **Paper** username and password.
3. Open **Configure -> Settings -> API -> Settings** and configure:
   - **Enable ActiveX and Socket Clients:** checked
   - **Read-Only API:** **checked** initially *(uncheck only when ready to test paper order submission)*
   - **Socket port:** `4002`
   - **Allow connections from localhost only:** **checked** *(prevents remote network connections to the gateway socket)*
4. Click **Apply** and **OK**.

### Default Socket Port Reference

| Application | Mode | Default Port |
| --- | --- | --- |
| IB Gateway | Paper Trading | `4002` |
| IB Gateway | Live Trading | `4001` |
| TWS | Paper Trading | `7497` |
| TWS | Live Trading | `7496` |

## 4. Environment Configuration

Copy `.env.example` to `.env` (gitignored) and keep paper defaults:

```text
IBKR_HOST=127.0.0.1
IBKR_PORT=4002
IBKR_CLIENT_ID=1
IBKR_MODE=paper
IBKR_READONLY=true
```

Never hardcode port `4001`, live account IDs, or IBKR credentials in source files, Docker images, logs, or Git.

## 5. Verification Snippet (`ib_async`)

In a local virtual environment outside Git (`pip install ib_async`), while IB Gateway is logged into **Paper Trading** on port `4002`:

```python
import asyncio
from ib_async import IB, Stock


async def main() -> None:
    ib = IB()
    await ib.connectAsync("127.0.0.1", 4002, clientId=1, readonly=True)

    for row in ib.accountSummary():
        if row.tag in {"NetLiquidation", "TotalCashValue", "BuyingPower"}:
            print(f"{row.tag}: {row.value} {row.currency}")

    for pos in ib.positions():
        print(f"Position: {pos.contract.symbol} qty={pos.position} avgCost={pos.avgCost}")

    ib.reqMarketDataType(3)  # 3 = free delayed market data
    contract = Stock("VTI", "SMART", "USD")
    await ib.qualifyContractsAsync(contract)
    ticker = ib.reqMktData(contract, "", True, False)
    await asyncio.sleep(2)
    print("VTI snapshot:", ticker.last or ticker.close)

    ib.disconnect()


asyncio.run(main())
```

## 6. Operational & Accounting Notes

- **Restarts & 2FA:** IB Gateway performs a daily restart (auto-restart works without 2FA on most days, with a weekly IB Key 2FA prompt). When containerizing later, headless `ib-gateway-docker` can run as an isolated service.
- **Bookkeeping / `AI_Finance_automation` integration:** For ERPNext reconciliation, IBKR also provides the **Flex Web Service** (*Performance & Reports -> Flex Queries* in Client Portal), which issues a static **read-only** HTTPS token for downloading official statement/trade/dividend CSV or XML reports without running IB Gateway.

## 7. Initial Execution Guardrails (Phase 4+)

When moving beyond read-only inspection into approved paper (and later live) execution, enforce these hard boundaries in Python before any order reaches IBKR:

- **Cash account only:** no margin, options, shorting, derivatives, or leveraged products.
- **Limit orders only:** reject market orders; require explicit limit prices.
- **Notional caps & kill switch:** enforce deterministic per-order notional limits, daily notional limits, and a kill switch that halts order submission immediately.
