#!/usr/bin/env python3
"""
Multi-Exchange Perpetual Funding-Rate Arbitrage & Polymarket Scanner.
Pure Python 3 standard library — zero third-party dependencies.
Supports: Hyperliquid, Binance, Bybit, Gate.io, Bitget, OKX + Polymarket Gamma.
"""
from __future__ import annotations

import concurrent.futures
import json
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

UA = "Mozilla/5.0 (compatible; FundingArbRadar/1.0)"


def _http_json(url: str, body: Optional[bytes] = None, timeout: float = 8.0) -> Any:
    headers = {"User-Agent": UA}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize_symbol(raw: str) -> str:
    """Normalize exchange-specific perp symbols to a canonical base asset symbol."""
    s = raw.upper().strip()
    for suffix in ("-USDT-SWAP", "_USDT", "-USDT", "USDT", "USD", "-PERP", "PERP"):
        if s.endswith(suffix) and len(s) > len(suffix):
            s = s[: -len(suffix)]
            break
    # Map Hyperliquid/Binance 1000x prefix variants cleanly
    if s.startswith("K") and len(s) >= 4 and s[1:] in ("PEPE", "SHIB", "FLOKI", "BONK", "LUNC", "NEIRO", "DOGS"):
        s = "1000" + s[1:]
    return s


def rate_to_apr(rate: float, interval_hours: float) -> float:
    """Convert per-interval funding rate (decimal, e.g. 0.0001 = 0.01%) to annualized APR %."""
    if interval_hours <= 0:
        interval_hours = 8.0
    periods_per_year = (24.0 / interval_hours) * 365.0
    return round(rate * periods_per_year * 100.0, 2)


def fetch_hyperliquid() -> List[Dict[str, Any]]:
    data = _http_json(
        "https://api.hyperliquid.xyz/info",
        body=json.dumps({"type": "metaAndAssetCtxs"}).encode("utf-8"),
    )
    meta, ctxs = data[0], data[1]
    out: List[Dict[str, Any]] = []
    for m, c in zip(meta.get("universe", []), ctxs):
        try:
            rate = float(c.get("funding") or 0.0)
            mark = float(c.get("markPx") or 0.0)
            oi_coins = float(c.get("openInterest") or 0.0)
            oi_usd = oi_coins * mark
            if mark <= 0:
                continue
            out.append({
                "exchange": "Hyperliquid",
                "raw_symbol": m["name"],
                "symbol": normalize_symbol(m["name"]),
                "funding_rate": rate,
                "interval_h": 1.0,
                "apr": rate_to_apr(rate, 1.0),
                "mark_px": mark,
                "oi_usd": round(oi_usd, 2),
            })
        except (ValueError, TypeError, KeyError):
            continue
    return out


def fetch_binance() -> List[Dict[str, Any]]:
    items = _http_json("https://fapi.binance.com/fapi/v1/premiumIndex")
    # Fetch fundingInfo for non-8h intervals (e.g., 4h or 1h coins)
    interval_map: Dict[str, float] = {}
    try:
        info = _http_json("https://fapi.binance.com/fapi/v1/fundingInfo", timeout=6.0)
        for row in info:
            sym = row.get("symbol")
            ih = row.get("fundingIntervalHours")
            if sym and ih:
                interval_map[sym] = float(ih)
    except Exception:
        pass
    out: List[Dict[str, Any]] = []
    for x in items:
        sym = x.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        try:
            rate = float(x.get("lastFundingRate") or 0.0)
            mark = float(x.get("markPrice") or 0.0)
            if mark <= 0:
                continue
            ih = interval_map.get(sym, 8.0)
            out.append({
                "exchange": "Binance",
                "raw_symbol": sym,
                "symbol": normalize_symbol(sym),
                "funding_rate": rate,
                "interval_h": ih,
                "apr": rate_to_apr(rate, ih),
                "mark_px": mark,
                "oi_usd": 0.0,
            })
        except (ValueError, TypeError):
            continue
    return out


def fetch_bybit() -> List[Dict[str, Any]]:
    data = _http_json("https://api.bybit.com/v5/market/tickers?category=linear")
    rows = data.get("result", {}).get("list", [])
    out: List[Dict[str, Any]] = []
    for x in rows:
        sym = x.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        try:
            rate_str = x.get("fundingRate", "")
            if rate_str == "":
                continue
            rate = float(rate_str)
            mark = float(x.get("markPrice") or 0.0)
            oi_usd = float(x.get("openInterestValue") or 0.0)
            ih = float(x.get("fundingIntervalHour") or 8.0)
            if mark <= 0:
                continue
            out.append({
                "exchange": "Bybit",
                "raw_symbol": sym,
                "symbol": normalize_symbol(sym),
                "funding_rate": rate,
                "interval_h": ih,
                "apr": rate_to_apr(rate, ih),
                "mark_px": mark,
                "oi_usd": round(oi_usd, 2),
            })
        except (ValueError, TypeError):
            continue
    return out


