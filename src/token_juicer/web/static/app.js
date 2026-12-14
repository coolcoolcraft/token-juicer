const DECISION_LABEL = {
  zh: {
    SPRINT: "可自动续跑",
    NIGHT_RUN: "夜间运行中",
    IDLE_FILL: "空闲可用",
    PRIMER: "开窗点火",
    RESERVED_FOR_HUMAN: "保留给真人使用",
    HUMAN_ACTIVE_YIELD: "真人使用中·避让",
    WEEKLY_THROTTLED: "周消耗偏快·已降档",
    WEEKLY_HARD_STOP: "周额度偏紧·暂停后台",
    WAIT_RESET: "等待额度重置",
    ERROR: "连接异常",
  },
  en: {
    SPRINT: "Ready to Resume",
    NIGHT_RUN: "Overnight Run",
    IDLE_FILL: "Idle Available",
    PRIMER: "Window Open",
    RESERVED_FOR_HUMAN: "Reserved for Human",
    HUMAN_ACTIVE_YIELD: "Human Active · Yield",
    WEEKLY_THROTTLED: "7d Pace Fast · Throttled",
    WEEKLY_HARD_STOP: "7d Tight · Paused",
    WAIT_RESET: "Waiting for Reset",
    ERROR: "Connection Error",
  },
};

const PACE_LABEL = {
  zh: {
    NORMAL: "正常",
    ON_TRACK: "正常",
    AHEAD: "偏快",
    BEHIND: "充裕",
    HARD_STOP: "偏紧",
    EXHAUSTED: "已用尽",
  },
  en: {
    NORMAL: "Normal",
    ON_TRACK: "On Track",
    AHEAD: "Fast",
    BEHIND: "Healthy",
    HARD_STOP: "Tight",
    EXHAUSTED: "Depleted",
  },
};

const WATCH_STATUS_LABEL = {
  zh: {
    waiting_reset: "等待触发",
    observing: "托管观察中",
    needs_attention: "需人工确认",
    paused: "已暂停",
    completed: "已完成",
    failed: "续跑失败",
    running: "执行中",
  },
  en: {
    waiting_reset: "Waiting",
    observing: "Observing",
    needs_attention: "Needs Attention",
    paused: "Paused",
    completed: "Completed",
    failed: "Failed",
    running: "Running",
  },
};

const POOL_LABEL = {
  codex_5h: "Codex",
  antigravity_gemini: "Antigravity Gemini",
  antigravity_3p: "Antigravity Claude/GPT",
};

let currentLang = (navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en";
let langSetting = "auto";
let promptTouched = false;
let onboardingDismissed = false;
let sidecarInfo = { alive: false, installed: false };
let visiblePools = ["codex_5h", "antigravity_gemini", "antigravity_3p"];
let cachedStatusPools = [];
let cachedStatusMeta = null;
let cachedUsage = null;
let cachedBinaries = null;
let autoKeepAwake = true;
let keepAwakeActive = false;
let cachedJudgeSettings = null;
const poolUsageTab = {};
let currentProduct = "codex";
let scopeFilter = "all";
let cachedSessions = [];
let cachedWatches = [];
let editingWatchId = null;
let nextCursor = null;
let hasMoreSessions = false;
let selectedSessionId = null;
let selectedSessionSsh = "";
let selectedSessionObj = null;
let sessionsReqSeq = 0;
const OVERNIGHT_DISMISS_KEY = "tj_overnight_dismissed";
let cachedOvernightSummary = null;

function t(key, vars) {
  const table = I18N[currentLang] || I18N.zh;
  let str = table[key] ?? I18N.zh[key] ?? key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      str = str.replaceAll(`{${k}}`, String(v));
    }
  }
  return str;
}

function applyStaticI18n() {
  document.documentElement.lang = currentLang === "en" ? "en" : "zh-CN";
  document.title = t("page.title");
  document.querySelectorAll("[data-i18n]").forEach(el => {
    el.textContent = t(el.getAttribute("data-i18n"));
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach(el => {
    el.setAttribute("placeholder", t(el.getAttribute("data-i18n-placeholder")));
  });
  document.querySelectorAll("[data-i18n-title]").forEach(el => {
    el.setAttribute("title", t(el.getAttribute("data-i18n-title")));
  });
  const toggleBtn = document.getElementById("btn-lang-toggle");
  if (toggleBtn) {
    toggleBtn.textContent = t("btn.lang_toggle");
    toggleBtn.title = t("btn.lang_toggle_tip");
  }
  const langSel = document.getElementById("cfg_language");
  if (langSel) langSel.value = langSetting;
  const promptEl = document.getElementById("w_prompt");
  if (promptEl && !promptTouched) {
    promptEl.value = t("form.default_prompt");
  }
  if (cachedStatusMeta) renderSysMeta();
  renderKeepAwakeButton();
  renderVersionBadge();
  if (cachedBinaries) renderBinaryDetected(cachedBinaries);
  syncInlineJudgeBox();
  if (cachedOvernightSummary) renderOvernightSummary();
  if (selectedSessionObj) checkSidecarGuideForSelection(selectedSessionObj);
}

async function saveLanguageSetting(val) {
  try {
    const resp = await fetch("/api/settings/language", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: val }),
    });
    if (!resp.ok) { toast(t("settings.lang.save_fail")); return; }
    const data = await resp.json();
    langSetting = data.language || "auto";
    currentLang = data.effective_language || currentLang;
    applyStaticI18n();
    toast(t("settings.lang.saved"));
    refresh();
    renderSessionsList();
    if (document.getElementById("judge-settings-panel").style.display !== "none") {
      loadJudgeSettings();
    }
  } catch (_) {
    toast(t("settings.lang.save_fail"));
  }
}

function toggleQuickLanguage() {
  const next = currentLang === "zh" ? "en" : "zh";
  saveLanguageSetting(next);
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.style.display = "none"; }, 3400);
}

async function withBusy(btn, busyText, fn) {
  if (!btn) return fn();
  const prev = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = busyText;
  try {
    return await fn();
  } finally {
    btn.disabled = false;
    btn.innerHTML = prev;
  }
}

function fmtSec(s) {
  if (s == null) return t("common.not_started");
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return `${h}h ${m}m`;
}

function badgeClass(dec) {
  if (["SPRINT", "NIGHT_RUN", "IDLE_FILL", "PRIMER"].includes(dec)) return "ok";
  if (["RESERVED_FOR_HUMAN", "HUMAN_ACTIVE_YIELD", "WEEKLY_THROTTLED", "WEEKLY_HARD_STOP"].includes(dec)) return "warn";
  return "stop";
}

function dismissOnboarding() {
  onboardingDismissed = true;
  document.getElementById("onboard-banner").style.display = "none";
}

function renderOnboarding(pools) {
  const banner = document.getElementById("onboard-banner");
  if (onboardingDismissed) { banner.style.display = "none"; return; }

  const issues = [];
  const codexPool = pools.find(p => p.pool_id === "codex_5h");
  const agyPool = pools.find(p => p.pool_id === "antigravity_gemini");

  const codexProbed = codexPool && codexPool.probe_source !== "local";
  const agyProbed = agyPool && agyPool.probe_source !== "local";
  if (codexPool && !codexPool.driver_available && !codexProbed) {
    issues.push(`<span class="badge warn">${esc(t("onboard.codex_missing"))}</span> ${esc(t("onboard.codex_hint"))} <button type="button" class="btn-sm" onclick="openBinarySettings('codex')">${esc(t("onboard.set_path"))}</button>`);
  }
  if (agyPool && !agyPool.driver_available && !agyProbed) {
    issues.push(`<span class="badge warn">${esc(t("onboard.agy_missing"))}</span> ${esc(t("onboard.agy_hint"))} <button type="button" class="btn-sm" onclick="openBinarySettings('agy')">${esc(t("onboard.set_agy_path"))}</button>`);
  }
  if (agyPool && (agyPool.driver_available || agyProbed) && !sidecarInfo.alive) {
    if (!sidecarInfo.installed) {
      issues.push(
        `<span class="badge warn">${esc(t("onboard.sidecar_missing"))}</span>` +
        `<button type="button" class="btn-sm btn-amber" onclick="installLocalSidecar(this)">${esc(t("onboard.sidecar_install_btn"))}</button>`
      );
    } else {
      issues.push(
        `<span class="badge warn">${esc(t("onboard.sidecar_disabled"))}</span> ${t("onboard.sidecar_enable_hint")}`
      );
    }
  }

  if (!issues.length) {
    banner.style.display = "none";
    return;
  }
  document.getElementById("onboard-content").innerHTML = issues.join(" · ");
  banner.style.display = "flex";
}

