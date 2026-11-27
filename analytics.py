from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections import defaultdict
from typing import Any

ZONES: list[dict[str, Any]] = [
    {
        "id": "zone1",
        "label": "Zone 1: Committed Floor",
        "short_label": "Zone 1 Floor",
        "target_inr": 1800000.0,
        "summary": "Lock in bank receipts from confirmed cash partners before cutoff.",
    },
    {
        "id": "zone2",
        "label": "Zone 2: Realistic Base",
        "short_label": "Zone 2 Base",
        "target_inr": 3150000.0,
        "summary": "Collect Tier 1 + close negotiating/proposal deals + pitch 18 qualified brands.",
    },
    {
        "id": "zone3",
        "label": "Zone 3: Chennai Stretch",
        "short_label": "Zone 3 Stretch",
        "target_inr": 5200000.0,
        "summary": "Base + 2-3 Chennai SaaS/EV Title tracks (₹4L-₹6L) + scale warm & creator intros.",
    },
]

WARM_CAMPAIGNS = {"SC02", "SC04", "SC05", "SC07", "SC08"}
COLD_CAMPAIGNS = {"SC01", "SC03", "SC06"}

STAGE_BASE_PROB: dict[str, float] = {
    "partner_confirmed": 1.0,
    "negotiating": 0.62,
    "proposal_sent": 0.38,
    "contacted": 0.18,
    "prospecting": 0.10,
    "lost": 0.0,
    "withdrawn": 0.0,
}

TIER_META: dict[str, dict[str, Any]] = {
    "tier_1_lockin": {"order": 1, "label": "Tier 1: Cash Lock-In"},
    "tier_2_sprint": {"order": 2, "label": "Tier 2: Closing Sprint"},
    "tier_3_untapped": {"order": 3, "label": "Tier 3: Untapped Qualified"},
    "tier_4_early": {"order": 4, "label": "Tier 4: Early Pipeline"},
    "tier_5_stop": {"order": 5, "label": "Tier 5: Stop / In-Kind"},
}

BENCHMARK_QUALIFIED_INR = 80000.0
BENCHMARK_ENGAGED_INR = 65000.0


def _get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    settings = {r["key"]: r["value"] for r in rows}
    settings.setdefault("active_zone", "zone2")
    settings.setdefault("custom_target_inr", "3150000")
    settings.setdefault("as_of_date", "2025-04-03")
    settings.setdefault("event_date", "2025-04-12")
    settings.setdefault("default_model", "gemini-3.5-flash-lite")
    settings.setdefault("mutation_seq", "1")
    return settings


def _days_between(d1_iso: str, d2_iso: str) -> int:
    d1 = dt.date.fromisoformat(d1_iso[:10])
    d2 = dt.date.fromisoformat(d2_iso[:10])
    return (d2 - d1).days


def _compute_new_bet_runway(days_left: int) -> float:
    if days_left >= 21:
        return 2200000.0
    if days_left >= 12:
        return round(400000.0 + (days_left - 12) * ((2200000.0 - 400000.0) / 9.0), 0)
    if days_left > 10:
        return round(200000.0 * (days_left - 10), 0)
    return 0.0


