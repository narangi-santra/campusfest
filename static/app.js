const state = {
  data: null,
  coordinator: "",
  scope: "all",
  activeTab: "partners",
  activeTier: "all",
  searchQuery: "",
  chatHistory: [],
  sessionTokens: 0,
  sessionApiKey: sessionStorage.getItem("cf_gemini_key") || "",
  selectedLoginRole: localStorage.getItem("cf_last_role") || "Festival Lead",
  selectedLoginZone: "zone2",
  theme: document.documentElement.dataset.theme || localStorage.getItem("cf_theme") || "dark",
  batchDrafts: {},
  collapsedBatches: {},
};

function applyTheme(theme) {
  const next = theme === "light" ? "light" : "dark";
  state.theme = next;
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("cf_theme", next);
  } catch (e) {}
  const btnText = next === "dark" ? "☀ Light" : "☾ Dark";
  const topLabel = document.getElementById("themeToggleLabel");
  if (topLabel) topLabel.textContent = btnText;
  const loginBtn = document.getElementById("loginThemeToggleBtn");
  if (loginBtn) loginBtn.textContent = btnText;
}

function toggleTheme() {
  applyTheme(state.theme === "dark" ? "light" : "dark");
}

function escapeAttr(val) {
  return String(val || "")
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

const ROLE_DESCRIPTIONS = {
  "Festival Lead": "Full Chennai portfolio & zone steering",
  "Riya Kapoor": "Warm Intros (SC02), LinkedIn & High-value closings",
  "Kabir Shah": "126 assigned brands, Inbound (SC04) & handoffs",
  "Nisha Rao": "Creator Referrals (SC05) & Tier 2 closings",
  "Meera Iyer": "EV / Enterprise closings & follow-ups",
};

function formatLakhs(inr) {
  const val = Number(inr || 0);
  if (val >= 100000) {
    return `₹${(val / 100000).toFixed(2)}L`;
  }
  return `₹${Math.round(val).toLocaleString("en-IN")}`;
}

function formatINR(inr) {
  return `₹${Math.round(Number(inr || 0)).toLocaleString("en-IN")}`;
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 3000);
}

async function api(url, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (state.sessionApiKey) {
    headers["X-Gemini-Key"] = state.sessionApiKey;
  }
  const resp = await fetch(url, { ...opts, headers });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

function renderMarkdownSafe(text) {
  const escaped = String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  const lines = escaped.split("\n");
  let html = "";
  let inList = false;
  for (const raw of lines) {
    const line = raw
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
    if (line.trim().startsWith("- ") || line.trim().startsWith("* ")) {
      if (!inList) {
        html += "<ul>";
        inList = true;
      }
      html += `<li>${line.trim().slice(2)}</li>`;
    } else {
      if (inList) {
        html += "</ul>";
        inList = false;
      }
      if (line.trim()) {
        html += `<p>${line}</p>`;
      }
    }
  }
  if (inList) html += "</ul>";
  return html || "<p></p>";
}

function renderAll() {
  const d = state.data;
  if (!d) return;

  // Header
  const coordLabel = state.coordinator || "Festival Lead";
  document.getElementById("headerCoordinatorLabel").textContent = coordLabel;
  document.getElementById("scopeAllBtn").classList.toggle("active", state.scope === "all");
  document.getElementById("scopeMyBtn").classList.toggle("active", state.scope === "mine");
  document.getElementById("scopeMyBtn").disabled = coordLabel === "Festival Lead";

  const hasKey = Boolean(d.api_status?.has_api_key || state.sessionApiKey);
  document.getElementById("apiKeyDot").className = `dot ${hasKey ? "dot-green" : "dot-amber"}`;
  document.getElementById("apiKeyLabel").textContent = hasKey ? "Gemini Ready" : "Set Gemini Key";

  const modelSel = document.getElementById("modelSelect");
  if (modelSel && d.api_status?.available_models) {
    const models = d.api_status.available_models;
    if (modelSel.options.length !== models.length) {
      modelSel.innerHTML = models
        .map((m) => `<option value="${m}">${m === "gemini-3.5-flash-lite" ? `${m} (Fast)` : m}</option>`)
        .join("");
    }
    modelSel.value = d.api_status.model || "gemini-3.5-flash-lite";
  }

  // Hero
  const k = d.kpis;
  const amb = d.ambition_tracker;
  const targetInr = amb.active_target_inr;
  const zoneLabel =
    amb.active_zone === "custom"
      ? "Custom Target"
      : (amb.zones.find((z) => z.id === amb.active_zone)?.short_label || amb.active_zone);

  document.getElementById("heroGreeting").textContent =
    `${coordLabel.toUpperCase()} · ${d.event?.display_name || "CAMPUSFEST CHENNAI"}`;
  document.getElementById("heroCollected").textContent = formatLakhs(k.cash_collected_inr);
  document.getElementById("heroTarget").textContent = formatLakhs(targetInr);
  document.getElementById("heroZoneName").textContent = zoneLabel;

  const pctCollected = targetInr > 0 ? Math.min(100, (k.cash_collected_inr / targetInr) * 100) : 0;
  const pctSigned = targetInr > 0 ? Math.min(100, (k.signed_cash_inr / targetInr) * 100) : 0;
  document.getElementById("progressCollectedBar").style.width = `${pctCollected.toFixed(1)}%`;
  document.getElementById("progressSignedBar").style.width = `${pctSigned.toFixed(1)}%`;
  document.getElementById("legendCollected").textContent = `${formatLakhs(k.cash_collected_inr)} (${pctCollected.toFixed(0)}%)`;
  document.getElementById("legendPending").textContent = formatLakhs(k.pending_collection_inr);
  document.getElementById("legendInKind").textContent = formatLakhs(k.in_kind_confirmed_inr);

  // Countdown
  document.getElementById("daysLeftNumber").textContent = String(d.days_left);
  document.getElementById("asOfDateInput").value = d.as_of_date;
  const cbox = document.getElementById("countdownBox");
  cbox.classList.remove("urgent", "tight");
  if (d.days_left <= 7) cbox.classList.add("urgent");
  else if (d.days_left <= 14) cbox.classList.add("tight");

  document.querySelectorAll(".preset-chip").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.date === d.as_of_date);
  });

  // Ambition Tracker
  document.getElementById("ceilingAmount").textContent = formatLakhs(amb.max_realistic_collectible_inr);
  document.getElementById("ceilingDays").textContent = String(d.days_left);

  const pivotBanner = document.getElementById("pivotBanner");
  if (amb.should_pivot) {
    pivotBanner.classList.remove("hidden");
    document.getElementById("pivotBannerText").textContent = amb.pivot_headline;
    const recZone = amb.zones.find((z) => z.id === amb.recommended_zone);
    document.getElementById("pivotActionBtn").textContent =
      `Pivot to ${recZone ? recZone.short_label : amb.recommended_zone.toUpperCase()}`;
    document.getElementById("pivotActionBtn").dataset.targetZone = amb.recommended_zone;
  } else {
    pivotBanner.classList.add("hidden");
  }

  renderZoneGrid(amb);
  renderDecisionRules(d.decision_factors);
  renderPartnersTab(d);
  renderCampaignsTab(d);
  renderTasksTab(d);
  renderPendingBatches(d.pending_actions || []);
  populateSelectOptions(d);
}

