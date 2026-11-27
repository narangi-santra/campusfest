from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import socket
import sqlite3
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from analytics import build_growth_snapshot, get_brand_detail
from db import bump_mutation_seq

PROJECT_ENV_PATH = Path(__file__).resolve().parent / ".env"
HOME_ENV_PATH = Path.home() / ".env"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_DECISION_MODEL = "gemini-3.1-flash-lite"
ROTATION_POOL = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-4-hydrogen",
]

SYSTEM_INSTRUCTION = """You are the Sponsorship Growth Copilot for CampusFest 2025 (Chennai Edition), embedded inside the team's live Growth Center.
Your job is to help coordinators (Riya Kapoor, Kabir Shah, Nisha Rao, Meera Iyer, and Festival Lead) maximize collectible sponsorship cash before the festival cutoff (Apr 12, 2025).

STRICT GROUNDING & HONESTY RULES:
1. ALWAYS call tools to inspect live data before stating metrics, counts, deal values, or campaign stats. Never invent numbers.
2. Distinguish SOURCED DATASET FACTS (historical brands, interactions, qualifications, opportunity stages, confirmed_value_inr, Sponsor activations) from SIMULATED / OPERATIONAL GROWTH CENTER DATA (cash_collected_inr bank receipts, EV probabilities, campaign budgets/spend, Chennai SC07/SC08 tracks).
3. Respect key dataset guardrails:
   - In-kind sponsorships contribute ₹0 toward cash collected (4 confirmed deals = ₹2.4L are in_kind).
   - confirmed_value_inr in historical records is reported partnership commitment, NOT proof of bank receipt.
   - Sponsor activations (Beardo, Mosaic Mobility, Maple Devices) only record observational associations with attendee campaigns; there is ZERO causal evidence of attendee uplift or ROI. If asked about attendee uplift or missing fields (like brand revenue or unrecorded bank statements), explicitly state what the data cannot answer.
   - Campaign attribution is observational, and a positive reply alone does not equal brand qualification or a confirmed deal.
4. Connect insights to the Ambition Zone Feasibility Tracker and days_left:
   - Zone 1 Floor: ₹18.0L | Zone 2 Base: ₹31.5L | Zone 3 Chennai Stretch: ₹52.0L.
   - When remaining days make Zone 3 (or Zone 2) unachievable, advise pivoting to the realistic zone and locking fast-wire cash.
5. Whenever you recommend concrete operational next steps (creating tasks, pausing/scaling campaigns, switching target zone, opening an opportunity for a qualified brand, or marking an invoice sent), call `propose_execution_actions` so the user gets a 1-click confirmation card—never claim an edit happened until the user confirms it.
6. When the user asks what decisions or next steps to take, how to reach their target given remaining days, or what to scale/change/stop, ALWAYS call `consult_gemini_decision_model` first to get Stage-1 strategic decisions, then present a clear Flash response (and call `propose_execution_actions` when tasks or zone pivots should be queued).
7. Keep answers crisp, structured, scannable, and concise (bullet points + INR formatted clearly like ₹13.25L or ₹1,35,000)."""