def fetch_gate() -> List[Dict[str, Any]]:
    rows = _http_json("https://api.gateio.ws/api/v4/futures/usdt/contracts")
    out: List[Dict[str, Any]] = []
    for x in rows:
        name = x.get("name", "")
        if not name.endswith("_USDT") or x.get("in_delisting"):
            continue
        try:
            rate = float(x.get("funding_rate") or 0.0)
            mark = float(x.get("mark_price") or 0.0)
            interval_sec = float(x.get("funding_interval") or 28800)
            ih = max(1.0, interval_sec / 3600.0)
            pos_size = float(x.get("position_size") or 0.0)
            mult = float(x.get("quanto_multiplier") or 1.0)
            oi_usd = pos_size * mult * mark
            if mark <= 0:
                continue
            out.append({
                "exchange": "Gate",
                "raw_symbol": name,
                "symbol": normalize_symbol(name),
                "funding_rate": rate,
                "interval_h": ih,
                "apr": rate_to_apr(rate, ih),
                "mark_px": mark,
                "oi_usd": round(oi_usd, 2),
            })
        except (ValueError, TypeError):
            continue
    return out


def fetch_bitget() -> List[Dict[str, Any]]:
    data = _http_json("https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES")
    rows = data.get("data", [])
    out: List[Dict[str, Any]] = []
    for x in rows:
        sym = x.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        try:
            rate = float(x.get("fundingRate") or 0.0)
            mark = float(x.get("markPrice") or 0.0)
            oi_coins = float(x.get("holdingAmount") or 0.0)
            if mark <= 0:
                continue
            out.append({
                "exchange": "Bitget",
                "raw_symbol": sym,
                "symbol": normalize_symbol(sym),
                "funding_rate": rate,
                "interval_h": 8.0,
                "apr": rate_to_apr(rate, 8.0),
                "mark_px": mark,
                "oi_usd": round(oi_coins * mark, 2),
            })
        except (ValueError, TypeError):
            continue
    return out


def fetch_polymarket(limit: int = 30) -> List[Dict[str, Any]]:
    url = (
        f"https://gamma-api.polymarket.com/markets"
        f"?active=true&closed=false&limit={limit}&order=volume24hr&ascending=false"
    )
    rows = _http_json(url, timeout=8.0)
    out: List[Dict[str, Any]] = []
    for m in rows:
        try:
            prices = json.loads(m.get("outcomePrices") or "[]")
            outcomes = json.loads(m.get("outcomes") or "[]")
            if len(prices) < 2:
                continue
            p_floats = [float(p) for p in prices]
            p_sum = round(sum(p_floats), 4)
            vol24 = round(float(m.get("volume24hr") or 0.0), 2)
            liq = round(float(m.get("liquidityNum") or m.get("liquidity") or 0.0), 2)
            spread_bps = round((1.0 - p_sum) * 10000.0, 1)
            slug = m.get("slug") or ""
            out.append({
                "question": m.get("question", ""),
                "slug": slug,
                "url": f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com",
                "outcomes": outcomes[:2],
                "prices": [round(p, 4) for p in p_floats[:2]],
                "price_sum": p_sum,
                "edge_bps": spread_bps,
                "volume24hr": vol24,
                "liquidity": liq,
                "end_date": (m.get("endDate") or "")[:10],
            })
        except (ValueError, TypeError, json.JSONDecodeError):
            continue
    return out