def compute_ambition_tracker(
    *,
    cash_collected_inr: float,
    signed_cash_inr: float,
    existing_pipeline_ceiling_inr: float,
    days_left: int,
    active_zone: str,
    custom_target_inr: float,
) -> dict[str, Any]:
    """Predict how far off each ambition zone is given remaining days and realistic EV ceiling."""
    new_bet_runway_inr = _compute_new_bet_runway(days_left)
    max_realistic_collectible_inr = round(existing_pipeline_ceiling_inr + new_bet_runway_inr, 2)

    if (
        cash_collected_inr >= 5200000.0
        or existing_pipeline_ceiling_inr >= 4800000.0
        or (max_realistic_collectible_inr >= 4500000.0 and days_left >= 21)
    ):
        recommended_zone = "zone3"
    elif (
        cash_collected_inr >= 3150000.0
        or existing_pipeline_ceiling_inr >= 2850000.0
        or (days_left >= 8 and max_realistic_collectible_inr >= 2520000.0)
    ):
        recommended_zone = "zone2"
    else:
        recommended_zone = "zone1"

    zone_entries: list[dict[str, Any]] = []
    active_target_inr = custom_target_inr

    for z in ZONES:
        zid = z["id"]
        target_inr = float(z["target_inr"])
        if active_zone == zid:
            active_target_inr = target_inr

        gap_to_collect_inr = max(0.0, round(target_inr - cash_collected_inr, 2))
        off_by_inr = max(0.0, round(target_inr - max_realistic_collectible_inr, 2))

        if cash_collected_inr >= target_inr:
            status = "achieved"
            off_by_inr = 0.0
            reason = (
                f"Goal achieved! ₹{cash_collected_inr:,.0f} bank cash collected meets/exceeds "
                f"₹{target_inr:,.0f} target."
            )
        elif existing_pipeline_ceiling_inr >= target_inr or max_realistic_collectible_inr >= target_inr * 1.02:
            status = "on_track"
            reason = (
                f"Realistic {days_left}-day collectible ceiling (₹{max_realistic_collectible_inr:,.0f}) "
                f"covers target (₹{target_inr:,.0f})."
            )
        elif signed_cash_inr >= target_inr or existing_pipeline_ceiling_inr >= target_inr * 0.85:
            status = "stretch_possible"
            reason = (
                f"Signed/active pipeline (₹{max(signed_cash_inr, existing_pipeline_ceiling_inr):,.0f}) is within "
                f"striking distance; collect pending wires before cutoff."
            )
        elif zid == "zone3" and days_left <= 10:
            status = "off_track_switch_recommended"
            reason = (
                f"With {days_left} days left, new Chennai Title/SaaS tracks cannot be sourced, "
                f"contracted, and bank-settled before cutoff (off by ₹{off_by_inr:,.0f}). "
                f"Switch focus to {'Zone 2' if recommended_zone == 'zone2' else 'Zone 1'}."
            )
        elif zid == "zone2" and days_left <= 7:
            status = "off_track_switch_recommended"
            reason = (
                f"With {days_left} days left, new proposals cannot clear corporate finance before Apr 12 "
                f"(short by ₹{off_by_inr:,.0f}). Switch to Zone 1 cash lock-in + fast-wire negotiating deals."
            )
        elif max_realistic_collectible_inr >= target_inr * 0.80 and not (zid == "zone3" and days_left < 18):
            status = "stretch_possible"
            if zid == "zone3":
                reason = (
                    f"Sufficient {days_left}-day runway to pursue Chennai SaaS/EV Title tracks "
                    f"(₹{new_bet_runway_inr:,.0f} new-bet capacity); needs immediate warm-intro execution."
                )
            else:
                reason = (
                    f"Within reach via tight sprint: ceiling is ₹{max_realistic_collectible_inr:,.0f} "
                    f"(₹{off_by_inr:,.0f} stretch above EV) with {days_left} days left."
                )
        else:
            status = "off_track_switch_recommended"
            fallback_zone = "zone1" if zid == recommended_zone else recommended_zone
            if days_left <= 7:
                reason = (
                    f"With {days_left} days left, new proposals and Zone 3 Title tracks cannot clear corporate "
                    f"finance before Apr 12 (short by ₹{off_by_inr:,.0f}). Lock Zone 1 cash + fast-wire negotiating deals."
                )
            else:
                reason = (
                    f"Zone target (₹{target_inr:,.0f}) is ₹{off_by_inr:,.0f} above your {days_left}-day "
                    f"collectible ceiling (₹{max_realistic_collectible_inr:,.0f}). Recommend pivoting to "
                    f"{fallback_zone.upper()}."
                )

        zone_entries.append(
            {
                "id": zid,
                "label": z["label"],
                "short_label": z["short_label"],
                "summary": z["summary"],
                "target_inr": target_inr,
                "achieved_collected_inr": round(cash_collected_inr, 2),
                "signed_cash_inr": round(signed_cash_inr, 2),
                "gap_to_collect_inr": gap_to_collect_inr,
                "off_by_inr": off_by_inr,
                "feasibility_status": status,
                "is_active": active_zone == zid,
                "is_recommended": recommended_zone == zid,
                "reason": reason,
            }
        )

    if active_zone == "custom":
        active_target_inr = float(custom_target_inr)
        if cash_collected_inr >= active_target_inr:
            active_status = "achieved"
            active_off_by = 0.0
            active_reason = f"Goal achieved! ₹{cash_collected_inr:,.0f} collected meets ₹{active_target_inr:,.0f} custom target."
        elif existing_pipeline_ceiling_inr >= active_target_inr or max_realistic_collectible_inr >= active_target_inr:
            active_status = "on_track"
            active_off_by = 0.0
            active_reason = f"Custom target ₹{active_target_inr:,.0f} covered by {days_left}-day ceiling ₹{max_realistic_collectible_inr:,.0f}."
        elif max_realistic_collectible_inr >= active_target_inr * 0.85:
            active_status = "stretch_possible"
            active_off_by = max(0.0, round(active_target_inr - max_realistic_collectible_inr, 2))
            active_reason = f"Custom target ₹{active_target_inr:,.0f} vs {days_left}-day realistic ceiling ₹{max_realistic_collectible_inr:,.0f}."
        else:
            active_status = "off_track_switch_recommended"
            active_off_by = max(0.0, round(active_target_inr - max_realistic_collectible_inr, 2))
            active_reason = f"Custom target ₹{active_target_inr:,.0f} is ₹{active_off_by:,.0f} above {days_left}-day ceiling."
    else:
        active_entry = next(z for z in zone_entries if z["id"] == active_zone)
        active_status = active_entry["feasibility_status"]
        active_off_by = active_entry["off_by_inr"]
        active_reason = active_entry["reason"]

    should_pivot = active_status == "off_track_switch_recommended" and active_zone != recommended_zone
    if should_pivot:
        rec_entry = next(z for z in zone_entries if z["id"] == recommended_zone)
        pivot_headline = (
            f"With {days_left} days remaining, your active target (₹{active_target_inr:,.0f}) is "
            f"₹{active_off_by:,.0f} beyond realistic collection velocity. Recommended switch: "
            f"{rec_entry['label']} (₹{rec_entry['target_inr']:,.0f})."
        )
    else:
        pivot_headline = active_reason

    return {
        "active_zone": active_zone,
        "active_target_inr": round(active_target_inr, 2),
        "active_status": active_status,
        "active_off_by_inr": active_off_by,
        "recommended_zone": recommended_zone,
        "should_pivot": should_pivot,
        "pivot_headline": pivot_headline,
        "max_realistic_collectible_inr": max_realistic_collectible_inr,
        "existing_pipeline_ceiling_inr": round(existing_pipeline_ceiling_inr, 2),
        "new_bet_runway_inr": round(new_bet_runway_inr, 2),
        "zones": zone_entries,
    }