async function installLocalSidecar(btn) {
  await withBusy(btn, t("sidecar.installing"), async () => {
    const resp = await fetch("/api/sidecar/install", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (!resp.ok) { toast(t("sidecar.install_fail")); return; }
    const data = await resp.json();
    sidecarInfo = { installed: true, alive: !!data.alive };
    toast(data.alive ? t("sidecar.ready") : t("sidecar.installed_hint"));
    refresh();
  });
}

async function installRemoteSidecar(sshHost, btn) {
  await withBusy(btn, t("sidecar.deploying"), async () => {
    const resp = await fetch("/api/sidecar/install", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ssh_host: sshHost }),
    });
    if (!resp.ok) { toast(t("sidecar.remote_fail", { host: sshHost })); return; }
    toast(t("sidecar.remote_ok", { host: sshHost }));
  });
}

let latestVersionInfo = null;

function renderVersionBadge() {
  const v = latestVersionInfo;
  const el = document.getElementById("version-badge");
  if (!v || !v.current_version || !el) return;
  if (v.has_update) {
    el.className = "";
    el.style.cssText = "display:inline-flex;align-items:center;gap:6px";
    el.innerHTML =
      `<button type="button" class="btn-sm btn-green" onclick="triggerSelfUpdate(this)">${esc(t("ver.new_btn", { ver: v.latest_version }))}</button>` +
      `<a class="badge" href="${esc(v.release_url)}" target="_blank" rel="noopener" title="${esc(t("ver.release_tip"))}">${esc(t("ver.release_page"))}</a>`;
  } else {
    el.className = "badge";
    el.style.cssText = "font-weight:500";
    el.textContent = `v${v.current_version}`;
    el.title = t("ver.up_to_date");
  }
}

async function loadVersion() {
  try {
    const resp = await fetch("/api/version");
    if (!resp.ok) return;
    const v = await resp.json();
    if (!v || !v.current_version) return;
    latestVersionInfo = v;
    renderVersionBadge();
  } catch (_) {}
}

async function triggerSelfUpdate(btn) {
  const v = latestVersionInfo;
  if (!v || !v.has_update) return;
  const ok = window.confirm(t("ver.confirm", { latest: v.latest_version, current: v.current_version }));
  if (!ok) return;
  await withBusy(btn, t("ver.downloading"), async () => {
    const resp = await fetch("/api/update/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tag: v.latest_tag }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      toast(t("ver.update_fail", { err: data.detail || t("ver.update_fail_default") }));
      return;
    }
    toast(data.message || t("ver.updating"));
  });
}

function fmtTok(n) {
  const v = Math.max(0, Number(n || 0));
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e4) return `${Math.round(v / 1e3)}K`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return String(Math.round(v));
}

