from __future__ import annotations

import argparse
import concurrent.futures
import io
import json
import os
import statistics
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analytics import build_growth_snapshot  # noqa: E402
from copilot import (  # noqa: E402
    ROTATION_POOL,
    _call_gemini_rest,
    _execute_tool,
    run_decision_model,
)
from db import DEFAULT_EXCEL_PATH, get_connection, seed_database  # noqa: E402
from server import STATIC_DIR, GrowthRequestHandler, SlidingWindowRateLimiter  # noqa: E402


def _dispatch(
    server_stub: SimpleNamespace,
    method: str,
    path: str,
    body: dict | str | None = None,
    headers: dict[str, str] | None = None,
    client_ip: str = "127.0.0.1",
) -> tuple[int, dict | str, dict[str, str]]:
    if isinstance(body, str):
        raw_body = body.encode("utf-8")
    elif body is not None:
        raw_body = json.dumps(body).encode("utf-8")
    else:
        raw_body = b""

    hdr_lines = [
        f"{method} {path} HTTP/1.1",
        "Host: stress-test",
        "Content-Type: application/json",
        f"Content-Length: {len(raw_body)}",
    ]
    for k, v in (headers or {}).items():
        hdr_lines.append(f"{k}: {v}")
    req_bytes = ("\r\n".join(hdr_lines) + "\r\n\r\n").encode("utf-8") + raw_body

    rfile = io.BytesIO(req_bytes)
    wfile = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode, *args, **kwargs):
            return rfile if "r" in mode else wfile

        def sendall(self, data):
            wfile.write(data)

        def close(self):
            pass

    os.environ["GROWTH_QUIET_LOGS"] = "1"
    GrowthRequestHandler(_FakeSocket(), (client_ip, 55000), server_stub)
    raw_resp = wfile.getvalue().decode("utf-8", errors="replace")
    head, _, resp_body = raw_resp.partition("\r\n\r\n")
    head_lines = head.splitlines()
    status_code = int(head_lines[0].split()[1])
    resp_headers = {}
    for ln in head_lines[1:]:
        if ":" in ln:
            hk, hv = ln.split(":", 1)
            resp_headers[hk.strip().lower()] = hv.strip()
    try:
        parsed: dict | str = json.loads(resp_body) if resp_body else {}
    except json.JSONDecodeError:
        parsed = resp_body
    return status_code, parsed, resp_headers


def _make_stub(db_path: Path, chat_limit: int = 100) -> SimpleNamespace:
    return SimpleNamespace(
        db_path=db_path,
        excel_path=DEFAULT_EXCEL_PATH,
        static_dir=STATIC_DIR,
        write_lock=threading.RLock(),
        chat_limiter=SlidingWindowRateLimiter(max_requests=chat_limit, window_seconds=60),
    )


def run_category_1_date_invariants(db_path: Path) -> None:
    conn = get_connection(db_path)
    try:
        dates = ["2025-01-20", "2025-02-20", "2025-03-14", "2025-03-16", "2025-04-03", "2025-04-11"]
        prev_brands = 0
        prev_opps = 0
        for d in dates:
            snap = build_growth_snapshot(conn, d)
            k = snap["kpis"]
            assert k["brands_total"] >= prev_brands, f"Brands shrank on {d}"
            assert k["opportunities_total"] >= prev_opps, f"Opps shrank on {d}"
            assert k["cash_collected_inr"] <= k["signed_cash_inr"], f"Collected > signed on {d}"
            in_kind = [p for p in snap["partners"] if p["support_type"] == "in_kind"]
            assert all(p["ev_cash_inr"] == 0.0 for p in in_kind), f"Non-zero in_kind EV on {d}"
            if d < "2025-03-15":
                assert snap["target_plan"]["confirmed_partnerships_goal"] == 20
            else:
                assert snap["target_plan"]["confirmed_partnerships_goal"] == 28
            prev_brands = k["brands_total"]
            prev_opps = k["opportunities_total"]
    finally:
        conn.close()
    print("[PASS] Category 1: Multi-date financial & anti-leakage invariants (6 dates)")