function renderDecisionRules(df) {
  const box = document.getElementById("decisionRulesPills");
  if (!box || !df) return;
  const scaleLabel = df.days_left >= 15 ? "SC02, SC04, SC05 + SC07/08" : "SC02, SC04, SC05";
  const changeLabel = df.change_pivots?.[0] ? df.change_pivots[0].slice(0, 58) : "Close Tier 2 sprint";
  const stopLabel = df.days_left <= 10 ? "Freeze SC01, SC06, In-Kind & new cold starts" : "Freeze SC01, SC06 & In-Kind";
  box.innerHTML = `
    <span class="rule-pill scale"><strong>SCALE:</strong> ${scaleLabel}</span>
    <span class="rule-pill change"><strong>CHANGE:</strong> ${changeLabel}</span>
    <span class="rule-pill stop"><strong>STOP:</strong> ${stopLabel}</span>
  `;
}

function renderZoneGrid(amb) {
  const grid = document.getElementById("zoneGrid");
  grid.innerHTML = amb.zones
    .map((z) => {
      let badgeCls = "badge-green";
      let badgeText = "On Track";
      if (z.feasibility_status === "achieved") {
        badgeCls = "badge-green";
        badgeText = "Goal Achieved ✓";
      } else if (z.feasibility_status === "stretch_possible") {
        badgeCls = "badge-amber";
        badgeText = "Stretch Possible";
      } else if (z.feasibility_status === "off_track_switch_recommended") {
        badgeCls = "badge-red";
        badgeText = "Off Track";
      }
      const gapText =
        z.feasibility_status === "achieved"
          ? "Target met in bank cash"
          : z.off_by_inr > 0
          ? `Off ceiling by ${formatLakhs(z.off_by_inr)}`
          : "Within realistic ceiling";
      return `
        <div class="zone-card ${z.is_active ? "active" : ""}">
          <div>
            <div class="zone-top">
              <span class="zone-name">${z.short_label}</span>
              <span class="badge ${badgeCls}">${badgeText}</span>
            </div>
            <div class="zone-target">${formatLakhs(z.target_inr)}</div>
            <p class="zone-reason">${z.reason}</p>
          </div>
          <div class="zone-footer">
            <span class="sub-meta">${gapText}</span>
            ${
              z.is_active
                ? '<span class="badge badge-blue">Active Target</span>'
                : `<button class="ghost-btn-xs" onclick="setZone('${z.id}')">Set Active</button>`
            }
          </div>
        </div>
      `;
    })
    .join("");
}