def build_growth_snapshot(conn: sqlite3.Connection, as_of_date: str | None = None) -> dict[str, Any]:
    """Compute point-in-time Growth Center metrics, EV subclasses, campaign funnels, and ambition tracker."""
    settings = _get_settings(conn)
    eff_date = (as_of_date or settings["as_of_date"])[:10]
    as_of_end = f"{eff_date}T23:59:59"
    event_date = settings["event_date"][:10]
    days_left = max(0, _days_between(eff_date, event_date))

    event_row = conn.execute("SELECT * FROM event LIMIT 1").fetchone()
    event_dict = dict(event_row) if event_row else {}

    target_row = conn.execute(
        "SELECT * FROM targets WHERE effective_at <= ? ORDER BY effective_at DESC LIMIT 1",
        (as_of_end,),
    ).fetchone()
    if not target_row:
        target_row = conn.execute("SELECT * FROM targets ORDER BY effective_at ASC LIMIT 1").fetchone()
    target_plan = dict(target_row) if target_row else {}

    # Brands created on or before snapshot date
    brands_rows = conn.execute(
        "SELECT * FROM brands WHERE created_at <= ? ORDER BY brand_name ASC",
        (as_of_end,),
    ).fetchall()
    brands_by_id = {r["brand_id"]: dict(r) for r in brands_rows}

    # Contacts created on or before snapshot date
    contacts_rows = conn.execute(
        "SELECT * FROM sponsor_contacts WHERE created_at <= ?",
        (as_of_end,),
    ).fetchall()
    contacts_by_brand: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in contacts_rows:
        contacts_by_brand[c["brand_id"]].append(dict(c))

    # Latest qualification per brand as of snapshot date
    qual_rows = conn.execute(
        "SELECT * FROM brand_qualification WHERE effective_at <= ? ORDER BY effective_at ASC, history_id ASC",
        (as_of_end,),
    ).fetchall()
    latest_qual: dict[str, dict[str, Any]] = {}
    for q in qual_rows:
        latest_qual[q["brand_id"]] = dict(q)

    # Interactions up to snapshot date
    inter_rows = conn.execute(
        "SELECT * FROM sponsor_interactions WHERE occurred_at <= ? ORDER BY occurred_at ASC, interaction_id ASC",
        (as_of_end,),
    ).fetchall()
    inter_by_brand: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "count": 0,
            "positive_replies": 0,
            "meetings_booked": 0,
            "meetings_held": 0,
            "last_at": None,
            "campaigns_touched": set(),
        }
    )
    camp_touched_brands: dict[str, set[str]] = defaultdict(set)
    camp_positive_brands: dict[str, set[str]] = defaultdict(set)
    camp_meetings_held: dict[str, int] = defaultdict(int)

    for ir in inter_rows:
        bid = ir["brand_id"]
        cid = ir["sponsor_campaign_id"]
        bstats = inter_by_brand[bid]
        bstats["count"] += 1
        bstats["last_at"] = ir["occurred_at"]
        bstats["campaigns_touched"].add(cid)
        camp_touched_brands[cid].add(bid)

        if ir["outcome"] == "positive" or ir["event_type"] == "web_inbound":
            bstats["positive_replies"] += 1
            camp_positive_brands[cid].add(bid)
        if ir["event_type"] == "meeting_booked":
            bstats["meetings_booked"] += 1
        if ir["event_type"] == "meeting_held":
            bstats["meetings_held"] += 1
            camp_meetings_held[cid] += 1

    # Opportunities created on or before snapshot date
    opp_rows = conn.execute(
        "SELECT * FROM partner_opportunities WHERE created_at <= ? ORDER BY created_at ASC",
        (as_of_end,),
    ).fetchall()
    opps_by_id = {r["opportunity_id"]: dict(r) for r in opp_rows}

    # Latest opportunity history per opportunity_id as of snapshot date
    oh_rows = conn.execute(
        "SELECT * FROM opportunity_history WHERE effective_at <= ? ORDER BY effective_at ASC, history_id ASC",
        (as_of_end,),
    ).fetchall()
    latest_oh: dict[str, dict[str, Any]] = {}
    for hr in oh_rows:
        if hr["opportunity_id"] in opps_by_id:
            latest_oh[hr["opportunity_id"]] = dict(hr)

    # Operational collection ledger
    coll_rows = conn.execute("SELECT * FROM opportunity_collections").fetchall()
    coll_by_opp = {r["opportunity_id"]: dict(r) for r in coll_rows}

    partners: list[dict[str, Any]] = []
    brands_with_opp: set[str] = set()

    cash_collected_inr = 0.0
    signed_cash_inr = 0.0
    in_kind_confirmed_inr = 0.0
    confirmed_cash_count = 0
    confirmed_in_kind_count = 0
    open_cash_proposed_inr = 0.0
    opportunities_open_cash = 0

    tier_summary: dict[str, dict[str, Any]] = {
        k: {"tier": k, "label": v["label"], "count": 0, "raw_inr": 0.0, "ev_cash_inr": 0.0}
        for k, v in TIER_META.items()
    }

    # 1) Evaluate every opportunity as of snapshot date
    for oid, opp in opps_by_id.items():
        hist = latest_oh.get(oid)
        if not hist:
            continue
        bid = opp["brand_id"]
        brands_with_opp.add(bid)
        brand = brands_by_id.get(bid, {})
        b_inter = inter_by_brand.get(bid, {})
        b_qual = latest_qual.get(bid, {})
        stage = hist["stage"]
        support_type = opp["support_type"]
        proposed_val = float(hist["proposed_value_inr"] or 0.0)
        confirmed_val = float(hist["confirmed_value_inr"] or 0.0)
        raw_val = confirmed_val if stage == "partner_confirmed" else proposed_val
        cid = opp["sponsor_campaign_id"]

        last_touch = b_inter.get("last_at") or hist["effective_at"]
        if hist["effective_at"] and last_touch and hist["effective_at"] > last_touch:
            last_touch = hist["effective_at"]
        stall_days = max(0, _days_between(last_touch[:10], eff_date)) if last_touch else 0

        # Resolve point-in-time payment status
        coll = coll_by_opp.get(oid)
        if support_type == "in_kind":
            payment_status = "in_kind_barter"
            opp_collected = 0.0
            invoice_due = None
            coll_is_sim = 1
        elif stage != "partner_confirmed":
            payment_status = "unbilled"
            opp_collected = 0.0
            invoice_due = None
            coll_is_sim = 1
        elif coll:
            coll_is_sim = int(coll.get("is_simulated", 1))
            if coll["payment_status"] == "collected":
                settled_at = coll.get("settled_at")
                if coll_is_sim == 1 and settled_at and settled_at > as_of_end:
                    payment_status = "invoiced"
                    opp_collected = 0.0
                else:
                    payment_status = "collected"
                    opp_collected = float(coll["cash_collected_inr"] or confirmed_val)
            else:
                payment_status = coll["payment_status"]
                opp_collected = 0.0
            invoice_due = coll.get("invoice_due_date")
        else:
            payment_status = "not_invoiced"
            opp_collected = 0.0
            invoice_due = "2025-04-09"
            coll_is_sim = 1

        # Compute P(Close), P(Collect), EV_cash, and Tier
        risk_flags: list[str] = []
        if support_type == "in_kind":
            tier = "tier_5_stop"
            p_close = 0.0
            p_collect = 0.0
            ev_cash = 0.0
            risk_flags.append("in_kind_zero_cash")
            if stage == "partner_confirmed":
                confirmed_in_kind_count += 1
                in_kind_confirmed_inr += confirmed_val
        elif stage in ("lost", "withdrawn"):
            tier = "tier_5_stop"
            p_close = 0.0
            p_collect = 0.0
            ev_cash = 0.0
            risk_flags.append(f"deal_{stage}")
        elif stage == "partner_confirmed":
            tier = "tier_1_lockin"
            p_close = 1.0
            if payment_status == "collected":
                p_collect = 1.0
            else:
                p_collect = 0.95 if days_left >= 7 else (0.82 if days_left >= 3 else 0.55)
                risk_flags.append(f"uncollected_{payment_status}")
            ev_cash = round(confirmed_val * p_close * p_collect, 2)
            confirmed_cash_count += 1
            signed_cash_inr += confirmed_val
            cash_collected_inr += opp_collected
        else:
            opportunities_open_cash += 1
            open_cash_proposed_inr += proposed_val
            p_close = STAGE_BASE_PROB.get(stage, 0.1)
            if cid in WARM_CAMPAIGNS or (b_inter.get("meetings_held", 0) > 0):
                p_close += 0.12
            if stall_days > 14 and cid in COLD_CAMPAIGNS:
                p_close -= 0.12
                risk_flags.append(f"stalled_{stall_days}d_cold")
            p_close = max(0.05, min(0.95, p_close))

            if stage == "negotiating":
                p_collect = 0.85 if days_left >= 10 else (0.55 if days_left >= 5 else 0.20)
                tier = "tier_2_sprint"
            elif stage == "proposal_sent":
                p_collect = 0.80 if days_left >= 14 else (0.35 if days_left >= 7 else 0.08)
                tier = "tier_2_sprint"
            else:
                p_collect = 0.65 if days_left >= 18 else (0.20 if days_left >= 10 else 0.04)
                tier = "tier_4_early"

            if cid in COLD_CAMPAIGNS:
                risk_flags.append("cold_channel_low_historical_win")
            if days_left <= 7 and stage != "negotiating":
                risk_flags.append("tight_collection_runway")

            ev_cash = round(proposed_val * p_close * p_collect, 2)

        tier_summary[tier]["count"] += 1
        tier_summary[tier]["raw_inr"] += raw_val if support_type == "cash" else 0.0
        tier_summary[tier]["ev_cash_inr"] += ev_cash

        partners.append(
            {
                "record_type": "opportunity",
                "opportunity_id": oid,
                "opportunity_name": opp["opportunity_name"],
                "brand_id": bid,
                "brand_name": opp["brand_name"],
                "industry": brand.get("industry", "Unknown"),
                "owner_name": hist["owner_name"],
                "campaign_id": cid,
                "campaign_name": opp.get("originating_campaign_name", ""),
                "primary_contact_name": opp.get("primary_contact_name"),
                "support_type": support_type,
                "qualification_status": b_qual.get("qualification_status", "unknown"),
                "stage": stage,
                "proposed_value_inr": proposed_val,
                "confirmed_value_inr": confirmed_val,
                "raw_value_inr": raw_val,
                "payment_status": payment_status,
                "cash_collected_inr": opp_collected,
                "invoice_due_date": invoice_due,
                "p_close": round(p_close, 3),
                "p_collect": round(p_collect, 3),
                "ev_cash_inr": ev_cash,
                "tier": tier,
                "tier_label": TIER_META[tier]["label"],
                "tier_order": TIER_META[tier]["order"],
                "interaction_count": b_inter.get("count", 0),
                "positive_replies": b_inter.get("positive_replies", 0),
                "meetings_held": b_inter.get("meetings_held", 0),
                "last_touch_at": last_touch,
                "stall_days": stall_days,
                "risk_flags": risk_flags,
                "is_simulated": int(opp.get("is_simulated", 0)) or coll_is_sim,
            }
        )

    # 2) Evaluate brands without an opportunity as of snapshot date
    for bid, brand in brands_by_id.items():
        if bid in brands_with_opp:
            continue
        b_qual = latest_qual.get(bid, {})
        q_status = b_qual.get("qualification_status", "unreviewed")
        b_inter = inter_by_brand.get(bid, {})
        cid = b_qual.get("sponsor_campaign_id") or (
            next(iter(b_inter["campaigns_touched"]), "SC01") if b_inter.get("campaigns_touched") else "SC01"
        )
        cname = b_qual.get("source_campaign_name") or ""
        last_touch = b_inter.get("last_at") or b_qual.get("effective_at") or brand["created_at"]
        stall_days = max(0, _days_between(last_touch[:10], eff_date)) if last_touch else 0
        contacts = contacts_by_brand.get(bid, [])
        primary_contact = contacts[0]["contact_name"] if contacts else None

        risk_flags = []
        if q_status == "qualified":
            tier = "tier_3_untapped"
            proposed_val = BENCHMARK_QUALIFIED_INR
            p_close = 0.42 + (0.12 if (cid in WARM_CAMPAIGNS or b_inter.get("meetings_held", 0) > 0) else 0.0)
            p_close = min(0.85, p_close)
            p_collect = 0.80 if days_left >= 14 else (0.35 if days_left >= 7 else 0.08)
            ev_cash = round(proposed_val * p_close * p_collect, 2)
            risk_flags.append("handoff_gap_no_opportunity")
        elif q_status == "engaged":
            tier = "tier_3_untapped"
            proposed_val = BENCHMARK_ENGAGED_INR
            p_close = 0.18 + (0.10 if cid in WARM_CAMPAIGNS else 0.0)
            p_collect = 0.65 if days_left >= 16 else (0.25 if days_left >= 9 else 0.05)
            ev_cash = round(proposed_val * p_close * p_collect, 2)
            risk_flags.append("fit_unverified_no_opportunity")
        elif q_status == "unreviewed":
            tier = "tier_4_early"
            proposed_val = 0.0
            p_close = 0.0
            p_collect = 0.0
            ev_cash = 0.0
            risk_flags.append("unreviewed_brand")
        else:
            tier = "tier_5_stop"
            proposed_val = 0.0
            p_close = 0.0
            p_collect = 0.0
            ev_cash = 0.0
            risk_flags.append(f"brand_{q_status}")

        tier_summary[tier]["count"] += 1
        tier_summary[tier]["raw_inr"] += proposed_val
        tier_summary[tier]["ev_cash_inr"] += ev_cash

        partners.append(
            {
                "record_type": "brand_only",
                "opportunity_id": None,
                "opportunity_name": None,
                "brand_id": bid,
                "brand_name": brand["brand_name"],
                "industry": brand["industry"],
                "owner_name": brand["owner_name"],
                "campaign_id": cid,
                "campaign_name": cname,
                "primary_contact_name": primary_contact,
                "support_type": "cash",
                "qualification_status": q_status,
                "stage": f"no_opp_{q_status}",
                "proposed_value_inr": proposed_val,
                "confirmed_value_inr": 0.0,
                "raw_value_inr": proposed_val,
                "payment_status": "not_applicable",
                "cash_collected_inr": 0.0,
                "invoice_due_date": None,
                "p_close": round(p_close, 3),
                "p_collect": round(p_collect, 3),
                "ev_cash_inr": ev_cash,
                "tier": tier,
                "tier_label": TIER_META[tier]["label"],
                "tier_order": TIER_META[tier]["order"],
                "interaction_count": b_inter.get("count", 0),
                "positive_replies": b_inter.get("positive_replies", 0),
                "meetings_held": b_inter.get("meetings_held", 0),
                "last_touch_at": last_touch,
                "stall_days": stall_days,
                "risk_flags": risk_flags,
                "is_simulated": int(brand.get("is_simulated", 0)),
            }
        )

    partners.sort(key=lambda x: (x["tier_order"], -x["ev_cash_inr"], -x["raw_value_inr"], x["brand_name"]))

    for t in tier_summary.values():
        t["raw_inr"] = round(t["raw_inr"], 2)
        t["ev_cash_inr"] = round(t["ev_cash_inr"], 2)

    # Qualification population counts
    qual_counts: dict[str, int] = defaultdict(int)
    for bid in brands_by_id:
        qs = latest_qual.get(bid, {}).get("qualification_status", "unreviewed")
        qual_counts[qs] += 1

    tier1_uncollected_ev = sum(
        p["ev_cash_inr"] for p in partners if p["tier"] == "tier_1_lockin" and p["payment_status"] != "collected"
    )
    existing_pipeline_ceiling_inr = (
        cash_collected_inr
        + tier1_uncollected_ev
        + tier_summary["tier_2_sprint"]["ev_cash_inr"]
        + tier_summary["tier_3_untapped"]["ev_cash_inr"]
        + tier_summary["tier_4_early"]["ev_cash_inr"]
    )

    ambition_tracker = compute_ambition_tracker(
        cash_collected_inr=cash_collected_inr,
        signed_cash_inr=signed_cash_inr,
        existing_pipeline_ceiling_inr=existing_pipeline_ceiling_inr,
        days_left=days_left,
        active_zone=settings["active_zone"],
        custom_target_inr=float(settings["custom_target_inr"]),
    )

    # Campaign aggregation
    camp_rows = conn.execute(
        """
        SELECT c.*, co.budget_inr, co.spend_inr, co.op_status, co.strategic_bet_rank, co.notes AS op_notes
        FROM sponsor_campaigns c
        LEFT JOIN campaign_operations co ON co.sponsor_campaign_id = c.sponsor_campaign_id
        ORDER BY c.sponsor_campaign_id ASC
        """
    ).fetchall()

    campaigns: list[dict[str, Any]] = []
    for cr in camp_rows:
        cid = cr["sponsor_campaign_id"]
        c_qual_brands = sum(
            1
            for bid, q in latest_qual.items()
            if q.get("sponsor_campaign_id") == cid and q.get("qualification_status") == "qualified"
        )
        c_opps = [p for p in partners if p["record_type"] == "opportunity" and p["campaign_id"] == cid]
        c_conf_cash = [p for p in c_opps if p["stage"] == "partner_confirmed" and p["support_type"] == "cash"]
        c_conf_kind = [p for p in c_opps if p["stage"] == "partner_confirmed" and p["support_type"] == "in_kind"]
        c_open_cash = [
            p for p in c_opps if p["stage"] in ("negotiating", "proposal_sent", "contacted", "prospecting") and p["support_type"] == "cash"
        ]
        campaigns.append(
            {
                "sponsor_campaign_id": cid,
                "campaign_name": cr["campaign_name"],
                "channel": cr["channel"],
                "objective": cr["objective"],
                "audience": cr["audience"],
                "owner_name": cr["owner_name"],
                "op_status": cr["op_status"] or "active",
                "budget_inr": float(cr["budget_inr"] or 0.0),
                "spend_inr": float(cr["spend_inr"] or 0.0),
                "strategic_bet_rank": int(cr["strategic_bet_rank"] or 99),
                "notes": cr["op_notes"] or "",
                "is_simulated": int(cr["is_simulated"]),
                "touched_brands": len(camp_touched_brands.get(cid, set())),
                "positive_reply_brands": len(camp_positive_brands.get(cid, set())),
                "meetings_held": camp_meetings_held.get(cid, 0),
                "qualified_brands": c_qual_brands,
                "opps_created": len(c_opps),
                "confirmed_cash_count": len(c_conf_cash),
                "confirmed_cash_inr": round(sum(p["confirmed_value_inr"] for p in c_conf_cash), 2),
                "cash_collected_inr": round(sum(p["cash_collected_inr"] for p in c_conf_cash), 2),
                "confirmed_in_kind_count": len(c_conf_kind),
                "open_cash_count": len(c_open_cash),
                "open_cash_inr": round(sum(p["proposed_value_inr"] for p in c_open_cash), 2),
                "ev_cash_inr": round(sum(p["ev_cash_inr"] for p in c_opps), 2),
            }
        )

    # Tasks
    task_rows = conn.execute(
        """
        SELECT t.*, b.brand_name
        FROM tasks t
        LEFT JOIN brands b ON b.brand_id = t.brand_id
        ORDER BY
            CASE t.status WHEN 'in_progress' THEN 1 WHEN 'todo' THEN 2 ELSE 3 END,
            CASE t.priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
            COALESCE(t.due_date, '9999-12-31') ASC
        """
    ).fetchall()
    tasks = [dict(tr) for tr in task_rows]

    # Owners summary
    owner_names = sorted(
        set(b["owner_name"] for b in brands_by_id.values())
        | set(p["owner_name"] for p in partners if p["owner_name"])
    )
    owners: list[dict[str, Any]] = []
    for oname in owner_names:
        o_brands = sum(1 for b in brands_by_id.values() if b["owner_name"] == oname)
        o_opps = [p for p in partners if p["record_type"] == "opportunity" and p["owner_name"] == oname]
        o_conf_cash = [p for p in o_opps if p["stage"] == "partner_confirmed" and p["support_type"] == "cash"]
        o_open_cash = [
            p for p in o_opps if p["stage"] in ("negotiating", "proposal_sent", "contacted", "prospecting") and p["support_type"] == "cash"
        ]
        o_tasks_open = sum(1 for t in tasks if t["owner_name"] == oname and t["status"] != "done")
        owners.append(
            {
                "owner_name": oname,
                "assigned_brands": o_brands,
                "open_cash_opps": len(o_open_cash),
                "open_cash_inr": round(sum(p["proposed_value_inr"] for p in o_open_cash), 2),
                "confirmed_cash_count": len(o_conf_cash),
                "confirmed_cash_inr": round(sum(p["confirmed_value_inr"] for p in o_conf_cash), 2),
                "cash_collected_inr": round(sum(p["cash_collected_inr"] for p in o_conf_cash), 2),
                "open_tasks": o_tasks_open,
            }
        )

    # Activations as of snapshot date
    act_rows = conn.execute(
        "SELECT * FROM sponsor_activations WHERE linked_at <= ? ORDER BY linked_at ASC",
        (as_of_end,),
    ).fetchall()
    activations = [dict(ar) for ar in act_rows]

    # Pending copilot batches
    pending_rows = conn.execute(
        "SELECT * FROM pending_copilot_actions WHERE status = 'pending' ORDER BY created_at DESC"
    ).fetchall()
    pending_actions = []
    for pr in pending_rows:
        d = dict(pr)
        d["actions"] = json.loads(d.pop("actions_json"))
        pending_actions.append(d)

    # Handoff bottleneck count: qualified brands without an opportunity
    qualified_no_opp = [
        p for p in partners if p["record_type"] == "brand_only" and p["qualification_status"] == "qualified"
    ]
    engaged_no_opp = [
        p for p in partners if p["record_type"] == "brand_only" and p["qualification_status"] == "engaged"
    ]

    snapshot = {
        "as_of_date": eff_date,
        "event_date": event_date,
        "days_left": days_left,
        "event": event_dict,
        "target_plan": target_plan,
        "settings": settings,
        "kpis": {
            "brands_total": len(brands_by_id),
            "brands_touched": len([b for b in brands_by_id if inter_by_brand.get(b, {}).get("count", 0) > 0]),
            "brands_qualified": qual_counts["qualified"],
            "brands_engaged": qual_counts["engaged"],
            "brands_dormant": qual_counts["dormant"],
            "brands_unqualified": qual_counts["unqualified"],
            "brands_unreviewed": qual_counts["unreviewed"],
            "qualified_without_opportunity": len(qualified_no_opp),
            "engaged_without_opportunity": len(engaged_no_opp),
            "opportunities_total": len([p for p in partners if p["record_type"] == "opportunity"]),
            "opportunities_open_cash": opportunities_open_cash,
            "confirmed_total": confirmed_cash_count + confirmed_in_kind_count,
            "confirmed_cash_count": confirmed_cash_count,
            "confirmed_in_kind_count": confirmed_in_kind_count,
            "cash_collected_inr": round(cash_collected_inr, 2),
            "signed_cash_inr": round(signed_cash_inr, 2),
            "pending_collection_inr": round(max(0.0, signed_cash_inr - cash_collected_inr), 2),
            "in_kind_confirmed_inr": round(in_kind_confirmed_inr, 2),
            "open_cash_proposed_inr": round(open_cash_proposed_inr, 2),
            "total_pipeline_ev_inr": round(existing_pipeline_ceiling_inr, 2),
            "tier_counts": tier_summary,
        },
        "ambition_tracker": ambition_tracker,
        "partners": partners,
        "campaigns": campaigns,
        "owners": owners,
        "tasks": tasks,
        "activations": activations,
        "pending_actions": pending_actions,
    }
    snapshot["decision_factors"] = build_decision_factors(snapshot)
    return snapshot


