# CampusFest 2025 (Chennai) — Sponsorship Growth Center

A clean, production-hardened sponsorship command center (**Dark Mode default + Light toggle**) and embedded **Two-Stage Gemini Decision → Flash** AI Growth Copilot built on top of `Sponsor Dataset.xlsx` for **Challenge B: Sponsorship Growth (Chennai Edition)**.

### Live Submission Links
| Deliverable | Link / Location | Status |
| :--- | :--- | :--- |
| **Live Hosted Product (Railway)** | **https://campusfest-production.up.railway.app** | Verified (7/7 Stress Checks + Live Gemini Copilot Passed) |
| **Part 1 — Growth Strategy (3 Slides)** | **[Ayush_Singh_RISA_Growth_Strategy.pdf](./Ayush_Singh_RISA_Growth_Strategy.pdf)** ([HTML Source](./slides/CampusFest_Chennai_Strategy_Deck.html)) | Ready |
| **AI & Prompt Engineering Declaration** | **[AI_DECLARATION.md](./AI_DECLARATION.md)** | Complete 9-stage prompt & ownership log |

---

## 1. Strategic Thesis & Ambition Zones (Chennai Context)

Why **Chennai**?
- **Dense Technical & Youth Footfall:** IIT Madras, Anna University (CEG), SRM, VIT Chennai, Loyola, and Stella Maris concentrate engineering and consumer buyers (`50K+` target campus ecosystem).
- **Sector Alignment + Upside Beyond Historical Data:** In `Sponsor Dataset.xlsx`, *Consumer products* (`₹4.50L` confirmed + `₹6.50L` open) and *Mobility* (`₹4.45L` confirmed, highest avg ticket `₹1.11L`) drive the largest cash tickets—matching Chennai's Auto/EV ecosystem (TVS, Royal Enfield, Ather ecosystem). Historical deals cap at `₹2.0L` and omit B2B SaaS; expanding into Chennai SaaS & Research Park companies unlocks `₹4L–₹6L` Title/Hackathon tracks.

### Three-Zone Ambition Model
| Zone | Target | What It Takes |
| :--- | :--- | :--- |
| **Zone 1: Committed Floor** | **₹18.00L** | Collect 90% of the `₹20.00L` already signed across `20` `cash` confirmed deals (`₹13.25L` banked + `₹6.75L` pending; excludes `₹2.40L` across `4` `in_kind` deals). |
| **Zone 2: Realistic Base** | **₹31.50L** | Lock Zone 1 cash + close stalled `negotiating`/`proposal_sent` Tier 2 deals (`14` deals, `₹10.50L`) + convert Kabir's **18 unpitched `qualified` brands**. |
| **Zone 3: Chennai Stretch** | **₹52.00L** | Base Case + 2–3 Chennai SaaS/EV Title tracks (`SC07`/`SC08`, requiring `30d+` corporate PO runway) + scaling `SC02 Warm Intros` & `SC05 Creator Referrals`. |

---

## 2. How the System Works (Architecture & Data Hygiene)

### Deduplication vs. Append-Only Funnel History
1. **Exact Retry Deduplication (`db.py`):** Strips the 6 exact duplicate ID rows from `Sponsor Dataset.xlsx` (`3` in `Sponsor interactions`, `1` in `Brand qualification`, `2` in `Opportunity history`) using `PRIMARY KEY` / `UNIQUE` constraints without touching the source Excel file.
2. **Point-in-Time Snapshot Filtering (`analytics.py`):** Preserves all historical stage transitions (`prospecting -> contacted -> proposal_sent -> negotiating -> partner_confirmed`) and evaluates every query as of the selected `as_of_date` (`effective_at <= as_of_end`), preventing future data leakage.
3. **Sourced vs. Simulated / Operational Separation:**
   - **Sourced Facts (`is_simulated=0`):** Historical brands, contacts, `SC01`–`SC06` interactions, qualification transitions, `confirmed_value_inr`, `support_type` (`cash` vs `in_kind`), and `Sponsor activations`.
   - **Operational Ledger (`is_simulated=1` unless updated by user):** `opportunity_collections` (`cash_collected_inr` bank receipts vs. invoiced commitments), `campaign_operations` (budgets/spend/status), `SC07`/`SC08` Chennai strategic tracks, and `tasks`.

### Risk-Adjusted Expected Collectible Cash ($\text{EV}_{\text{cash}}$) & Subclasses
$$\text{EV}_{\text{cash}} = \text{Deal Value (₹)} \times \text{IsCash} \times P(\text{Close}) \times P(\text{Collect Before Apr 12})$$
- **Tier 1 (`Cash Lock-In`):** 20 confirmed `cash` deals (`₹20.00L` committed; tracks bank settlement vs. invoiced/not invoiced).
- **Tier 2 (`Closing Sprint`):** 14 open `cash` deals in `negotiating` (`₹7.20L`) and `proposal_sent` (`₹3.30L`).
- **Tier 3 (`Untapped Qualified`):** 18 `qualified` + 21 `engaged` brands with **no opportunity created yet** (Kabir Shah handoff bottleneck: `126/180` brands, `0` closed deals).
- **Tier 4 (`Early Pipeline`):** `contacted`, `prospecting`, and `unreviewed` leads.
- **Tier 5 (`Stop / In-Kind`):** `dormant`, `unqualified`, `lost`, `withdrawn`, and the 4 `in_kind` confirmed deals (`₹2.40L` barter -> `₹0` collectible cash).