function renderPartnersTab(d) {
  let list = d.partners || [];
  if (state.scope === "mine" && state.coordinator && state.coordinator !== "Festival Lead") {
    list = list.filter((p) => p.owner_name === state.coordinator);
  }
  document.getElementById("tabPartnersCount").textContent = String(list.length);

  // Tier filter chips
  const tierOrder = [
    { id: "all", label: "All" },
    { id: "tier_1_lockin", label: "Tier 1: Lock-In" },
    { id: "tier_2_sprint", label: "Tier 2: Sprint" },
    { id: "tier_3_untapped", label: "Tier 3: Untapped" },
    { id: "tier_4_early", label: "Tier 4: Early" },
    { id: "tier_5_stop", label: "Tier 5: Stop / In-Kind" },
  ];
  const counts = {};
  for (const p of list) counts[p.tier] = (counts[p.tier] || 0) + 1;

  document.getElementById("tierChips").innerHTML = tierOrder
    .map((t) => {
      const cnt = t.id === "all" ? list.length : counts[t.id] || 0;
      return `<button class="tier-chip ${state.activeTier === t.id ? "active" : ""}" onclick="setTierFilter('${t.id}')">${t.label} (${cnt})</button>`;
    })
    .join("");

  let filtered = list;
  if (state.activeTier !== "all") {
    filtered = filtered.filter((p) => p.tier === state.activeTier);
  }
  if (state.searchQuery) {
    const q = state.searchQuery.toLowerCase();
    filtered = filtered.filter(
      (p) =>
        (p.brand_name || "").toLowerCase().includes(q) ||
        (p.industry || "").toLowerCase().includes(q) ||
        (p.owner_name || "").toLowerCase().includes(q) ||
        (p.campaign_name || "").toLowerCase().includes(q)
    );
  }

  const tbody = document.getElementById("partnersTableBody");
  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="sub-meta">No partners match your filter.</td></tr>';
    return;
  }

  tbody.innerHTML = filtered
    .slice(0, 120)
    .map((p) => {
      const tierBadge =
        p.tier === "tier_1_lockin"
          ? '<span class="badge badge-green">Tier 1</span>'
          : p.tier === "tier_2_sprint"
          ? '<span class="badge badge-amber">Tier 2</span>'
          : p.tier === "tier_3_untapped"
          ? '<span class="badge badge-blue">Tier 3</span>'
          : p.tier === "tier_5_stop"
          ? '<span class="badge badge-slate">Tier 5</span>'
          : '<span class="badge badge-slate">Tier 4</span>';

      const payText =
        p.support_type === "in_kind"
          ? '<span class="badge badge-slate">in_kind (₹0 cash)</span>'
          : p.stage === "partner_confirmed"
          ? `<span class="badge ${p.payment_status === "collected" ? "badge-green" : "badge-amber"}">${p.payment_status}</span>`
          : `<span class="sub-meta">${p.stage}</span>`;

      let actionCell = "";
      if (p.record_type === "opportunity") {
        const stages = ["prospecting", "contacted", "proposal_sent", "negotiating", "partner_confirmed", "lost"];
        const stageOptions = stages
          .map((s) => `<option value="${s}" ${p.stage === s ? "selected" : ""}>${s}</option>`)
          .join("");
        const collectBtn =
          p.stage === "partner_confirmed" && p.support_type === "cash" && p.payment_status !== "collected"
            ? `<button class="btn-primary-sm" style="margin-top:4px;" onclick="markCashCollected('${p.opportunity_id}')">Mark Collected</button>`
            : "";
        actionCell = `
          <select class="inline-select" onchange="updateOpportunityStage('${p.opportunity_id}', this.value)">
            ${stageOptions}
          </select>
          <div>${collectBtn}</div>
        `;
      } else {
        actionCell =
          p.qualification_status === "qualified" || p.qualification_status === "engaged"
            ? `<button class="btn-primary-sm" onclick="openDealFromBrand('${p.brand_id}', '${p.brand_name.replace(/'/g, "\\'")}', '${p.owner_name.replace(/'/g, "\\'")}', '${p.campaign_id}')">+ Open Deal</button>`
            : '<span class="sub-meta">No deal</span>';
      }

      return `
        <tr>
          <td>
            <button class="brand-link" onclick="inspectBrand('${p.brand_id}')">${p.brand_name}</button>
            <div class="sub-meta">${tierBadge} ${p.industry} · ${p.interaction_count} touches</div>
          </td>
          <td>
            <div>${p.owner_name}</div>
            <div class="sub-meta">${p.campaign_id} ${p.campaign_name || ""}</div>
          </td>
          <td>${payText}</td>
          <td class="num-col">${p.raw_value_inr > 0 ? formatINR(p.raw_value_inr) : "—"}</td>
          <td class="num-col"><strong>${formatINR(p.ev_cash_inr)}</strong></td>
          <td>${actionCell}</td>
        </tr>
      `;
    })
    .join("");
}

function renderCampaignsTab(d) {
  const k = d.kpis;
  const steps = [
    { num: k.brands_total, lbl: "Total Brands" },
    { num: k.brands_qualified, lbl: "Qualified Brands" },
    { num: k.opportunities_total, lbl: "Opportunities" },
    { num: `${k.confirmed_cash_count} (+${k.confirmed_in_kind_count} kind)`, lbl: "Confirmed Cash" },
    { num: formatLakhs(k.cash_collected_inr), lbl: "Cash Collected" },
  ];
  document.getElementById("funnelStrip").innerHTML = steps
    .map((s) => `<div class="funnel-step"><div class="funnel-step-num">${s.num}</div><div class="funnel-step-lbl">${s.lbl}</div></div>`)
    .join("");

  const statuses = ["scale", "active", "planned", "paused", "stop_recommended"];
  document.getElementById("campaignsTableBody").innerHTML = (d.campaigns || [])
    .map((c) => {
      const opts = statuses
        .map((st) => `<option value="${st}" ${c.op_status === st ? "selected" : ""}>${st}</option>`)
        .join("");
      return `
        <tr>
          <td>
            <strong>${c.sponsor_campaign_id} · ${c.campaign_name}</strong>
            <div class="sub-meta">${c.channel} · Owner: ${c.owner_name}${c.is_simulated ? " · Chennai Bet" : ""}</div>
          </td>
          <td class="num-col">${c.touched_brands} → ${c.qualified_brands}</td>
          <td class="num-col">${c.opps_created} → ${c.confirmed_cash_count}</td>
          <td class="num-col"><strong>${formatINR(c.cash_collected_inr)}</strong><div class="sub-meta">Signed: ${formatINR(c.confirmed_cash_inr)}</div></td>
          <td class="num-col">${formatINR(c.budget_inr)} / ${formatINR(c.spend_inr)}</td>
          <td>
            <select class="inline-select" onchange="updateCampaignStatus('${c.sponsor_campaign_id}', this.value)">
              ${opts}
            </select>
          </td>
        </tr>
      `;
    })
    .join("");
}