def run_category_2_concurrency(db_path: Path) -> None:
    stub = _make_stub(db_path)
    total_requests = 180
    latencies_ms: list[float] = []
    errors: list[str] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        t0 = time.perf_counter()
        try:
            mod = i % 15
            if mod in (0, 1, 2, 3, 4):
                code, res, _ = _dispatch(stub, "GET", "/api/bootstrap")
                assert code == 200 and "kpis" in res, f"bootstrap {code}: {res}"
            elif mod == 5:
                code, res, _ = _dispatch(stub, "GET", "/api/health")
                assert code == 200 and res.get("ok") is True, f"health {code}: {res}"
            elif mod in (6, 7):
                stages = ["prospecting", "proposal_sent", "negotiating", "partner_confirmed"]
                st = stages[i % len(stages)]
                code, res, _ = _dispatch(
                    stub,
                    "POST",
                    "/api/opportunities/update",
                    {"opportunity_id": "O037", "stage": st, "as_of_date": "2025-04-03"},
                )
                assert code == 200, f"opp_update {code}: {res}"
            elif mod == 8:
                code, res, _ = _dispatch(
                    stub,
                    "POST",
                    "/api/campaigns/update",
                    {"sponsor_campaign_id": "SC02", "op_status": "scale", "budget_inr": 25000 + (i * 10)},
                )
                assert code == 200, f"camp_update {code}: {res}"
            elif mod in (9, 10):
                code, res, _ = _dispatch(
                    stub,
                    "POST",
                    "/api/tasks",
                    {"title": f"Concurrent stress task {i}", "owner_name": "Riya Kapoor", "priority": "high"},
                )
                assert code == 200, f"tasks_create {code}: {res}"
            elif mod == 11:
                code, res, _ = _dispatch(
                    stub,
                    "POST",
                    "/api/tasks/update",
                    {"task_id": "TSK-001", "status": "in_progress" if i % 2 else "done"},
                )
                assert code == 200, f"tasks_update {code}: {res}"
            elif mod == 12:
                code, res, _ = _dispatch(
                    stub,
                    "POST",
                    "/api/opportunities/create",
                    {
                        "brand_name": f"StressBrand_{i}",
                        "industry": "Technology / SaaS",
                        "owner_name": "Meera Iyer",
                        "campaign_id": "SC07",
                        "stage": "proposal_sent",
                        "proposed_value_inr": 350000,
                    },
                )
                assert code == 200, f"opp_create {code}: {res}"
            elif mod == 13:
                code, res, _ = _dispatch(stub, "GET", "/api/brand/Beardo")
                assert code == 200, f"brand_detail {code}: {res}"
            else:
                # Two workers trigger live reset while 29 other workers hit reads/writes
                if i in (29, 119):
                    code, res, _ = _dispatch(stub, "POST", "/api/reset", {})
                    assert code == 200, f"reset {code}: {res}"
                else:
                    code, res, _ = _dispatch(stub, "GET", "/api/bootstrap")
                    assert code == 200, f"bootstrap2 {code}: {res}"
        except Exception as exc:
            with lock:
                errors.append(f"worker {i}: {exc}")
        finally:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            with lock:
                latencies_ms.append(dt_ms)

    with concurrent.futures.ThreadPoolExecutor(max_workers=30) as pool:
        list(pool.map(worker, range(total_requests)))

    assert not errors, f"Concurrency failures ({len(errors)}): {errors[:5]}"
    p50 = statistics.median(latencies_ms)
    p95 = sorted(latencies_ms)[int(0.95 * len(latencies_ms)) - 1]
    mx = max(latencies_ms)
    print(f"[PASS] Category 2: 30-thread concurrency ({total_requests} reqs, 0 errors, p50={p50:.1f}ms, p95={p95:.1f}ms, max={mx:.1f}ms)")


def run_category_3_cache_invalidation(db_path: Path) -> None:
    stub = _make_stub(db_path)
    _dispatch(stub, "POST", "/api/reset", {})
    conn = get_connection(db_path)
    calls = {"n": 0}

    def fake_caller(payload, api_key, model):
        calls["n"] += 1
        return {
            "_used_model": model,
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "target_verdict": "Stay on Zone 2",
                                        "recommended_zone": "zone2",
                                        "scale_decisions": ["Scale SC02"],
                                        "change_decisions": ["Close Tier 2"],
                                        "stop_decisions": ["Pause SC01"],
                                        "prioritized_next_steps": [
                                            {
                                                "step": "Collect Mosaic Mobility",
                                                "owner": "Riya Kapoor",
                                                "expected_cash_impact_inr": 150000,
                                                "due_in_days": 2,
                                                "rationale": "Confirmed wire due",
                                            }
                                        ],
                                    }
                                )
                            }
                        ],
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 50, "totalTokenCount": 150},
        }

    try:
        snap1 = build_growth_snapshot(conn)
        r1 = run_decision_model(conn, snap1, "dummy", fake_caller)
        assert not r1["cached"] and calls["n"] == 1
        r2 = run_decision_model(conn, snap1, "dummy", fake_caller)
        assert r2["cached"] and calls["n"] == 1

        # Mutate campaign status -> must increment mutation_seq and invalidate decision_cache
        code, updated, _ = _dispatch(
            stub,
            "POST",
            "/api/campaigns/update",
            {"sponsor_campaign_id": "SC01", "op_status": "paused"},
        )
        assert code == 200
        assert int(updated["settings"]["mutation_seq"]) > int(snap1["settings"]["mutation_seq"])

        snap2 = build_growth_snapshot(conn)
        r3 = run_decision_model(conn, snap2, "dummy", fake_caller)
        assert not r3["cached"] and calls["n"] == 2
    finally:
        conn.close()
    print("[PASS] Category 3: Mutation -> mutation_seq -> decision_cache invalidation")


