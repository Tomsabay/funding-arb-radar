# FundingArb & Polymarket Live Radar

[![Live Radar](https://img.shields.io/badge/Live%20Web%20Radar-stylefuse.top%2Farb-10b981?style=for-the-badge)](https://stylefuse.top/arb/)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B%20Zero%20Deps-38bdf8?style=for-the-badge)](https://github.com/Tomsabay/funding-arb-radar)
[![License: MIT](https://img.shields.io/badge/License-MIT-6366f1?style=for-the-badge)](LICENSE)

Zero-dependency Python 3 **cross-exchange perpetual funding-rate arbitrage scanner** + **Polymarket 24h top-volume odds tracker** + **Telegram alert bot** + **Apify Store Pay-Per-Event (PPE) Actor**.

> **Live hosted dashboard (auto-refreshed every 45s across 3,900+ perp quotes):**
> **https://stylefuse.top/arb/**

## What It Tracks in Real Time
- **Hyperliquid** (1h funding rate + open interest)
- **Binance Futures** (dynamic 1h/4h/8h `fundingInfo` intervals)
- **Bybit Linear** (dynamic `fundingIntervalHour` + OI)
- **Gate.io USDT Perpetuals** (dynamic `funding_interval` + OI)
- **Bitget USDT-Futures** (8h funding + OI)
- **Polymarket Gamma API** (24h volume, binary YES/NO probabilities & price-sum edge)

Pairs identical base symbols across exchanges to find **Delta-Neutral Long/Short spreads** (Long the most-negative funding venue + Short the most-positive venue) while filtering out 1000x unit-mismatch contracts (`abs(basis_pct) > 15%`).

## Quick Start (Zero Dependencies)
```bash
# 1. Run one-shot live scan across all 5 perp venues + Polymarket
python3 scanner.py

# 2. Run unit tests
python3 -m unittest -v test_scanner.py

# 3. Run standalone Telegram alert daemon
TG_BOT_TOKEN=... TG_CHAT_ID=... MIN_NET_APR=80 python3 telegram_alert.py
```

## Live Hosted Pro API & Full Self-Hosted Kit
- **Free Live Top-5 Dashboard**: [https://stylefuse.top/arb/](https://stylefuse.top/arb/)
- **Pro Live API & CSV Export** (all 250+ spreads, JSON API `/arb/api/scan?key=...`): instant activation at [https://stylefuse.top/arb/#pricingSection](https://stylefuse.top/arb/#pricingSection)
- **Apify Store PPE Actor**: ready-to-push [`apify-actor/`](apify-actor/) wrapper for global Pay-Per-Event / MCP agent consumption.

## Disclaimer
Public market-data aggregation & monitoring tool only. Not financial advice. Never custodies funds or executes trades automatically.