### Ambition Zone Feasibility Tracker & Workspace UX
- **Feasibility Pivot Alerts:** Combines time-weighted $\text{EV}_{\text{cash}}$ pipeline ceilings (`₹48.92L` at `28d` left → `₹26.13L` at `9d` left) with remaining days (`new_bet_runway_inr` drops to `₹0` once `days_left <= 10`). When Zone 3 becomes unreachable, it displays exact rupee gaps and recommends pivoting to Zone 2 / Zone 1—while immediately flipping to **Goal Achieved ✓** whenever collected bank cash crosses a target.
- **Non-Overlapping Review & Amend Workflow:** Copilot task/pivot proposals route cleanly to a dedicated **Review & Amend** tab (with minimize, inline editing, Save for Later, and selective Approve & Execute) so chat transcripts stay readable at all times.
- **Persisted Dark / Light Mode + Startup Coordinator Login:** Defaults to a calm slate Dark Mode with 1-click toggle persisted in `localStorage`, and prompts for coordinator profile selection on every page refresh.

### Two-Stage Gemini Decision → Flash Copilot (`copilot.py`)
- **Stage 1 — Decision Model (`gemini-3.1-flash-lite`, SQLite-cached):** Evaluates `days_left`, active Ambition Zone target, funnel bottlenecks (`build_decision_factors`), and campaign ROI to emit structured `Scale / Change / Stop` decisions and prioritized next steps (`consult_gemini_decision_model`). Cached in `decision_cache` by state hash + `mutation_seq` so repeated chats consume zero extra Stage-1 quota.
- **Stage 2 — Flash Responder (`gemini-3.5-flash-lite`, default):** Consumes Stage 1's decision plan plus live SQLite tools (`get_growth_overview`, `query_partners_and_deals`, `analyze_campaigns_and_bottlenecks`, `inspect_brand_detail_and_uncertainty`, and `propose_execution_actions`) to answer questions clearly and draft 1-click confirmation tasks.
- **Automatic `429` / `503` / Timeout Rotation:** Rotates across `gemini-3.5-flash-lite → gemini-3.1-flash-lite → gemini-3.5-flash → gemini-4-hydrogen` on transient quota (`429`), demand (`503`), or read-timeout errors.
- Preserves raw model `content` turns (including `thoughtSignature`) during multi-turn function calling and never mutates operational tables without explicit user confirmation.

---

## 3. Running Locally & Verification

### Prerequisites
- Python 3.9+ with `openpyxl`.
- A Google AI Studio API key (`GEMINI_API_KEY`) for the live chatbot (the dashboard and data engine work out of the box even before entering a key).

### Configure API Key Safely (Optional via Terminal)
```bash
printf "Enter GEMINI_API_KEY (typing hidden): " && read -s val && echo && echo "GEMINI_API_KEY=$val" >> "/Users/ayushsingh/RISA/.env" && chmod 600 "/Users/ayushsingh/RISA/.env" && echo "Saved."
```
Or enter your key inside the web app's startup login modal / **Set Gemini Key** button.

### Start Local Server
```bash
python3 /Users/ayushsingh/RISA/server.py
```
Then open **http://127.0.0.1:8000** in your browser.

### Run Unit Tests & Live Stress Suite
```bash
python3 -m unittest discover -s /Users/ayushsingh/RISA/tests -v
python3 /Users/ayushsingh/RISA/tests/stress_test.py --live-url https://campusfest-production.up.railway.app
```

---

## 4. Pushing Updates & Production Hosting (Railway / Render)

`.gitignore` excludes `.env`, `*.db*`, and `__pycache__/`, keeping local secrets and SQLite test artifacts private.

### Railway Production Setup (Active)
- **Live URL:** `https://campusfest-production.up.railway.app`
- **Build & Health:** Configured via `Dockerfile` (`PRODUCTION=1`) and `railway.json` (`/api/health` healthcheck).
- **Persistent Disk:** Attach a Railway **Volume** mounted at `/data` (`GROWTH_DB_PATH=/data/growth_center.db`) so coordinator edits survive redeploys.
- **Environment Variable:** Set `GEMINI_API_KEY` in Railway Variables.

---

## 5. AI Declaration & Known Limitations
- **AI Transparency:** See **[AI_DECLARATION.md](./AI_DECLARATION.md)** for complete documentation of AI tools used, human-vs-AI decision boundaries, and the chronological 9-stage prompt log.
- **Dataset Caveats:** Historical `Sponsor Dataset.xlsx` records `confirmed_value_inr` as reported partnership value without bank statement timestamps; initial bank collection splits in `opportunity_collections` are simulated operational seed data clearly flagged with `is_simulated=1`.
- **Observational Correlation Warning:** `Sponsor activations` (`Beardo`, `Mosaic Mobility`, `Maple Devices`) link sponsorships to attendee campaigns observationally and cannot establish causal attendee uplift.
- **Single-Node Persistence:** SQLite (`WAL` mode) serves small team / evaluation concurrency cleanly; multi-region scaling would swap `db.py` to Postgres.