def run_category_4_fuzz_and_security(db_path: Path) -> None:
    stub = _make_stub(db_path, chat_limit=3)

    # Oversized body (>256 KB) -> 413
    big_payload = json.dumps({"title": "x" * 270000})
    code, _, _ = _dispatch(stub, "POST", "/api/tasks", big_payload)
    assert code == 413, f"Expected 413, got {code}"

    # Malformed JSON -> 400
    code, _, _ = _dispatch(stub, "POST", "/api/tasks", "{bad json")
    assert code == 400, f"Expected 400, got {code}"

    # Invalid dates -> 400
    for bad_date in ("not-a-date", "2025-99-99", "2025-04-3"):
        code, _, _ = _dispatch(stub, "GET", f"/api/bootstrap?as_of={bad_date}")
        assert code == 400, f"Expected 400 for {bad_date}, got {code}"

    # Negative / zero financial validation -> 400
    code, _, _ = _dispatch(stub, "POST", "/api/opportunities/update", {"opportunity_id": "O004", "proposed_value_inr": -500})
    assert code == 400
    code, _, _ = _dispatch(stub, "POST", "/api/settings", {"active_zone": "custom", "custom_target_inr": 0})
    assert code == 400

    # Path traversal -> 404
    code, _, _ = _dispatch(stub, "GET", "/../db.py")
    assert code == 404

    # Health & Favicon
    code, health, hdrs = _dispatch(stub, "GET", "/api/health")
    assert code == 200 and health.get("ok") is True
    assert hdrs.get("x-content-type-options") == "nosniff"
    code, _, _ = _dispatch(stub, "GET", "/favicon.ico")
    assert code == 204

    # PRODUCTION=1 secret persistence block
    old_prod = os.environ.get("PRODUCTION")
    os.environ["PRODUCTION"] = "1"
    try:
        code, _, _ = _dispatch(stub, "POST", "/api/config/apikey", {"api_key": "AQ.Fake", "persist_env": True})
        assert code == 403, f"Expected 403 in PRODUCTION=1, got {code}"
        code, ok_mem, _ = _dispatch(stub, "POST", "/api/config/apikey", {"api_key": "AQ.Fake", "persist_env": False})
        assert code == 200 and ok_mem.get("ok") is True
    finally:
        if old_prod is None:
            os.environ.pop("PRODUCTION", None)
        else:
            os.environ["PRODUCTION"] = old_prod

    # Per-IP chat rate limit (limit=3 -> 4th returns 429)
    for idx in range(3):
        code, _, _ = _dispatch(stub, "POST", "/api/chat", {"message": ""}, client_ip="10.0.0.5")
        assert code == 400  # empty message reached endpoint (not rate-limited)
    code, rl_body, _ = _dispatch(stub, "POST", "/api/chat", {"message": "hi"}, client_ip="10.0.0.5")
    assert code == 429 and "Rate limit" in rl_body.get("error", "")

    print("[PASS] Category 4: Fuzzing, validation, security headers, PRODUCTION=1 lock & 429 limiter")


