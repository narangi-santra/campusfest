from __future__ import annotations

import collections
import datetime as dt
import json
import math
import mimetypes
import os
import sqlite3
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from analytics import build_growth_snapshot, get_brand_detail
from copilot import (
    DEFAULT_MODEL,
    ROTATION_POOL,
    apply_pending_action_batch,
    resolve_gemini_api_key,
    run_copilot_turn,
    save_project_api_key,
)
from db import DEFAULT_DB_PATH, DEFAULT_EXCEL_PATH, bump_mutation_seq, get_connection, seed_database

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY_BYTES = 262144  # 256 KB
COORDINATORS = [
    "Festival Lead",
    "Riya Kapoor",
    "Kabir Shah",
    "Nisha Rao",
    "Meera Iyer",
]

DEFAULT_WRITE_LOCK = threading.RLock()


class PayloadTooLargeError(Exception):
    """Raised when incoming request body exceeds MAX_BODY_BYTES."""


class SlidingWindowRateLimiter:
    """Thread-safe per-key sliding window rate limiter."""

    def __init__(self, max_requests: int = 20, window_seconds: int = 60) -> None:
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(1, int(window_seconds))
        self._hits: dict[str, collections.deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._hits.setdefault(key, collections.deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(now)
            return True


DEFAULT_CHAT_LIMITER = SlidingWindowRateLimiter(
    max_requests=int(os.environ.get("CHAT_RATE_LIMIT_PER_MIN", "20")),
    window_seconds=60,
)


def _validate_iso_date(val: Any, field_name: str = "date") -> str | None:
    if val is None:
        return None
    text = str(val).strip()
    if not text:
        return None
    if len(text) != 10:
        raise ValueError(f"Invalid {field_name}; expected YYYY-MM-DD.")
    try:
        dt.date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name}; expected YYYY-MM-DD.") from exc
    return text


def _validate_num(val: Any, field_name: str, *, positive_only: bool = False) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid number.") from exc
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite.")
    if positive_only and num <= 0:
        raise ValueError(f"{field_name} must be greater than 0.")
    if not positive_only and num < 0:
        raise ValueError(f"{field_name} cannot be negative.")
    return num


def _next_effective_ts(
    conn: sqlite3.Connection,
    table: str,
    id_col: str,
    id_val: str,
    eff_date: str,
) -> str:
    """Produce a monotonically non-decreasing timestamp inside eff_date so append-only history orders cleanly."""
    as_of_end = f"{eff_date}T23:59:59"
    row = conn.execute(
        f"SELECT MAX(effective_at) AS max_ts FROM {table} WHERE {id_col} = ? AND effective_at <= ?",
        (id_val, as_of_end),
    ).fetchone()
    default_ts = f"{eff_date}T12:00:00"
    max_ts = row["max_ts"] if row and row["max_ts"] else None
    if not max_ts or max_ts < default_ts:
        return default_ts
    parsed = dt.datetime.strptime(max_ts[:19], "%Y-%m-%dT%H:%M:%S")
    bumped = parsed + dt.timedelta(seconds=1)
    cap = dt.datetime.strptime(as_of_end, "%Y-%m-%dT%H:%M:%S")
    if bumped > cap:
        bumped = cap
    return bumped.strftime("%Y-%m-%dT%H:%M:%S")


def _build_bootstrap_payload(
    conn: sqlite3.Connection,
    as_of_date: str | None = None,
    header_api_key: str | None = None,
) -> dict[str, Any]:
    snap = build_growth_snapshot(conn, as_of_date)
    key, key_source = resolve_gemini_api_key(header_api_key)
    return {
        **snap,
        "coordinators": COORDINATORS,
        "api_status": {
            "has_api_key": bool(key),
            "key_source": key_source,
            "model": snap["settings"].get("default_model", DEFAULT_MODEL),
            "available_models": ROTATION_POOL,
            "production_mode": os.environ.get("PRODUCTION") == "1",
        },
    }


class GrowthHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        db_path: Path = DEFAULT_DB_PATH,
        excel_path: Path = DEFAULT_EXCEL_PATH,
        static_dir: Path = STATIC_DIR,
    ) -> None:
        self.db_path = Path(db_path)
        self.excel_path = Path(excel_path)
        self.static_dir = Path(static_dir)
        self.write_lock = threading.RLock()
        self.chat_limiter = SlidingWindowRateLimiter(
            max_requests=int(os.environ.get("CHAT_RATE_LIMIT_PER_MIN", "20")),
            window_seconds=60,
        )
        seed_database(self.db_path, self.excel_path, force_reset=False)
        super().__init__(server_address, GrowthRequestHandler)


class GrowthRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("GROWTH_QUIET_LOGS") == "1":
            return
        super().log_message(fmt, *args)

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_static(self, rel_path: str) -> None:
        static_root = self.server.static_dir.resolve()  # type: ignore[attr-defined]
        target = (static_root / rel_path.lstrip("/")).resolve()
        if not str(target).startswith(str(static_root)) or not target.is_file():
            self._send_json(404, {"error": "File not found"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        try:
            self.send_response(200)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length < 0:
            raise ValueError("Invalid negative Content-Length header.")
        if length > MAX_BODY_BYTES:
            raise PayloadTooLargeError(f"Request body exceeds {MAX_BODY_BYTES} bytes limit.")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        if len(raw) > MAX_BODY_BYTES:
            raise PayloadTooLargeError(f"Request body exceeds {MAX_BODY_BYTES} bytes limit.")
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON request body must be an object.")
        return parsed

    def _client_ip(self) -> str:
        if os.environ.get("PRODUCTION") == "1":
            xff = self.headers.get("X-Forwarded-For", "").strip()
            if xff:
                return xff.split(",")[0].strip()
        return self.client_address[0] if self.client_address else "unknown"

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        header_key = self.headers.get("X-Gemini-Key")

        if path == "/":
            self._send_static("index.html")
            return
        if path in ("/styles.css", "/app.js", "/index.html"):
            self._send_static(path)
            return
        if path == "/favicon.ico":
            try:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self._send_security_headers()
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        try:
            as_of = _validate_iso_date(qs.get("as_of", [None])[0], "as_of")
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return

        conn = get_connection(self.server.db_path)  # type: ignore[attr-defined]
        try:
            if path == "/api/health":
                brands_cnt = conn.execute("SELECT COUNT(*) FROM brands").fetchone()[0]
                seq_row = conn.execute("SELECT value FROM app_settings WHERE key='mutation_seq'").fetchone()
                seq_val = int(seq_row["value"]) if seq_row and str(seq_row["value"]).isdigit() else 1
                self._send_json(
                    200,
                    {"ok": True, "status": "healthy", "brands": brands_cnt, "mutation_seq": seq_val},
                )
                return
            if path == "/api/bootstrap":
                self._send_json(200, _build_bootstrap_payload(conn, as_of, header_key))
                return
            if path.startswith("/api/brand/"):
                brand_key = urllib.parse.unquote(path[len("/api/brand/") :])
                self._send_json(200, get_brand_detail(conn, brand_key, as_of))
                return
            self._send_json(404, {"error": f"Unknown route: {path}"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})
        finally:
            conn.close()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        header_key = self.headers.get("X-Gemini-Key")

        try:
            body = self._read_json_body()
        except PayloadTooLargeError as exc:
            self._send_json(413, {"error": str(exc)})
            return
        except Exception as exc:
            self._send_json(400, {"error": f"Invalid JSON body: {exc}"})
            return

        db_path = self.server.db_path  # type: ignore[attr-defined]
        excel_path = self.server.excel_path  # type: ignore[attr-defined]
        write_lock = getattr(self.server, "write_lock", DEFAULT_WRITE_LOCK)

        if path == "/api/reset":
            with write_lock:
                counts = seed_database(db_path, excel_path, force_reset=True)
                conn = get_connection(db_path)
                try:
                    payload = _build_bootstrap_payload(conn, None, header_key)
                    payload["reset_counts"] = counts
                    self._send_json(200, payload)
                finally:
                    conn.close()
            return

        conn = get_connection(db_path)
        try:
            if path == "/api/settings":
                as_of_val = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                custom_val = (
                    _validate_num(body["custom_target_inr"], "custom_target_inr", positive_only=True)
                    if body.get("custom_target_inr") is not None
                    else None
                )
                with write_lock, conn:
                    if body.get("active_zone") is not None:
                        conn.execute(
                            "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('active_zone', ?)",
                            (str(body["active_zone"]),),
                        )
                    if custom_val is not None:
                        conn.execute(
                            "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('custom_target_inr', ?)",
                            (str(custom_val),),
                        )
                    if as_of_val is not None:
                        conn.execute(
                            "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('as_of_date', ?)",
                            (as_of_val,),
                        )
                    if body.get("default_model") is not None:
                        conn.execute(
                            "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('default_model', ?)",
                            (str(body["default_model"]),),
                        )
                    bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, as_of_val, header_key))
                return

            if path == "/api/config/apikey":
                api_key = str(body.get("api_key") or "").strip()
                persist = bool(body.get("persist_env", True))
                if not api_key:
                    self._send_json(400, {"error": "API key cannot be empty."})
                    return
                if os.environ.get("PRODUCTION") == "1" and persist:
                    self._send_json(
                        403,
                        {
                            "error": (
                                "Persisting API keys to server disk is disabled in production mode. "
                                "Uncheck 'Save locally' to use a session-only key."
                            )
                        },
                    )
                    return
                if persist:
                    with write_lock:
                        save_project_api_key(api_key)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "has_api_key": True,
                        "key_source": "project_env" if persist else "header",
                    },
                )
                return

            if path == "/api/opportunities/update":
                oid = str(body.get("opportunity_id") or "").strip()
                if not oid:
                    self._send_json(400, {"error": "opportunity_id is required."})
                    return
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                with write_lock:
                    opp = conn.execute("SELECT * FROM partner_opportunities WHERE opportunity_id = ?", (oid,)).fetchone()
                    if not opp:
                        self._send_json(404, {"error": f"Opportunity {oid} not found."})
                        return
                    eff_row = conn.execute("SELECT value FROM app_settings WHERE key='as_of_date'").fetchone()
                    eff_date = (req_as_of or (eff_row["value"] if eff_row else "2025-04-03"))[:10]
                    as_of_end = f"{eff_date}T23:59:59"
                    latest = conn.execute(
                        "SELECT * FROM opportunity_history WHERE opportunity_id = ? AND effective_at <= ? ORDER BY effective_at DESC, history_id DESC LIMIT 1",
                        (oid, as_of_end),
                    ).fetchone()
                    eff_ts = _next_effective_ts(conn, "opportunity_history", "opportunity_id", oid, eff_date)

                    new_stage = str(body.get("stage") or (latest["stage"] if latest else "prospecting"))
                    new_prop = _validate_num(
                        body["proposed_value_inr"]
                        if body.get("proposed_value_inr") is not None
                        else (latest["proposed_value_inr"] if latest else 80000.0),
                        "proposed_value_inr",
                    )
                    if new_stage == "partner_confirmed":
                        new_conf = _validate_num(
                            body["confirmed_value_inr"]
                            if body.get("confirmed_value_inr") is not None
                            else (latest["confirmed_value_inr"] if latest and latest["confirmed_value_inr"] > 0 else new_prop),
                            "confirmed_value_inr",
                        )
                    else:
                        new_conf = 0.0
                    new_owner = str(body.get("owner_name") or (latest["owner_name"] if latest else "Riya Kapoor"))

                    with conn:
                        changed_hist = (
                            not latest
                            or new_stage != latest["stage"]
                            or abs(new_prop - float(latest["proposed_value_inr"])) > 0.01
                            or abs(new_conf - float(latest["confirmed_value_inr"])) > 0.01
                            or new_owner != latest["owner_name"]
                        )
                        if changed_hist:
                            conn.execute(
                                "DELETE FROM opportunity_history WHERE opportunity_id = ? AND effective_at > ?",
                                (oid, as_of_end),
                            )
                            hid = f"OH{uuid.uuid4().hex[:6].upper()}"
                            conn.execute(
                                """
                                INSERT INTO opportunity_history
                                (history_id, opportunity_id, opportunity_name, brand_id, brand_name, stage, proposed_value_inr, confirmed_value_inr, owner_name, effective_at, is_simulated)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                                """,
                                (
                                    hid,
                                    oid,
                                    opp["opportunity_name"],
                                    opp["brand_id"],
                                    opp["brand_name"],
                                    new_stage,
                                    new_prop,
                                    new_conf,
                                    new_owner,
                                    eff_ts,
                                ),
                            )

                        if "payment_status" in body or "cash_collected_inr" in body:
                            p_status = str(body.get("payment_status") or "not_invoiced")
                            if opp["support_type"] == "in_kind":
                                p_status = "in_kind_barter"
                                cash_col = 0.0
                                settled_ts = None
                            elif p_status == "collected":
                                cash_col = _validate_num(
                                    body["cash_collected_inr"]
                                    if body.get("cash_collected_inr") is not None
                                    else (new_conf or new_prop),
                                    "cash_collected_inr",
                                )
                                settled_ts = eff_ts
                            else:
                                cash_col = 0.0
                                settled_ts = None
                            conn.execute(
                                """
                                INSERT INTO opportunity_collections
                                (opportunity_id, payment_status, cash_collected_inr, settled_at, invoice_due_date, notes, is_simulated)
                                VALUES (?, ?, ?, ?, '2025-04-08', 'Updated via Growth Center UI.', 0)
                                ON CONFLICT(opportunity_id) DO UPDATE SET
                                    payment_status = excluded.payment_status,
                                    cash_collected_inr = excluded.cash_collected_inr,
                                    settled_at = excluded.settled_at,
                                    is_simulated = 0
                                """,
                                (oid, p_status, cash_col, settled_ts),
                            )
                        elif new_stage == "partner_confirmed" and opp["support_type"] == "cash":
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO opportunity_collections
                                (opportunity_id, payment_status, cash_collected_inr, settled_at, invoice_due_date, notes, is_simulated)
                                VALUES (?, 'not_invoiced', 0.0, NULL, '2025-04-09', 'Newly confirmed deal; invoice pending.', 0)
                                """,
                                (oid,),
                            )
                        elif new_stage != "partner_confirmed" and opp["support_type"] == "cash":
                            conn.execute(
                                """
                                UPDATE opportunity_collections
                                SET payment_status = 'unbilled', cash_collected_inr = 0.0, settled_at = NULL, is_simulated = 0
                                WHERE opportunity_id = ?
                                """,
                                (oid,),
                            )
                        bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, eff_date, header_key))
                return

            if path == "/api/opportunities/create":
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                proposed_val = _validate_num(
                    body["proposed_value_inr"] if body.get("proposed_value_inr") is not None else 80000.0,
                    "proposed_value_inr",
                )
                with write_lock:
                    eff_row = conn.execute("SELECT value FROM app_settings WHERE key='as_of_date'").fetchone()
                    eff_date = (req_as_of or (eff_row["value"] if eff_row else "2025-04-03"))[:10]
                    eff_ts = f"{eff_date}T12:00:00"

                    bid = body.get("brand_id")
                    brand_name = str(body.get("brand_name") or "").strip()
                    industry = str(body.get("industry") or "Technology / SaaS").strip()
                    owner_name = str(body.get("owner_name") or "Riya Kapoor").strip()
                    cid = str(body.get("campaign_id") or "SC07").strip()
                    stage = str(body.get("stage") or "proposal_sent").strip()
                    support_type = str(body.get("support_type") or "cash").strip()
                    contact_name = str(body.get("contact_name") or "Partnerships Lead").strip()

                    with conn:
                        if bid:
                            b_row = conn.execute("SELECT * FROM brands WHERE brand_id = ?", (bid,)).fetchone()
                            if not b_row:
                                self._send_json(404, {"error": f"Brand {bid} not found."})
                                return
                            brand_name = b_row["brand_name"]
                        else:
                            if not brand_name:
                                self._send_json(400, {"error": "brand_name is required for a new partner."})
                                return
                            bid = f"B{uuid.uuid4().hex[:5].upper()}"
                            conn.execute(
                                """
                                INSERT INTO brands (brand_id, brand_name, industry, owner_name, created_at, is_simulated)
                                VALUES (?, ?, ?, ?, ?, 1)
                                """,
                                (bid, brand_name, industry, owner_name, eff_ts),
                            )
                            conn.execute(
                                """
                                INSERT INTO brand_qualification (history_id, brand_id, brand_name, qualification_status, reason, sponsor_campaign_id, source_campaign_name, effective_at)
                                VALUES (?, ?, ?, 'qualified', 'Added directly via Chennai Growth Center.', ?, '', ?)
                                """,
                                (f"BQ{uuid.uuid4().hex[:5].upper()}", bid, brand_name, cid, eff_ts),
                            )

                        camp = conn.execute(
                            "SELECT campaign_name FROM sponsor_campaigns WHERE sponsor_campaign_id = ?",
                            (cid,),
                        ).fetchone()
                        cname = camp["campaign_name"] if camp else cid
                        oid = f"O{uuid.uuid4().hex[:4].upper()}"
                        opp_name = f"{brand_name} festival partnership"
                        conn.execute(
                            """
                            INSERT INTO partner_opportunities
                            (opportunity_id, opportunity_name, brand_id, brand_name, primary_contact_name, sponsor_campaign_id, originating_campaign_name, support_type, created_at, is_simulated)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                            """,
                            (oid, opp_name, bid, brand_name, contact_name, cid, cname, support_type, eff_ts),
                        )
                        conf_val = proposed_val if (stage == "partner_confirmed" and support_type == "cash") else 0.0
                        conn.execute(
                            """
                            INSERT INTO opportunity_history
                            (history_id, opportunity_id, opportunity_name, brand_id, brand_name, stage, proposed_value_inr, confirmed_value_inr, owner_name, effective_at, is_simulated)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                            """,
                            (f"OH{uuid.uuid4().hex[:6].upper()}", oid, opp_name, bid, brand_name, stage, proposed_val, conf_val, owner_name, eff_ts),
                        )
                        if stage == "partner_confirmed" and support_type == "cash":
                            conn.execute(
                                """
                                INSERT INTO opportunity_collections
                                (opportunity_id, payment_status, cash_collected_inr, settled_at, invoice_due_date, notes, is_simulated)
                                VALUES (?, 'not_invoiced', 0.0, NULL, '2025-04-09', 'Created as confirmed deal.', 0)
                                """,
                                (oid,),
                            )
                        bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, eff_date, header_key))
                return

            if path == "/api/campaigns/update":
                cid = str(body.get("sponsor_campaign_id") or "").strip()
                if not cid:
                    self._send_json(400, {"error": "sponsor_campaign_id is required."})
                    return
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                with write_lock, conn:
                    existing = conn.execute("SELECT * FROM campaign_operations WHERE sponsor_campaign_id = ?", (cid,)).fetchone()
                    op_status = str(body.get("op_status") or (existing["op_status"] if existing else "active"))
                    budget_inr = _validate_num(
                        body["budget_inr"] if body.get("budget_inr") is not None else (existing["budget_inr"] if existing else 0.0),
                        "budget_inr",
                    )
                    spend_inr = _validate_num(
                        body["spend_inr"] if body.get("spend_inr") is not None else (existing["spend_inr"] if existing else 0.0),
                        "spend_inr",
                    )
                    notes = str(body.get("notes") if body.get("notes") is not None else (existing["notes"] if existing else ""))
                    conn.execute(
                        """
                        INSERT INTO campaign_operations (sponsor_campaign_id, budget_inr, spend_inr, op_status, is_simulated, notes)
                        VALUES (?, ?, ?, ?, 0, ?)
                        ON CONFLICT(sponsor_campaign_id) DO UPDATE SET
                            op_status = excluded.op_status,
                            budget_inr = excluded.budget_inr,
                            spend_inr = excluded.spend_inr,
                            notes = excluded.notes,
                            is_simulated = 0
                        """,
                        (cid, budget_inr, spend_inr, op_status, notes),
                    )
                    bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, req_as_of, header_key))
                return

            if path == "/api/campaigns/create":
                name = str(body.get("campaign_name") or "").strip()
                if not name:
                    self._send_json(400, {"error": "campaign_name is required."})
                    return
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                budget_val = _validate_num(
                    body["budget_inr"] if body.get("budget_inr") is not None else 25000.0,
                    "budget_inr",
                )
                cid = f"SC{uuid.uuid4().hex[:3].upper()}"
                now_ts = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                with write_lock, conn:
                    conn.execute(
                        """
                        INSERT INTO sponsor_campaigns
                        (sponsor_campaign_id, campaign_name, channel, objective, audience, owner_name, planned_start_at, planned_end_at, created_at, is_simulated)
                        VALUES (?, ?, ?, ?, ?, ?, ?, '2025-04-10T18:00:00', ?, 1)
                        """,
                        (
                            cid,
                            name,
                            str(body.get("channel") or "executive_intro"),
                            str(body.get("objective") or ""),
                            str(body.get("audience") or ""),
                            str(body.get("owner_name") or "Riya Kapoor"),
                            now_ts,
                            now_ts,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO campaign_operations (sponsor_campaign_id, budget_inr, spend_inr, op_status, strategic_bet_rank, is_simulated, notes)
                        VALUES (?, ?, 0.0, 'active', 1, 0, ?)
                        """,
                        (cid, budget_val, str(body.get("notes") or "Added via Growth Center.")),
                    )
                    bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, req_as_of, header_key))
                return

            if path == "/api/tasks":
                title = str(body.get("title") or "").strip()
                if not title:
                    self._send_json(400, {"error": "Task title is required."})
                    return
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                due_date = _validate_iso_date(body.get("due_date") or "2025-04-08", "due_date")
                tid = f"TSK-{uuid.uuid4().hex[:6].upper()}"
                now_ts = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                with write_lock, conn:
                    conn.execute(
                        """
                        INSERT INTO tasks
                        (task_id, title, description, owner_name, brand_id, opportunity_id, sponsor_campaign_id, due_date, priority, status, created_by, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tid,
                            title,
                            str(body.get("description") or ""),
                            str(body.get("owner_name") or "Riya Kapoor"),
                            body.get("brand_id"),
                            body.get("opportunity_id"),
                            body.get("sponsor_campaign_id"),
                            due_date,
                            str(body.get("priority") or "medium"),
                            str(body.get("status") or "todo"),
                            str(body.get("created_by") or "Coordinator"),
                            now_ts,
                        ),
                    )
                    bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, req_as_of, header_key))
                return

            if path == "/api/tasks/update":
                tid = str(body.get("task_id") or "").strip()
                if not tid:
                    self._send_json(400, {"error": "task_id is required."})
                    return
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                req_due = _validate_iso_date(body.get("due_date"), "due_date")
                with write_lock:
                    existing = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                    if not existing:
                        self._send_json(404, {"error": f"Task {tid} not found."})
                        return
                    with conn:
                        conn.execute(
                            """
                            UPDATE tasks
                            SET status = ?, owner_name = ?, priority = ?, due_date = ?
                            WHERE task_id = ?
                            """,
                            (
                                str(body.get("status") or existing["status"]),
                                str(body.get("owner_name") or existing["owner_name"]),
                                str(body.get("priority") or existing["priority"]),
                                str(req_due or existing["due_date"]),
                                tid,
                            ),
                        )
                        bump_mutation_seq(conn)
                self._send_json(200, _build_bootstrap_payload(conn, req_as_of, header_key))
                return

            if path == "/api/chat":
                limiter = getattr(self.server, "chat_limiter", DEFAULT_CHAT_LIMITER)
                if not limiter.allow(self._client_ip()):
                    self._send_json(429, {"error": "Rate limit exceeded on /api/chat. Please wait a moment."})
                    return
                msg = str(body.get("message") or "").strip()
                if not msg:
                    self._send_json(400, {"error": "Message cannot be empty."})
                    return
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                dm_row = conn.execute("SELECT value FROM app_settings WHERE key='default_model'").fetchone()
                selected_model = str(body.get("model") or (dm_row["value"] if dm_row else DEFAULT_MODEL))
                result = run_copilot_turn(
                    conn,
                    message=msg,
                    history=body.get("history") or [],
                    as_of_date=req_as_of,
                    coordinator=str(body.get("coordinator") or "Festival Lead"),
                    header_api_key=header_key,
                    model=selected_model,
                )
                result["bootstrap"] = _build_bootstrap_payload(conn, req_as_of, header_key)
                self._send_json(200, result)
                return

            if path == "/api/actions/confirm":
                batch_id = str(body.get("batch_id") or "").strip()
                decision = str(body.get("decision") or "").strip()
                req_as_of = _validate_iso_date(body.get("as_of_date"), "as_of_date")
                with write_lock:
                    res = apply_pending_action_batch(
                        conn,
                        batch_id=batch_id,
                        decision=decision,
                        actor_name=str(body.get("actor_name") or "Coordinator"),
                        as_of_date=req_as_of,
                        amended_actions=body.get("actions"),
                        summary=body.get("summary"),
                    )
                res["bootstrap"] = _build_bootstrap_payload(conn, req_as_of, header_key)
                self._send_json(200, res)
                return

            self._send_json(404, {"error": f"Unknown route: {path}"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})
        finally:
            conn.close()


def run_server(host: str | None = None, port: int | None = None) -> None:
    listen_port = port or int(os.environ.get("PORT", "8000"))
    listen_host = host or os.environ.get(
        "GROWTH_HOST",
        "0.0.0.0" if (os.environ.get("PORT") or os.environ.get("PRODUCTION") == "1") else "127.0.0.1",
    )
    server = GrowthHTTPServer((listen_host, listen_port))
    print(f"CampusFest Chennai Growth Center running on http://{listen_host}:{listen_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