function fmtUsd(u) {
  const v = Math.max(0, Number(u || 0));
  return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`;
}

function setPoolUsageTab(poolId, tabKey) {
  poolUsageTab[poolId] = tabKey;
  renderPoolCards();
}

function renderPoolUsageSection(poolId) {
  const pUsage = cachedUsage && cachedUsage.pools ? cachedUsage.pools[poolId] : null;
  if (!pUsage) return "";
  const activeKey = poolUsageTab[poolId] || "window_5h";
  const bucket = pUsage[activeKey] || pUsage.window_5h;
  if (!bucket) return "";
  const models = bucket.models || [];
  const tip = t("usage.tip", {
    fresh: fmtTok(bucket.fresh_input_tokens),
    cached: fmtTok(bucket.cached_input_tokens),
    output: fmtTok(bucket.output_tokens),
  });
  const modelsHtml = models.length
    ? models.slice(0, 4).map(m => `
        <div class="model-row">
          <div class="model-row-top">
            <span class="model-name" title="${esc(m.model)}">${esc(m.model)}</span>
            <span>${fmtTok(m.total_tokens)} · <span class="usage-usd">${fmtUsd(m.estimated_usd)}</span></span>
          </div>
          <div class="model-bar"><div class="model-bar-fill" style="width:${Math.max(4, Math.min(100, m.share_pct || 0))}%"></div></div>
        </div>`).join("")
    : `<div class="sub" style="font-size:0.74rem;margin-top:4px">${esc(t("usage.empty"))}</div>`;

  return `
    <div class="usage-box" title="${esc(tip)}">
      <div class="usage-head">
        <span style="font-size:0.76rem;color:var(--muted)">${esc(t("usage.title"))}</span>
        <div class="usage-tabs">
          <button type="button" class="usage-tab ${activeKey === 'window_5h' ? 'active' : ''}" onclick="setPoolUsageTab('${esc(poolId)}','window_5h')">5h</button>
          <button type="button" class="usage-tab ${activeKey === 'window_7d' ? 'active' : ''}" onclick="setPoolUsageTab('${esc(poolId)}','window_7d')">7d</button>
          <button type="button" class="usage-tab ${activeKey === 'cycle' ? 'active' : ''}" onclick="setPoolUsageTab('${esc(poolId)}','cycle')">${esc(t("usage.tab_cycle"))}</button>
        </div>
      </div>
      <div class="usage-kpi">
        <span><strong>${fmtTok(bucket.total_tokens)}</strong> tok${bucket.total_tokens > 0 ? ` <span style="color:var(--muted);font-size:0.74rem">${esc(t("usage.cache_pct", { pct: bucket.cache_hit_rate }))}</span>` : ""}</span>
        <span class="usage-usd">${esc(t("usage.approx_usd", { usd: fmtUsd(bucket.estimated_usd) }))}</span>
      </div>
      ${modelsHtml}
    </div>`;
}

function poolResumeBadge(p) {
  if (p.probe_source === "local") {
    return { cls: "", label: t("pool.status.undetected") };
  }
  if (p.clamped_by_weekly || (p.weekly_remaining_pct != null && Number(p.weekly_remaining_pct) <= 0)) {
    return { cls: "stop", label: t("pool.status.weekly_exhausted") };
  }
  if (Number(p.window_remaining_pct || 0) <= 0 || p.decision === "EXHAUSTED") {
    return { cls: "stop", label: t("pool.status.five_exhausted") };
  }
  if (p.decision === "COOLDOWN") {
    return { cls: "warn", label: t("pool.status.cooldown") };
  }
  if (p.weekly_remaining_pct != null && Number(p.weekly_remaining_pct) < 20) {
    return { cls: "warn", label: t("pool.status.ready_weekly_low") };
  }
  return { cls: "ok", label: t("pool.status.ready") };
}

function probeSourceLabel(src) {
  if (src === "codex_rpc") return t("pool.src.codex_rpc");
  if (src === "antigravity_local") return t("pool.src.antigravity_local");
  if (src === "agy_cli") return t("pool.src.agy_cli");
  if (src === "local" || !src) return t("pool.src.local");
  return src;
}

function renderPoolCards() {
  const visibleSet = new Set(visiblePools);
  const shownPools = cachedStatusPools.filter(p => visibleSet.has(p.pool_id));
  const paceMap = PACE_LABEL[currentLang] || PACE_LABEL.zh;
  document.getElementById("pools-grid").innerHTML = shownPools.map(p => {
    const fillCls = p.clamped_by_weekly ? "clamped" : (p.window_type === "daily" ? "daily" : "");
    const paceLbl = paceMap[p.weekly_pace] || p.weekly_pace;
    const resumeBadge = poolResumeBadge(p);
    const isLocalEst = p.probe_source === "local";
    const srcLabel = probeSourceLabel(p.probe_source);
    const techTip = t("pool.probe_tip", { src: srcLabel, drv: p.driver_status });
    if (isLocalEst) {
      return `
      <div class="card" title="${esc(techTip)}">
        <div class="tank-header">
          <div>
            <div class="tank-title">${esc(I18N[currentLang]?.[`pool.name.${p.pool_id}`] || p.display_name)}</div>
            <div style="margin-top:5px;display:flex;gap:6px;flex-wrap:wrap">
              <span class="badge">${esc(resumeBadge.label)}</span>
              <span class="badge ${p.driver_available ? 'ok' : 'warn'}" title="${esc(p.driver_status)}">${esc(p.driver_available ? t("pool.driver_ready") : t("pool.driver_disconnected"))}</span>
            </div>
          </div>
        </div>
        <div class="sub" style="margin:14px 0 8px;padding:12px;border-radius:10px;background:rgba(148,163,184,0.06);line-height:1.5">${esc(t("pool.undetected_hint"))}</div>
        ${renderPoolUsageSection(p.pool_id)}
      </div>`;
    }
    const wkHtml = p.weekly_remaining_pct != null ? `
      <div class="meta-row"><span>${esc(t("pool.win_7d_quota", { pace: paceLbl }))}</span><span>${p.weekly_remaining_pct.toFixed(0)}% · ${fmtSec(p.seconds_to_weekly_reset)}</span></div>
      <div class="weekly-bar"><div class="weekly-fill" style="width:${p.weekly_remaining_pct}%"></div></div>
    ` : `<div class="meta-row"><span>${esc(t("pool.weekly_limit"))}</span><span>${esc(t("pool.daily_reset"))}</span></div>`;
    const groups = Object.entries(p.model_groups || {}).map(([k, v]) => `<span class="badge">${esc(k)}: ${v}%</span>`).join(" ");
    return `
      <div class="card" title="${esc(techTip)}">
        <div class="tank-header">
          <div>
            <div class="tank-title">${esc(I18N[currentLang]?.[`pool.name.${p.pool_id}`] || p.display_name)}</div>
            <div style="margin-top:5px;display:flex;gap:6px;flex-wrap:wrap">
              <span class="badge ${resumeBadge.cls}">${esc(resumeBadge.label)}</span>
              <span class="badge ${p.driver_available ? 'ok' : 'warn'}" title="${esc(p.driver_status)}">${esc(p.driver_available ? t("pool.driver_ready") : t("pool.driver_not_ready"))}</span>
              <span class="badge probe" title="${esc(t("pool.live_tip"))}">${esc(srcLabel)}</span>
              ${p.clamped_by_weekly ? `<span class="badge stop">${esc(t("pool.weekly_clamped"))}</span>` : ''}
            </div>
          </div>
        </div>
        <div class="tank-visual">
          <div class="tank-fill ${fillCls}" style="height:${p.window_remaining_pct}%"></div>
          <div class="tank-pct">${p.window_remaining_pct.toFixed(0)}%</div>
        </div>
        <div class="meta-row"><span>${esc(t("pool.win_5h_countdown"))}</span><span>${fmtSec(p.seconds_to_window_reset)}</span></div>
        ${wkHtml}
        ${groups ? `<div style="margin-top:6px">${groups}</div>` : ""}
        <div class="reason">${esc(p.reason)}</div>
        ${renderPoolUsageSection(p.pool_id)}
      </div>`;
  }).join("");
}

function renderPaybackCards() {
  const box = document.getElementById("payback-grid");
  const provs = cachedUsage && cachedUsage.providers ? cachedUsage.providers : null;
  if (!provs) { box.style.display = "none"; return; }
  const vis = new Set(visiblePools);
  const keys = [];
  if (vis.has("codex_5h") && provs.codex) keys.push("codex");
  if ((vis.has("antigravity_gemini") || vis.has("antigravity_3p")) && provs.antigravity) keys.push("antigravity");
  if (!keys.length) { box.style.display = "none"; return; }
  box.style.display = "grid";
  box.innerHTML = keys.map(k => {
    const pr = provs[k];
    const cycMeta = pr.is_custom_cycle && pr.days_remaining != null
      ? esc(t("payback.cycle_rem", { label: pr.cycle_label, days: pr.days_remaining }))
      : esc(t("payback.cycle_no_bday", { label: pr.cycle_label }));
    let statusHtml = "";
    let barHtml = "";
    if (pr.monthly_fee_usd != null && pr.monthly_fee_usd > 0) {
      const pct = Math.min(100, Math.max(0, pr.payback_pct || 0));
      const paid = !!pr.is_paid_back;
      statusHtml = paid
        ? `<span class="badge ok">${esc(t("payback.paid", { ratio: pr.payback_ratio.toFixed(2), net: fmtUsd(pr.net_value_usd) }))}</span>`
        : `<span class="badge warn">${esc(t("payback.progress", { pct: (pr.payback_pct || 0).toFixed(0), rem: fmtUsd(Math.max(0, pr.monthly_fee_usd - pr.estimated_usd)) }))}</span>`;
      barHtml = `<div class="payback-bar"><div class="payback-fill ${paid ? 'paid' : ''}" style="width:${pct}%"></div></div>`;
    } else {
      statusHtml = `<button type="button" class="btn-sm btn-ghost" onclick="openBillingSettings()">${esc(t("payback.set_fee"))}</button>`;
    }
    const feeText = pr.monthly_fee_usd != null ? esc(t("payback.sub_fee", { fee: fmtUsd(pr.monthly_fee_usd) })) : "";
    const pricing = cachedUsage && cachedUsage.pricing ? cachedUsage.pricing : null;
    const pricingNote = pricing && (pricing.source === "litellm_live" || pricing.source === "litellm_cache")
      ? t("payback.pricing_live", { n: pricing.models_loaded || 0 })
      : t("payback.pricing_builtin");
    return `
      <div class="payback-card">
        <div class="payback-top">
          <div>
            <strong style="font-size:0.92rem">${esc(t("payback.title", { name: pr.display_name }))}</strong>
            <span class="sub" style="margin-left:8px;font-size:0.78rem">${cycMeta}</span>
          </div>
          ${statusHtml}
        </div>
        ${barHtml}
        <div class="meta-row" style="margin-top:6px">
          <span>${t("payback.total_tok", { tok: fmtTok(pr.total_tokens) })}${pr.total_tokens > 0 ? esc(t("payback.cache_hit", { pct: pr.cache_hit_rate })) : ""}</span>
          <span>${esc(t("payback.equiv_usd"))}<strong class="usage-usd">${fmtUsd(pr.estimated_usd)}</strong>${feeText}</span>
        </div>
        <div class="sub" style="margin-top:4px;font-size:0.72rem">${esc(pricingNote)}</div>
      </div>`;
  }).join("");
}

function renderSysMeta() {
  if (!cachedStatusMeta) return;
  const st = cachedStatusMeta;
  document.getElementById("sys-meta").textContent =
    `${st.human_active ? t("sys.human_active") : t("sys.idle")} · ${t("sys.updated_at", { time: new Date(st.now).toLocaleTimeString() })}`;
}

function renderKeepAwakeButton() {
  const btn = document.getElementById("btn-keep-awake");
  if (!btn) return;
  if (keepAwakeActive) {
    btn.textContent = t("keep_awake.active");
    btn.title = t("keep_awake.tip_auto");
    btn.classList.add("btn-green");
    btn.classList.remove("btn-ghost");
  } else if (autoKeepAwake) {
    btn.textContent = t("keep_awake.auto");
    btn.title = t("keep_awake.tip_auto");
    btn.classList.remove("btn-green");
    btn.classList.remove("btn-ghost");
  } else {
    btn.textContent = t("keep_awake.off");
    btn.title = t("keep_awake.tip_off");
    btn.classList.remove("btn-green");
    btn.classList.add("btn-ghost");
  }
}

async function toggleKeepAwakeSetting(btn) {
  const nextVal = !autoKeepAwake;
  await withBusy(btn, t("busy.saving"), async () => {
    try {
      const resp = await fetch("/api/settings/keep-awake", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ auto_keep_awake_while_watching: nextVal }),
      });
      if (!resp.ok) { toast(t("keep_awake.save_fail")); return; }
      const data = await resp.json();
      autoKeepAwake = !!data.auto_keep_awake_while_watching;
      keepAwakeActive = !!data.keep_awake_active;
      toast(autoKeepAwake ? t("keep_awake.saved_on") : t("keep_awake.saved_off"));
    } catch (_) {
      toast(t("keep_awake.save_fail"));
    }
  });
  renderKeepAwakeButton();
}

async function refresh() {
  const [st, wt, sc, ug, ov] = await Promise.all([
    fetch("/api/status").then(r => r.json()),
    fetch("/api/watches").then(r => r.json()),
    fetch("/api/sidecar").then(r => r.json()).catch(() => sidecarInfo),
    fetch("/api/usage").then(r => r.json()).catch(() => cachedUsage),
    fetch("/api/overnight-summary?hours=12").then(r => r.json()).catch(() => cachedOvernightSummary),
  ]);
  sidecarInfo = sc;
  if (ug) cachedUsage = ug;
  if (ov) cachedOvernightSummary = ov;
  if (st.language) langSetting = st.language;
  if (st.effective_language && st.effective_language !== currentLang) {
    currentLang = st.effective_language;
    applyStaticI18n();
  } else {
    const langSel = document.getElementById("cfg_language");
    if (langSel) langSel.value = langSetting;
  }
  if (typeof st.auto_keep_awake_while_watching === "boolean") {
    autoKeepAwake = st.auto_keep_awake_while_watching;
  }
  if (typeof st.keep_awake_active === "boolean") {
    keepAwakeActive = st.keep_awake_active;
  }
  if (Array.isArray(st.visible_pools) && st.visible_pools.length) {
    visiblePools = st.visible_pools;
  }
  syncProductTabsVisibility();
  cachedStatusPools = st.pools || [];
  cachedStatusMeta = st;
  const visibleSet = new Set(visiblePools);
  const shownPools = cachedStatusPools.filter(p => visibleSet.has(p.pool_id));
  renderOnboarding(shownPools);
  renderOvernightSummary();
  renderSysMeta();
  renderKeepAwakeButton();
  renderPoolCards();
  renderPaybackCards();

  cachedWatches = wt.watches || [];
  if (!editingWatchId) {
    renderWatchesList();
  }
}

function dismissOvernightBanner() {
  try {
    sessionStorage.setItem(OVERNIGHT_DISMISS_KEY, "1");
  } catch (_) {}
  const el = document.getElementById("overnight-banner");
  if (el) el.style.display = "none";
}

function renderOvernightSummary() {
  const el = document.getElementById("overnight-banner");
  if (!el) return;
  let dismissed = false;
  try {
    dismissed = sessionStorage.getItem(OVERNIGHT_DISMISS_KEY) === "1";
  } catch (_) {}
  const ov = cachedOvernightSummary;
  if (dismissed || !ov || !ov.has_activity) {
    el.style.display = "none";
    return;
  }
  const hours = ov.hours || 12;
  const subtitle = t("overnight.subtitle", {
    hours,
    sessions: ov.resumed_sessions || 0,
    rounds: ov.total_rounds || 0,
    completed: ov.completed_sessions || 0,
    tokens: fmtTok(ov.total_tokens || 0),
    usd: fmtUsd(ov.estimated_usd || 0),
  });
  const itemsHtml = (ov.items || []).slice(0, 5).map(item => {
    const stMap = WATCH_STATUS_LABEL[currentLang] || WATCH_STATUS_LABEL.zh;
    const stLbl = stMap[item.status] || item.status;
    return `<span class="badge" style="margin-right:6px">${esc(item.session_title)} · ${esc(stLbl)} (${item.resume_count || 0})</span>`;
  }).join("");
  const attnHtml = (ov.attention_sessions || 0) > 0
    ? `<div class="overnight-pill"><span class="badge stop">${esc(t("overnight.attention", { n: ov.attention_sessions }))}</span></div>`
    : "";
  el.innerHTML = `
    <div class="overnight-top">
      <div>
        <div style="font-weight:700;font-size:1rem">${esc(t("overnight.title", { hours }))}</div>
        <div class="sub" style="margin-top:4px">${esc(subtitle)}</div>
      </div>
      <button type="button" class="btn-sm btn-ghost" onclick="dismissOvernightBanner()">${esc(t("overnight.dismiss"))}</button>
    </div>
    <div class="overnight-metrics">
      <div class="overnight-pill">${esc(t("overnight.stat_sessions"))}: <strong>${ov.resumed_sessions || 0}</strong></div>
      <div class="overnight-pill">${esc(t("overnight.stat_rounds"))}: <strong>${ov.total_rounds || 0}</strong></div>
      <div class="overnight-pill">${esc(t("overnight.stat_completed"))}: <strong>${ov.completed_sessions || 0}</strong></div>
      <div class="overnight-pill">${esc(t("overnight.stat_usage"))}: <strong>${esc(fmtTok(ov.total_tokens || 0))}</strong> · <span class="usage-usd">${esc(fmtUsd(ov.estimated_usd || 0))}</span></div>
      ${attnHtml}
    </div>
    ${itemsHtml ? `<div style="margin-top:10px;display:flex;flex-wrap:wrap;gap:6px">${itemsHtml}</div>` : ""}`;
  el.style.display = "block";
}

let editingWatchFreshGoals = false;

function renderWatchesList() {
  const watches = cachedWatches;
  const stMap = WATCH_STATUS_LABEL[currentLang] || WATCH_STATUS_LABEL.zh;
  document.getElementById("watches-list").innerHTML = watches.length ? watches.map(w => {
    const stCls = (w.status === "completed") ? "ok" : ((w.status === "failed" || w.status === "needs_attention") ? "stop" : (w.status === "observing" ? "probe" : "warn"));
    const stLbl = stMap[w.status] || w.status;
    const isAuto = w.mode === "autonomous";
    const modeBadge = isAuto
      ? `<span class="badge probe">${esc(t("watches.mode_auto"))}</span>`
      : `<span class="badge">${esc(t("watches.mode_single"))}</span>`;
    const wkMin = w.min_weekly_remaining_pct ?? 1;
    const condText = `5h≥${w.min_remaining_pct}% · 7d≥${wkMin}%`;
    const until = w.wait_until ? t("watches.eta", { time: new Date(w.wait_until).toLocaleTimeString() }) : "";
    const goals = w.goal_items || [];
    const doneCount = goals.filter(g => g.done).length;
    const goalHtml = isAuto && goals.length
      ? `<div class="task-meta">${esc(t("watches.goal_progress", { done: doneCount, total: goals.length }))}${goals.map(g => `<span class="goal-item ${g.done ? 'done' : ''}"><span class="goal-check ${g.done ? 'done' : ''}">${g.done ? '✓' : ''}</span>${esc(g.text)}</span>`).join('')}</div>`
      : (isAuto && w.goal_text ? `<div class="task-meta">${esc(t("watches.goal_text", { text: w.goal_text }))}</div>` : '');
    const judgeHtml = w.last_judgement
      ? `<div class="task-meta" style="color:var(--accent)">${esc(t("watches.judge", { dec: w.last_judgement.decision, conf: (Number(w.last_judgement.confidence || 0) * 100).toFixed(0), reason: w.last_judgement.reason }))}</div>`
      : '';
    const shouldResumeOnAck = (w.status === "paused" || w.status === "needs_attention");
    const activityBannerHtml = w.user_activity_detected_at ? `
      <div class="watch-notice">
        <span>${esc(t("watches.user_activity"))}</span>
        <div class="watch-notice-actions">
          <button class="btn-sm" onclick="openAndSyncWatchGoals('${esc(w.watch_id)}', false, this)">${esc(t("watches.reextract_goals"))}</button>
          <button class="btn-sm btn-ghost" onclick="ackWatchActivity('${esc(w.watch_id)}', ${shouldResumeOnAck}, this)">${esc(shouldResumeOnAck ? t("watches.keep_old_goals") : t("watches.ignore"))}</button>
        </div>
      </div>` : '';
    const suggested = w.suggested_new_goals || [];
    const allOldDone = goals.length > 0 && doneCount === goals.length;
    const suggestedBannerHtml = suggested.length ? `
      <div class="watch-notice suggest">
        <div>${esc(t("watches.suggested_goals", { n: suggested.length }))}${suggested.map(g => `<span class="badge probe" style="margin:2px 4px 2px 0">${esc(g)}</span>`).join('')}</div>
        <div class="watch-notice-actions">
          <button class="btn-sm btn-green" onclick="handleSuggestedGoals('${esc(w.watch_id)}', 'adopt', this)">${esc(t("watches.adopt_goals"))}</button>
          <button class="btn-sm btn-ghost" onclick="handleSuggestedGoals('${esc(w.watch_id)}', 'dismiss', this)">${esc((allOldDone && w.status === 'needs_attention') ? t("watches.dismiss_and_done") : t("watches.ignore"))}</button>
        </div>
      </div>` : '';
    const isEditing = editingWatchId === w.watch_id;
    const editGoalsText = goals.length ? goals.map(g => g.text).join("\n") : (w.goal_text || "");
    const canRestart = (w.status === "completed" || w.status === "paused" || w.status === "needs_attention");
    return `
      <div class="task-item">
        <div class="task-top">
          <span class="task-title">${esc(w.session_title)}</span>
          <span style="display:flex;gap:6px;align-items:center">${modeBadge}<span class="badge ${stCls}">${esc(stLbl)}</span></span>
        </div>
        <div class="task-meta">
          ${esc(POOL_LABEL[w.pool_id] || w.pool_id)}${w.ssh_host ? ` · 🌐 ${esc(w.ssh_host)}` : ` · ${esc(t("sessions.local_tag"))}`} · ${esc(t("watches.meta_session"))} <code>#${esc((w.session_id || '').slice(0, 8))}</code> · ${esc(t("watches.meta_trigger"))} ${esc(condText)} · ${esc(t("watches.meta_resumed", { count: w.resume_count, max: w.max_resumes }))}${esc(until)}${w.verify_cmd ? ` · ${esc(t("watches.meta_gate"))} <code>${esc(w.verify_cmd)}</code>` : ''}
        </div>
        ${goalHtml}
        ${judgeHtml}
        ${activityBannerHtml}
        ${suggestedBannerHtml}
        ${w.last_output ? `<pre>${esc(w.last_output.slice(0, 280))}</pre>` : ''}
        ${w.last_error ? `<div style="color:var(--amber);font-size:0.8rem;margin-top:6px">${esc(w.last_error)}</div>` : ''}
        ${isEditing ? `
          <div class="edit-panel">
            ${isAuto ? `
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
                <label style="margin:0">${esc(t("watches.edit.goals"))}</label>
                <button type="button" class="btn-sm" id="btn_sync_goals_${esc(w.watch_id)}" onclick="syncGoalsInEdit('${esc(w.watch_id)}', this)">${esc(t("watches.edit.sync_btn"))}</button>
              </div>
              <textarea id="edit_goals_${esc(w.watch_id)}" style="min-height:68px;margin-bottom:8px" placeholder="${esc(t("watches.edit.goals_ph"))}">${esc(editGoalsText)}</textarea>
            ` : ''}
            <label style="margin-top:0">${esc(t("watches.edit.prompt"))}</label>
            <textarea id="edit_prompt_${esc(w.watch_id)}" style="min-height:54px">${esc(w.resume_prompt || "")}</textarea>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px">
              <div>
                <label style="margin-top:0">${esc(t("form.pool"))}</label>
                <select id="edit_pool_${esc(w.watch_id)}">
                  <option value="codex_5h" ${w.pool_id === 'codex_5h' ? 'selected' : ''}>Codex</option>
                  <option value="antigravity_gemini" ${w.pool_id === 'antigravity_gemini' ? 'selected' : ''}>Antigravity Gemini</option>
                  <option value="antigravity_3p" ${w.pool_id === 'antigravity_3p' ? 'selected' : ''}>Antigravity Claude/GPT</option>
                </select>
              </div>
              <div>
                <label style="margin-top:0">${esc(t("watches.edit.max"))}</label>
                <input id="edit_max_${esc(w.watch_id)}" type="number" min="1" max="20" value="${w.max_resumes}" />
              </div>
              <div>
                <label style="margin-top:0" title="${esc(t("form.min_5h_tip"))}">${esc(t("form.min_5h"))}</label>
                <input id="edit_min_${esc(w.watch_id)}" type="number" min="0" max="100" value="${w.min_remaining_pct}" />
              </div>
              <div>
                <label style="margin-top:0" title="${esc(t("form.min_7d_tip"))}">${esc(t("form.min_7d"))}</label>
                <input id="edit_min_weekly_${esc(w.watch_id)}" type="number" min="0" max="100" value="${wkMin}" />
              </div>
            </div>
            <label style="margin-top:6px">${esc(t("watches.edit.verify"))}</label>
            <input id="edit_verify_${esc(w.watch_id)}" value="${esc(w.verify_cmd || '')}" placeholder="${esc(t("watches.edit.verify_ph"))}" />
            <div class="task-actions">
              ${canRestart ? `<button class="btn-sm btn-green" onclick="saveEditWatch('${esc(w.watch_id)}', true, this)">${esc(t("watches.edit.save_restart"))}</button>` : ''}
              <button class="btn-sm ${canRestart ? '' : 'btn-green'}" onclick="saveEditWatch('${esc(w.watch_id)}', false, this)">${esc(t("watches.edit.save"))}</button>
              <button class="btn-sm btn-ghost" onclick="cancelEditWatch()">${esc(t("btn.cancel"))}</button>
            </div>
          </div>
        ` : `
          <div class="task-actions">
            ${w.status === 'completed'
              ? `<button class="btn-sm btn-green" onclick="openAndSyncWatchGoals('${esc(w.watch_id)}', true, this)">${esc(t("watches.act.sync_restart"))}</button>`
              : `<button class="btn-sm btn-green" onclick="runWatchNow('${esc(w.watch_id)}', this)">${esc(t("watches.act.run_now"))}</button>`}
            ${(isAuto && w.status !== 'completed') ? `<button class="btn-sm" onclick="openAndSyncWatchGoals('${esc(w.watch_id)}', false, this)">${esc(t("watches.act.sync_goals"))}</button>` : ''}
            <button class="btn-sm" onclick="startEditWatch('${esc(w.watch_id)}')">${esc(t("watches.act.edit"))}</button>
            ${w.status !== 'completed' ? `<button class="btn-sm btn-green" onclick="completeWatch('${esc(w.watch_id)}')">${esc(t("watches.act.complete"))}</button>` : ''}
            ${(w.status === 'paused' || w.status === 'needs_attention')
              ? `<button class="btn-sm" onclick="resumeWatch('${esc(w.watch_id)}')">${esc(t("watches.act.resume"))}</button>`
              : ((w.status === 'waiting_reset' || w.status === 'observing') ? `<button class="btn-sm" onclick="pauseWatch('${esc(w.watch_id)}')">${esc(t("watches.act.pause"))}</button>` : '')}
            <button class="btn-sm btn-red" onclick="deleteWatch('${esc(w.watch_id)}')">${esc(t("watches.act.delete"))}</button>
          </div>
        `}
      </div>`;
  }).join("") : `<div class="sub">${esc(t("watches.empty"))}</div>`;
}

function startEditWatch(id) {
  editingWatchId = id;
  editingWatchFreshGoals = false;
  renderWatchesList();
}

function cancelEditWatch() {
  editingWatchId = null;
  editingWatchFreshGoals = false;
  renderWatchesList();
}

async function syncGoalsInEdit(id, btn) {
  const box = document.getElementById(`edit_goals_${id}`);
  await withBusy(btn, t("busy.extracting"), async () => {
    if (box) box.placeholder = t("form.goals_extracting");
    const resp = await fetch(`/api/watches/${id}/sync-goals`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ apply: false, restart: false }),
    });
    if (!resp.ok) { toast(t("toast.sync_goals_fail")); return; }
    const data = await resp.json();
    const lines = (data.items || []).map(i => i.text).filter(Boolean);
    if (box) {
      box.value = lines.length ? lines.join("\n") : (data.goal_text || "");
      box.focus();
    }
    editingWatchFreshGoals = true;
    toast(t("toast.sync_goals_ok"));
  });
}

async function openAndSyncWatchGoals(id, _forRestart, _btn) {
  editingWatchId = id;
  editingWatchFreshGoals = false;
  renderWatchesList();
  const syncBtn = document.getElementById(`btn_sync_goals_${id}`);
  if (syncBtn) {
    await syncGoalsInEdit(id, syncBtn);
  }
}

async function ackWatchActivity(id, shouldResume, btn) {
  await withBusy(btn, t("busy.processing"), async () => {
    const resp = await fetch(`/api/watches/${id}/ack-activity`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resume: !!shouldResume }),
    });
    if (!resp.ok) { toast(t("toast.op_fail")); return; }
    toast(shouldResume ? t("toast.ack_resumed") : t("toast.ack_ignored"));
    refresh();
    if (shouldResume) {
      setTimeout(refresh, 2500);
      setTimeout(refresh, 7000);
    }
  });
}

async function handleSuggestedGoals(id, action, btn) {
  await withBusy(btn, t("busy.processing"), async () => {
    const resp = await fetch(`/api/watches/${id}/suggested-goals`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    if (!resp.ok) { toast(t("toast.suggested_fail")); return; }
    toast(action === "adopt" ? t("toast.suggested_adopted") : t("toast.suggested_dismissed"));
    refresh();
    if (action === "adopt") {
      setTimeout(refresh, 2500);
      setTimeout(refresh, 7000);
    }
  });
}

async function saveEditWatch(id, restart, btn) {
  await withBusy(btn, restart ? t("busy.starting") : t("busy.saving"), async () => {
    const minVal = document.getElementById(`edit_min_${id}`).value;
    const wkVal = document.getElementById(`edit_min_weekly_${id}`).value;
    const body = {
      resume_prompt: document.getElementById(`edit_prompt_${id}`).value,
      pool_id: document.getElementById(`edit_pool_${id}`).value,
      min_remaining_pct: minVal === "" ? 15 : Number(minVal),
      min_weekly_remaining_pct: wkVal === "" ? 1 : Number(wkVal),
      max_resumes: Number(document.getElementById(`edit_max_${id}`).value || 5),
      verify_cmd: (document.getElementById(`edit_verify_${id}`)?.value || "").trim(),
      restart: !!restart,
    };
    const goalsEl = document.getElementById(`edit_goals_${id}`);
    if (goalsEl) {
      const existing = cachedWatches.find(x => x.watch_id === id);
      const doneMap = new Set(
        ((existing && existing.goal_items) || [])
          .filter(g => g.done)
          .map(g => String(g.text || "").trim().toLowerCase())
      );
      const lines = goalsEl.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
      body.goal_items = lines.map(text => ({
        text,
        done: (!restart && !editingWatchFreshGoals) ? doneMap.has(text.toLowerCase()) : false,
      }));
      body.goal_text = lines.join("；");
    }
    const resp = await fetch(`/api/watches/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) { toast(t("toast.save_fail")); return; }
    editingWatchId = null;
    editingWatchFreshGoals = false;
    toast(restart ? t("toast.watch_restarted") : t("toast.watch_updated"));
    refresh();
    if (restart) {
      setTimeout(refresh, 2500);
      setTimeout(refresh, 7000);
    }
  });
}