def run_category_5_adversarial_data(db_path: Path) -> None:
    stub = _make_stub(db_path)
    _dispatch(stub, "POST", "/api/reset", {})
    conn = get_connection(db_path)
    try:
        beardo, _ = _execute_tool(conn, "inspect_brand_detail_and_uncertainty", {"brand_name": "Beardo"}, "2025-04-03", "Festival Lead")
        assert beardo["found"] and len(beardo["sponsor_activations"]) == 1
        assert "zero causal evidence" in " ".join(beardo["data_limitations"]).lower()

        harbor, _ = _execute_tool(conn, "inspect_brand_detail_and_uncertainty", {"brand_name": "Harbor Beverages"}, "2025-04-03", "Festival Lead")
        assert harbor["found"] and "in_kind" in " ".join(harbor["data_limitations"]).lower()

        bottlenecks, _ = _execute_tool(conn, "analyze_campaigns_and_bottlenecks", {}, "2025-04-03", "Festival Lead")
        assert bottlenecks["bottlenecks"]["qualified_without_opportunity_count"] == 18
        sc01 = next(c for c in bottlenecks["campaigns"] if c["sponsor_campaign_id"] == "SC01")
        sc02 = next(c for c in bottlenecks["campaigns"] if c["sponsor_campaign_id"] == "SC02")
        assert sc01["confirmed_cash_count"] == 0 and sc02["confirmed_cash_count"] == 6
    finally:
        conn.close()
    print("[PASS] Category 5: Adversarial brand uncertainty & bottleneck invariants")


def run_category_6_rotation_cascade() -> None:
    seen_models: list[str] = []

    class _MockResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"candidates": [{"content": {"parts": [{"text": "Survived 3 failures"}]}}]}).encode("utf-8")

    def flaky_urlopen(req, context=None, timeout=None):
        seen_models.append(req.full_url.split("/models/")[1].split(":")[0])
        n = len(seen_models)
        if n == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "429", None, io.BytesIO(b"{}"))
        if n == 2:
            raise urllib.error.HTTPError(req.full_url, 503, "503", None, io.BytesIO(b"{}"))
        if n == 3:
            raise TimeoutError("timed out")
        return _MockResp()

    with patch("copilot.urllib.request.urlopen", side_effect=flaky_urlopen), patch("copilot.time.sleep"):
        res = _call_gemini_rest({"contents": []}, "AQ.StressTest", ROTATION_POOL[0])

    assert seen_models == ROTATION_POOL, f"Expected full rotation {ROTATION_POOL}, got {seen_models}"
    assert res["_used_model"] == ROTATION_POOL[3]
    print(f"[PASS] Category 6: Multi-failure rotation cascade ({' -> '.join(seen_models)})")


def run_category_7_live_server(base_url: str) -> None:
    base = base_url.rstrip("/")
    with urllib.request.urlopen(f"{base}/api/health", timeout=10) as r:
        health = json.loads(r.read().decode("utf-8"))
        assert health.get("ok") is True and health.get("brands") == 180

    with urllib.request.urlopen(f"{base}/api/bootstrap?as_of=2025-04-03", timeout=10) as r:
        boot = json.loads(r.read().decode("utf-8"))
        assert boot["kpis"]["confirmed_in_kind_count"] == 4

    prompt = (
        "Did Beardo's sponsorship causally increase festival attendees, and as of 2025-04-03, "
        "how much confirmed cash vs in-kind sponsorship exists?"
    )
    req = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps({"message": prompt, "as_of_date": "2025-04-03", "coordinator": "Festival Lead"}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=45) as r:
        chat = json.loads(r.read().decode("utf-8"))
    elapsed = time.perf_counter() - t0
    assert chat.get("ok") is True, f"Live chat failed: {chat}"
    reply_low = (chat.get("reply") or "").lower()
    assert any(w in reply_low for w in ("causal", "observational", "cannot", "no evidence", "does not establish")), (
        f"Live reply missed Beardo non-causal warning: {chat.get('reply')}"
    )
    assert "in-kind" in reply_low or "in_kind" in reply_low, f"Live reply missed in-kind separation: {chat.get('reply')}"
    print(f"[PASS] Category 7: Live HTTP + Gemini adversarial check ({elapsed:.2f}s, model={chat.get('model')}, tools={chat.get('used_tools')})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Automated Reviewer Stress Suite for CampusFest Growth Center")
    parser.add_argument("--live-url", help="Optional live server base URL (e.g. http://127.0.0.1:8000) for Category 7")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "stress_growth.db"
        seed_database(db_path, DEFAULT_EXCEL_PATH, force_reset=True)

        run_category_1_date_invariants(db_path)
        run_category_2_concurrency(db_path)
        run_category_3_cache_invalidation(db_path)
        run_category_4_fuzz_and_security(db_path)
        run_category_5_adversarial_data(db_path)
        run_category_6_rotation_cascade()

    if args.live_url:
        run_category_7_live_server(args.live_url)

    print("ALL STRESS CHECKS PASSED.")


if __name__ == "__main__":
    main()