function renderTasksTab(d) {
  let tasks = d.tasks || [];
  if (state.scope === "mine" && state.coordinator && state.coordinator !== "Festival Lead") {
    tasks = tasks.filter((t) => t.owner_name === state.coordinator);
  }
  const openCount = tasks.filter((t) => t.status !== "done").length;
  document.getElementById("tabTasksCount").textContent = String(openCount);

  document.getElementById("tasksList").innerHTML = tasks.length
    ? tasks
        .map((t) => {
          const isDone = t.status === "done";
          const prioBadge =
            t.priority === "high"
              ? '<span class="badge badge-red">high</span>'
              : t.priority === "medium"
              ? '<span class="badge badge-amber">medium</span>'
              : '<span class="badge badge-slate">low</span>';
          return `
            <div class="task-item ${isDone ? "done" : ""}">
              <input type="checkbox" ${isDone ? "checked" : ""} onchange="toggleTask('${t.task_id}', this.checked)" />
              <div style="flex:1;">
                <div class="task-title">${t.title}</div>
                <div class="task-meta">
                  ${prioBadge}
                  <span>Owner: <strong>${t.owner_name}</strong></span>
                  <span>Due: ${t.due_date || "—"}</span>
                  <span>By: ${t.created_by}</span>
                </div>
              </div>
            </div>
          `;
        })
        .join("")
    : '<div class="sub-meta">No tasks for this filter yet.</div>';
}

function switchTab(tabId) {
  state.activeTab = tabId;
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
}

function renderPendingBatches(batches) {
  const countBadge = document.getElementById("tabProposalsCount");
  if (countBadge) countBadge.textContent = String(batches.length);

  const chatNotice = document.getElementById("chatProposalNotice");
  if (chatNotice) {
    if (!batches.length) {
      chatNotice.classList.add("hidden");
      chatNotice.innerHTML = "";
    } else {
      chatNotice.classList.remove("hidden");
      chatNotice.innerHTML = `<span>${batches.length} Pending Copilot Proposal${batches.length > 1 ? "s" : ""} ready</span><span>Review &amp; Amend →</span>`;
    }
  }

  const activeIds = new Set(batches.map((b) => b.batch_id));
  for (const existingId of Object.keys(state.batchDrafts)) {
    if (!activeIds.has(existingId)) {
      delete state.batchDrafts[existingId];
      delete state.collapsedBatches[existingId];
    }
  }
  for (const b of batches) {
    if (!state.batchDrafts[b.batch_id]) {
      state.batchDrafts[b.batch_id] = (b.actions || []).map((a) => ({
        _included: true,
        ...a,
      }));
    }
  }

  const listEl = document.getElementById("proposalsManagerList");
  if (!listEl) return;
  if (!batches.length) {
    listEl.innerHTML =
      '<div class="sub-meta" style="padding:12px;">No pending Copilot proposals. Ask Growth Copilot to recommend tasks or zone switches to review them here without covering your chat.</div>';
    return;
  }

  const owners = (state.data?.coordinators || ["Riya Kapoor", "Kabir Shah", "Nisha Rao", "Meera Iyer"]).filter(
    (c) => c !== "Festival Lead"
  );

  listEl.innerHTML = batches
    .map((b) => {
      const collapsed = Boolean(state.collapsedBatches[b.batch_id]);
      const draftRows = state.batchDrafts[b.batch_id] || [];
      const rowsHtml = draftRows
        .map((a, idx) => {
          const ownerOpts = ["Festival Lead", ...owners]
            .map((o) => `<option value="${escapeAttr(o)}" ${(a.owner_name || "Riya Kapoor") === o ? "selected" : ""}>${escapeAttr(o)}</option>`)
            .join("");
          const prioOpts = ["high", "medium", "low"]
            .map((p) => `<option value="${p}" ${(a.priority || "high") === p ? "selected" : ""}>${p}</option>`)
            .join("");

          let extraCtrl = `<input type="date" value="${escapeAttr(a.due_date || state.data?.as_of_date || "2025-04-06")}" onchange="updateDraftField('${b.batch_id}', ${idx}, 'due_date', this.value)" />`;
          if (a.action_type === "switch_ambition_zone") {
            extraCtrl = `<select onchange="updateDraftField('${b.batch_id}', ${idx}, 'target_zone', this.value)">${["zone1", "zone2", "zone3"]
              .map((z) => `<option value="${z}" ${(a.target_zone || "zone2") === z ? "selected" : ""}>${z.toUpperCase()}</option>`)
              .join("")}</select>`;
          } else if (a.action_type === "update_campaign_status") {
            extraCtrl = `<select onchange="updateDraftField('${b.batch_id}', ${idx}, 'op_status', this.value)">${["scale", "active", "paused", "stop_recommended"]
              .map((s) => `<option value="${s}" ${(a.op_status || "paused") === s ? "selected" : ""}>${s}</option>`)
              .join("")}</select>`;
          } else if (a.action_type === "create_opportunity_from_brand") {
            extraCtrl = `<input type="number" step="5000" value="${Number(a.proposed_value_inr || 80000)}" onchange="updateDraftField('${b.batch_id}', ${idx}, 'proposed_value_inr', Number(this.value))" />`;
          }

          return `
            <div class="proposal-action-row">
              <input type="checkbox" ${a._included !== false ? "checked" : ""} onchange="updateDraftField('${b.batch_id}', ${idx}, '_included', this.checked)" title="Include when executing" />
              <input type="text" value="${escapeAttr(a.title || "")}" onchange="updateDraftField('${b.batch_id}', ${idx}, 'title', this.value)" />
              <select onchange="updateDraftField('${b.batch_id}', ${idx}, 'owner_name', this.value)">${ownerOpts}</select>
              <select onchange="updateDraftField('${b.batch_id}', ${idx}, 'priority', this.value)">${prioOpts}</select>
              ${extraCtrl}
              <button class="ghost-btn-xs" type="button" onclick="removeDraftRow('${b.batch_id}', ${idx})" title="Remove row">×</button>
            </div>
          `;
        })
        .join("");

      return `
        <div class="proposal-batch-card">
          <div class="proposal-batch-head">
            <div>
              <strong style="font-size:12.5px;">${escapeAttr(b.batch_id)} · ${escapeAttr(b.summary)}</strong>
              <div class="sub-meta">${draftRows.length} action item(s)</div>
            </div>
            <button class="ghost-btn-xs" type="button" onclick="toggleBatchCollapse('${b.batch_id}')">
              ${collapsed ? "Expand" : "Minimize"}
            </button>
          </div>
          ${
            collapsed
              ? ""
              : `
            <div class="proposal-batch-body">${rowsHtml}</div>
            <div class="proposal-batch-footer">
              <div style="display:flex;gap:6px;">
                <button class="ghost-btn-xs" type="button" onclick="addDraftAction('${b.batch_id}')">+ Add Task Row</button>
                <button class="ghost-btn-xs" type="button" onclick="saveBatchDraft('${b.batch_id}')">Save for Later</button>
              </div>
              <div style="display:flex;gap:6px;">
                <button class="btn-primary-sm" type="button" onclick="confirmBatchDraft('${b.batch_id}')">Approve &amp; Execute Checked</button>
                <button class="ghost-btn-xs" type="button" onclick="decideBatch('${b.batch_id}', 'dismiss')">Dismiss</button>
              </div>
            </div>
          `
          }
        </div>
      `;
    })
    .join("");
}