function fmtRelTime(isoStr) {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  if (isNaN(d.getTime())) return "";
  const now = new Date();
  const pad = n => String(n).padStart(2, "0");
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return t("sessions.today", { hm });
  const yest = new Date(now); yest.setDate(now.getDate() - 1);
  if (d.toDateString() === yest.toDateString()) return t("sessions.yesterday", { hm });
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`;
}

function shortPath(p, sid) {
  if (!p) return sid.slice(0, 12);
  const parts = p.split("/").filter(Boolean);
  return parts.length >= 2 ? `…/${parts.slice(-2).join("/")}` : p;
}

function setScope(scope) {
  scopeFilter = scope;
  for (const k of ["all", "local", "ssh"]) {
    document.getElementById(`scope-${k}`).classList.toggle("active", k === scope);
  }
  renderSessionsList();
}

function syncProductTabsVisibility() {
  const vis = new Set(visiblePools);
  const showCodex = vis.has("codex_5h");
  const showAgy = vis.has("antigravity_gemini") || vis.has("antigravity_3p");
  const tabCodex = document.getElementById("tab-codex");
  const tabAgy = document.getElementById("tab-antigravity");
  if (tabCodex) tabCodex.style.display = showCodex ? "" : "none";
  if (tabAgy) tabAgy.style.display = showAgy ? "" : "none";
  if (currentProduct === "codex" && !showCodex && showAgy) {
    switchProduct("antigravity");
  } else if (currentProduct === "antigravity" && !showAgy && showCodex) {
    switchProduct("codex");
  }
}

function switchProduct(prod) {
  currentProduct = prod;
  document.getElementById("tab-codex").classList.toggle("active", prod === "codex");
  document.getElementById("tab-antigravity").classList.toggle("active", prod === "antigravity");
  if (prod === "codex") {
    document.getElementById("w_pool").value = "codex_5h";
    document.getElementById("w_provider").value = "codex";
  } else {
    const vis = new Set(visiblePools);
    document.getElementById("w_pool").value = (!vis.has("antigravity_gemini") && vis.has("antigravity_3p")) ? "antigravity_3p" : "antigravity_gemini";
    document.getElementById("w_provider").value = "antigravity_desktop";
  }
  syncInlineJudgeBox();
  loadSessions(true);
}

function renderSessionsList() {
  const box = document.getElementById("sessions-list");
  const q = (document.getElementById("sess-search")?.value || "").trim().toLowerCase();
  const filtered = cachedSessions
    .map((s, idx) => ({ s, idx }))
    .filter(({ s }) => {
      if (scopeFilter === "local" && s.ssh_host) return false;
      if (scopeFilter === "ssh" && !s.ssh_host) return false;
      if (!q) return true;
      const hay = `${s.title || ""} ${s.cwd || ""} ${s.ssh_host || ""} ${s.ssh_label || ""}`.toLowerCase();
      return hay.includes(q);
    });

  if (!filtered.length) {
    const msg = cachedSessions.length ? t("sessions.no_match") : t("sessions.empty");
    box.innerHTML = `<div class="sub">${esc(msg)}</div>`;
    return;
  }
  const modeLabel = p => {
    if (p === "agy_cli") return t("sessions.mode.agy_cli");
    if (p === "codex") return t("sessions.mode.codex");
    return sidecarInfo.alive ? t("sessions.mode.agy_online") : t("sessions.mode.agy_offline");
  };
  const rowsHtml = filtered.map(({ s, idx }) => {
    const isSel = s.session_id === selectedSessionId && (s.ssh_host || "") === selectedSessionSsh;
    const sshTag = s.ssh_host ? ` · 🌐 ${esc(s.ssh_label || s.ssh_host)}` : ` · ${esc(t("sessions.local_tag"))}`;
    return `
      <div class="sess-row ${isSel ? 'selected' : ''}" onclick="selectSession(${idx})">
        <div class="task-top">
          <span class="sess-title">${isSel ? '✓ ' : ''}${esc(s.title)}</span>
          <span class="sess-time">${esc(fmtRelTime(s.updated_at))}</span>
        </div>
        <div class="sess-sub">${esc(modeLabel(s.provider))}${sshTag} · ${esc(shortPath(s.cwd, s.session_id))}</div>
      </div>`;
  }).join("");
  const moreHtml = hasMoreSessions
    ? `<button type="button" style="width:100%;margin-top:4px;background:rgba(148,163,184,0.08)" onclick="loadSessions(false)">${esc(t("sessions.load_more"))}</button>`
    : `<div class="sub" style="text-align:center;margin-top:4px">${esc(t("sessions.total", { n: filtered.length }))}</div>`;
  box.innerHTML = rowsHtml + moreHtml;
}

function dedupeSessions(list) {
  const seen = new Set();
  const out = [];
  for (const s of list) {
    const key = `${s.session_id}::${s.ssh_host || ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(s);
  }
  return out;
}

