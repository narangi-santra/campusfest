from __future__ import annotations

import datetime as dt
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

import openpyxl

DEFAULT_DB_PATH = Path(
    os.environ.get("GROWTH_DB_PATH", str(Path(__file__).resolve().parent / "growth_center.db"))
)
DEFAULT_EXCEL_PATH = Path(__file__).resolve().parent / "Sponsor Dataset.xlsx"

_MIGRATION_LOCK = threading.Lock()
_MIGRATED_PATHS: set[str] = set()


def ensure_runtime_migrations(conn: sqlite3.Connection) -> None:
    """Apply lightweight additive migrations on existing SQLite DBs without resetting data."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decision_cache (
            state_hash TEXT PRIMARY KEY,
            decision_model TEXT NOT NULL,
            decision_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    has_settings = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_settings'"
    ).fetchone()
    if has_settings:
        migrated = conn.execute(
            "SELECT value FROM app_settings WHERE key='migration_flash_default_v1'"
        ).fetchone()
        if not migrated:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('default_model', 'gemini-3.5-flash-lite')"
                )
                conn.execute(
                    "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('migration_flash_default_v1', '1')"
                )
        has_seq = conn.execute(
            "SELECT value FROM app_settings WHERE key='mutation_seq'"
        ).fetchone()
        if not has_seq:
            with conn:
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('mutation_seq', '1')"
                )


def bump_mutation_seq(conn: sqlite3.Connection) -> int:
    """Increment the monotonic mutation counter inside the active transaction to invalidate decision caches."""
    row = conn.execute("SELECT value FROM app_settings WHERE key='mutation_seq'").fetchone()
    current = int(row["value"]) if row and str(row["value"]).isdigit() else 1
    nxt = current + 1
    conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('mutation_seq', ?)", (str(nxt),))
    return nxt


def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode, busy timeout, foreign keys, and dict-like rows."""
    target_path = Path(db_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target_path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    resolved = str(target_path.resolve())
    if resolved not in _MIGRATED_PATHS:
        with _MIGRATION_LOCK:
            if resolved not in _MIGRATED_PATHS:
                ensure_runtime_migrations(conn)
                _MIGRATED_PATHS.add(resolved)
    return conn


def _iso_ts(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, dt.datetime):
        return val.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S")
    if isinstance(val, dt.date):
        return dt.datetime(val.year, val.month, val.day, 0, 0, 0).strftime("%Y-%m-%dT%H:%M:%S")
    text = str(val).strip()
    if not text:
        return None
    # Strip trailing timezone like +05:30 or Z while keeping local wall clock
    for sep in ("+", "Z"):
        if sep in text[10:]:
            text = text.split(sep)[0]
    text = text.replace(" ", "T")
    if len(text) == 10:
        return f"{text}T00:00:00"
    return text[:19]


def _iso_date(val: Any) -> str | None:
    ts = _iso_ts(val)
    return ts[:10] if ts else None


def _add_days_iso(ts: str, days: int) -> str:
    base = dt.datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
    return (base + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")


def _load_sheet_dicts(wb: openpyxl.Workbook, sheet_name: str) -> list[dict[str, Any]]:
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(h).strip() for h in rows[0]]
    result: list[dict[str, Any]] = []
    for row in rows[1:]:
        if all(cell is None for cell in row):
            continue
        result.append(dict(zip(headers, row)))
    return result


def _create_schema(conn: sqlite3.Connection) -> None:
    ddl = """
        CREATE TABLE IF NOT EXISTS event (
            event_name TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            city TEXT NOT NULL,
            history_start TEXT NOT NULL,
            history_end TEXT NOT NULL,
            event_starts_at TEXT NOT NULL,
            event_ends_at TEXT NOT NULL,
            timezone TEXT NOT NULL,
            currency TEXT NOT NULL,
            fictional INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS targets (
            effective_at TEXT PRIMARY KEY,
            qualified_brands_goal INTEGER NOT NULL,
            confirmed_partnerships_goal INTEGER NOT NULL,
            target_version TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS brands (
            brand_id TEXT PRIMARY KEY,
            brand_name TEXT NOT NULL,
            industry TEXT NOT NULL,
            owner_name TEXT NOT NULL,
            owner_id TEXT,
            created_at TEXT NOT NULL,
            is_simulated INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS sponsor_contacts (
            contact_id TEXT PRIMARY KEY,
            contact_name TEXT NOT NULL,
            job_title TEXT,
            brand_id TEXT NOT NULL,
            brand_name TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id)
        );

        CREATE TABLE IF NOT EXISTS sponsor_campaigns (
            sponsor_campaign_id TEXT PRIMARY KEY,
            campaign_name TEXT NOT NULL,
            channel TEXT NOT NULL,
            objective TEXT,
            audience TEXT,
            owner_name TEXT NOT NULL,
            owner_id TEXT,
            planned_start_at TEXT,
            planned_end_at TEXT,
            created_at TEXT NOT NULL,
            is_simulated INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS sponsor_interactions (
            interaction_id TEXT PRIMARY KEY,
            attempt_id TEXT,
            origin_interaction_id TEXT,
            brand_id TEXT NOT NULL,
            brand_name TEXT NOT NULL,
            contact_id TEXT,
            contact_name TEXT,
            sponsor_campaign_id TEXT NOT NULL,
            campaign_name TEXT,
            channel TEXT,
            event_type TEXT NOT NULL,
            outcome TEXT,
            summary TEXT,
            occurred_at TEXT NOT NULL,
            owner_id TEXT,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id),
            FOREIGN KEY (sponsor_campaign_id) REFERENCES sponsor_campaigns(sponsor_campaign_id)
        );

        CREATE TABLE IF NOT EXISTS brand_qualification (
            history_id TEXT PRIMARY KEY,
            brand_id TEXT NOT NULL,
            brand_name TEXT NOT NULL,
            qualification_status TEXT NOT NULL,
            reason TEXT,
            sponsor_campaign_id TEXT,
            source_campaign_name TEXT,
            effective_at TEXT NOT NULL,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id)
        );

        CREATE TABLE IF NOT EXISTS partner_opportunities (
            opportunity_id TEXT PRIMARY KEY,
            opportunity_name TEXT NOT NULL,
            brand_id TEXT NOT NULL,
            brand_name TEXT NOT NULL,
            primary_contact_id TEXT,
            primary_contact_name TEXT,
            sponsor_campaign_id TEXT NOT NULL,
            originating_campaign_name TEXT,
            support_type TEXT NOT NULL,
            created_at TEXT NOT NULL,
            is_simulated INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id),
            FOREIGN KEY (sponsor_campaign_id) REFERENCES sponsor_campaigns(sponsor_campaign_id)
        );

        CREATE TABLE IF NOT EXISTS opportunity_history (
            history_id TEXT PRIMARY KEY,
            opportunity_id TEXT NOT NULL,
            opportunity_name TEXT NOT NULL,
            brand_id TEXT NOT NULL,
            brand_name TEXT NOT NULL,
            stage TEXT NOT NULL,
            proposed_value_inr REAL NOT NULL,
            confirmed_value_inr REAL NOT NULL,
            owner_name TEXT NOT NULL,
            owner_id TEXT,
            effective_at TEXT NOT NULL,
            is_simulated INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (opportunity_id) REFERENCES partner_opportunities(opportunity_id),
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id)
        );

        CREATE TABLE IF NOT EXISTS sponsor_activations (
            activation_id TEXT PRIMARY KEY,
            brand_id TEXT NOT NULL,
            brand_name TEXT NOT NULL,
            opportunity_id TEXT NOT NULL,
            opportunity_name TEXT NOT NULL,
            attendee_campaign_id TEXT,
            attendee_campaign_name TEXT,
            activation_note TEXT,
            linked_at TEXT NOT NULL,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id),
            FOREIGN KEY (opportunity_id) REFERENCES partner_opportunities(opportunity_id)
        );

        CREATE TABLE IF NOT EXISTS opportunity_collections (
            opportunity_id TEXT PRIMARY KEY,
            payment_status TEXT NOT NULL,
            cash_collected_inr REAL NOT NULL DEFAULT 0.0,
            settled_at TEXT,
            invoice_due_date TEXT,
            notes TEXT,
            is_simulated INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (opportunity_id) REFERENCES partner_opportunities(opportunity_id)
        );

        CREATE TABLE IF NOT EXISTS campaign_operations (
            sponsor_campaign_id TEXT PRIMARY KEY,
            budget_inr REAL NOT NULL DEFAULT 0.0,
            spend_inr REAL NOT NULL DEFAULT 0.0,
            op_status TEXT NOT NULL DEFAULT 'active',
            strategic_bet_rank INTEGER DEFAULT 99,
            is_simulated INTEGER NOT NULL DEFAULT 1,
            notes TEXT,
            FOREIGN KEY (sponsor_campaign_id) REFERENCES sponsor_campaigns(sponsor_campaign_id)
        );

        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            owner_name TEXT NOT NULL,
            brand_id TEXT,
            opportunity_id TEXT,
            sponsor_campaign_id TEXT,
            due_date TEXT,
            priority TEXT NOT NULL DEFAULT 'medium',
            status TEXT NOT NULL DEFAULT 'todo',
            created_by TEXT NOT NULL DEFAULT 'System Seed',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pending_copilot_actions (
            batch_id TEXT PRIMARY KEY,
            summary TEXT NOT NULL,
            actions_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS decision_cache (
            state_hash TEXT PRIMARY KEY,
            decision_model TEXT NOT NULL,
            decision_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_interactions_occurred ON sponsor_interactions(occurred_at);
        CREATE INDEX IF NOT EXISTS idx_interactions_brand ON sponsor_interactions(brand_id);
        CREATE INDEX IF NOT EXISTS idx_qual_brand_eff ON brand_qualification(brand_id, effective_at);
        CREATE INDEX IF NOT EXISTS idx_oh_opp_eff ON opportunity_history(opportunity_id, effective_at);
    """
    for stmt in ddl.split(";"):
        cleaned = stmt.strip()
        if cleaned:
            conn.execute(cleaned)


def _drop_all_tables(conn: sqlite3.Connection) -> None:
    tables = [
        "decision_cache",
        "pending_copilot_actions",
        "app_settings",
        "tasks",
        "campaign_operations",
        "opportunity_collections",
        "sponsor_activations",
        "opportunity_history",
        "partner_opportunities",
        "brand_qualification",
        "sponsor_interactions",
        "sponsor_campaigns",
        "sponsor_contacts",
        "brands",
        "targets",
        "event",
    ]
    for tbl in tables:
        conn.execute(f"DROP TABLE IF EXISTS {tbl};")


def seed_database(
    db_path: str | Path = DEFAULT_DB_PATH,
    excel_path: str | Path = DEFAULT_EXCEL_PATH,
    force_reset: bool = False,
) -> dict[str, int]:
    """Seed SQLite database cleanly from Sponsor Dataset.xlsx, deduplicating import retries."""
    conn = get_connection(db_path)
    in_tx = False
    try:
        if not force_reset:
            has_settings = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='app_settings'"
            ).fetchone()
            if has_settings:
                seeded = conn.execute(
                    "SELECT value FROM app_settings WHERE key='seeded_at'"
                ).fetchone()
                if seeded:
                    return {"already_seeded": 1}

        wb = openpyxl.load_workbook(str(excel_path), data_only=True)
        resolved = str(Path(db_path).resolve())

        with _MIGRATION_LOCK:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE;")
            in_tx = True
            if force_reset:
                _drop_all_tables(conn)
            _create_schema(conn)

            # 1. Event
            for r in _load_sheet_dicts(wb, "Event"):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO event
                    (event_name, display_name, city, history_start, history_end, event_starts_at, event_ends_at, timezone, currency, fictional)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["event_name"],
                        "CampusFest 2025 — Chennai Edition",
                        "Chennai",
                        _iso_date(r["history_start"]),
                        _iso_date(r["history_end"]),
                        _iso_ts(r["event_starts_at"]),
                        _iso_ts(r["event_ends_at"]),
                        r["timezone"],
                        r["currency"],
                        1 if r["fictional"] else 0,
                    ),
                )

            # 2. Targets
            for r in _load_sheet_dicts(wb, "Targets"):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO targets
                    (effective_at, qualified_brands_goal, confirmed_partnerships_goal, target_version)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        _iso_ts(r["effective_at"]),
                        int(r["qualified_brands_goal"]),
                        int(r["confirmed_partnerships_goal"]),
                        r["target_version"],
                    ),
                )

            # 3. Brands
            brands_rows = _load_sheet_dicts(wb, "Brands")
            conn.executemany(
                """
                INSERT OR IGNORE INTO brands
                (brand_id, brand_name, industry, owner_name, owner_id, created_at, is_simulated)
                VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                [
                    (
                        r["brand_id"],
                        r["brand_name"],
                        r["industry"],
                        r["owner_name"],
                        r.get("owner_id"),
                        _iso_ts(r["created_at"]),
                    )
                    for r in brands_rows
                ],
            )

            # 4. Sponsor contacts
            contacts_rows = _load_sheet_dicts(wb, "Sponsor contacts")
            conn.executemany(
                """
                INSERT OR IGNORE INTO sponsor_contacts
                (contact_id, contact_name, job_title, brand_id, brand_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["contact_id"],
                        r["contact_name"],
                        r.get("job_title"),
                        r["brand_id"],
                        r["brand_name"],
                        _iso_ts(r["created_at"]),
                    )
                    for r in contacts_rows
                ],
            )

            # 5. Sponsor campaigns (SC01-SC06 historical + SC07-SC08 planned Chennai bets)
            camp_rows = _load_sheet_dicts(wb, "Sponsor campaigns")
            conn.executemany(
                """
                INSERT OR IGNORE INTO sponsor_campaigns
                (sponsor_campaign_id, campaign_name, channel, objective, audience, owner_name, owner_id, planned_start_at, planned_end_at, created_at, is_simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                [
                    (
                        r["sponsor_campaign_id"],
                        r["campaign_name"],
                        r["channel"],
                        r.get("objective"),
                        r.get("audience"),
                        r["owner_name"],
                        r.get("owner_id"),
                        _iso_ts(r.get("planned_start_at")),
                        _iso_ts(r.get("planned_end_at")),
                        _iso_ts(r["created_at"]),
                    )
                    for r in camp_rows
                ],
            )

            chennai_campaigns = [
                (
                    "SC07",
                    "Chennai SaaS & Research Park Title Track",
                    "executive_intro",
                    "Close 2-3 high-ticket Title / Hackathon sponsorships (₹4L-₹6L)",
                    "Chennai B2B SaaS, FinTech & IITM Research Park companies",
                    "Riya Kapoor",
                    "T01",
                    "2025-03-15T09:00:00",
                    "2025-04-10T18:00:00",
                    "2025-03-15T09:00:00",
                    1,
                ),
                (
                    "SC08",
                    "EV & Auto Mobility Campus Experience",
                    "cxo_outreach",
                    "Activate Chennai EV/Auto OEMs for flagship mobility zones",
                    "Tamil Nadu EV & two-wheeler / mobility OEMs",
                    "Meera Iyer",
                    "T03",
                    "2025-03-15T09:00:00",
                    "2025-04-10T18:00:00",
                    "2025-03-15T09:00:00",
                    1,
                ),
            ]
            conn.executemany(
                """
                INSERT OR IGNORE INTO sponsor_campaigns
                (sponsor_campaign_id, campaign_name, channel, objective, audience, owner_name, owner_id, planned_start_at, planned_end_at, created_at, is_simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                chennai_campaigns,
            )

            # 6. Sponsor interactions (deduplicated by interaction_id)
            inter_rows = _load_sheet_dicts(wb, "Sponsor interactions")
            conn.executemany(
                """
                INSERT OR IGNORE INTO sponsor_interactions
                (interaction_id, attempt_id, origin_interaction_id, brand_id, brand_name, contact_id, contact_name,
                 sponsor_campaign_id, campaign_name, channel, event_type, outcome, summary, occurred_at, owner_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["interaction_id"],
                        r.get("attempt_id"),
                        r.get("origin_interaction_id"),
                        r["brand_id"],
                        r["brand_name"],
                        r.get("contact_id"),
                        r.get("contact_name"),
                        r["sponsor_campaign_id"],
                        r.get("campaign_name"),
                        r.get("channel"),
                        r["event_type"],
                        r.get("outcome"),
                        r.get("summary"),
                        _iso_ts(r["occurred_at"]),
                        r.get("owner_id"),
                    )
                    for r in inter_rows
                ],
            )

            # 7. Brand qualification (deduplicated by history_id)
            qual_rows = _load_sheet_dicts(wb, "Brand qualification")
            conn.executemany(
                """
                INSERT OR IGNORE INTO brand_qualification
                (history_id, brand_id, brand_name, qualification_status, reason, sponsor_campaign_id, source_campaign_name, effective_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["history_id"],
                        r["brand_id"],
                        r["brand_name"],
                        r["qualification_status"],
                        r.get("reason"),
                        r.get("sponsor_campaign_id"),
                        r.get("source_campaign_name"),
                        _iso_ts(r["effective_at"]),
                    )
                    for r in qual_rows
                ],
            )

            # 8. Partner opportunities
            opp_rows = _load_sheet_dicts(wb, "Partner opportunities")
            conn.executemany(
                """
                INSERT OR IGNORE INTO partner_opportunities
                (opportunity_id, opportunity_name, brand_id, brand_name, primary_contact_id, primary_contact_name,
                 sponsor_campaign_id, originating_campaign_name, support_type, created_at, is_simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                [
                    (
                        r["opportunity_id"],
                        r["opportunity_name"],
                        r["brand_id"],
                        r["brand_name"],
                        r.get("primary_contact_id"),
                        r.get("primary_contact_name"),
                        r["sponsor_campaign_id"],
                        r.get("originating_campaign_name"),
                        r["support_type"],
                        _iso_ts(r["created_at"]),
                    )
                    for r in opp_rows
                ],
            )

            # 9. Opportunity history (deduplicated by history_id)
            oh_rows = _load_sheet_dicts(wb, "Opportunity history")
            conn.executemany(
                """
                INSERT OR IGNORE INTO opportunity_history
                (history_id, opportunity_id, opportunity_name, brand_id, brand_name, stage,
                 proposed_value_inr, confirmed_value_inr, owner_name, owner_id, effective_at, is_simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                [
                    (
                        r["history_id"],
                        r["opportunity_id"],
                        r["opportunity_name"],
                        r["brand_id"],
                        r["brand_name"],
                        r["stage"],
                        float(r["proposed_value_inr"] or 0.0),
                        float(r["confirmed_value_inr"] or 0.0),
                        r["owner_name"],
                        r.get("owner_id"),
                        _iso_ts(r["effective_at"]),
                    )
                    for r in oh_rows
                ],
            )

            # 10. Sponsor activations
            act_rows = _load_sheet_dicts(wb, "Sponsor activations")
            conn.executemany(
                """
                INSERT OR IGNORE INTO sponsor_activations
                (activation_id, brand_id, brand_name, opportunity_id, opportunity_name,
                 attendee_campaign_id, attendee_campaign_name, activation_note, linked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["activation_id"],
                        r["brand_id"],
                        r["brand_name"],
                        r["opportunity_id"],
                        r["opportunity_name"],
                        r.get("attendee_campaign_id"),
                        r.get("attendee_campaign_name"),
                        r.get("activation_note"),
                        _iso_ts(r["linked_at"]),
                    )
                    for r in act_rows
                ],
            )

            # 11. Operational Collection Ledger (simulated operational data)
            latest_opps = conn.execute(
                """
                SELECT oh.opportunity_id, oh.stage, oh.confirmed_value_inr, oh.effective_at, po.support_type
                FROM opportunity_history oh
                JOIN partner_opportunities po ON po.opportunity_id = oh.opportunity_id
                WHERE oh.effective_at = (
                    SELECT MAX(oh2.effective_at) FROM opportunity_history oh2 WHERE oh2.opportunity_id = oh.opportunity_id
                )
                """
            ).fetchall()

            collection_rows: list[tuple[Any, ...]] = []
            for row in latest_opps:
                if row["stage"] != "partner_confirmed":
                    continue
                if row["support_type"] == "in_kind":
                    collection_rows.append(
                        (
                            row["opportunity_id"],
                            "in_kind_barter",
                            0.0,
                            None,
                            None,
                            "In-kind sponsorship (barter/merchandise); ₹0 collectible cash.",
                            1,
                        )
                    )
                    continue

                eff_date = row["effective_at"][:10]
                if eff_date <= "2025-03-16":
                    settled_ts = _add_days_iso(row["effective_at"], 12)
                    due_date = _add_days_iso(row["effective_at"], 10)[:10]
                    collection_rows.append(
                        (
                            row["opportunity_id"],
                            "collected",
                            float(row["confirmed_value_inr"]),
                            settled_ts,
                            due_date,
                            "Simulated operational receipt: NEFT settled 12 days post-confirmation.",
                            1,
                        )
                    )
                elif eff_date <= "2025-03-28":
                    collection_rows.append(
                        (
                            row["opportunity_id"],
                            "invoiced",
                            0.0,
                            None,
                            "2025-04-08",
                            "Invoice sent; awaiting finance wire before Apr 12 cutoff.",
                            1,
                        )
                    )
                else:
                    collection_rows.append(
                        (
                            row["opportunity_id"],
                            "not_invoiced",
                            0.0,
                            None,
                            "2025-04-09",
                            "Recently confirmed; GST invoice & advance payment reminder pending.",
                            1,
                        )
                    )

            conn.executemany(
                """
                INSERT OR REPLACE INTO opportunity_collections
                (opportunity_id, payment_status, cash_collected_inr, settled_at, invoice_due_date, notes, is_simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                collection_rows,
            )

            # 12. Campaign Operations (budgets, spend, status, strategic rank)
            camp_ops = [
                ("SC01", 15000.0, 12000.0, "stop_recommended", 5, 1, "High outreach volume (91 brands), 0 confirmed deals; freeze cold blasts."),
                ("SC02", 20000.0, 11000.0, "scale", 1, 1, "Highest historical conversion (8/9 opps confirmed). Double down via IITM alumni."),
                ("SC03", 25000.0, 18000.0, "active", 3, 1, "Mid-funnel LinkedIn pipeline; push 5 stalled negotiating/proposal deals to close."),
                ("SC04", 10000.0, 6000.0, "active", 2, 1, "100% opp-to-confirm conversion on inbound interest forms; ensure fast SLA."),
                ("SC05", 30000.0, 18000.0, "scale", 4, 1, "9/9 opps confirmed via creator links; bundle Chennai campus activation booths."),
                ("SC06", 10000.0, 8000.0, "stop_recommended", 6, 1, "0 confirmed deals; shift rep hours to Tier 2 closing & Tier 3 qualified brands."),
                ("SC07", 40000.0, 0.0, "planned", 1, 1, "Chennai Stretch Bet: pitch ₹4L-₹6L Title & Hackathon tracks to SaaS/Research Park."),
                ("SC08", 35000.0, 0.0, "planned", 2, 1, "Chennai Bet: EV & Auto OEM flagship mobility experience stalls."),
            ]
            conn.executemany(
                """
                INSERT OR REPLACE INTO campaign_operations
                (sponsor_campaign_id, budget_inr, spend_inr, op_status, strategic_bet_rank, is_simulated, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                camp_ops,
            )

            # 13. Starter Execution Tasks
            starter_tasks = [
                (
                    "TSK-001",
                    "Collect ₹1.50L invoice from Mosaic Mobility (O004)",
                    "Confirmed Apr 2 via Partner Interest Form; issue GST invoice and offer prime Chennai entrance zone for wire before Apr 8.",
                    "Riya Kapoor",
                    "A003",
                    "O004",
                    "SC04",
                    "2025-04-06",
                    "high",
                    "in_progress",
                    "Growth Strategy Seed",
                    "2025-04-03T09:00:00",
                ),
                (
                    "TSK-002",
                    "Issue & follow up invoice for Bramble Living (₹1.05L) and Bramble Active (₹1.25L)",
                    "Both confirmed cash deals lack settled bank receipt; lock advance wire before festival week.",
                    "Nisha Rao",
                    "A020",
                    "O021",
                    "SC04",
                    "2025-04-07",
                    "high",
                    "todo",
                    "Growth Strategy Seed",
                    "2025-04-03T09:05:00",
                ),
                (
                    "TSK-003",
                    "Close Evergreen Collective (₹1.35L) & Evergreen Studio (₹1.35L) in negotiating",
                    "Two highest-value negotiating deals stuck since Feb/Mar; route through alumni warm intro or offer hackathon naming hook.",
                    "Riya Kapoor",
                    "A053",
                    "O054",
                    "SC01",
                    "2025-04-07",
                    "high",
                    "todo",
                    "Growth Strategy Seed",
                    "2025-04-03T09:10:00",
                ),
                (
                    "TSK-004",
                    "Handoff 18 unpitched qualified brands from Kabir to closing team",
                    "18 brands marked qualified in Brand Qualification have zero partner opportunities created; assign 6 each to Riya, Nisha, and Meera.",
                    "Kabir Shah",
                    None,
                    None,
                    "SC05",
                    "2025-04-05",
                    "high",
                    "todo",
                    "Growth Strategy Seed",
                    "2025-04-03T09:15:00",
                ),
                (
                    "TSK-005",
                    "Pitch Creator-Bundled Campus Booth to Consumer & F&B Tier-2 deals",
                    "Combine SC05 creator shoutouts with Chennai student sampling zones to close stalled proposal_sent brands.",
                    "Meera Iyer",
                    "A048",
                    "O049",
                    "SC05",
                    "2025-04-08",
                    "medium",
                    "todo",
                    "Growth Strategy Seed",
                    "2025-04-03T09:20:00",
                ),
                (
                    "TSK-006",
                    "Pause cold outreach on SC01 (Brand Discovery Email) & SC06 (Past Revival)",
                    "91 brands touched on SC01 for ₹0 confirmed cash; stop cold email volume and reallocate rep hours to Tier 1-3.",
                    "Kabir Shah",
                    None,
                    None,
                    "SC01",
                    "2025-04-04",
                    "medium",
                    "todo",
                    "Growth Strategy Seed",
                    "2025-04-03T09:25:00",
                ),
            ]
            conn.executemany(
                """
                INSERT OR IGNORE INTO tasks
                (task_id, title, description, owner_name, brand_id, opportunity_id, sponsor_campaign_id, due_date, priority, status, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                starter_tasks,
            )

            # 14. Default App Settings
            settings = [
                ("active_zone", "zone2"),
                ("custom_target_inr", "3150000"),
                ("as_of_date", "2025-04-03"),
                ("event_date", "2025-04-12"),
                ("default_model", "gemini-3.5-flash-lite"),
                ("migration_flash_default_v1", "1"),
                ("mutation_seq", "1"),
                ("seeded_at", dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
            ]
            conn.executemany(
                "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                settings,
            )
            conn.execute("COMMIT;")
            in_tx = False
        _MIGRATED_PATHS.add(resolved)

        counts = {
            "brands": conn.execute("SELECT COUNT(*) FROM brands").fetchone()[0],
            "contacts": conn.execute("SELECT COUNT(*) FROM sponsor_contacts").fetchone()[0],
            "campaigns": conn.execute("SELECT COUNT(*) FROM sponsor_campaigns").fetchone()[0],
            "interactions": conn.execute("SELECT COUNT(*) FROM sponsor_interactions").fetchone()[0],
            "qualifications": conn.execute("SELECT COUNT(*) FROM brand_qualification").fetchone()[0],
            "opportunities": conn.execute("SELECT COUNT(*) FROM partner_opportunities").fetchone()[0],
            "opportunity_history": conn.execute("SELECT COUNT(*) FROM opportunity_history").fetchone()[0],
            "collections": conn.execute("SELECT COUNT(*) FROM opportunity_collections").fetchone()[0],
            "tasks": conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],
        }
        return counts
    except Exception:
        if in_tx:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    summary = seed_database(force_reset=True)
    print("Seeded DB:", summary)