function toggleBatchCollapse(batchId) {
  state.collapsedBatches[batchId] = !state.collapsedBatches[batchId];
  renderPendingBatches(state.data?.pending_actions || []);
}

function updateDraftField(batchId, idx, field, value) {
  const rows = state.batchDrafts[batchId];
  if (rows && rows[idx]) {
    rows[idx][field] = value;
  }
}

function removeDraftRow(batchId, idx) {
  const rows = state.batchDrafts[batchId];
  if (rows) {
    rows.splice(idx, 1);
    renderPendingBatches(state.data?.pending_actions || []);
  }
}

function addDraftAction(batchId) {
  if (!state.batchDrafts[batchId]) state.batchDrafts[batchId] = [];
  state.batchDrafts[batchId].push({
    _included: true,
    action_type: "create_task",
    title: "Follow up priority sponsor",
    owner_name: state.coordinator && state.coordinator !== "Festival Lead" ? state.coordinator : "Riya Kapoor",
    priority: "high",
    due_date: state.data?.as_of_date || "2025-04-06",
  });
  renderPendingBatches(state.data?.pending_actions || []);
}

function _stripDraftMeta(rows) {
  return (rows || []).map(({ _included, ...rest }) => rest);
}

async function saveBatchDraft(batchId) {
  const actions = _stripDraftMeta(state.batchDrafts[batchId] || []);
  const res = await api("/api/actions/confirm", {
    method: "POST",
    body: JSON.stringify({
      batch_id: batchId,
      decision: "save",
      actions,
      actor_name: state.coordinator || "Festival Lead",
      as_of_date: state.data.as_of_date,
    }),
  });
  state.data = res.bootstrap;
  delete state.batchDrafts[batchId];
  renderAll();
  showToast("Saved amendments for later.");
}

async function confirmBatchDraft(batchId) {
  const checked = (state.batchDrafts[batchId] || []).filter((r) => r._included !== false);
  if (!checked.length) {
    showToast("Check at least one action row to execute.");
    return;
  }
  const actions = _stripDraftMeta(checked);
  const res = await api("/api/actions/confirm", {
    method: "POST",
    body: JSON.stringify({
      batch_id: batchId,
      decision: "confirm",
      actions,
      actor_name: state.coordinator || "Festival Lead",
      as_of_date: state.data.as_of_date,
    }),
  });
  state.data = res.bootstrap;
  delete state.batchDrafts[batchId];
  renderAll();
  showToast(`Executed ${res.applied_count} amended action(s).`);
}

function populateSelectOptions(d) {
  const owners = (d.coordinators || []).filter((c) => c !== "Festival Lead");
  const taskOwner = document.getElementById("taskOwnerSelect");
  const npOwner = document.getElementById("npOwner");
  if (taskOwner && !taskOwner.options.length) {
    taskOwner.innerHTML = owners.map((o) => `<option value="${o}">${o}</option>`).join("");
  }
  if (npOwner && !npOwner.options.length) {
    npOwner.innerHTML = owners.map((o) => `<option value="${o}">${o}</option>`).join("");
  }
  const npCamp = document.getElementById("npCampaign");
  if (npCamp) {
    npCamp.innerHTML = (d.campaigns || [])
      .map((c) => `<option value="${c.sponsor_campaign_id}">${c.sponsor_campaign_id} · ${c.campaign_name}</option>`)
      .join("");
    npCamp.value = "SC07";
  }
}

/* Interactive Mutations */
async function refreshBootstrap(asOfDate = null) {
  const qs = asOfDate ? `?as_of=${encodeURIComponent(asOfDate)}` : "";
  state.data = await api(`/api/bootstrap${qs}`);
  renderAll();
}

async function setZone(zoneId) {
  state.data = await api("/api/settings", {
    method: "POST",
    body: JSON.stringify({ active_zone: zoneId }),
  });
  renderAll();
  showToast(`Target switched to ${zoneId.toUpperCase()}`);
}

async function setSnapshotDate(dateStr) {
  state.data = await api("/api/settings", {
    method: "POST",
    body: JSON.stringify({ as_of_date: dateStr }),
  });
  renderAll();
}

function setTierFilter(tier) {
  state.activeTier = tier;
  renderPartnersTab(state.data);
}