FUNCTION_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "consult_gemini_decision_model",
        "description": "Run the Stage-1 Gemini Decision Model to evaluate time remaining (days_left), active cash target, Ambition Zone feasibility, campaign ROI, and pipeline bottlenecks, returning structured Scale / Change / Stop decisions and ranked next steps.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {
                    "type": "STRING",
                    "description": "Optional decision question or constraint focus.",
                }
            },
        },
    },
    {
        "name": "get_growth_overview",
        "description": "Fetch live Growth Center KPIs, as_of_date, days_left to festival, Ambition Zone feasibility predictions, Tier 1-5 summary, and coordinator workloads.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "focus": {
                    "type": "STRING",
                    "description": "Optional focus area such as 'ambition', 'kpis', 'owners', or 'all'.",
                }
            },
        },
    },
    {
        "name": "query_partners_and_deals",
        "description": "Search and rank brands/opportunities by risk-adjusted expected collectible cash (ev_cash_inr). Filter by tier, stage, campaign_id, owner_name, industry, support_type, or search_query.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "tier": {
                    "type": "STRING",
                    "description": "Optional subclass filter: tier_1_lockin, tier_2_sprint, tier_3_untapped, tier_4_early, tier_5_stop.",
                },
                "stage": {
                    "type": "STRING",
                    "description": "Optional stage filter: partner_confirmed, negotiating, proposal_sent, contacted, prospecting, lost, withdrawn, no_opp_qualified, no_opp_engaged.",
                },
                "campaign_id": {
                    "type": "STRING",
                    "description": "Optional campaign ID e.g. SC01, SC02, SC03, SC04, SC05, SC06.",
                },
                "owner_name": {
                    "type": "STRING",
                    "description": "Optional coordinator name e.g. Riya Kapoor, Kabir Shah, Nisha Rao, Meera Iyer.",
                },
                "industry": {
                    "type": "STRING",
                    "description": "Optional industry filter e.g. Mobility, Consumer products, Food and beverage, Education, Media.",
                },
                "support_type": {
                    "type": "STRING",
                    "description": "Optional support type: cash or in_kind.",
                },
                "search_query": {
                    "type": "STRING",
                    "description": "Optional substring match on brand_name or opportunity_name.",
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "Max records to return (default 15, max 40).",
                },
            },
        },
    },
    {
        "name": "analyze_campaigns_and_bottlenecks",
        "description": "Analyze conversion funnels across all campaigns (SC01-SC08), budget vs spend, cash vs in-kind, and top pipeline bottlenecks including unpitched qualified brands and stalled cold deals.",
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "inspect_brand_detail_and_uncertainty",
        "description": "Inspect full interaction timeline, qualification history, opportunity stages, collection status, sponsor activations, and explicit data limitations for a specific brand.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "brand_name": {
                    "type": "STRING",
                    "description": "Brand name or brand_id to inspect (e.g. Beardo, Mosaic Mobility, Evergreen Collective).",
                }
            },
            "required": ["brand_name"],
        },
    },
    {
        "name": "propose_execution_actions",
        "description": "Propose trackable operational actions in the Growth Center for 1-click user confirmation. Does NOT mutate data until the coordinator clicks Approve.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "summary": {
                    "type": "STRING",
                    "description": "Short summary of why these actions are recommended.",
                },
                "actions": {
                    "type": "ARRAY",
                    "description": "List of proposed actions.",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "action_type": {
                                "type": "STRING",
                                "description": "One of: create_task, update_campaign_status, switch_ambition_zone, create_opportunity_from_brand, mark_invoice_sent.",
                            },
                            "title": {
                                "type": "STRING",
                                "description": "Readable title for task or action card.",
                            },
                            "owner_name": {
                                "type": "STRING",
                                "description": "Assigned coordinator name.",
                            },
                            "brand_id": {
                                "type": "STRING",
                                "description": "Optional brand_id (e.g. A053).",
                            },
                            "opportunity_id": {
                                "type": "STRING",
                                "description": "Optional opportunity_id (e.g. O004).",
                            },
                            "sponsor_campaign_id": {
                                "type": "STRING",
                                "description": "Optional campaign_id (e.g. SC01, SC02, SC07).",
                            },
                            "due_date": {
                                "type": "STRING",
                                "description": "Optional YYYY-MM-DD deadline.",
                            },
                            "priority": {
                                "type": "STRING",
                                "description": "high, medium, or low.",
                            },
                            "target_zone": {
                                "type": "STRING",
                                "description": "For switch_ambition_zone: zone1, zone2, or zone3.",
                            },
                            "op_status": {
                                "type": "STRING",
                                "description": "For update_campaign_status: scale, active, paused, stop_recommended.",
                            },
                            "proposed_value_inr": {
                                "type": "NUMBER",
                                "description": "For create_opportunity_from_brand: INR value.",
                            },
                        },
                        "required": ["action_type", "title"],
                    },
                },
            },
            "required": ["summary", "actions"],
        },
    },
]