def compute_arb_opportunities(
    quotes: List[Dict[str, Any]],
    min_abs_apr: float = 15.0,
    max_basis_pct: float = 15.0,
) -> List[Dict[str, Any]]:
    """
    Pair exchanges on the same canonical base symbol to find Delta-Neutral funding arbitrage:
      - LONG on exchange with lowest (most negative) APR
      - SHORT on exchange with highest (most positive) APR
      - Net APR = short_apr - long_apr
    Filters out mismatched-price contracts (e.g., 1000x unit mismatch where basis > max_basis_pct).
    """
    by_sym: Dict[str, List[Dict[str, Any]]] = {}
    for q in quotes:
        by_sym.setdefault(q["symbol"], []).append(q)

    arbs: List[Dict[str, Any]] = []
    for sym, items in by_sym.items():
        if len(items) < 2:
            continue
        # Evaluate all distinct exchange pairs; pick best valid pair per symbol
        best: Optional[Dict[str, Any]] = None
        for i in range(len(items)):
            for j in range(len(items)):
                if i == j or items[i]["exchange"] == items[j]["exchange"]:
                    continue
                long_q = items[i]
                short_q = items[j]
                net_apr = round(short_q["apr"] - long_q["apr"], 2)
                if net_apr < min_abs_apr:
                    continue
                mid_px = (long_q["mark_px"] + short_q["mark_px"]) / 2.0
                if mid_px <= 0:
                    continue
                basis_pct = round(((short_q["mark_px"] - long_q["mark_px"]) / long_q["mark_px"]) * 100.0, 3)
                if abs(basis_pct) > max_basis_pct:
                    # Skip mismatched contract multiplier / dead ticker
                    continue
                daily_10k = round(10000.0 * (net_apr / 100.0) / 365.0, 2)
                min_oi = min(x["oi_usd"] for x in (long_q, short_q) if x["oi_usd"] > 0) if (long_q["oi_usd"] > 0 or short_q["oi_usd"] > 0) else 0.0
                cand = {
                    "symbol": sym,
                    "long_exchange": long_q["exchange"],
                    "long_symbol": long_q["raw_symbol"],
                    "long_apr": long_q["apr"],
                    "long_interval_h": long_q["interval_h"],
                    "long_px": long_q["mark_px"],
                    "short_exchange": short_q["exchange"],
                    "short_symbol": short_q["raw_symbol"],
                    "short_apr": short_q["apr"],
                    "short_interval_h": short_q["interval_h"],
                    "short_px": short_q["mark_px"],
                    "net_apr": net_apr,
                    "daily_usd_per_10k": daily_10k,
                    "basis_pct": basis_pct,
                    "ref_oi_usd": round(min_oi, 2),
                }
                if best is None or cand["net_apr"] > best["net_apr"]:
                    best = cand
        if best is not None:
            arbs.append(best)

    arbs.sort(key=lambda r: r["net_apr"], reverse=True)
    return arbs


def run_full_scan() -> Dict[str, Any]:
    started = time.time()
    fetchers = {
        "Hyperliquid": fetch_hyperliquid,
        "Binance": fetch_binance,
        "Bybit": fetch_bybit,
        "Gate": fetch_gate,
        "Bitget": fetch_bitget,
    }
    quotes: List[Dict[str, Any]] = []
    exchange_status: Dict[str, Dict[str, Any]] = {}
    polymarket: List[Dict[str, Any]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(fn): name for name, fn in fetchers.items()}
        poly_fut = pool.submit(fetch_polymarket, 30)
        for fut in concurrent.futures.as_completed(futs):
            name = futs[fut]
            try:
                res = fut.result()
                quotes.extend(res)
                exchange_status[name] = {"ok": True, "count": len(res)}
            except Exception as exc:
                exchange_status[name] = {"ok": False, "error": str(exc)[:120], "count": 0}
        try:
            polymarket = poly_fut.result()
            exchange_status["Polymarket"] = {"ok": True, "count": len(polymarket)}
        except Exception as exc:
            exchange_status["Polymarket"] = {"ok": False, "error": str(exc)[:120], "count": 0}

    arbs = compute_arb_opportunities(quotes, min_abs_apr=15.0)
    extreme_single = sorted(
        [q for q in quotes if abs(q["apr"]) >= 40.0],
        key=lambda q: abs(q["apr"]),
        reverse=True,
    )[:40]

    return {
        "updated_at": int(time.time()),
        "elapsed_ms": int((time.time() - started) * 1000),
        "exchanges": exchange_status,
        "total_quotes": len(quotes),
        "total_arbs": len(arbs),
        "arbs": arbs,
        "extreme_single": extreme_single,
        "polymarket": polymarket,
    }


if __name__ == "__main__":
    snap = run_full_scan()
    print(f"Scanned {snap['total_quotes']} quotes across {len(snap['exchanges'])} venues in {snap['elapsed_ms']}ms")
    print(f"Found {snap['total_arbs']} delta-neutral arb spreads (>=15% APR). Top 10:")
    for row in snap["arbs"][:10]:
        print(
            f"  {row['symbol']:10s} | Net {row['net_apr']:+7.1f}% APR (${row['daily_usd_per_10k']:5.2f}/d per $10k) "
            f"| LONG {row['long_exchange']}({row['long_apr']:+.1f}%) / SHORT {row['short_exchange']}({row['short_apr']:+.1f}%) "
            f"| basis={row['basis_pct']:+.2f}%"
        )