async function loadSessions(reset = true) {
  const box = document.getElementById("sessions-list");
  const reqId = ++sessionsReqSeq;
  if (reset) {
    cachedSessions = [];
    nextCursor = null;
    hasMoreSessions = false;
    box.innerHTML = `<div class="sub">${esc(t("sessions.fetching", { prod: currentProduct === 'codex' ? 'Codex' : 'Antigravity' }))}</div>`;
  }
  const params = new URLSearchParams({ product: currentProduct, limit: "10" });
  if (!reset && nextCursor) params.set("cursor", nextCursor);

  const resp = await fetch(`/api/sessions?${params.toString()}`);
  if (reqId !== sessionsReqSeq) return;
  if (!resp.ok) {
    box.innerHTML = `<div class="sub" style="color:var(--amber)">${esc(t("sessions.load_fail", { status: resp.status }))}</div>`;
    return;
  }
  const data = await resp.json();
  if (reqId !== sessionsReqSeq) return;
  const incoming = data.sessions || [];
  cachedSessions = dedupeSessions(reset ? incoming : cachedSessions.concat(incoming));
  nextCursor = data.next_cursor || null;
  hasMoreSessions = Boolean(data.has_more);
  renderSessionsList();
}

async function loadDisplaySettings() {
  try {
    const data = await fetch("/api/settings/display").then(r => r.json());
    if (Array.isArray(data.visible_pools) && data.visible_pools.length) {
      visiblePools = data.visible_pools;
    }
    const vis = new Set(visiblePools);
    document.querySelectorAll(".cfg-pool-cb").forEach(cb => {
      cb.checked = vis.has(cb.value);
    });
  } catch (_) {}
}

