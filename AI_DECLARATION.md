# AI Collaboration & Prompt Engineering Declaration

**Candidate:** Ayush Singh — IIT Madras × RISA Labs Growth APM Assignment (Challenge B: Sponsorship Growth — Chennai Edition)  
**Deliverable:** CampusFest 2025 (Chennai) Sponsorship Growth Center + Two-Stage Gemini Decision → Flash Copilot  
**Live Hosted Product:** https://campusfest-production.up.railway.app  
**Strategy Deck:** [Ayush_Singh_RISA_Growth_Strategy.pdf](./Ayush_Singh_RISA_Growth_Strategy.pdf)  

---

## 1. Why This Declaration Exists (The 48-Hour Product Velocity Thesis)

Building a complete, production-hardened sponsorship command center inside a 48-hour sprint—covering Excel ETL with retry deduplication, point-in-time SQLite snapshotting, a risk-adjusted expected collectible cash ($\text{EV}_{\text{cash}}$) scoring engine, an automated Ambition Zone Feasibility Tracker, an interactive non-overlapping execution workspace, a two-stage tool-calling Gemini copilot, and a multi-threaded stress suite—would traditionally require 1–2 weeks of engineering effort.

Rather than avoiding AI or hiding its role, I treated AI as a **principal engineering accelerator** while retaining **100% human APM ownership** over:
1. **Metric & Problem Framing** (separating collected cash from `in_kind` commitments, avoiding observational causal traps).
2. **Domain Localization** (Chennai college & EV/SaaS market thesis breaking through the dataset's historical ₹2.0L ticket cap).
3. **Decision-Science Design** ($\text{EV}_{\text{cash}}$, 5 actionable partner subclasses, and time-decay Ambition Zones).
4. **UX Simplification & Adversarial QA** (catching real layout, state-sync, refresh-login, and temporal-leak bugs through hands-on testing).

---

## 2. AI Systems Used

| Layer | Model / Tool | Role in This Project |
| :--- | :--- | :--- |
| **Development Copilots** | **Google Antigravity (IDE / CLI Agent)** | Implemented Python backend (`db.py`, `analytics.py`, `copilot.py`, `server.py`), vanilla HTML/CSS/JS frontend, Docker/Railway/Render deployment manifests, unit tests (`tests/test_app.py`), and stress tests (`tests/stress_test.py`). |
| **In-App Stage 1 (Decision Engine)** | **Gemini `gemini-3.1-flash-lite`** (via Google AI Studio REST API) | Synthesizes remaining days to festival cutoff, active Ambition Zone gap, funnel bottlenecks, and campaign ROI into structured `Scale / Change / Stop` next steps (`consult_gemini_decision_model`), cached in SQLite `decision_cache` by pipeline mutation sequence. |
| **In-App Stage 2 (Conversational Responder)** | **Gemini `gemini-3.5-flash-lite`** (default, selectable across `gemini-3.5-flash`, `gemini-3.1-flash-lite`, `gemini-4-hydrogen`) | Consumes Stage 1 decisions plus 5 read/propose SQLite tools with automatic `429` / `503` / timeout failover rotation, `LOW` thinking level, and `thoughtSignature` preservation. |

---

## 3. Division of Ownership: Human APM Decisions vs. AI Execution

| Responsibility Area | What I (Human PM) Decided & Owned | What AI Accelerated |
| :--- | :--- | :--- |
| **Dataset Forensics & Cash Metric** | Rejected naive "sort sponsors by highest rupee ask". Distinguished signed value vs. bank cash collected and forced all `in_kind` deals (`₹2.40L` across 4 deals) to `₹0` cash EV. | Parsed `Sponsor Dataset.xlsx`, detected the 6 exact import-retry duplicate rows, and surfaced Kabir Shah's `126/180` brand bottleneck (`18` qualified leads with zero opportunities). |
| **Temporal & Schema Hygiene** | Decided to strip exact duplicate ID clones **without** collapsing legitimate stage progressions (`prospecting → partner_confirmed`), and required an operational ledger separate from historical facts. | Wrote `PRIMARY KEY` deduplication, append-only `opportunity_history` snapshots (`effective_at <= as_of_end`), `is_simulated` flagging, and SQLite `WAL` atomic resets. |
| **Chennai Localization & Ambition Zones** | Chose **Chennai** (college ecosystem + EV/Auto + Research Park B2B SaaS upside) and approved the 3-tier ladder: **Zone 1 (`₹18.0L`)**, **Zone 2 (`₹31.5L`)**, **Zone 3 (`₹52.0L`)**. | Calibrated time-decay weights (`new_bet_runway_inr` dropping to `₹0` once `days_left <= 10`) and computed real-time zone feasibility gaps. |
| **Product UX & Anti-Eyesore Design** | Insisted on a calm "to-and-fro" layout (left execution command center, right copilot), coordinator login showing Target vs. Achieved + countdown timer, Ambition Zone switch alerts, and a persisted Dark Mode toggle. | Built zero-dependency HTML/CSS/JS UI with instant client filtering, non-overlapping proposal workflows, and Dark/Light theme variables. |
| **Two-Stage Decision → Flash Architecture** | Diagnosed `400 API_KEY_INVALID` and `429` Hydrogen rate-limit errors during live testing, then directed splitting strategic reasoning (`Decision Model`) from user delivery (`Flash`). | Implemented `?key=` query-param auth, SQLite-cached Stage-1 decision briefings, automatic model rotation on `429`/`503`/timeouts, and token efficiency (`thinkingLevel: "LOW"`). |
| **Manual QA & Bug Discovery** | Personally stress-tested UI workflows and caught **4 critical bugs** (proposal overlay blocking chat scroll, cash collection vs. unfeasible zone status, refresh bypassing login, and stage-update UI snapback). | Traced root causes, patched frontend + backend atomic queries, and added automated regression & concurrency stress tests (`12` unit tests + `7` stress categories). |

---

## 4. Chronological Prompt & Iteration Log (How the System Was Built)

Below is the actual progression of product prompts, critiques, and debugging feedback I gave while building the system from dataset exploration to hosted production readiness:

### Stage 1 — Framing Actionable Growth Beyond Static Tables
- **Prompt Intent:** Challenged how an embedded Growth Copilot creates value beyond simply reading the Excel sheet for the largest rupee offer and sorting by value.
- **Outcome:** Shifted architecture from a passive FAQ bot to a live operational copilot with read + draft-proposal tools grounded in stage transition probability, cash-vs-kind support type, and campaign channel yield (`SC02`/`SC04`/`SC05` vs `SC01`/`SC03`/`SC06`).

### Stage 2 — Data Hygiene, Deduplication & Live Team Concurrency
- **Prompt Intent:** Directed cleaning duplicate/conflicting records while preserving longitudinal Jan–Apr campaign history, and questioned how a 4–5 coordinator team can update deals concurrently without manual or scheduled script re-runs.
- **Outcome:** Deduplicated only exact retry clones (`953 → 950` interactions, `434 → 433` qualifications, `230 → 228` opportunity history rows) while preserving stage timelines; backed all reads/writes with shared SQLite `WAL` + stateless per-turn tool calls so every chat answer reflects commits made seconds earlier.

### Stage 3 — Risk-Adjusted Expected Value & Partner Subclasses
- **Prompt Intent:** Proposed ranking every partner by Expected Value from contact/negotiation history and risk, creating clear partner subclasses, and gauging target stretch via an "ambition meter".
- **Outcome:** Formulated $\text{EV}_{\text{cash}} = \text{Deal Value} \times \text{IsCash} \times P(\text{Close}) \times P(\text{Collect Before Apr 12})$ and grouped all 180+ partners into 5 action tiers (`Tier 1 Lock-In`, `Tier 2 Closing Sprint`, `Tier 3 Untapped Qualified`, `Tier 4 Early`, `Tier 5 Stop / In-Kind`).

### Stage 4 — Grounding in Chennai & Locking Zones of Ambition
- **Prompt Intent:** Chose **Chennai** (campus & local corporate ecosystem) as the target market and adopted the **Zones of Ambition** framework.
- **Outcome:** Anchored Zone 1 (`₹18.00L` floor), Zone 2 (`₹31.50L` realistic base via closing Tier 2 + unlocking Kabir's 18 qualified leads), and Zone 3 (`₹52.00L` Chennai Stretch via `SC07` EV/Mobility Sprint & `SC08` Research Park SaaS Title tracks).

### Stage 5 — Coordinator UX, Countdown & Feasibility Pivot Tracker
- **Prompt Intent:** Selected the Gemini API (initially Hydrogen for low credit usage), specified a clean "not an eyesore" interface, coordinator login on startup displaying *Target vs. Achieved* + *Days Remaining*, and a feasibility predictor that warns when short runway (e.g., 1 week left) makes Zone 3 unrealistic so coordinators pivot early to Zone 1 or Zone 2.
- **Outcome:** Built the Hero Target/Achieved dual progress bar, interactive timeline testing chips (`Feb 20`, `Mar 15`, `Apr 3`, `Apr 5`, `Apr 9`), countdown urgency states, and automatic Ambition Pivot banner.

### Stage 6 — Live API Troubleshooting (`400` Key Error & `429` Quota Spike)
- **Prompt Intent:** Reported exact live runtime failures during key paste (`HTTP 400 API_KEY_INVALID` on a 53-char key) and subsequent `HTTP 429` rate-limiting on `gemini-4-hydrogen`, asking whether switching to Flash resolves throughput.
- **Outcome:** Fixed Google AI Studio auth to pass `?key=` safely via URL query parameter (never logged to disk), switched default responder to Flash with `LOW` thinking budget, and added automatic cross-model failover.

### Stage 7 — Two-Stage Decision Model → Flash Pipeline
- **Prompt Intent:** Directed implementing the Flash switch *while splitting strategic reasoning*: a **Gemini Decision Model** computes concrete next steps given remaining time, active target, and funnel factors, and **Flash** delivers concise, user-ready guidance from that structured output.
- **Outcome:** Implemented `consult_gemini_decision_model` backed by `gemini-3.1-flash-lite` + SQLite `decision_cache` (`Stage 1`) feeding `gemini-3.5-flash-lite` (`Stage 2`), saving latency and quota across follow-up questions.

### Stage 8 — Manual QA & Four Real-World Bug Catches
- **Prompt Intent:** Tested the live web app end-to-end as a team lead and reported 4 specific functional/UX failures:
  1. Task-amendment drawer overlapped the chatbot window, blocking scrolling and lacking minimize / save-for-later.
  2. Manually confirming/collecting cash past an "unfeasible" target didn't flip the zone badge to achieved.
  3. Refreshing the browser bypassed the Coordinator Login chooser.
  4. Changing a deal stage (e.g., `proposal_sent → negotiating`) flashed briefly and snapped back in the UI.
- **Outcome:** Replaced the chat overlay with a dedicated **Review & Amend** tab (with minimize, inline edit, row toggle, save-for-later, and approve), added achieved-before-ceiling precedence in `compute_ambition_tracker`, restored Login prompt on every reload, and fixed timestamp ordering (`MAX(rowid)` tie-breaking + clearing future snapshot history on manual edits) alongside regression unit tests.

### Stage 9 — Stress Testing, Dark Mode & Deployment Hardening
- **Prompt Intent:** Requested an automated stress-test suite mimicking how evaluators test production systems, added comfortable **Dark Mode**, and asked for this **AI Declaration** plus GitHub & cloud hosting steps.
- **Outcome:** Built and passed a 7-category stress suite (`tests/stress_test.py` including 30-thread concurrency torture, fuzzing, SQLi/XSS checks, and live Gemini adversarial prompting), implemented persisted Dark/Light themes, and packaged Docker/Railway/Render deployment configs.

---

## 5. Verification Guardrails Against AI Error & Hallucination

To ensure neither the coding assistant nor the runtime Gemini copilot fabricates metrics:
- **Deterministic Backend Math (`analytics.py`):** All rupee totals, $\text{EV}_{\text{cash}}$, funnel conversion counts, and Ambition Zone gaps are computed deterministically in Python/SQLite—never estimated by the LLM.
- **Explicit Uncertainty & Causal Discipline:** Simulated seed operational collections (`is_simulated=1`) are clearly flagged; `Sponsor activations` (`Beardo`) explicitly warn against drawing causal attendee-uplift conclusions from observational logs.
- **Automated Regression & Stress Coverage:**
  - `python3 -m unittest discover -s /Users/ayushsingh/RISA/tests -v` verifies deduplication, temporal isolation, zone transitions, CSV/tool correctness, the 4 bug fixes, and failover logic.
  - `tests/stress_test.py` stresses concurrency, atomic DB resets, input validation, `PRODUCTION=1` secret locks, and live API grounding.