async function updateOpportunityStage(oid, stage) {
  state.data = await api("/api/opportunities/update", {
    method: "POST",
    body: JSON.stringify({ opportunity_id: oid, stage, as_of_date: state.data.as_of_date }),
  });
  renderAll();
  showToast(`Updated ${oid} to ${stage}`);
}

async function markCashCollected(oid) {
  state.data = await api("/api/opportunities/update", {
    method: "POST",
    body: JSON.stringify({
      opportunity_id: oid,
      stage: "partner_confirmed",
      payment_status: "collected",
      as_of_date: state.data.as_of_date,
    }),
  });
  renderAll();
  showToast(`Recorded bank cash collected for ${oid}`);
}

async function openDealFromBrand(brandId, brandName, ownerName, campaignId) {
  state.data = await api("/api/opportunities/create", {
    method: "POST",
    body: JSON.stringify({
      brand_id: brandId,
      brand_name: brandName,
      owner_name: ownerName === "Kabir Shah" ? "Riya Kapoor" : ownerName,
      campaign_id: campaignId || "SC05",
      stage: "proposal_sent",
      proposed_value_inr: 80000,
      support_type: "cash",
      as_of_date: state.data.as_of_date,
    }),
  });
  renderAll();
  showToast(`Opened proposal for ${brandName}`);
}

async function updateCampaignStatus(cid, opStatus) {
  state.data = await api("/api/campaigns/update", {
    method: "POST",
    body: JSON.stringify({ sponsor_campaign_id: cid, op_status: opStatus, as_of_date: state.data.as_of_date }),
  });
  renderAll();
  showToast(`Campaign ${cid} set to ${opStatus}`);
}

async function toggleTask(tid, checked) {
  state.data = await api("/api/tasks/update", {
    method: "POST",
    body: JSON.stringify({ task_id: tid, status: checked ? "done" : "todo", as_of_date: state.data.as_of_date }),
  });
  renderAll();
}

async function decideBatch(batchId, decision) {
  const res = await api("/api/actions/confirm", {
    method: "POST",
    body: JSON.stringify({
      batch_id: batchId,
      decision,
      actor_name: state.coordinator || "Festival Lead",
      as_of_date: state.data.as_of_date,
    }),
  });
  state.data = res.bootstrap;
  renderAll();
  showToast(decision === "confirm" ? `Executed ${res.applied_count} action(s)` : "Dismissed proposal");
}

async function inspectBrand(brandId) {
  const detail = await api(`/api/brand/${encodeURIComponent(brandId)}?as_of=${encodeURIComponent(state.data.as_of_date)}`);
  if (!detail.found) return;
  document.getElementById("bdTitle").textContent = `${detail.brand.brand_name} (${detail.brand.brand_id})`;
  document.getElementById("bdSubtitle").textContent = `${detail.brand.industry} · Owner: ${detail.brand.owner_name} · As of ${detail.as_of_date}`;

  const interHtml = detail.interactions
    .slice(-8)
    .reverse()
    .map((i) => `<li><strong>${i.occurred_at.slice(0, 10)}</strong> [${i.campaign_name}] ${i.event_type} → ${i.outcome || ""}</li>`)
    .join("");

  const histHtml = detail.opportunity_history
    .map((h) => `<li><strong>${h.effective_at.slice(0, 10)}</strong>: ${h.stage} · Proposed ${formatINR(h.proposed_value_inr)} · Confirmed ${formatINR(h.confirmed_value_inr)}</li>`)
    .join("");

  const limHtml = detail.data_limitations.map((l) => `<li>${l}</li>`).join("");

  document.getElementById("bdContent").innerHTML = `
    <div class="bd-box">
      <strong>Contacts (${detail.contacts.length})</strong>
      <div>${detail.contacts.map((c) => `${c.contact_name} (${c.job_title || "Partner Contact"})`).join(", ") || "None recorded"}</div>
    </div>
    <div class="bd-box">
      <strong>Opportunity Stage History (${detail.opportunity_history.length})</strong>
      <ul>${histHtml || "<li>No opportunity created yet</li>"}</ul>
    </div>
    <div class="bd-box">
      <strong>Recent Interactions (showing up to 8 of ${detail.interactions.length})</strong>
      <ul>${interHtml || "<li>No interactions recorded</li>"}</ul>
    </div>
    <div class="bd-box" style="background: var(--amber-soft); border-color: var(--amber-border);">
      <strong>Data Evidence &amp; Limitations</strong>
      <ul>${limHtml}</ul>
    </div>
  `;
  document.getElementById("brandDetailModal").classList.remove("hidden");
}

/* Chat */
function appendChatMessage(role, htmlOrText, metaLabel) {
  const container = document.getElementById("chatMessages");
  const div = document.createElement("div");
  div.className = `msg msg-${role}`;
  div.innerHTML = `
    <div class="msg-meta">${metaLabel}</div>
    <div class="msg-body">${role === "user" ? `<p>${htmlOrText.replace(/</g, "&lt;")}</p>` : renderMarkdownSafe(htmlOrText)}</div>
  `;
  container.appendChild(div);
  container.scrollTop = container.scrollHeight;
}