async function saveDisplaySettings(btn) {
  const checked = Array.from(document.querySelectorAll(".cfg-pool-cb"))
    .filter(cb => cb.checked)
    .map(cb => cb.value);
  if (!checked.length) {
    toast(t("settings.pools.min_one"));
    return;
  }
  await withBusy(btn, t("busy.saving"), async () => {
    const resp = await fetch("/api/settings/display", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ visible_pools: checked }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      toast(err.detail || t("settings.pools.save_fail"));
      return;
    }
    const data = await resp.json();
    visiblePools = data.visible_pools || checked;
    syncProductTabsVisibility();
    toast(t("settings.pools.saved"));
    refresh();
  });
}

async function loadBillingSettings() {
  try {
    const data = await fetch("/api/settings/billing").then(r => r.json());
    document.getElementById("cfg_codex_fee").value = data.codex_monthly_fee_usd ?? "";
    document.getElementById("cfg_codex_bday").value = data.codex_billing_day ?? "";
    document.getElementById("cfg_agy_fee").value = data.antigravity_monthly_fee_usd ?? "";
    document.getElementById("cfg_agy_bday").value = data.antigravity_billing_day ?? "";
  } catch (_) {}
}

async function saveBillingSettings(btn) {
  const parseNum = (id, isInt) => {
    const raw = document.getElementById(id).value.trim();
    if (!raw) return null;
    const n = isInt ? parseInt(raw, 10) : parseFloat(raw);
    return Number.isFinite(n) && n > 0 ? n : null;
  };
  const body = {
    codex_monthly_fee_usd: parseNum("cfg_codex_fee", false),
    codex_billing_day: parseNum("cfg_codex_bday", true),
    antigravity_monthly_fee_usd: parseNum("cfg_agy_fee", false),
    antigravity_billing_day: parseNum("cfg_agy_bday", true),
  };
  await withBusy(btn, t("busy.saving"), async () => {
    const resp = await fetch("/api/settings/billing", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      toast(err.detail || t("settings.billing.save_fail"));
      return;
    }
    toast(t("settings.billing.saved"));
    refresh();
  });
}

function toggleJudgeSettings() {
  const panel = document.getElementById("judge-settings-panel");
  const show = panel.style.display === "none";
  panel.style.display = show ? "block" : "none";
  if (show) {
    const langSel = document.getElementById("cfg_language");
    if (langSel) langSel.value = langSetting;
    loadDisplaySettings();
    loadBillingSettings();
    loadJudgeSettings();
    loadBinarySettings();
  }
}

function openBillingSettings() {
  const panel = document.getElementById("judge-settings-panel");
  panel.style.display = "block";
  loadDisplaySettings();
  loadBillingSettings();
  loadJudgeSettings();
  loadBinarySettings();
  panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  setTimeout(() => document.getElementById("cfg_codex_fee")?.focus(), 150);
}

function openBinarySettings(target) {
  const panel = document.getElementById("judge-settings-panel");
  panel.style.display = "block";
  loadDisplaySettings();
  loadBillingSettings();
  loadJudgeSettings();
  loadBinarySettings();
  const el = document.getElementById(target === "agy" ? "cfg_agy_bin" : "cfg_codex_bin");
  if (el) {
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    setTimeout(() => el.focus(), 150);
  }
}

function renderBinaryDetected(data) {
  cachedBinaries = data;
  document.getElementById("cfg_codex_bin").value = data.codex_bin || "";
  document.getElementById("cfg_agy_bin").value = data.agy_bin || "";
  document.getElementById("cfg_codex_detected").textContent = data.detected_codex
    ? t("settings.bin.detected", { path: data.detected_codex })
    : t("settings.bin.not_detected_codex");
  document.getElementById("cfg_agy_detected").textContent = data.detected_agy
    ? t("settings.bin.detected", { path: data.detected_agy })
    : t("settings.bin.not_detected_agy");
}

