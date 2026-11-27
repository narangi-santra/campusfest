from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from unittest.mock import patch

from analytics import build_growth_snapshot, get_brand_detail  # noqa: E402
from copilot import _call_gemini_rest, _execute_tool, apply_pending_action_batch, run_copilot_turn  # noqa: E402
from db import DEFAULT_EXCEL_PATH, get_connection, seed_database  # noqa: E402
from server import STATIC_DIR, GrowthRequestHandler  # noqa: E402


def _call_handler(db_path: Path, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """Invoke GrowthRequestHandler in-process without opening TCP sockets."""
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    req_bytes = (
        f"{method} {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:8000\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(raw_body)}\r\n"
        f"\r\n"
    ).encode("utf-8") + raw_body

    rfile = io.BytesIO(req_bytes)
    wfile = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode, *args, **kwargs):
            return rfile if "r" in mode else wfile

        def sendall(self, data):
            wfile.write(data)

        def close(self):
            pass

    server_stub = SimpleNamespace(
        db_path=db_path,
        excel_path=DEFAULT_EXCEL_PATH,
        static_dir=STATIC_DIR,
    )
    os.environ["GROWTH_QUIET_LOGS"] = "1"
    GrowthRequestHandler(_FakeSocket(), ("127.0.0.1", 0), server_stub)
    raw_resp = wfile.getvalue().decode("utf-8")
    head, _, resp_body = raw_resp.partition("\r\n\r\n")
    status_code = int(head.splitlines()[0].split()[1])
    return status_code, json.loads(resp_body)


class GrowthCenterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_growth.db"
        self.counts = seed_database(self.db_path, DEFAULT_EXCEL_PATH, force_reset=True)
        self.conn = get_connection(self.db_path)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()

    def test_deduplication_and_seed_counts(self) -> None:
        self.assertEqual(self.counts["brands"], 180)
        self.assertEqual(self.counts["contacts"], 270)
        self.assertEqual(self.counts["campaigns"], 8)
        self.assertEqual(self.counts["interactions"], 950)
        self.assertEqual(self.counts["qualifications"], 433)
        self.assertEqual(self.counts["opportunities"], 58)
        self.assertEqual(self.counts["opportunity_history"], 228)

    def test_point_in_time_snapshot_isolation_and_targets(self) -> None:
        early = build_growth_snapshot(self.conn, "2025-02-20")
        self.assertEqual(early["target_plan"]["target_version"], "Sponsor launch plan")
        self.assertEqual(early["target_plan"]["confirmed_partnerships_goal"], 20)
        self.assertEqual(early["kpis"]["cash_collected_inr"], 0.0)
        self.assertEqual(early["kpis"]["signed_cash_inr"], 315000.0)
        self.assertEqual(early["kpis"]["qualified_without_opportunity"], 12)

        apr = build_growth_snapshot(self.conn, "2025-04-03")
        self.assertEqual(apr["target_plan"]["target_version"], "Sponsor revised plan")
        self.assertEqual(apr["target_plan"]["confirmed_partnerships_goal"], 28)
        self.assertEqual(apr["kpis"]["confirmed_cash_count"], 20)
        self.assertEqual(apr["kpis"]["signed_cash_inr"], 2000000.0)
        self.assertEqual(apr["kpis"]["confirmed_in_kind_count"], 4)
        self.assertEqual(apr["kpis"]["in_kind_confirmed_inr"], 240000.0)
        self.assertEqual(apr["kpis"]["cash_collected_inr"], 1325000.0)
        self.assertEqual(apr["kpis"]["qualified_without_opportunity"], 18)

        # All in-kind deals must always have 0 collectible cash EV
        in_kind_deals = [p for p in apr["partners"] if p["support_type"] == "in_kind"]
        self.assertEqual(len(in_kind_deals), 4)
        self.assertTrue(all(p["ev_cash_inr"] == 0.0 for p in in_kind_deals))

    def test_ambition_zone_feasibility_transitions(self) -> None:
        # 28 days left -> Zone 3 reachable as stretch_possible
        s_28 = build_growth_snapshot(self.conn, "2025-03-15")
        self.assertEqual(s_28["days_left"], 28)
        self.assertEqual(s_28["ambition_tracker"]["recommended_zone"], "zone3")
        z3_28 = next(z for z in s_28["ambition_tracker"]["zones"] if z["id"] == "zone3")
        self.assertEqual(z3_28["feasibility_status"], "stretch_possible")

        # 9 days left -> Zone 3 unreachable, recommends Zone 2
        s_9 = build_growth_snapshot(self.conn, "2025-04-03")
        self.assertEqual(s_9["days_left"], 9)
        self.assertEqual(s_9["ambition_tracker"]["recommended_zone"], "zone2")
        z3_9 = next(z for z in s_9["ambition_tracker"]["zones"] if z["id"] == "zone3")
        z2_9 = next(z for z in s_9["ambition_tracker"]["zones"] if z["id"] == "zone2")
        self.assertEqual(z3_9["feasibility_status"], "off_track_switch_recommended")
        self.assertEqual(z2_9["feasibility_status"], "stretch_possible")

        # 7 days left (Final Week) -> Zone 3 & Zone 2 unreachable, recommends Zone 1
        s_7 = build_growth_snapshot(self.conn, "2025-04-05")
        self.assertEqual(s_7["days_left"], 7)
        self.assertEqual(s_7["ambition_tracker"]["recommended_zone"], "zone1")
        z2_7 = next(z for z in s_7["ambition_tracker"]["zones"] if z["id"] == "zone2")
        self.assertEqual(z2_7["feasibility_status"], "off_track_switch_recommended")

    def test_brand_uncertainty_and_activations(self) -> None:
        detail = get_brand_detail(self.conn, "Beardo", "2025-04-03")
        self.assertTrue(detail["found"])
        self.assertEqual(len(detail["sponsor_activations"]), 1)
        joined_notes = " ".join(detail["data_limitations"]).lower()
        self.assertIn("zero causal evidence", joined_notes)
        self.assertIn("not sourced proof of bank receipt", joined_notes)

        inkind_detail = get_brand_detail(self.conn, "Harbor Beverages", "2025-04-03")
        self.assertTrue(inkind_detail["found"])
        self.assertIn("in_kind", " ".join(inkind_detail["data_limitations"]).lower())

    def test_mocked_hydrogen_tool_loop_preserves_thought_signature_and_confirms(self) -> None:
        captured_payloads = []
        turn_counter = {"n": 0}

        def mock_gemini_caller(payload, api_key, model):
            captured_payloads.append(json.loads(json.dumps(payload)))
            turn_counter["n"] += 1
            if turn_counter["n"] == 1:
                return {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"thought": True, "text": "Checking overview and proposing tasks."},
                                    {
                                        "functionCall": {"name": "get_growth_overview", "args": {}},
                                        "thoughtSignature": "SIG_HYDROGEN_TEST_123",
                                    },
                                ],
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 25, "totalTokenCount": 145},
                }
            if turn_counter["n"] == 2:
                return {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "propose_execution_actions",
                                            "args": {
                                                "summary": "Pivot target to Zone 2 and chase Mosaic Mobility cash",
                                                "actions": [
                                                    {
                                                        "action_type": "create_task",
                                                        "title": "Collect Mosaic Mobility ₹1.5L today",
                                                        "owner_name": "Riya Kapoor",
                                                        "opportunity_id": "O004",
                                                        "priority": "high",
                                                    }
                                                ],
                                            },
                                        },
                                        "thoughtSignature": "SIG_HYDROGEN_TEST_456",
                                    }
                                ],
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 210, "candidatesTokenCount": 40, "totalTokenCount": 250},
                }
            return {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Bank cash is ₹13.25L vs ₹31.50L Zone 2 target. Confirm the task card to assign Riya."}],
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 260, "candidatesTokenCount": 30, "totalTokenCount": 290},
            }

        res = run_copilot_turn(
            self.conn,
            message="What should Riya focus on?",
            as_of_date="2025-04-03",
            coordinator="Riya Kapoor",
            header_api_key="dummy-test-key",
            gemini_caller=mock_gemini_caller,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["used_tools"], ["get_growth_overview", "propose_execution_actions"])
        self.assertEqual(res["usage"]["totalTokenCount"], 685)
        self.assertIsNotNone(res["pending_batch"])

        # Verify thoughtSignature from turn 1 survived verbatim in turn 2 contents
        second_payload_contents = captured_payloads[1]["contents"]
        model_turn = next(c for c in second_payload_contents if c["role"] == "model")
        sig_parts = [p for p in model_turn["parts"] if p.get("thoughtSignature") == "SIG_HYDROGEN_TEST_123"]
        self.assertEqual(len(sig_parts), 1)

        # Confirm pending batch -> adds task to DB
        batch_id = res["pending_batch"]["batch_id"]
        apply_res = apply_pending_action_batch(
            self.conn, batch_id=batch_id, decision="confirm", actor_name="Riya Kapoor", as_of_date="2025-04-03"
        )
        self.assertEqual(apply_res["applied_count"], 1)
        snap = build_growth_snapshot(self.conn, "2025-04-03")
        self.assertTrue(any("Mosaic Mobility ₹1.5L today" in t["title"] for t in snap["tasks"]))

    def test_live_http_api_mutations(self) -> None:
        code, boot = _call_handler(self.db_path, "GET", "/api/bootstrap")
        self.assertEqual(code, 200)
        self.assertEqual(boot["kpis"]["cash_collected_inr"], 1325000.0)

        # Mark Mosaic Mobility (O004, ₹1.5L) as bank-collected
        code, updated = _call_handler(
            self.db_path,
            "POST",
            "/api/opportunities/update",
            {
                "opportunity_id": "O004",
                "stage": "partner_confirmed",
                "payment_status": "collected",
                "as_of_date": "2025-04-03",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(updated["kpis"]["cash_collected_inr"], 1475000.0)

        # Add a task
        code, after_task = _call_handler(
            self.db_path,
            "POST",
            "/api/tasks",
            {"title": "Test Chennai EV outreach", "owner_name": "Meera Iyer", "priority": "high"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(any(t["title"] == "Test Chennai EV outreach" for t in after_task["tasks"]))

        # Reset back to clean baseline
        code, reset_res = _call_handler(self.db_path, "POST", "/api/reset", {})
        self.assertEqual(code, 200)
        self.assertEqual(reset_res["kpis"]["cash_collected_inr"], 1325000.0)

    def test_call_gemini_rest_uses_query_key_auth_without_header(self) -> None:
        captured = {}

        class _MockResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}).encode("utf-8")

        def fake_urlopen(req, context=None, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            return _MockResp()

        with patch("copilot.urllib.request.urlopen", side_effect=fake_urlopen):
            res = _call_gemini_rest({"contents": []}, "AQ.TestKey123", "gemini-4-hydrogen")

        self.assertEqual(res["candidates"][0]["content"]["parts"][0]["text"], "OK")
        self.assertIn("?key=AQ.TestKey123", captured["url"])
        self.assertNotIn("x-goog-api-key", captured["headers"])

    def test_call_gemini_rest_rotates_on_429_and_503(self) -> None:
        called_urls = []

        class _MockResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"candidates": [{"content": {"parts": [{"text": "Rotated OK"}]}}]}).encode("utf-8")

        def fake_urlopen(req, context=None, timeout=None):
            called_urls.append(req.full_url)
            if len(called_urls) == 1:
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"code":429}}'),
                )
            return _MockResp()

        with patch("copilot.urllib.request.urlopen", side_effect=fake_urlopen), patch("copilot.time.sleep"):
            res = _call_gemini_rest({"contents": []}, "AQ.TestKey123", "gemini-3.5-flash-lite")

        self.assertEqual(res["_used_model"], "gemini-3.1-flash-lite")
        self.assertIn("models/gemini-3.5-flash-lite:generateContent", called_urls[0])
        self.assertIn("models/gemini-3.1-flash-lite:generateContent", called_urls[1])

        # Verify timeout also rotates cleanly to next model
        timeout_urls = []

        def fake_timeout_urlopen(req, context=None, timeout=None):
            timeout_urls.append(req.full_url)
            if len(timeout_urls) == 1:
                raise TimeoutError("timed out")
            return _MockResp()

        with patch("copilot.urllib.request.urlopen", side_effect=fake_timeout_urlopen), patch("copilot.time.sleep"):
            res_t = _call_gemini_rest({"contents": []}, "AQ.TestKey123", "gemini-3.5-flash-lite")

        self.assertEqual(res_t["_used_model"], "gemini-3.1-flash-lite")

    def test_two_stage_decision_model_to_flash_responder_and_cache(self) -> None:
        calls = []

        def mock_caller(payload, api_key, model):
            calls.append(model)
            # Stage-1 Decision Model call uses responseMimeType application/json
            gen_cfg = payload.get("generationConfig") or {}
            if gen_cfg.get("responseMimeType") == "application/json":
                plan = {
                    "target_verdict": "Stay on Zone 2 and lock Tier 1 invoices.",
                    "recommended_zone": "zone2",
                    "scale_decisions": ["Scale SC02 and SC05"],
                    "change_decisions": ["Escalate 8 negotiating deals"],
                    "stop_decisions": ["Pause SC01 cold blasts"],
                    "prioritized_next_steps": [
                        {
                            "step": "Collect Mosaic Mobility ₹1.5L invoice",
                            "owner": "Riya Kapoor",
                            "expected_cash_impact_inr": 150000,
                            "due_in_days": 2,
                            "rationale": "Confirmed cash awaiting bank wire",
                        }
                    ],
                }
                return {
                    "_used_model": model,
                    "candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(plan)}]}}],
                    "usageMetadata": {"promptTokenCount": 300, "candidatesTokenCount": 120, "totalTokenCount": 420},
                }

            # Stage-2 Flash Responder calls consult_gemini_decision_model on first step, then answers
            last_parts = payload["contents"][-1]["parts"]
            if any("functionResponse" in p for p in last_parts):
                return {
                    "_used_model": model,
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"text": "Stage-1 Decision Plan ready: stay on Zone 2 and collect Mosaic Mobility ₹1.5L first."}],
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 400, "candidatesTokenCount": 45, "totalTokenCount": 445},
                }
            return {
                "_used_model": model,
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {
                                    "functionCall": {
                                        "name": "consult_gemini_decision_model",
                                        "args": {"question": "What next steps for our target?"},
                                    },
                                    "thoughtSignature": "SIG_DECISION_1",
                                }
                            ],
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 250, "candidatesTokenCount": 20, "totalTokenCount": 270},
            }

        res1 = run_copilot_turn(
            self.conn,
            message="What decisions and next steps should we take?",
            as_of_date="2025-04-03",
            coordinator="Festival Lead",
            header_api_key="dummy-key",
            model="gemini-3.5-flash-lite",
            gemini_caller=mock_caller,
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["model"], "gemini-3.5-flash-lite")
        self.assertEqual(res1["decision_model"], "gemini-3.1-flash-lite")
        self.assertIn("consult_gemini_decision_model", res1["used_tools"])
        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])

        # Second call with identical pipeline state hits SQLite decision_cache (no Stage-1 call!)
        calls.clear()
        res2 = run_copilot_turn(
            self.conn,
            message="Repeat the next steps?",
            as_of_date="2025-04-03",
            coordinator="Festival Lead",
            header_api_key="dummy-key",
            model="gemini-3.5-flash-lite",
            gemini_caller=mock_caller,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"])

    def test_stage_update_at_earlier_snapshot_ignores_future_seed_rows(self) -> None:
        # Find an opportunity that has a pre-Feb-20 stage AND a different future stage after Feb 20
        snap_feb = build_growth_snapshot(self.conn, "2025-02-20")
        target_opp = None
        future_stage = None
        for p in snap_feb["partners"]:
            if p["record_type"] != "opportunity" or p["stage"] in ("partner_confirmed", "lost", "withdrawn"):
                continue
            fut = self.conn.execute(
                "SELECT stage FROM opportunity_history WHERE opportunity_id = ? AND effective_at > '2025-02-20T23:59:59' ORDER BY effective_at DESC LIMIT 1",
                (p["opportunity_id"],),
            ).fetchone()
            if fut and fut["stage"] != p["stage"]:
                target_opp = p
                future_stage = fut["stage"]
                break

        self.assertIsNotNone(target_opp)
        oid = target_opp["opportunity_id"]

        # Update to the exact future stage at as_of_date = 2025-02-20; previously this flashed & reverted!
        code, updated = _call_handler(
            self.db_path,
            "POST",
            "/api/opportunities/update",
            {"opportunity_id": oid, "stage": future_stage, "as_of_date": "2025-02-20"},
        )
        self.assertEqual(code, 200)
        matched = next(p for p in updated["partners"] if p["opportunity_id"] == oid)
        self.assertEqual(matched["stage"], future_stage)

    def test_manual_collection_marks_unfeasible_zone_achieved(self) -> None:
        code, s = _call_handler(
            self.db_path,
            "POST",
            "/api/settings",
            {"as_of_date": "2025-04-08", "active_zone": "zone3"},
        )
        self.assertEqual(code, 200)
        z3_before = next(z for z in s["ambition_tracker"]["zones"] if z["id"] == "zone3")
        self.assertEqual(z3_before["feasibility_status"], "off_track_switch_recommended")

        # Create & confirm a ₹40L Chennai Title deal and mark cash collected on Apr 8 (4 days left)
        code, created = _call_handler(
            self.db_path,
            "POST",
            "/api/opportunities/create",
            {
                "brand_name": "Chennai SaaS MegaTitle",
                "industry": "Technology / SaaS",
                "owner_name": "Riya Kapoor",
                "campaign_id": "SC07",
                "stage": "partner_confirmed",
                "proposed_value_inr": 4000000,
                "support_type": "cash",
                "as_of_date": "2025-04-08",
            },
        )
        self.assertEqual(code, 200)
        mega = next(p for p in created["partners"] if p["brand_name"] == "Chennai SaaS MegaTitle")

        code, collected = _call_handler(
            self.db_path,
            "POST",
            "/api/opportunities/update",
            {
                "opportunity_id": mega["opportunity_id"],
                "stage": "partner_confirmed",
                "payment_status": "collected",
                "cash_collected_inr": 4000000,
                "as_of_date": "2025-04-08",
            },
        )
        self.assertEqual(code, 200)
        amb = collected["ambition_tracker"]
        self.assertGreaterEqual(collected["kpis"]["cash_collected_inr"], 5200000.0)
        self.assertEqual(amb["recommended_zone"], "zone3")
        self.assertEqual(amb["active_status"], "achieved")
        self.assertFalse(amb["should_pivot"])
        for zid in ("zone1", "zone2", "zone3"):
            z = next(item for item in amb["zones"] if item["id"] == zid)
            self.assertEqual(z["feasibility_status"], "achieved")

    def test_save_amendments_and_confirm_amended_batch(self) -> None:
        _, batch = _execute_tool(
            self.conn,
            "propose_execution_actions",
            {
                "summary": "Initial proposal",
                "actions": [
                    {
                        "action_type": "create_task",
                        "title": "Original task title",
                        "owner_name": "Kabir Shah",
                        "priority": "medium",
                        "due_date": "2025-04-06",
                    }
                ],
            },
            "2025-04-03",
            "Festival Lead",
        )
        self.assertIsNotNone(batch)
        bid = batch["batch_id"]

        # Save amended task for later review
        amended = [
            {
                "action_type": "create_task",
                "title": "Amended task by Lead",
                "owner_name": "Riya Kapoor",
                "priority": "high",
                "due_date": "2025-04-05",
            }
        ]
        code, saved = _call_handler(
            self.db_path,
            "POST",
            "/api/actions/confirm",
            {"batch_id": bid, "decision": "save", "actions": amended, "actor_name": "Festival Lead"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(saved["decision"], "saved")
        pending = saved["bootstrap"]["pending_actions"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["actions"][0]["title"], "Amended task by Lead")
        self.assertEqual(pending[0]["actions"][0]["owner_name"], "Riya Kapoor")

        # Now approve & execute amended action
        code, executed = _call_handler(
            self.db_path,
            "POST",
            "/api/actions/confirm",
            {"batch_id": bid, "decision": "confirm", "actions": amended, "actor_name": "Festival Lead"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(executed["applied_count"], 1)
        self.assertEqual(len(executed["bootstrap"]["pending_actions"]), 0)
        self.assertTrue(
            any(
                t["title"] == "Amended task by Lead" and t["owner_name"] == "Riya Kapoor"
                for t in executed["bootstrap"]["tasks"]
            )
        )


if __name__ == "__main__":
    unittest.main()
