#!/usr/bin/env python3
"""
FundingArb & Polymarket Live Radar — Production HTTP Server + XunhuPay WeChat Checkout.
Pure Python 3 stdlib (http.server + sqlite3 + threading). Zero third-party runtime deps.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import secrets
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from scanner import run_full_scan

PORT = int(os.environ.get("ARB_PORT", "8890"))
DB_PATH = os.environ.get("ARB_DB_PATH", "/opt/funding-arb-radar/arb.db")
KIT_ZIP_PATH = os.environ.get("ARB_KIT_ZIP", "/opt/funding-arb-radar/funding-arb-pro-kit.zip")
PUBLIC_BASE_URL = os.environ.get("ARB_PUBLIC_BASE_URL", "https://stylefuse.top/arb")
XUNHU_APP_ID = os.environ.get("XUNHU_APP_ID", "")
XUNHU_APP_SECRET = os.environ.get("XUNHU_APP_SECRET", "")
XUNHU_GATEWAY = "https://api.xunhupay.com/payment/do.html"
NOTIFIER_URL = os.environ.get("NOTIFIER_URL", "")
NOTIFIER_TOKEN = os.environ.get("NOTIFIER_TOKEN", "")
SCAN_INTERVAL_SEC = int(os.environ.get("ARB_SCAN_INTERVAL", "45"))
FREE_LIMIT = 5

PLANS: Dict[str, Dict[str, Any]] = {
    "pro_day": {
        "name": "FundingArb Radar 24小时全量套利冲刺卡",
        "price_cents": 499,
        "days": 1,
        "includes_kit": False,
    },
    "pro_week": {
        "name": "FundingArb Radar 7天Pro通行证",
        "price_cents": 990,
        "days": 7,
        "includes_kit": False,
    },
    "pro_month": {
        "name": "FundingArb Radar 30天Pro实时雷达+API",
        "price_cents": 2990,
        "days": 30,
        "includes_kit": False,
    },
    "source_kit": {
        "name": "FundingArb 6大所套利监控+Polymarket完整源码包(含Pro30天)",
        "price_cents": 9900,
        "days": 30,
        "includes_kit": True,
    },
}

_cache_lock = threading.Lock()
_latest_snapshot: Dict[str, Any] = {
    "updated_at": 0,
    "elapsed_ms": 0,
    "exchanges": {},
    "total_quotes": 0,
    "total_arbs": 0,
    "arbs": [],
    "extreme_single": [],
    "polymarket": [],
}

_db_lock = threading.Lock()


def init_db(db_path: str = DB_PATH) -> None:
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                trade_no TEXT PRIMARY KEY,
                plan TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                xunhu_trade_no TEXT DEFAULT '',
                license_key TEXT DEFAULT '',
                download_token TEXT DEFAULT '',
                expires_at INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL,
                paid_at INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS licenses (
                license_key TEXT PRIMARY KEY,
                plan TEXT NOT NULL,
                trade_no TEXT NOT NULL,
                includes_kit INTEGER NOT NULL DEFAULT 0,
                expires_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.commit()


def xunhu_sign(params: Dict[str, str], app_secret: str) -> str:
    pairs = []
    for k in sorted(params.keys()):
        if k == "hash":
            continue
        v = params[k]
        if v == "":
            continue
        pairs.append(f"{k}={v}")
    raw = "&".join(pairs) + app_secret
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def call_xunhupay(params: Dict[str, str]) -> Tuple[str, str]:
    encoded = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        XUNHU_GATEWAY,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if int(data.get("errcode", -1)) != 0:
        raise RuntimeError(f"xunhupay errcode={data.get('errcode')} errmsg={data.get('errmsg')}")
    return str(data.get("url_qrcode") or ""), str(data.get("url") or "")


def notify_telegram(title: str, body: str) -> None:
    if not NOTIFIER_URL:
        return
    try:
        payload = json.dumps({"source": "FundingArb", "title": title, "message": body, "level": "ok"}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if NOTIFIER_TOKEN:
            headers["Authorization"] = f"Bearer {NOTIFIER_TOKEN}"
        req = urllib.request.Request(NOTIFIER_URL, data=payload, headers=headers)
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass


def create_order_record(plan_id: str, db_path: str = DB_PATH) -> Dict[str, Any]:
    plan = PLANS[plan_id]
    now = int(time.time())
    trade_no = f"ARB{time.strftime('%Y%m%d%H%M%S', time.gmtime(now))}{secrets.token_hex(4).upper()}"
    with _db_lock, sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO orders (trade_no, plan, amount_cents, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
            (trade_no, plan_id, plan["price_cents"], now),
        )
        conn.commit()
    return {"trade_no": trade_no, "plan": plan_id, "amount_cents": plan["price_cents"], "name": plan["name"]}


def fulfill_order(trade_no: str, xunhu_trade_no: str = "", db_path: str = DB_PATH) -> Optional[Dict[str, Any]]:
    now = int(time.time())
    with _db_lock, sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT trade_no, plan, amount_cents, status, license_key, download_token, expires_at FROM orders WHERE trade_no = ?",
            (trade_no,),
        ).fetchone()
        if not row:
            return None
        if row[3] == "paid":
            return {
                "trade_no": row[0],
                "plan": row[1],
                "amount_cents": row[2],
                "status": "paid",
                "license_key": row[4],
                "download_token": row[5],
                "expires_at": row[6],
            }
        plan = PLANS.get(row[1], PLANS["pro_week"])
        lic_key = f"FARB-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
        dl_tok = secrets.token_urlsafe(18) if plan["includes_kit"] else ""
        exp = now + int(plan["days"]) * 86400
        conn.execute(
            """
            UPDATE orders
            SET status='paid', xunhu_trade_no=?, license_key=?, download_token=?, expires_at=?, paid_at=?
            WHERE trade_no=?
            """,
            (xunhu_trade_no, lic_key, dl_tok, exp, now, trade_no),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO licenses (license_key, plan, trade_no, includes_kit, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (lic_key, row[1], trade_no, 1 if plan["includes_kit"] else 0, exp, now),
        )
        conn.commit()
        return {
            "trade_no": row[0],
            "plan": row[1],
            "amount_cents": row[2],
            "status": "paid",
            "license_key": lic_key,
            "download_token": dl_tok,
            "expires_at": exp,
        }


def verify_license(key: str, db_path: str = DB_PATH) -> Optional[Dict[str, Any]]:
    if not key:
        return None
    now = int(time.time())
    with _db_lock, sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT license_key, plan, includes_kit, expires_at FROM licenses WHERE license_key = ?",
            (key.strip(),),
        ).fetchone()
    if not row or int(row[3]) < now:
        return None
    return {"license_key": row[0], "plan": row[1], "includes_kit": bool(row[2]), "expires_at": int(row[3])}


def check_order_status(trade_no: str, db_path: str = DB_PATH) -> Optional[Dict[str, Any]]:
    with _db_lock, sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT trade_no, plan, amount_cents, status, license_key, download_token, expires_at, paid_at FROM orders WHERE trade_no = ?",
            (trade_no,),
        ).fetchone()
    if not row:
        return None
    return {
        "trade_no": row[0],
        "plan": row[1],
        "amount_yuan": f"{row[2]/100:.2f}",
        "status": row[3],
        "license_key": row[4] if row[3] == "paid" else "",
        "download_url": f"/arb/api/download?token={row[5]}" if (row[3] == "paid" and row[5]) else "",
        "expires_at": row[6],
        "paid_at": row[7],
    }


def validate_download_token(token: str, db_path: str = DB_PATH) -> bool:
    if not token:
        return False
    with _db_lock, sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM orders WHERE download_token = ? AND status = 'paid'",
            (token,),
        ).fetchone()
    return row is not None


def _scanner_loop() -> None:
    while True:
        try:
            snap = run_full_scan()
            with _cache_lock:
                _latest_snapshot.clear()
                _latest_snapshot.update(snap)
        except Exception as exc:
            print(f"[scanner] error: {exc}", flush=True)
        time.sleep(SCAN_INTERVAL_SEC)


STATIC_DIR = os.path.dirname(os.path.abspath(__file__))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[http] {self.address_string()} - {fmt % args}", flush=True)

    def _send_json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, code: int, text: str, ctype: str = "text/plain; charset=utf-8") -> None:
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _extract_key(self, qs: Dict[str, list]) -> str:
        k = (qs.get("key") or [""])[0]
        if not k:
            k = self.headers.get("X-API-Key", "")
        return k.strip()

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        # Strip optional /arb prefix so both direct :8890 and Nginx /arb/ work identically
        if path.startswith("/arb"):
            path = path[4:] or "/"

        if path in ("/", "/index.html"):
            index_file = os.path.join(STATIC_DIR, "index.html")
            with open(index_file, "r", encoding="utf-8") as f:
                self._send_text(200, f.read(), "text/html; charset=utf-8")
            return

        if path == "/api/health":
            with _cache_lock:
                upd = _latest_snapshot.get("updated_at", 0)
                cnt = _latest_snapshot.get("total_arbs", 0)
            self._send_json(200, {"ok": True, "updated_at": upd, "total_arbs": cnt, "pay_ready": bool(XUNHU_APP_ID)})
            return

        if path == "/api/v1/spreads":
            # Machine-Pay / HTTP 402 Payment Required agent-friendly metered endpoint
            lic = verify_license(self._extract_key(qs))
            if not lic:
                body = json.dumps(
                    {
                        "error": "payment_required",
                        "message": "Provide X-API-Key (FARB-...) or create a WeChat/Alipay Machine-Pay order via POST /arb/api/order",
                        "pricing": {
                            "pro_day_cny": 4.99,
                            "pro_week_cny": 9.90,
                            "pro_month_cny": 29.90,
                            "checkout_endpoint": f"{PUBLIC_BASE_URL}/api/order",
                            "web_url": f"{PUBLIC_BASE_URL}/",
                        },
                        "protocol": "HTTP-402-MachinePay-Ready",
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(402)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("WWW-Authenticate", 'Bearer realm="FundingArb-API", error="payment_required"')
                self.send_header("X-Payment-Required", "CNY 4.99 / 24h; POST /arb/api/order")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            with _cache_lock:
                snap = dict(_latest_snapshot)
            self._send_json(200, {"ok": True, "plan": lic["plan"], "updated_at": snap.get("updated_at", 0), "total_arbs": snap.get("total_arbs", 0), "arbs": snap.get("arbs", []), "polymarket": snap.get("polymarket", [])})
            return

        if path == "/api/scan":
            lic = verify_license(self._extract_key(qs))
            is_pro = lic is not None
            with _cache_lock:
                snap = dict(_latest_snapshot)
            all_arbs = snap.get("arbs", [])
            all_poly = snap.get("polymarket", [])
            if is_pro:
                visible_arbs = all_arbs
                visible_poly = all_poly
                teasers = []
            else:
                visible_arbs = all_arbs[:FREE_LIMIT]
                visible_poly = all_poly[:6]
                teasers = [
                    {
                        "net_apr": r["net_apr"],
                        "daily_usd_per_10k": r["daily_usd_per_10k"],
                        "long_exchange": r["long_exchange"],
                        "short_exchange": r["short_exchange"],
                        "basis_pct": r["basis_pct"],
                    }
                    for r in all_arbs[FREE_LIMIT : FREE_LIMIT + 6]
                ]
            self._send_json(
                200,
                {
                    "is_pro": is_pro,
                    "plan": lic["plan"] if lic else "free",
                    "expires_at": lic["expires_at"] if lic else 0,
                    "updated_at": snap.get("updated_at", 0),
                    "elapsed_ms": snap.get("elapsed_ms", 0),
                    "exchanges": snap.get("exchanges", {}),
                    "total_quotes": snap.get("total_quotes", 0),
                    "total_arbs": len(all_arbs),
                    "locked_arbs": max(0, len(all_arbs) - len(visible_arbs)),
                    "arbs": visible_arbs,
                    "locked_teasers": teasers,
                    "polymarket_total": len(all_poly),
                    "polymarket": visible_poly,
                },
            )
            return

        if path == "/api/export.csv":
            lic = verify_license(self._extract_key(qs))
            if not lic:
                self._send_json(402, {"error": "CSV全量导出仅对 Pro 通行证开放，请先解锁 Pro。"})
                return
            with _cache_lock:
                rows = list(_latest_snapshot.get("arbs", []))
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["symbol", "net_apr_pct", "daily_usd_per_10k", "long_exchange", "long_apr", "short_exchange", "short_apr", "basis_pct", "ref_oi_usd"])
            for r in rows:
                w.writerow([r["symbol"], r["net_apr"], r["daily_usd_per_10k"], r["long_exchange"], r["long_apr"], r["short_exchange"], r["short_apr"], r["basis_pct"], r["ref_oi_usd"]])
            body = buf.getvalue().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="funding_arb_live.csv"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/api/order/"):
            trade_no = path.split("/api/order/", 1)[1].strip("/")
            st = check_order_status(trade_no)
            if not st:
                self._send_json(404, {"error": "订单不存在"})
                return
            self._send_json(200, st)
            return

        if path == "/api/download":
            token = (qs.get("token") or [""])[0]
            if not validate_download_token(token) or not os.path.exists(KIT_ZIP_PATH):
                self._send_json(403, {"error": "无效或未支付的下载凭证"})
                return
            with open(KIT_ZIP_PATH, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="funding-arb-pro-kit.zip"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/arb"):
            path = path[4:] or "/"

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(min(length, 1024 * 64))

        if path == "/api/order":
            try:
                payload = json.loads(raw_body.decode("utf-8") or "{}")
            except Exception:
                self._send_json(400, {"error": "JSON 格式错误"})
                return
            plan_id = str(payload.get("plan") or "")
            if plan_id not in PLANS:
                self._send_json(400, {"error": "无效套餐，支持 pro_week / pro_month / source_kit"})
                return
            if not XUNHU_APP_ID or not XUNHU_APP_SECRET:
                self._send_json(503, {"error": "微信支付通道未配置"})
                return
            order = create_order_record(plan_id)
            amount_yuan = f"{order['amount_cents']/100:.2f}"
            notify_url = f"{PUBLIC_BASE_URL.rstrip('/')}/api/notify"
            params = {
                "version": "1.1",
                "appid": XUNHU_APP_ID,
                "trade_order_id": order["trade_no"],
                "total_fee": amount_yuan,
                "title": order["name"],
                "time": str(int(time.time())),
                "notify_url": notify_url,
                "nonce_str": secrets.token_hex(8),
                "type": "WAP",
                "wap_url": PUBLIC_BASE_URL,
                "wap_name": "FundingArbRadar",
            }
            params["hash"] = xunhu_sign(params, XUNHU_APP_SECRET)
            try:
                qr_code, pay_url = call_xunhupay(params)
            except Exception as exc:
                self._send_json(502, {"error": f"创建支付单失败: {exc}"})
                return
            self._send_json(
                200,
                {
                    "trade_no": order["trade_no"],
                    "plan": plan_id,
                    "title": order["name"],
                    "amount": amount_yuan,
                    "qr_code": qr_code,
                    "pay_url": pay_url,
                },
            )
            return

        if path == "/api/notify":
            form = urllib.parse.parse_qs(raw_body.decode("utf-8", errors="replace"))
            params = {k: v[0] for k, v in form.items() if v}
            received_hash = params.get("hash", "")
            expected_hash = xunhu_sign(params, XUNHU_APP_SECRET)
            if not received_hash or received_hash != expected_hash:
                self._send_text(400, "fail")
                return
            trade_no = params.get("trade_order_id", "")
            status = params.get("status", "")
            xunhu_tid = params.get("transaction_id", "")
            if status == "OD":
                res = fulfill_order(trade_no, xunhu_tid)
                if res:
                    notify_telegram(
                        f"FundingArb 新收款 +¥{res['amount_cents']/100:.2f}",
                        f"plan={res['plan']}\ntrade_no={trade_no}\nlicense={res['license_key']}",
                    )
            self._send_text(200, "success")
            return

        self._send_json(404, {"error": "not found"})


def main() -> None:
    init_db()
    # Initial synchronous warmup so first page load has real data immediately
    try:
        snap = run_full_scan()
        with _cache_lock:
            _latest_snapshot.update(snap)
        print(f"[boot] warm scan OK: {snap['total_quotes']} quotes, {snap['total_arbs']} arbs", flush=True)
    except Exception as exc:
        print(f"[boot] initial scan failed: {exc}", flush=True)
    t = threading.Thread(target=_scanner_loop, daemon=True)
    t.start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[boot] FundingArb Radar listening on http://127.0.0.1:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