def build_decision_factors(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Build deterministic time- and target-aware factors for Stage-1 Decision Model & UI rules."""
    days_left = int(snapshot["days_left"])
    amb = snapshot["ambition_tracker"]
    kpis = snapshot["kpis"]
    campaigns = {c["sponsor_campaign_id"]: c for c in snapshot["campaigns"]}

    if days_left >= 21:
        urgency_band = "runway_open"
    elif days_left >= 8:
        urgency_band = "sprint_window"
    else:
        urgency_band = "final_week_lockdown"

    scale_bets: list[str] = []
    for cid in ("SC02", "SC04", "SC05"):
        c = campaigns.get(cid)
        if c:
            scale_bets.append(
                f"{cid} {c['campaign_name']}: {c['confirmed_cash_count']} cash confirmed (₹{c['confirmed_cash_inr']/100000:.2f}L)"
            )
    if days_left >= 15:
        for cid in ("SC07", "SC08"):
            c = campaigns.get(cid)
            if c:
                scale_bets.append(f"{cid} {c['campaign_name']}: ₹4L-₹6L Chennai Title/EV bet viable with {days_left}d left")

    change_pivots: list[str] = []
    if amb["should_pivot"]:
        change_pivots.append(
            f"Pivot target from {amb['active_zone']} (₹{amb['active_target_inr']/100000:.2f}L) to {amb['recommended_zone']}"
        )
    if days_left >= 8 and kpis["qualified_without_opportunity"] > 0:
        change_pivots.append(
            f"Hand off {kpis['qualified_without_opportunity']} unpitched qualified brands from Kabir Shah to Riya, Nisha & Meera"
        )
    elif days_left <= 7:
        change_pivots.append(
            "Final-week focus: chase Tier 1 uncollected invoices + fast-wire Tier 2 negotiating deals only"
        )
    t2 = kpis["tier_counts"]["tier_2_sprint"]
    if t2["count"] > 0:
        change_pivots.append(
            f"Escalate {t2['count']} Tier 2 sprint deals (₹{t2['raw_inr']/100000:.2f}L raw / ₹{t2['ev_cash_inr']/100000:.2f}L EV)"
        )

    stop_actions: list[str] = [
        "Pause cold email blasts on SC01 (Brand Discovery Email) & SC06 (Past Revival) — 0 confirmed cash deals",
        f"Reject new in_kind barter deals ({kpis['confirmed_in_kind_count']} confirmed = ₹{kpis['in_kind_confirmed_inr']/100000:.2f}L yield ₹0 cash)",
    ]
    if days_left <= 10:
        stop_actions.append(
            f"Freeze new cold Chennai Title starts (SC07/SC08) — insufficient {days_left}-day corporate finance runway"
        )

    top_priority_deals = [
        {
            "opportunity_id": p["opportunity_id"],
            "brand_name": p["brand_name"],
            "stage": p["stage"],
            "payment_status": p["payment_status"],
            "raw_value_inr": p["raw_value_inr"],
            "ev_cash_inr": p["ev_cash_inr"],
            "owner_name": p["owner_name"],
            "campaign_id": p["campaign_id"],
        }
        for p in snapshot["partners"]
        if p["tier"] in ("tier_1_lockin", "tier_2_sprint") and p["payment_status"] != "collected"
    ][:6]

    return {
        "as_of_date": snapshot["as_of_date"],
        "days_left": days_left,
        "urgency_band": urgency_band,
        "active_zone": amb["active_zone"],
        "active_target_inr": amb["active_target_inr"],
        "recommended_zone": amb["recommended_zone"],
        "should_pivot": amb["should_pivot"],
        "max_realistic_collectible_inr": amb["max_realistic_collectible_inr"],
        "gap_to_collect_inr": max(0.0, round(amb["active_target_inr"] - kpis["cash_collected_inr"], 2)),
        "pending_signed_cash_inr": kpis["pending_collection_inr"],
        "scale_bets": scale_bets,
        "change_pivots": change_pivots,
        "stop_actions": stop_actions,
        "top_priority_deals": top_priority_deals,
        "open_tasks_count": sum(1 for t in snapshot["tasks"] if t["status"] != "done"),
    }


def get_brand_detail(conn: sqlite3.Connection, brand_query: str, as_of_date: str | None = None) -> dict[str, Any]:
    """Retrieve complete brand timeline, interactions, opportunities, activations, and uncertainty flags."""
    settings = _get_settings(conn)
    eff_date = (as_of_date or settings["as_of_date"])[:10]
    as_of_end = f"{eff_date}T23:59:59"

    q = brand_query.strip()
    brand_row = conn.execute(
        "SELECT * FROM brands WHERE UPPER(brand_id) = UPPER(?) OR LOWER(brand_name) = LOWER(?) LIMIT 1",
        (q, q),
    ).fetchone()
    if not brand_row:
        brand_row = conn.execute(
            "SELECT * FROM brands WHERE LOWER(brand_name) LIKE LOWER(?) LIMIT 1",
            (f"%{q}%",),
        ).fetchone()
    if not brand_row:
        return {"found": False, "query": brand_query, "message": f"No brand matching '{brand_query}' in database."}

    brand = dict(brand_row)
    bid = brand["brand_id"]

    contacts = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM sponsor_contacts WHERE brand_id = ? AND created_at <= ?",
            (bid, as_of_end),
        ).fetchall()
    ]
    quals = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM brand_qualification WHERE brand_id = ? AND effective_at <= ? ORDER BY effective_at ASC",
            (bid, as_of_end),
        ).fetchall()
    ]
    interactions = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM sponsor_interactions WHERE brand_id = ? AND occurred_at <= ? ORDER BY occurred_at ASC",
            (bid, as_of_end),
        ).fetchall()
    ]
    opps = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM partner_opportunities WHERE brand_id = ? AND created_at <= ?",
            (bid, as_of_end),
        ).fetchall()
    ]
    opp_history = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM opportunity_history WHERE brand_id = ? AND effective_at <= ? ORDER BY effective_at ASC",
            (bid, as_of_end),
        ).fetchall()
    ]
    collections = [
        dict(r)
        for r in conn.execute(
            """
            SELECT oc.* FROM opportunity_collections oc
            JOIN partner_opportunities po ON po.opportunity_id = oc.opportunity_id
            WHERE po.brand_id = ?
            """,
            (bid,),
        ).fetchall()
    ]
    activations = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM sponsor_activations WHERE brand_id = ? AND linked_at <= ?",
            (bid, as_of_end),
        ).fetchall()
    ]

    data_limitations: list[str] = [
        "confirmed_value_inr in historical records represents reported partnership value, not sourced proof of bank receipt; cash_collected_inr comes from the Growth Center operational ledger.",
    ]
    if activations:
        data_limitations.append(
            "Sponsor activations record observational links to attendee campaigns only; dataset provides zero causal evidence of incremental attendee uplift or ROI."
        )
    if any(o["support_type"] == "in_kind" for o in opps):
        data_limitations.append(
            "This brand includes an in_kind partnership (barter/merchandise) which contributes ₹0 toward cash collected."
        )

    return {
        "found": True,
        "as_of_date": eff_date,
        "brand": brand,
        "contacts": contacts,
        "qualification_history": quals,
        "interactions": interactions,
        "opportunities": opps,
        "opportunity_history": opp_history,
        "operational_collections": collections,
        "sponsor_activations": activations,
        "data_limitations": data_limitations,
    }