async function sendChatMessage(text) {
  const trimmed = text.trim();
  if (!trimmed) return;
  const input = document.getElementById("chatInput");
  const btn = document.getElementById("chatSendBtn");
  input.value = "";
  appendChatMessage("user", trimmed, state.coordinator || "Festival Lead");
  btn.disabled = true;
  btn.textContent = "...";

  try {
    const selectedModel =
      document.getElementById("modelSelect")?.value ||
      state.data?.api_status?.model ||
      "gemini-3.5-flash-lite";
    const res = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message: trimmed,
        history: state.chatHistory,
        as_of_date: state.data?.as_of_date,
        coordinator: state.coordinator || "Festival Lead",
        model: selectedModel,
      }),
    });

    if (res.needs_api_key) {
      appendChatMessage("assistant", res.reply, "Growth Copilot · API Key Needed");
      document.getElementById("apiKeyModal").classList.remove("hidden");
      return;
    }

    state.chatHistory.push({ role: "user", content: trimmed });
    state.chatHistory.push({ role: "assistant", content: res.reply });
    const tok = res.usage?.totalTokenCount || 0;
    state.sessionTokens += tok;
    document.getElementById("tokenBadge").textContent = `${state.sessionTokens.toLocaleString()} tok`;

    const toolsTag = res.used_tools?.length ? `Grounded: ${[...new Set(res.used_tools)].join(", ")}` : "Direct reply";
    const modelTag = res.decision_model
      ? `Decision: ${res.decision_model} → ${res.model || selectedModel}`
      : `Model: ${res.model || selectedModel}`;
    appendChatMessage("assistant", res.reply, `${modelTag} · ${toolsTag}`);

    if (res.bootstrap) {
      state.data = res.bootstrap;
      renderAll();
    }
  } catch (err) {
    appendChatMessage("assistant", `Error: ${err.message}`, "Growth Copilot · Error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Send";
  }
}

/* Login Modal */
function renderLoginModal() {
  const d = state.data;
  if (!d) return;
  const roleGrid = document.getElementById("loginRoleGrid");
  roleGrid.innerHTML = d.coordinators
    .map(
      (c) => `
      <button type="button" class="role-card ${state.selectedLoginRole === c ? "selected" : ""}" onclick="selectLoginRole('${c}')">
        <div style="font-weight:700;font-size:13px;">${c}</div>
        <div class="sub-meta">${ROLE_DESCRIPTIONS[c] || ""}</div>
      </button>
    `
    )
    .join("");

  const zoneGrid = document.getElementById("loginZoneGrid");
  zoneGrid.innerHTML = d.ambition_tracker.zones
    .map(
      (z) => `
      <button type="button" class="login-zone-card ${state.selectedLoginZone === z.id ? "selected" : ""}" onclick="selectLoginZone('${z.id}')">
        <div style="font-weight:700;font-size:13px;">${z.short_label} · ${formatLakhs(z.target_inr)}</div>
        <div class="sub-meta">${z.summary}</div>
      </button>
    `
    )
    .join("");

  const badge = document.getElementById("loginKeyStatusBadge");
  const hasKey = Boolean(d.api_status?.has_api_key || state.sessionApiKey);
  badge.textContent = hasKey ? "Connected" : "Not configured yet";
  badge.className = `inline-badge ${hasKey ? "badge-green" : "badge-amber"}`;
}

function selectLoginRole(role) {
  state.selectedLoginRole = role;
  renderLoginModal();
}

function selectLoginZone(zoneId) {
  state.selectedLoginZone = zoneId;
  renderLoginModal();
}