async function loadBinarySettings() {
  try {
    const data = await fetch("/api/settings/binaries").then(r => r.json());
    renderBinaryDetected(data);
  } catch (_) {}
}

async function saveBinarySettings(btn) {
  await withBusy(btn, t("settings.bin.saving"), async () => {
    const body = {
      codex_bin: document.getElementById("cfg_codex_bin").value.trim(),
      agy_bin: document.getElementById("cfg_agy_bin").value.trim(),
    };
    const resp = await fetch("/api/settings/binaries", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      toast(err.detail || t("settings.bin.save_fail"));
      return;
    }
    const data = await resp.json();
    renderBinaryDetected(data);
    await fetch("/api/probe", { method: "POST" }).catch(() => {});
    toast(t("settings.bin.saved"));
    refresh();
  });
}

function onCodexJudgeSelectChange() {
  const sel = document.getElementById("cfg_codex_judge");
  const custom = document.getElementById("cfg_codex_judge_custom");
  custom.style.display = sel.value === "__custom__" ? "block" : "none";
}

function judgeProviderForPool(poolId) {
  return poolId === "codex_5h" ? "codex" : "antigravity";
}

function pickRecommendedJudgeModel(provider, models) {
  if (!Array.isArray(models) || !models.length) return "";
  if (provider === "codex") {
    const exact = models.find(m => m.id === "gpt-5.1-codex-mini");
    if (exact) return exact.id;
    const mini = models.find(m => `${m.id} ${m.label || ""}`.toLowerCase().includes("mini"));
    if (mini) return mini.id;
  } else {
    const exact = models.find(m => m.id === "gemini-4-hydrogen-low");
    if (exact) return exact.id;
    const light = models.find(m => {
      const txt = `${m.id} ${m.label || ""}`.toLowerCase();
      return txt.includes("low") || txt.includes("flash");
    });
    if (light) return light.id;
  }
  return models[0].id || "";
}

async function syncInlineJudgeBox() {
  const box = document.getElementById("inline-judge-box");
  const sel = document.getElementById("inline_judge_select");
  const modeEl = document.getElementById("w_mode");
  const poolEl = document.getElementById("w_pool");
  if (!box || !sel || !modeEl || !poolEl) return;
  if (modeEl.value !== "autonomous") {
    box.style.display = "none";
    return;
  }
  if (!cachedJudgeSettings) {
    try {
      cachedJudgeSettings = await fetch("/api/settings/judge").then(r => r.json());
    } catch (_) {
      box.style.display = "none";
      return;
    }
  }
  const provider = judgeProviderForPool(poolEl.value);
  const configured = provider === "codex"
    ? (cachedJudgeSettings.codex_judge_model || "")
    : (cachedJudgeSettings.antigravity_judge_model || "");
  if (configured) {
    box.style.display = "none";
    return;
  }
  const models = (cachedJudgeSettings.models && cachedJudgeSettings.models[provider]) || [];
  const prevVal = sel.value;
  if (!models.length) {
    sel.innerHTML = `<option value="">${esc(t("inline_judge.no_models"))}</option>`;
    sel.value = "";
  } else {
    sel.innerHTML = models.map(m => {
      const txt = m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id;
      return `<option value="${esc(m.id)}">${esc(txt)}</option>`;
    }).join("");
    const keepPrev = prevVal && models.some(m => m.id === prevVal);
    sel.value = keepPrev ? prevVal : pickRecommendedJudgeModel(provider, models);
  }
  box.style.display = "block";
}

async function enableInlineJudgeModel(btn) {
  const sel = document.getElementById("inline_judge_select");
  const modelId = (sel?.value || "").trim();
  if (!modelId) return;
  const poolId = document.getElementById("w_pool")?.value || "codex_5h";
  const provider = judgeProviderForPool(poolId);
  await withBusy(btn, t("busy.saving"), async () => {
    const body = {
      antigravity_judge_model: provider === "antigravity" ? modelId : (cachedJudgeSettings?.antigravity_judge_model || ""),
      codex_judge_model: provider === "codex" ? modelId : (cachedJudgeSettings?.codex_judge_model || ""),
      judge_confidence_threshold: cachedJudgeSettings?.judge_confidence_threshold ?? 0.85,
    };
    const resp = await fetch("/api/settings/judge", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) { toast(t("inline_judge.enable_fail")); return; }
    await loadJudgeSettings();
    toast(t("inline_judge.enabled", { model: modelId }));
  });
}

async function loadJudgeSettings() {
  try {
    const data = await fetch("/api/settings/judge").then(r => r.json());
    cachedJudgeSettings = data;
    const agySel = document.getElementById("cfg_agy_judge");
    const agyModels = (data.models && data.models.antigravity) || [];
    agySel.innerHTML = `<option value="">${esc(t("settings.judge.none"))}</option>` +
      agyModels.map(m => `<option value="${esc(m.id)}">${esc(m.label)} (${esc(m.id)})</option>`).join("");
    agySel.value = data.antigravity_judge_model || "";

    const codexSel = document.getElementById("cfg_codex_judge");
    const codexCustom = document.getElementById("cfg_codex_judge_custom");
    const codexModels = (data.models && data.models.codex) || [];
    const curCodex = data.codex_judge_model || "";
    const hasCur = !curCodex || codexModels.some(m => m.id === curCodex);
    codexSel.innerHTML = `<option value="">${esc(t("settings.judge.none"))}</option>` +
      codexModels.map(m => {
        const txt = m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id;
        return `<option value="${esc(m.id)}">${esc(txt)}</option>`;
      }).join("") +
      `<option value="__custom__">${esc(t("settings.judge.custom"))}</option>`;
    if (hasCur) {
      codexSel.value = curCodex;
      codexCustom.value = "";
      codexCustom.style.display = "none";
    } else {
      codexSel.value = "__custom__";
      codexCustom.value = curCodex;
      codexCustom.style.display = "block";
    }
    document.getElementById("cfg_judge_conf").value = data.judge_confidence_threshold ?? 0.85;
    syncInlineJudgeBox();
  } catch (_) {}
}

async function saveJudgeSettings(btn) {
  await withBusy(btn, t("busy.saving"), async () => {
    const codexSelVal = document.getElementById("cfg_codex_judge").value;
    const codexVal = codexSelVal === "__custom__"
      ? document.getElementById("cfg_codex_judge_custom").value.trim()
      : codexSelVal;
    const body = {
      antigravity_judge_model: document.getElementById("cfg_agy_judge").value,
      codex_judge_model: codexVal,
      judge_confidence_threshold: Number(document.getElementById("cfg_judge_conf").value || 0.85),
    };
    const resp = await fetch("/api/settings/judge", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) { toast(t("settings.judge.save_fail")); return; }
    if (cachedJudgeSettings) {
      cachedJudgeSettings.antigravity_judge_model = body.antigravity_judge_model;
      cachedJudgeSettings.codex_judge_model = body.codex_judge_model;
      cachedJudgeSettings.judge_confidence_threshold = body.judge_confidence_threshold;
    }
    syncInlineJudgeBox();
    toast(t("settings.judge.saved"));
  });
}

function onWatchModeChange() {
  const mode = document.getElementById("w_mode").value;
  const box = document.getElementById("autonomous-goal-box");
  box.style.display = mode === "autonomous" ? "block" : "none";
  syncInlineJudgeBox();
  if (mode === "autonomous" && document.getElementById("w_session_id").value.trim() && !document.getElementById("w_goal_items").value.trim()) {
    extractGoalForSelection();
  }
}

async function extractGoalForSelection(btn) {
  const sid = document.getElementById("w_session_id").value.trim();
  if (!sid) { toast(t("toast.select_session_first")); return; }
  const goalBox = document.getElementById("w_goal_items");
  await withBusy(btn, t("busy.extracting"), async () => {
    goalBox.placeholder = t("form.goals_extracting");
    const resp = await fetch("/api/sessions/extract-goal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        pool_id: document.getElementById("w_pool").value,
        session_id: sid,
        session_title: document.getElementById("w_title").value.trim(),
        ssh_host: document.getElementById("w_ssh_host").value.trim() || null,
      }),
    });
    if (!resp.ok) { toast(t("toast.extract_fail")); return; }
    const data = await resp.json();
    const lines = (data.items || []).map(i => i.text).filter(Boolean);
    goalBox.value = lines.length ? lines.join("\n") : (data.goal_text || "");
  });
}

