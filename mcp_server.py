#!/usr/bin/env python3
"""
MCP (Model Context Protocol) stdio server for FundingArb & Polymarket Live Radar.
Pure Python 3 stdlib — exposes live 5-exchange perpetual funding-rate arbitrage
and Polymarket top-volume markets directly to Claude Code, Cursor, and Codex.
"""
from __future__ import annotations

import json
import sys
from typing import Any, Dict

from scanner import run_full_scan

SERVER_INFO = {"name": "funding-arb-radar", "version": "1.0.0"}

TOOLS = [
    {
        "name": "scan_funding_arb",
        "description": "Scan live Delta-Neutral perpetual funding-rate arbitrage spreads across Hyperliquid, Binance, Bybit, Gate.io, and Bitget.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_apr": {"type": "number", "description": "Minimum net annualized APR % (default 25)", "default": 25},
                "limit": {"type": "integer", "description": "Max opportunities to return (default 15)", "default": 15},
            },
        },
    },
    {
        "name": "scan_polymarket_top",
        "description": "Fetch live Polymarket active markets ranked by 24h trading volume with YES/NO probabilities and binary price-sum spread.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max markets to return (default 15)", "default": 15},
            },
        },
    },
]


def handle_rpc(req: Dict[str, Any]) -> Dict[str, Any]:
    rid = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        snap = run_full_scan()
        if name == "scan_funding_arb":
            min_apr = float(args.get("min_apr", 25))
            limit = int(args.get("limit", 15))
            rows = [r for r in snap["arbs"] if r["net_apr"] >= min_apr][:limit]
            out = {
                "updated_at": snap["updated_at"],
                "total_quotes": snap["total_quotes"],
                "total_arbs": snap["total_arbs"],
                "opportunities": rows,
                "live_dashboard": "https://stylefuse.top/arb/",
            }
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}]},
            }
        if name == "scan_polymarket_top":
            limit = int(args.get("limit", 15))
            out = {
                "updated_at": snap["updated_at"],
                "markets": snap["polymarket"][:limit],
                "live_dashboard": "https://stylefuse.top/arb/",
            }
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}]},
            }
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}

    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in req:
            continue
        resp = handle_rpc(req)
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
