#!/usr/bin/env python3
"""
Standalone Telegram Alert Bot for Cross-Exchange Funding-Rate Arbitrage.
Configure via environment variables:
  TG_BOT_TOKEN, TG_CHAT_ID, MIN_NET_APR (default 80), POLL_SECONDS (default 300)
"""
import json
import os
import time
import urllib.request
from scanner import run_full_scan

TOKEN = os.environ.get("TG_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TG_CHAT_ID", "")
MIN_APR = float(os.environ.get("MIN_NET_APR", "80"))
POLL_SEC = int(os.environ.get("POLL_SECONDS", "300"))


def send_tg(text: str) -> None:
    if not TOKEN or not CHAT_ID:
        print(text, flush=True)
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    body = json.dumps({"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).read()


def main() -> None:
    while True:
        snap = run_full_scan()
        hits = [r for r in snap["arbs"] if r["net_apr"] >= MIN_APR][:8]
        if hits:
            lines = [f"[FundingArb Radar] Top spreads >= {MIN_APR:.0f}% APR:"]
            for r in hits:
                lines.append(
                    f"• {r['symbol']}: +{r['net_apr']:.1f}% APR (${r['daily_usd_per_10k']}/d per $10k) | "
                    f"L {r['long_exchange']}({r['long_apr']:+.1f}%) / S {r['short_exchange']}({r['short_apr']:+.1f}%)"
                )
            send_tg("\n".join(lines))
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