async function checkSidecarGuideForSelection(sessionOrNull, forceRecheck = false) {
  const box = document.getElementById("sidecar-guide-box");
  if (!box) return false;
  if (!sessionOrNull || sessionOrNull.provider !== "antigravity_desktop") {
    box.style.display = "none";
    return true;
  }
  const sshHost = (sessionOrNull.ssh_host || "").trim();
  if (sshHost) {
    let alive = false;
    try {
      const resp = await fetch(`/api/sidecar?ssh_host=${encodeURIComponent(sshHost)}`);
      if (resp.ok) {
        const data = await resp.json();
        alive = !!data.alive;
      }
    } catch (_) {
      alive = false;
    }
    if (alive) {
      box.style.display = "none";
      return true;
    }
    box.innerHTML = `
      <div style="font-weight:600;color:var(--amber);margin-bottom:4px">${esc(t("sidecar.guide_title_remote", { host: sshHost }))}</div>
      <div>${esc(t("sidecar.guide_step1_remote", { host: sshHost }))}</div>
      <div>${t("sidecar.guide_step2")}</div>
      <div class="sidecar-guide-actions">
        <button type="button" class="btn-sm btn-amber" onclick="installRemoteSidecar('${esc(sshHost)}', this)">${esc(t("form.deploy_remote"))}</button>
        <button type="button" class="btn-sm" onclick="recheckSelectedSidecar(this)">${esc(t("sidecar.guide_recheck"))}</button>
      </div>`;
    box.style.display = "block";
    return false;
  }
  if (forceRecheck) {
    try {
      const resp = await fetch("/api/sidecar");
      if (resp.ok) sidecarInfo = await resp.json();
    } catch (_) {}
  }
  if (sidecarInfo && sidecarInfo.alive) {
    box.style.display = "none";
    return true;
  }
  box.innerHTML = `
    <div style="font-weight:600;color:var(--amber);margin-bottom:4px">${esc(t("sidecar.guide_title_local"))}</div>
    <div>${esc(t("sidecar.guide_step1_local"))}</div>
    <div>${t("sidecar.guide_step2")}</div>
    <div class="sidecar-guide-actions">
      <button type="button" class="btn-sm btn-amber" onclick="installLocalSidecar(this)">${esc(t("onboard.sidecar_install_btn"))}</button>
      <button type="button" class="btn-sm" onclick="recheckSelectedSidecar(this)">${esc(t("sidecar.guide_recheck"))}</button>
    </div>`;
  box.style.display = "block";
  return false;
}

async function recheckSelectedSidecar(btn) {
  await withBusy(btn, t("sidecar.guide_checking"), async () => {
    const ok = await checkSidecarGuideForSelection(selectedSessionObj, true);
    toast(ok ? t("sidecar.guide_online") : t("sidecar.guide_still_offline"));
  });
}

function selectSession(idx) {
  const s = cachedSessions[idx];
  if (!s) return;
  selectedSessionObj = s;
  selectedSessionId = s.session_id;
  selectedSessionSsh = s.ssh_host || "";
  document.getElementById("w_session_id").value = s.session_id;
  document.getElementById("w_title").value = s.title;
  document.getElementById("w_provider").value = s.provider;
  document.getElementById("w_pool").value = s.pool_id;
  document.getElementById("w_cwd").value = s.cwd || "";
  document.getElementById("w_ssh_host").value = s.ssh_host || "";
  const sshBadge = s.ssh_host ? `<span class="badge warn">🌐 ${esc(s.ssh_label || s.ssh_host)}</span>` : "";
  const remoteSidecarBtn = (s.ssh_host && s.provider === "antigravity_desktop")
    ? `<button type="button" class="btn-sm btn-amber" onclick="installRemoteSidecar('${esc(s.ssh_host)}', this)">${esc(t("form.deploy_remote"))}</button>`
    : "";
  document.getElementById("selected-banner").innerHTML =
    `<span><b>${esc(t("form.selected"))}</b>${esc(s.title)} <code style="color:var(--muted);font-size:0.75rem">#${esc((s.session_id || '').slice(0, 8))}</code></span><span style="display:flex;gap:6px;align-items:center">${sshBadge}${remoteSidecarBtn}</span>`;
  renderSessionsList();
  syncInlineJudgeBox();
  checkSidecarGuideForSelection(s);
  if (document.getElementById("w_mode").value === "autonomous") {
    document.getElementById("w_goal_items").value = "";
    extractGoalForSelection();
  }
}

async function submitWatch(e) {
  e.preventDefault();
  const sid = document.getElementById("w_session_id").value.trim();
  if (!sid) {
    const listEl = document.getElementById("sessions-list");
    listEl.classList.add("pulse");
    setTimeout(() => listEl.classList.remove("pulse"), 1400);
    toast(t("toast.click_session_first"));
    return;
  }
  const btn = document.getElementById("btn-submit-watch");
  await withBusy(btn, t("busy.submitting"), async () => {
    const minVal = document.getElementById("w_min_pct").value;
    const wkVal = document.getElementById("w_min_weekly_pct").value;
    const mode = document.getElementById("w_mode").value;
    const poolId = document.getElementById("w_pool").value;
    if (mode === "autonomous") {
      const provider = judgeProviderForPool(poolId);
      const configured = provider === "codex"
        ? (cachedJudgeSettings?.codex_judge_model || "")
        : (cachedJudgeSettings?.antigravity_judge_model || "");
      const inlineModel = (document.getElementById("inline_judge_select")?.value || "").trim();
      if (!configured && inlineModel) {
        const judgeBody = {
          antigravity_judge_model: provider === "antigravity" ? inlineModel : (cachedJudgeSettings?.antigravity_judge_model || ""),
          codex_judge_model: provider === "codex" ? inlineModel : (cachedJudgeSettings?.codex_judge_model || ""),
          judge_confidence_threshold: cachedJudgeSettings?.judge_confidence_threshold ?? 0.85,
        };
        try {
          const jr = await fetch("/api/settings/judge", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(judgeBody),
          });
          if (jr.ok) {
            await loadJudgeSettings();
          }
        } catch (_) {}
      }
    }
    const rawGoalLines = document.getElementById("w_goal_items").value
      .split(/\r?\n/)
      .map(x => x.trim())
      .filter(Boolean);
    const goalItems = rawGoalLines.map(text => ({ text, done: false }));
    const body = {
      session_id: sid,
      session_title: document.getElementById("w_title").value.trim(),
      provider: document.getElementById("w_provider").value,
      pool_id: poolId,
      cwd: document.getElementById("w_cwd").value.trim() || null,
      ssh_host: document.getElementById("w_ssh_host").value.trim() || null,
      resume_prompt: document.getElementById("w_prompt").value,
      min_remaining_pct: minVal === "" ? 15 : Number(minVal),
      min_weekly_remaining_pct: wkVal === "" ? 1 : Number(wkVal),
      max_resumes: Number(document.getElementById("w_max_resumes").value || 5),
      wait_for_next_reset: false,
      mode,
      goal_text: rawGoalLines.join("；") || null,
      goal_items: goalItems,
      verify_cmd: document.getElementById("w_verify_cmd").value.trim() || null,
      initial_status: mode === "autonomous" ? "observing" : "waiting_reset",
    };
    const res = await fetch("/api/watches", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(r => r.json());
    const baseMsg = res.deduplicated
      ? t("toast.watch_dedup")
      : (mode === "autonomous" ? t("toast.watch_created_auto") : t("toast.watch_created_single"));
    toast(!res.deduplicated && autoKeepAwake ? `${baseMsg}${t("keep_awake.watch_hint")}` : baseMsg);
    refresh();
    setTimeout(refresh, 2500);
    setTimeout(refresh, 7000);
  });
}

async function completeWatch(id) {
  await fetch(`/api/watches/${id}/complete`, { method: "POST" });
  toast(t("toast.watch_completed"));
  refresh();
}

async function runWatchTick(btn) {
  await withBusy(btn, t("busy.checking"), async () => {
    const r = await fetch("/api/watches/tick", { method: "POST" }).then(r => r.json());
    toast(t("toast.tick_done", { n: (r.actions || []).length }));
    refresh();
  });
}

async function runWatchNow(id, btn) {
  await withBusy(btn, t("busy.resuming"), async () => {
    await fetch(`/api/watches/${id}/run-now`, { method: "POST" });
    toast(t("toast.run_now_ok"));
    refresh();
  });
}

async function pauseWatch(id) {
  await fetch(`/api/watches/${id}/pause`, { method: "POST" });
  toast(t("toast.paused"));
  refresh();
}

async function resumeWatch(id) {
  await fetch(`/api/watches/${id}/resume`, { method: "POST" });
  toast(t("toast.resumed"));
  refresh();
  setTimeout(refresh, 2500);
  setTimeout(refresh, 7000);
}

async function deleteWatch(id) {
  await fetch(`/api/watches/${id}`, { method: "DELETE" });
  toast(t("toast.deleted"));
  refresh();
}

async function runProbe(btn) {
  await withBusy(btn, t("busy.syncing"), async () => {
    const res = await fetch("/api/probe", { method: "POST" }).then(r => r.json());
    const triggered = (res.watch_actions || []).filter(a => a.action === "watch_completed").length;
    toast(triggered
      ? t("toast.probe_triggered", { n: triggered })
      : t("toast.probe_done", { n: res.synced }));
    refresh();
  });
}

applyStaticI18n();
refresh();
loadSessions();
loadJudgeSettings();
loadVersion();
setInterval(refresh, 15000);