function wireEvents() {
  applyTheme(state.theme);
  const topThemeBtn = document.getElementById("themeToggleBtn");
  if (topThemeBtn) topThemeBtn.onclick = toggleTheme;
  const loginThemeBtn = document.getElementById("loginThemeToggleBtn");
  if (loginThemeBtn) loginThemeBtn.onclick = toggleTheme;

  document.getElementById("scopeAllBtn").onclick = () => {
    state.scope = "all";
    renderAll();
  };
  document.getElementById("scopeMyBtn").onclick = () => {
    state.scope = "mine";
    renderAll();
  };

  document.getElementById("switchCoordinatorBtn").onclick = () => {
    state.selectedLoginRole = state.coordinator || "Festival Lead";
    state.selectedLoginZone = state.data?.settings?.active_zone || "zone2";
    renderLoginModal();
    document.getElementById("loginModal").classList.remove("hidden");
  };

  document.getElementById("enterWorkspaceBtn").onclick = async () => {
    const keyVal = document.getElementById("loginApiKeyInput").value.trim();
    const persist = document.getElementById("loginPersistKeyChk").checked;
    if (keyVal) {
      if (persist) {
        await api("/api/config/apikey", { method: "POST", body: JSON.stringify({ api_key: keyVal, persist_env: true }) });
      } else {
        state.sessionApiKey = keyVal;
        sessionStorage.setItem("cf_gemini_key", keyVal);
      }
      document.getElementById("loginApiKeyInput").value = "";
    }
    state.coordinator = state.selectedLoginRole;
    localStorage.setItem("cf_last_role", state.coordinator);
    state.scope = state.coordinator === "Festival Lead" ? "all" : "mine";
    await setZone(state.selectedLoginZone);
    document.getElementById("loginModal").classList.add("hidden");
  };

  document.getElementById("apiKeyPillBtn").onclick = () => {
    document.getElementById("apiKeyModal").classList.remove("hidden");
  };
  document.getElementById("closeApiKeyModalBtn").onclick = () => {
    document.getElementById("apiKeyModal").classList.add("hidden");
  };
  document.getElementById("saveApiKeyBtn").onclick = async () => {
    const keyVal = document.getElementById("settingsApiKeyInput").value.trim();
    const persist = document.getElementById("settingsPersistKeyChk").checked;
    if (!keyVal) {
      showToast("Enter a valid API key.");
      return;
    }
    if (persist) {
      await api("/api/config/apikey", { method: "POST", body: JSON.stringify({ api_key: keyVal, persist_env: true }) });
    } else {
      state.sessionApiKey = keyVal;
      sessionStorage.setItem("cf_gemini_key", keyVal);
    }
    document.getElementById("settingsApiKeyInput").value = "";
    document.getElementById("apiKeyModal").classList.add("hidden");
    await refreshBootstrap(state.data?.as_of_date);
    showToast("Gemini API key saved.");
  };

  document.getElementById("resetDemoBtn").onclick = async () => {
    state.data = await api("/api/reset", { method: "POST", body: JSON.stringify({}) });
    renderAll();
    showToast("Demo data restored to original Excel snapshot.");
  };

  document.getElementById("asOfDateInput").onchange = (e) => setSnapshotDate(e.target.value);
  document.querySelectorAll(".preset-chip").forEach((btn) => {
    btn.onclick = () => setSnapshotDate(btn.dataset.date);
  });

  document.getElementById("pivotActionBtn").onclick = (e) => {
    const tz = e.target.dataset.targetZone || "zone2";
    setZone(tz);
  };

  document.getElementById("generateNextStepsBtn").onclick = () => {
    sendChatMessage(
      "Given our remaining days and active target, run the decision model and give our prioritized Scale/Change/Stop plan and next steps."
    );
  };

  document.getElementById("modelSelect").onchange = async (e) => {
    state.data = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ default_model: e.target.value }),
    });
    renderAll();
    showToast(`Responder model set to ${e.target.value}`);
  };

  document.getElementById("customTargetBtn").onclick = async () => {
    const val = prompt("Enter custom cash target in INR (e.g. 2500000 for ₹25L):", String(state.data?.ambition_tracker?.active_target_inr || 3150000));
    if (!val) return;
    const num = Number(val);
    if (!Number.isFinite(num) || num <= 0) return;
    state.data = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ active_zone: "custom", custom_target_inr: num }),
    });
    renderAll();
  };

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => switchTab(btn.dataset.tab);
  });

  const chatNotice = document.getElementById("chatProposalNotice");
  if (chatNotice) {
    chatNotice.onclick = () => {
      switchTab("proposals");
      document.querySelector(".workspace-card")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
  }

  document.getElementById("partnerSearchInput").oninput = (e) => {
    state.searchQuery = e.target.value;
    renderPartnersTab(state.data);
  };

  document.getElementById("openNewPartnerBtn").onclick = () => {
    document.getElementById("newPartnerModal").classList.remove("hidden");
  };
  document.getElementById("closeNewPartnerModalBtn").onclick = () => {
    document.getElementById("newPartnerModal").classList.add("hidden");
  };
  document.getElementById("newPartnerForm").onsubmit = async (e) => {
    e.preventDefault();
    state.data = await api("/api/opportunities/create", {
      method: "POST",
      body: JSON.stringify({
        brand_name: document.getElementById("npBrandName").value,
        industry: document.getElementById("npIndustry").value,
        owner_name: document.getElementById("npOwner").value,
        campaign_id: document.getElementById("npCampaign").value,
        stage: document.getElementById("npStage").value,
        proposed_value_inr: Number(document.getElementById("npValue").value),
        support_type: document.getElementById("npSupportType").value,
        as_of_date: state.data.as_of_date,
      }),
    });
    document.getElementById("newPartnerForm").reset();
    document.getElementById("newPartnerModal").classList.add("hidden");
    renderAll();
    showToast("Added new Chennai sponsorship opportunity.");
  };

  document.getElementById("openNewCampaignBtn").onclick = async () => {
    const cname = prompt("New Chennai campaign name (e.g. IITM Alumni Founder Outreach):");
    if (!cname || !cname.trim()) return;
    const budget = Number(prompt("Budget in INR:", "30000") || "30000");
    state.data = await api("/api/campaigns/create", {
      method: "POST",
      body: JSON.stringify({
        campaign_name: cname.trim(),
        budget_inr: Number.isFinite(budget) ? budget : 30000,
        owner_name: state.coordinator === "Festival Lead" ? "Riya Kapoor" : state.coordinator,
        as_of_date: state.data.as_of_date,
      }),
    });
    renderAll();
    showToast("Added new campaign.");
  };

  document.getElementById("quickTaskForm").onsubmit = async (e) => {
    e.preventDefault();
    const title = document.getElementById("taskTitleInput").value.trim();
    if (!title) return;
    state.data = await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        title,
        owner_name: document.getElementById("taskOwnerSelect").value,
        priority: document.getElementById("taskPrioritySelect").value,
        due_date: document.getElementById("taskDueInput").value,
        created_by: state.coordinator || "Coordinator",
        as_of_date: state.data.as_of_date,
      }),
    });
    document.getElementById("taskTitleInput").value = "";
    renderAll();
    showToast("Task added.");
  };

  document.getElementById("closeBrandDetailBtn").onclick = () => {
    document.getElementById("brandDetailModal").classList.add("hidden");
  };

  document.querySelectorAll(".prompt-chip").forEach((chip) => {
    chip.onclick = () => sendChatMessage(chip.dataset.prompt);
  });

  document.getElementById("clearChatBtn").onclick = () => {
    state.chatHistory = [];
    document.getElementById("chatMessages").innerHTML = `
      <div class="msg msg-assistant">
        <div class="msg-meta">Growth Copilot · Cleared</div>
        <div class="msg-body"><p>Conversation reset. Ask anything about live deals, campaigns, or ambition zones.</p></div>
      </div>
    `;
  };

  document.getElementById("chatForm").onsubmit = (e) => {
    e.preventDefault();
    sendChatMessage(document.getElementById("chatInput").value);
  };

  document.getElementById("chatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage(e.target.value);
    }
  });
}

(async function init() {
  wireEvents();
  await refreshBootstrap();
  state.selectedLoginZone = state.data?.settings?.active_zone || "zone2";
  renderLoginModal();
  document.getElementById("loginModal").classList.remove("hidden");
})();