def _read_key_from_env_file(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned
    except OSError:
        return None
    return None


def resolve_gemini_api_key(header_key: str | None = None) -> tuple[str | None, str]:
    """Resolve Gemini API key cleanly from request header, process environment, or .env files."""
    if header_key and header_key.strip():
        return header_key.strip(), "header"
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(var, "").strip()
        if val:
            return val, "environment"
    proj_key = _read_key_from_env_file(PROJECT_ENV_PATH)
    if proj_key:
        return proj_key, "project_env"
    home_key = _read_key_from_env_file(HOME_ENV_PATH)
    if home_key:
        return home_key, "home_env"
    return None, "missing"


def save_project_api_key(api_key: str, env_path: Path = PROJECT_ENV_PATH) -> None:
    """Persist GEMINI_API_KEY safely into project .env with 0600 permissions."""
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("API key cannot be empty.")
    lines: list[str] = []
    if env_path.exists():
        lines = [
            ln
            for ln in env_path.read_text(encoding="utf-8").splitlines()
            if not ln.strip().startswith("GEMINI_API_KEY=")
        ]
    lines.append(f"GEMINI_API_KEY={cleaned}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(env_path, 0o600)


def _call_gemini_rest(
    payload: dict[str, Any],
    api_key: str,
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    qkey = urllib.parse.quote(api_key.strip(), safe="")
    ctx = ssl.create_default_context()

    candidates_seq = [model] + [m for m in ROTATION_POOL if m != model]

    for idx, target_model in enumerate(candidates_seq):
        req_payload = dict(payload)
        gen_cfg = dict(payload.get("generationConfig") or {})
        gen_cfg.setdefault("thinkingConfig", {"thinkingLevel": "LOW"})
        req_payload["generationConfig"] = gen_cfg

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent?key={qkey}"
        req = urllib.request.Request(
            url,
            data=json.dumps(req_payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=18) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
                parsed["_used_model"] = target_model
                return parsed
        except urllib.error.HTTPError as err:
            body = ""
            try:
                body = err.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                body = ""
            if err.code in (429, 503) and idx < len(candidates_seq) - 1:
                time.sleep(0.4)
                continue
            if err.code in (401, 403) or (err.code == 400 and "API_KEY_INVALID" in body):
                raise RuntimeError("Gemini API authentication failed. Check your GEMINI_API_KEY.")
            if err.code == 429:
                raise RuntimeError("All Flash/Hydrogen models hit quota limits (HTTP 429). Retry in a minute.")
            if err.code == 503:
                raise RuntimeError("Gemini API is temporarily experiencing high demand (HTTP 503). Please retry.")
            raise RuntimeError(f"Gemini API returned HTTP {err.code}: {body}")
        except (TimeoutError, socket.timeout):
            if idx < len(candidates_seq) - 1:
                time.sleep(0.3)
                continue
            raise RuntimeError("Gemini API timed out across all models.")
        except urllib.error.URLError as err:
            if "timed out" in str(err.reason).lower() and idx < len(candidates_seq) - 1:
                time.sleep(0.3)
                continue
            raise RuntimeError(f"Network error reaching Gemini API: {err.reason}")

    raise RuntimeError("Gemini API request failed across all models.")


def _extract_json_block(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return json.loads(cleaned)


def run_decision_model(
    conn: sqlite3.Connection,
    snap: dict[str, Any],
    api_key: str,
    caller: Callable[[dict[str, Any], str, str], dict[str, Any]],
    decision_model: str = DEFAULT_DECISION_MODEL,
    question: str = "",
) -> dict[str, Any]:
    """Stage-1 Gemini Decision Engine producing structured Scale/Change/Stop & next steps with SQLite caching."""
    factors = snap["decision_factors"]
    state_tuple = (
        snap["as_of_date"],
        snap["days_left"],
        snap["ambition_tracker"]["active_zone"],
        snap["ambition_tracker"]["active_target_inr"],
        snap["kpis"]["cash_collected_inr"],
        snap["kpis"]["signed_cash_inr"],
        snap["kpis"]["confirmed_cash_count"],
        snap["kpis"]["open_cash_proposed_inr"],
        snap["kpis"]["qualified_without_opportunity"],
        len(snap["tasks"]),
        snap["settings"].get("mutation_seq", "1"),
    )
    state_hash = hashlib.sha256(json.dumps(state_tuple).encode("utf-8")).hexdigest()[:24]

    cached_row = conn.execute(
        "SELECT decision_model, decision_json FROM decision_cache WHERE state_hash = ?",
        (state_hash,),
    ).fetchone()
    if cached_row:
        return {
            "decision_model": cached_row["decision_model"],
            "cached": True,
            "plan": json.loads(cached_row["decision_json"]),
            "baseline_factors": factors,
            "usage": {"promptTokenCount": 0, "candidatesTokenCount": 0, "totalTokenCount": 0},
        }

    decision_prompt = (
        "You are the Stage-1 Gemini Decision Engine for CampusFest 2025 Chennai Sponsorships. "
        "Analyze the live quantitative state below and output ONLY valid JSON with keys: "
        "target_verdict (string), recommended_zone (zone1|zone2|zone3), "
        "scale_decisions (array of strings), change_decisions (array of strings), "
        "stop_decisions (array of strings), and prioritized_next_steps (array of objects with "
        "step, owner, expected_cash_impact_inr, due_in_days, rationale). "
        f"Focus question: {question or 'Maximize pre-fest cash collected given days_left and active target.'}\n\n"
        f"LIVE STATE:\n{json.dumps(factors, ensure_ascii=False)}"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": decision_prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 2500,
            "responseMimeType": "application/json",
        },
    }

    used_dm = decision_model
    usage_meta: dict[str, int] = {"promptTokenCount": 0, "candidatesTokenCount": 0, "totalTokenCount": 0}
    plan: dict[str, Any] | None = None

    try:
        resp = caller(payload, api_key or "mock-key", decision_model)
        used_dm = str(resp.get("_used_model") or decision_model)
        raw_usage = resp.get("usageMetadata") or {}
        for k in usage_meta:
            usage_meta[k] = int(raw_usage.get(k, 0) or 0)
        parts = (resp.get("candidates") or [{}])[0].get("content", {}).get("parts") or []
        text_parts = [p["text"] for p in parts if "text" in p and not p.get("thought")]
        if text_parts:
            plan = _extract_json_block("\n".join(text_parts))
    except Exception:
        plan = None

    if not isinstance(plan, dict) or "prioritized_next_steps" not in plan:
        used_dm = f"{decision_model} (deterministic fallback)"
        plan = {
            "target_verdict": snap["ambition_tracker"]["pivot_headline"],
            "recommended_zone": factors["recommended_zone"],
            "scale_decisions": factors["scale_bets"],
            "change_decisions": factors["change_pivots"],
            "stop_decisions": factors["stop_actions"],
            "prioritized_next_steps": [
                {
                    "step": f"Follow up {d['brand_name']} ({d['stage']} / {d['payment_status']})",
                    "owner": d["owner_name"],
                    "expected_cash_impact_inr": d["ev_cash_inr"],
                    "due_in_days": 2,
                    "rationale": f"Top EV deal in {d['campaign_id']} worth ₹{d['raw_value_inr']:,.0f}",
                }
                for d in factors["top_priority_deals"][:4]
            ],
        }

    now_ts = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    if "(deterministic fallback)" not in used_dm:
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO decision_cache (state_hash, decision_model, decision_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (state_hash, used_dm, json.dumps(plan), now_ts),
            )

    return {
        "decision_model": used_dm,
        "cached": False,
        "plan": plan,
        "baseline_factors": factors,
        "usage": usage_meta,
    }


def _execute_tool(
    conn: sqlite3.Connection,
    name: str,
    args: dict[str, Any],
    as_of_date: str,
    coordinator: str,
    *,
    api_key: str = "",
    caller: Callable[[dict[str, Any], str, str], dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Execute a copilot tool against live SQLite state. Returns (result_dict, optional_pending_batch)."""
    snap = build_growth_snapshot(conn, as_of_date)

    if name == "consult_gemini_decision_model":
        dec_res = run_decision_model(
            conn,
            snap,
            api_key,
            caller or _call_gemini_rest,
            decision_model=DEFAULT_DECISION_MODEL,
            question=str(args.get("question") or ""),
        )
        return dec_res, None

    if name == "get_growth_overview":
        return (
            {
                "as_of_date": snap["as_of_date"],
                "event_date": snap["event_date"],
                "days_left": snap["days_left"],
                "target_plan": snap["target_plan"],
                "kpis": snap["kpis"],
                "ambition_tracker": snap["ambition_tracker"],
                "owners": snap["owners"],
                "open_tasks_count": sum(1 for t in snap["tasks"] if t["status"] != "done"),
            },
            None,
        )

    if name == "query_partners_and_deals":
        tier = args.get("tier")
        stage = args.get("stage")
        cid = args.get("campaign_id")
        owner = args.get("owner_name")
        industry = args.get("industry")
        support_type = args.get("support_type")
        search_q = (args.get("search_query") or "").strip().lower()
        limit = max(1, min(40, int(args.get("limit") or 15)))

        filtered = []
        for p in snap["partners"]:
            if tier and p["tier"] != tier:
                continue
            if stage and p["stage"] != stage:
                continue
            if cid and p["campaign_id"].upper() != str(cid).upper():
                continue
            if owner and owner.lower() not in (p["owner_name"] or "").lower():
                continue
            if industry and industry.lower() not in (p["industry"] or "").lower():
                continue
            if support_type and p["support_type"] != support_type:
                continue
            if search_q and (
                search_q not in (p["brand_name"] or "").lower()
                and search_q not in (p["opportunity_name"] or "").lower()
            ):
                continue
            filtered.append(p)

        total_ev = round(sum(p["ev_cash_inr"] for p in filtered), 2)
        total_raw = round(sum(p["raw_value_inr"] for p in filtered if p["support_type"] == "cash"), 2)
        return (
            {
                "as_of_date": snap["as_of_date"],
                "days_left": snap["days_left"],
                "matched_count": len(filtered),
                "matched_cash_raw_inr": total_raw,
                "matched_ev_cash_inr": total_ev,
                "records": filtered[:limit],
            },
            None,
        )

    if name == "analyze_campaigns_and_bottlenecks":
        qual_no_opp = [
            {
                "brand_id": p["brand_id"],
                "brand_name": p["brand_name"],
                "industry": p["industry"],
                "owner_name": p["owner_name"],
                "campaign_id": p["campaign_id"],
                "ev_cash_inr": p["ev_cash_inr"],
                "interaction_count": p["interaction_count"],
            }
            for p in snap["partners"]
            if p["record_type"] == "brand_only" and p["qualification_status"] == "qualified"
        ]
        stalled_sprint = [
            {
                "opportunity_id": p["opportunity_id"],
                "brand_name": p["brand_name"],
                "stage": p["stage"],
                "campaign_id": p["campaign_id"],
                "owner_name": p["owner_name"],
                "proposed_value_inr": p["proposed_value_inr"],
                "ev_cash_inr": p["ev_cash_inr"],
                "stall_days": p["stall_days"],
            }
            for p in snap["partners"]
            if p["tier"] == "tier_2_sprint"
        ]
        uncollected_confirmed = [
            {
                "opportunity_id": p["opportunity_id"],
                "brand_name": p["brand_name"],
                "confirmed_value_inr": p["confirmed_value_inr"],
                "payment_status": p["payment_status"],
                "owner_name": p["owner_name"],
                "invoice_due_date": p["invoice_due_date"],
            }
            for p in snap["partners"]
            if p["tier"] == "tier_1_lockin" and p["payment_status"] != "collected"
        ]
        return (
            {
                "as_of_date": snap["as_of_date"],
                "days_left": snap["days_left"],
                "campaigns": snap["campaigns"],
                "bottlenecks": {
                    "qualified_without_opportunity_count": len(qual_no_opp),
                    "qualified_without_opportunity_sample": qual_no_opp[:12],
                    "tier2_sprint_deals_count": len(stalled_sprint),
                    "tier2_sprint_deals": stalled_sprint,
                    "uncollected_confirmed_cash_count": len(uncollected_confirmed),
                    "uncollected_confirmed_cash": uncollected_confirmed,
                    "activations_observational_only": snap["activations"],
                },
            },
            None,
        )

    if name == "inspect_brand_detail_and_uncertainty":
        detail = get_brand_detail(conn, str(args.get("brand_name") or ""), as_of_date)
        return detail, None

    if name == "propose_execution_actions":
        batch_id = f"ACT-{uuid.uuid4().hex[:6].upper()}"
        summary = str(args.get("summary") or "Proposed Growth Center updates")
        actions = args.get("actions") or []
        now_ts = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with conn:
            conn.execute(
                """
                INSERT INTO pending_copilot_actions (batch_id, summary, actions_json, status, created_at)
                VALUES (?, ?, ?, 'pending', ?)
                """,
                (batch_id, summary, json.dumps(actions), now_ts),
            )
        batch_obj = {
            "batch_id": batch_id,
            "summary": summary,
            "actions": actions,
            "status": "pending",
            "created_at": now_ts,
        }
        return (
            {
                "status": "awaiting_user_confirmation",
                "batch_id": batch_id,
                "summary": summary,
                "action_count": len(actions),
                "message": "Action proposal queued for 1-click user confirmation in the UI.",
            },
            batch_obj,
        )

    return {"error": f"Unknown tool: {name}"}, None


def run_copilot_turn(
    conn: sqlite3.Connection,
    *,
    message: str,
    history: list[dict[str, str]] | None = None,
    as_of_date: str | None = None,
    coordinator: str = "Festival Lead",
    header_api_key: str | None = None,
    model: str = DEFAULT_MODEL,
    gemini_caller: Callable[[dict[str, Any], str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run a grounded gemini-4-hydrogen conversation turn with live SQLite tool calling."""
    snap = build_growth_snapshot(conn, as_of_date)
    eff_date = snap["as_of_date"]

    api_key, key_source = resolve_gemini_api_key(header_api_key)
    caller = gemini_caller or _call_gemini_rest

    if gemini_caller is None and not api_key:
        return {
            "ok": False,
            "needs_api_key": True,
            "model": model,
            "reply": (
                "No Gemini API key is configured yet. Click the **API Key** button in the top bar "
                "(or paste your key in Settings) to connect `gemini-4-hydrogen`."
            ),
            "used_tools": [],
            "pending_batch": None,
            "usage": {"promptTokenCount": 0, "candidatesTokenCount": 0, "totalTokenCount": 0},
        }

    # Build initial Gemini contents from clean chat history + live context header
    contents: list[dict[str, Any]] = []
    for turn in (history or [])[-8:]:
        role = "model" if turn.get("role") == "assistant" else "user"
        text = str(turn.get("content") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})

    context_prefix = (
        f"[Active Coordinator: {coordinator} | Snapshot Date: {eff_date} | "
        f"Days Left to Apr 12 Festival: {snap['days_left']} | Active Zone: {snap['ambition_tracker']['active_zone']} "
        f"(₹{snap['ambition_tracker']['active_target_inr']:,.0f})]\n\n"
    )
    contents.append({"role": "user", "parts": [{"text": context_prefix + message.strip()}]})

    used_tools: list[str] = []
    pending_batch: dict[str, Any] | None = None
    total_usage = {"promptTokenCount": 0, "candidatesTokenCount": 0, "totalTokenCount": 0}
    actual_model_used = model
    decision_model_used: str | None = None

    for _ in range(5):
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": contents,
            "tools": [{"functionDeclarations": FUNCTION_DECLARATIONS}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 2048,
            },
        }
        try:
            resp = caller(payload, api_key or "mock-key", model)
        except Exception as exc:
            err_msg = str(exc)
            return {
                "ok": False,
                "needs_api_key": (
                    "401" in err_msg
                    or "403" in err_msg
                    or "authentication" in err_msg.lower()
                    or "API_KEY_INVALID" in err_msg
                ),
                "model": actual_model_used,
                "decision_model": decision_model_used,
                "reply": f"Gemini Copilot request failed: {exc}",
                "used_tools": used_tools,
                "pending_batch": pending_batch,
                "usage": total_usage,
            }

        if resp.get("_used_model"):
            actual_model_used = str(resp["_used_model"])

        usage_meta = resp.get("usageMetadata") or {}
        for k in total_usage:
            total_usage[k] += int(usage_meta.get(k, 0) or 0)

        candidates = resp.get("candidates") or []
        if not candidates:
            return {
                "ok": False,
                "needs_api_key": False,
                "model": actual_model_used,
                "decision_model": decision_model_used,
                "reply": "Model returned no response candidates.",
                "used_tools": used_tools,
                "pending_batch": pending_batch,
                "usage": total_usage,
            }

        model_content = candidates[0].get("content") or {}
        parts = model_content.get("parts") or []
        function_calls = [p["functionCall"] for p in parts if "functionCall" in p]

        if not function_calls:
            text_parts = [p["text"] for p in parts if "text" in p and not p.get("thought")]
            if not text_parts:
                text_parts = [p["text"] for p in parts if "text" in p]
            reply_text = "\n".join(text_parts).strip() or "No text response produced."
            return {
                "ok": True,
                "needs_api_key": False,
                "key_source": key_source,
                "model": actual_model_used,
                "decision_model": decision_model_used,
                "reply": reply_text,
                "used_tools": used_tools,
                "pending_batch": pending_batch,
                "usage": total_usage,
            }

        # Preserve model_content verbatim (critical for Gemini 4 thoughtSignature!)
        contents.append(model_content)

        response_parts: list[dict[str, Any]] = []
        for fc in function_calls:
            fname = fc["name"]
            fargs = fc.get("args") or {}
            used_tools.append(fname)
            tool_res, maybe_batch = _execute_tool(
                conn,
                fname,
                fargs,
                eff_date,
                coordinator,
                api_key=api_key or "mock-key",
                caller=caller,
            )
            if fname == "consult_gemini_decision_model":
                decision_model_used = str(tool_res.get("decision_model") or DEFAULT_DECISION_MODEL)
                dm_usage = tool_res.get("usage") or {}
                for k in total_usage:
                    total_usage[k] += int(dm_usage.get(k, 0) or 0)
            if maybe_batch:
                pending_batch = maybe_batch
            response_parts.append(
                {
                    "functionResponse": {
                        "name": fname,
                        "response": {"result": tool_res},
                    }
                }
            )
        contents.append({"role": "user", "parts": response_parts})

    return {
        "ok": True,
        "needs_api_key": False,
        "model": actual_model_used,
        "decision_model": decision_model_used,
        "reply": "Completed analysis steps; please refine your follow-up question.",
        "used_tools": used_tools,
        "pending_batch": pending_batch,
        "usage": total_usage,
    }


def apply_pending_action_batch(
    conn: sqlite3.Connection,
    *,
    batch_id: str,
    decision: str,
    actor_name: str = "Coordinator",
    as_of_date: str | None = None,
    amended_actions: list[dict[str, Any]] | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Apply, save amendments for, or dismiss a pending copilot action batch."""
    row = conn.execute(
        "SELECT * FROM pending_copilot_actions WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"Action batch '{batch_id}' not found.")
    if row["status"] != "pending":
        raise ValueError(f"Action batch '{batch_id}' is already '{row['status']}'.")

    if decision == "dismiss":
        with conn:
            conn.execute(
                "UPDATE pending_copilot_actions SET status = 'dismissed' WHERE batch_id = ?",
                (batch_id,),
            )
        return {"ok": True, "batch_id": batch_id, "decision": "dismissed", "applied_count": 0, "results": []}

    if decision == "save":
        if amended_actions is None:
            raise ValueError("actions list is required when saving amendments.")
        new_summary = str(summary if summary is not None else row["summary"])
        with conn:
            conn.execute(
                "UPDATE pending_copilot_actions SET actions_json = ?, summary = ? WHERE batch_id = ?",
                (json.dumps(amended_actions), new_summary, batch_id),
            )
            bump_mutation_seq(conn)
        return {
            "ok": True,
            "batch_id": batch_id,
            "decision": "saved",
            "applied_count": 0,
            "results": ["Saved amendments for later review."],
        }

    if decision != "confirm":
        raise ValueError("Decision must be 'confirm', 'save', or 'dismiss'.")

    settings_as_of = conn.execute("SELECT value FROM app_settings WHERE key='as_of_date'").fetchone()
    eff_date = (as_of_date or (settings_as_of["value"] if settings_as_of else "2025-04-03"))[:10]
    eff_ts = f"{eff_date}T12:00:00"
    actions = amended_actions if amended_actions is not None else json.loads(row["actions_json"])
    if amended_actions is not None:
        new_summary = str(summary if summary is not None else row["summary"])
        with conn:
            conn.execute(
                "UPDATE pending_copilot_actions SET actions_json = ?, summary = ? WHERE batch_id = ?",
                (json.dumps(amended_actions), new_summary, batch_id),
            )
    results: list[str] = []

    with conn:
        for act in actions:
            atype = act.get("action_type")
            if atype == "create_task":
                tid = f"TSK-{uuid.uuid4().hex[:6].upper()}"
                conn.execute(
                    """
                    INSERT INTO tasks
                    (task_id, title, description, owner_name, brand_id, opportunity_id, sponsor_campaign_id, due_date, priority, status, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'todo', ?, ?)
                    """,
                    (
                        tid,
                        act.get("title") or "Follow-up task",
                        f"Created from Hydrogen Copilot recommendation ({batch_id}).",
                        act.get("owner_name") or actor_name,
                        act.get("brand_id"),
                        act.get("opportunity_id"),
                        act.get("sponsor_campaign_id"),
                        act.get("due_date") or eff_date,
                        act.get("priority") or "high",
                        f"Hydrogen Copilot ({actor_name})",
                        eff_ts,
                    ),
                )
                results.append(f"Created task {tid}: {act.get('title')}")

            elif atype == "update_campaign_status":
                cid = act.get("sponsor_campaign_id")
                op_status = act.get("op_status") or "paused"
                if cid:
                    conn.execute(
                        "UPDATE campaign_operations SET op_status = ? WHERE sponsor_campaign_id = ?",
                        (op_status, cid),
                    )
                    results.append(f"Updated campaign {cid} status to {op_status}")

            elif atype == "switch_ambition_zone":
                tz = act.get("target_zone") or "zone2"
                conn.execute(
                    "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('active_zone', ?)",
                    (tz,),
                )
                results.append(f"Switched active ambition zone to {tz}")

            elif atype == "mark_invoice_sent":
                oid = act.get("opportunity_id")
                if oid:
                    conn.execute(
                        """
                        INSERT INTO opportunity_collections (opportunity_id, payment_status, cash_collected_inr, settled_at, invoice_due_date, notes, is_simulated)
                        VALUES (?, 'invoiced', 0.0, NULL, '2025-04-08', 'Invoice marked sent via Copilot.', 0)
                        ON CONFLICT(opportunity_id) DO UPDATE SET payment_status = 'invoiced', cash_collected_inr = 0.0, settled_at = NULL, is_simulated = 0
                        """,
                        (oid,),
                    )
                    results.append(f"Marked invoice sent for {oid}")

            elif atype == "create_opportunity_from_brand":
                bid = act.get("brand_id")
                if bid:
                    brand = conn.execute("SELECT * FROM brands WHERE brand_id = ?", (bid,)).fetchone()
                    if brand:
                        oid = f"O{uuid.uuid4().hex[:4].upper()}"
                        hid = f"OH{uuid.uuid4().hex[:6].upper()}"
                        val = float(act.get("proposed_value_inr") or 80000.0)
                        owner = act.get("owner_name") or brand["owner_name"]
                        cid = act.get("sponsor_campaign_id") or "SC05"
                        camp = conn.execute(
                            "SELECT campaign_name FROM sponsor_campaigns WHERE sponsor_campaign_id = ?",
                            (cid,),
                        ).fetchone()
                        cname = camp["campaign_name"] if camp else cid
                        opp_name = f"{brand['brand_name']} festival partnership"
                        conn.execute(
                            """
                            INSERT INTO partner_opportunities
                            (opportunity_id, opportunity_name, brand_id, brand_name, sponsor_campaign_id, originating_campaign_name, support_type, created_at, is_simulated)
                            VALUES (?, ?, ?, ?, ?, ?, 'cash', ?, 1)
                            """,
                            (oid, opp_name, bid, brand["brand_name"], cid, cname, eff_ts),
                        )
                        conn.execute(
                            """
                            INSERT INTO opportunity_history
                            (history_id, opportunity_id, opportunity_name, brand_id, brand_name, stage, proposed_value_inr, confirmed_value_inr, owner_name, effective_at, is_simulated)
                            VALUES (?, ?, ?, ?, ?, 'proposal_sent', ?, 0.0, ?, ?, 1)
                            """,
                            (hid, oid, opp_name, bid, brand["brand_name"], val, owner, eff_ts),
                        )
                        results.append(f"Opened proposal {oid} for {brand['brand_name']} (₹{val:,.0f})")

        conn.execute(
            "UPDATE pending_copilot_actions SET status = 'applied' WHERE batch_id = ?",
            (batch_id,),
        )
        bump_mutation_seq(conn)

    return {
        "ok": True,
        "batch_id": batch_id,
        "decision": "confirmed",
        "applied_count": len(results),
        "results": results,
    }
