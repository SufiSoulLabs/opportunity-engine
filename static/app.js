(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (n) => {
    if (n == null || isNaN(n)) return "—";
    const a = Math.abs(n);
    if (a >= 1e6) return (n / 1e6).toFixed(a >= 1e7 ? 0 : 1) + "M";
    if (a >= 1e3) return (n / 1e3).toFixed(a >= 1e4 ? 0 : 1) + "k";
    return Math.round(n).toString();
  };
  const usd = (n) => "$" + num(n);
  const pct = (x) => (x == null ? "—" : Math.round(x * 100) + "%");
  const stars = (r) => (r == null ? "unrated" : r.toFixed(1) + "★");

  const form = $("#analyze-form"), btn = $("#analyze-btn");
  let current = null;

  document.querySelectorAll(".chip").forEach((c) => {
    if (!c.dataset.url) return;
    c.addEventListener("click", () => { $("#url-input").value = c.dataset.url; $("#focus-input").value = ""; form.requestSubmit(); });
  });
  $("#method-btn").onclick = () => $("#method-dialog").showModal();
  $("#history-btn").onclick = openHistory;
  $("#tests-btn").onclick = openTests;
  $("#accuracy-btn").onclick = openAccuracy;
  if ($("#query-btn")) $("#query-btn").onclick = () => { $("#query-dialog").showModal(); $("#qa-query").focus(); };
  if ($("#arbitrage-btn")) $("#arbitrage-btn").onclick = () => openArbitrage("both", false, false, false, "gaps");
  if ($("#hero-arb-btn")) $("#hero-arb-btn").onclick = () => openArbitrage("both", false, false, false, "gaps");

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { url: $("#url-input").value.trim(), focus: $("#focus-input").value.trim() || null };
    const mx = parseInt($("#max-input").value, 10);
    if (mx) body.max_listings = mx;
    show("progress"); hide("results"); hide("error");
    $("#log").innerHTML = ""; $("#progress-title").textContent = "Analyzing " + body.url;
    btn.disabled = true;
    try {
      const r = await fetch("/api/analyze", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const { job_id } = await r.json();
      await poll(job_id);
    } catch (err) { fail(String(err)); }
    btn.disabled = false;
  });

  async function poll(id) {
    let seen = 0;
    for (;;) {
      const j = await (await fetch("/api/jobs/" + id)).json();
      j.log.slice(seen).forEach((l) => {
        const li = document.createElement("li");
        li.innerHTML = `<span class="t">${l.t.toFixed(1)}s</span>${esc(l.msg)}`;
        $("#log").appendChild(li);
      });
      seen = j.log.length;
      if (j.status === "done") { hide("progress"); render(j.result); return; }
      if (j.status === "error") { hide("progress"); fail(j.error); return; }
      await new Promise((r) => setTimeout(r, 600));
    }
  }

  function fail(msg) { const el = $("#error"); el.textContent = msg; show("error"); }
  function show(id) { $("#" + id).classList.remove("hidden"); }
  function hide(id) { $("#" + id).classList.add("hidden"); }

  let blindMode = false;
  let blindScores = {};
  let activeLane = "all";

  function renderCards(res, lane) {
    activeLane = lane;
    document.querySelectorAll(".lane-pill").forEach((p) => p.classList.toggle("on", p.dataset.lane === lane));
    const list = lane === "all" ? res.top : res.ranked.filter((n) => n.metrics.lane === lane).slice(0, 8);
    if (!res.top.length) {
      $("#cards").innerHTML = `<div class="error">Every niche failed a gate. That's a finding: this scope looks saturated or shrinking. Open “Killed by gates” to see why.</div>`;
      return;
    }
    if (!list.length) {
      const names = { safe_entry: "Safe Entry", caution: "Caution", early_wave: "Early-Wave" };
      $("#cards").innerHTML = `<div class="empty-lane">No <b>${esc(names[lane] || lane)}</b> niches in this scan. Try another lane above or narrow with Focus.</div>`;
      return;
    }
    const lo = Math.max(1, Math.min(...list.map((n) => n.ev.mrr_p10)));
    const hi = Math.max(...list.map((n) => n.ev.mrr_p90));
    const topP25 = Math.max(list[0].ev.mrr_p25 || 1, 1e-6);
    const topP50 = Math.max(list[0].ev.mrr_p50 || 1, 1e-6);
    const tierOf = (n, idx) => {
      if (lane === "all" && n.ev.tier) return n.ev.tier;
      if (idx < 8 && (n.ev.mrr_p25 >= 0.65 * topP25 || n.ev.mrr_p50 >= 0.75 * topP50)) return "Tier A";
      if (n.ev.mrr_p25 >= 0.35 * topP25) return "Tier B";
      return "Tier C";
    };
    $("#cards").innerHTML = list.map((n, idx) => card(n, res, lo, hi, tierOf(n, idx))).join("");
    $("#cards").querySelectorAll("[data-start-test]").forEach((b) => b.addEventListener("click", startTest));
    $("#cards").querySelectorAll("[data-deepdive]").forEach((b) => b.addEventListener("click", () => runDeepDive(b)));
    $("#cards").querySelectorAll(".blind-bar").forEach((bar) => {
      const btn0 = bar.querySelector("[data-blind-score]");
      const saved = btn0 && blindScores[btn0.dataset.label];
      if (saved) {
        bar.querySelectorAll("[data-blind-score]").forEach((x) => x.classList.toggle("on", parseInt(x.dataset.blindScore, 10) === saved));
        const tag = bar.querySelector(".blind-saved");
        if (tag) tag.textContent = `your blind score: ${saved}/5`;
      }
    });
    $("#cards").querySelectorAll("[data-blind-score]").forEach((b) => b.addEventListener("click", async () => {
      const lbl = b.dataset.label, sc = parseInt(b.dataset.blindScore, 10);
      blindScores[lbl] = sc;
      const bar = b.closest(".blind-bar");
      bar.querySelectorAll("[data-blind-score]").forEach((x) => x.classList.toggle("on", parseInt(x.dataset.blindScore, 10) === sc));
      const tag = bar.querySelector(".blind-saved");
      if (tag) tag.textContent = `your blind score: ${sc}/5 (saved)`;
      if (current && current.run_id) {
        try {
          const r = await fetch(`/api/runs/${encodeURIComponent(current.run_id)}/blind`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ niche_label: lbl, score: sc }),
          });
          if (r.ok) {
            const d = await r.json();
            blindScores = d.scores || blindScores;
            renderBlendPanel(d.blend);
          }
        } catch (_) {}
      }
    }));
    $("#cards").querySelectorAll(".launch-det").forEach((det) => wireLaunchDrawer(det, res));
  }

  function renderBlueprintHtml(bp, moat) {
    if (!bp && !moat) return "";
    const lu = (bp && bp.lead_user_method) || {};
    const rc = (bp && bp.review_cliff_spec) || {};
    const ap = (bp && bp.activation_and_pricing) || {};
    const act = ap.day1_activation || {};
    const pr = ap.pricing_architecture || {};
    const js = (moat && moat.judo_shield) || null;
    const tv = (moat && moat.team_visibility) || null;
    const jCls = js && js.tier === "HIGH" ? "tag-high" : js && js.tier === "MODERATE" ? "tag-assume" : "tag-low";
    const tCls = tv && tv.tier === "TEAM-VISIBLE" ? "tag-high" : tv && tv.tier === "ADMIN-ONLY" ? "tag-low" : "tag-assume";
    const moatHtml = (js || tv) ? `
      <div class="moat-grid">
        ${js ? `<div class="moat-card"><div><b>Judo Shield</b> <span class="tag ${jCls}">${esc(js.tier)}</span> <span class="muted small">Game Theory · 1.97×</span></div><span>${esc(js.note)}</span></div>` : ""}
        ${tv ? `<div class="moat-card"><div><b>Team Visibility (R₀)</b> <span class="tag ${tCls}">${esc(tv.tier)}</span> <span class="muted small">Epidemiology · 2.77×</span></div><span>${esc(tv.note)}</span></div>` : ""}
      </div>` : "";
    const targetsHtml = (lu.targets || []).length
      ? `<ul class="dd-threads">${lu.targets.map((t) => `<li><span><b>${esc(t.source)}</b>: ${t.url ? `<a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.title)}</a>` : esc(t.title)}</span><span class="tag tag-measured">${esc(t.signal)}</span></li>`).join("")}</ul>`
      : `<p class="muted small" style="margin:0">${esc(lu.fallback_hint || "")}</p>`;
    const actHtml = (act.endowed_checklist || []).length ? `
      <div class="bp-box">
        <h4>Day-1 Activation &amp; Pricing Sheet <span class="tag tag-measured">Endowed Progress · Mechanism Design</span></h4>
        <p class="small" style="margin:0"><b>Infant-Mortality Shield (${esc(act.ttfv_target || "< 2 min")}):</b> ${esc(act.why || "")}</p>
        <ol class="next" style="margin:0">${act.endowed_checklist.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
        <p class="small" style="margin:4px 0 0"><b>Price Corridor:</b> ${esc(pr.corridor || "")} <b>Paid Anchor:</b> ${esc(pr.paid_anchor || "")}</p>
        <p class="small muted" style="margin:0"><b>Value-Moment Gate:</b> ${esc(pr.upgrade_gate || "")}</p>
      </div>` : "";
    const rs = (bp && bp.reverse_saas_and_partner) || null;
    const rsHtml = rs ? `
      <div class="bp-box">
        <h4>Reverse-SaaS &amp; Partner Co-Sell Kit <span class="tag tag-high">v8.0 · Paid-First Pull</span></h4>
        <p class="small" style="margin:0">${esc(rs.odds_note || "")}</p>
        <p class="small" style="margin:4px 0 0"><b>1. Paid-First Client Pitch (Fixed $${rs.fixed_fee_usd} · 48h custom v1):</b></p>
        <div class="copy-box" data-copy-src="client">${esc(rs.client_pitch || "")}</div>
        <div><button type="button" class="btn-ghost" data-copy-box="client">Copy client pitch</button></div>
        <p class="small" style="margin:4px 0 0"><b>2. Standard IP-Retention Clause:</b></p>
        <div class="copy-box" data-copy-src="ip">${esc(rs.ip_clause || "")}</div>
        <div><button type="button" class="btn-ghost" data-copy-box="ip">Copy IP clause</button></div>
        <p class="small" style="margin:4px 0 0"><b>3. Boutique Partner Co-Sell (${esc(rs.partner_target || "")})</b>${rs.partner_directory_url ? ` · <a href="${esc(rs.partner_directory_url)}" target="_blank" rel="noopener">Open Partner Directory ↗</a>` : ""}:</p>
        <div class="copy-box" data-copy-src="partner">${esc(rs.partner_pitch || "")}</div>
        <div><button type="button" class="btn-ghost" data-copy-box="partner">Copy partner email</button></div>
      </div>` : "";
    return `
      ${moatHtml}
      ${rsHtml}
      ${actHtml}
      <div class="bp-box">
        <h4>Lead-User Co-Build Pack <span class="tag tag-measured">von Hippel MIT</span></h4>
        <p class="small" style="margin:0">${esc(lu.goal || "")}</p>
        ${targetsHtml}
        <div class="copy-box" data-copy-src="lead">${esc(lu.outreach_template || "")}</div>
        <div><button type="button" class="btn-ghost" data-copy-box="lead">Copy outreach message</button></div>
      </div>
      <div class="bp-box">
        <h4>3-Review Cold-Start Cliff Spec <span class="tag tag-assume">TOS-clean · Steam 4.1× prompt</span></h4>
        <p class="small" style="margin:0"><b>Measured cliff:</b> ${esc(rc.measured_cliff || "")}</p>
        <p class="small" style="margin:0"><b>Trigger rule:</b> ${esc(rc.trigger_spec || "")}</p>
        <p class="small muted" style="margin:0">${esc(rc.reply_rule || "")} ${esc(rc.honesty_note || "")}</p>
      </div>
      <div class="bp-box">
        <h4>30-Day Release Cadence</h4>
        <ol class="next" style="margin:0">${(bp.cadence_30d || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
      </div>`;
  }

  function wireLaunchDrawer(det, res) {
    const label = det.dataset.launchDet;
    const box = det.querySelector(".launch-box");
    const chipsEl = box.querySelector(".cat-chips");
    const customCat = box.querySelector("[data-la-custom-cat]");
    const nameIn = box.querySelector("[data-la-name]");
    const tagIn = box.querySelector("[data-la-tagline]");
    const priceSel = box.querySelector("[data-la-price]");
    const runBtn = box.querySelector("[data-la-run]");
    const outEl = box.querySelector(".la-out");
    const bpEl = box.querySelector(".la-bp");
    let loaded = false;
    let hasBeachhead = false;

    const bindCopy = (root) => {
      root.querySelectorAll("[data-copy-box]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const key = btn.dataset.copyBox;
          const src = btn.closest(".bp-box").querySelector(`[data-copy-src="${key}"]`);
          const orig = btn.textContent;
          if (!src) return;
          try { await navigator.clipboard.writeText(src.textContent); btn.textContent = "Copied!"; setTimeout(() => { btn.textContent = orig; }, 1600); }
          catch (_) { btn.textContent = "Select text above"; }
        });
      });
    };

    det.addEventListener("toggle", async () => {
      if (!det.open || loaded || !res.run_id) return;
      loaded = true;
      chipsEl.innerHTML = `<span class="muted small">Loading winner shelves…</span>`;
      try {
        const r = await fetch(`/api/launch-recs?run_id=${encodeURIComponent(res.run_id)}&label=${encodeURIComponent(label)}`);
        if (!r.ok) throw new Error("failed");
        const d = await r.json();
        hasBeachhead = !!d.has_beachhead;
        const recs = (d.categories && d.categories.recommended) || [];
        const backup = (d.categories && d.categories.backup) || [];
        const allChips = [...recs, ...backup];
        chipsEl.innerHTML = `<span class="muted small">Target ${esc((d.categories && d.categories.kind) || "categories")} (${d.categories.target_min}–${d.categories.target_max}):</span>` +
          allChips.map((c, idx) => `<button type="button" class="cat-chip ${idx < (d.categories.target_max || 3) ? "on" : ""}" data-cat-val="${esc(c.name)}" title="${c.winner_hits ? `${c.winner_hits} winner hits` : `${c.app_hits} niche hits`}">${esc(c.name)}</button>`).join("");
        chipsEl.querySelectorAll(".cat-chip").forEach((ch) => ch.addEventListener("click", () => ch.classList.toggle("on")));
        if (bpEl && (d.blueprint || d.moat_signals)) {
          bpEl.innerHTML = renderBlueprintHtml(d.blueprint, d.moat_signals);
          bindCopy(bpEl);
        }
      } catch (_) {
        chipsEl.innerHTML = `<span class="muted small">Enter 2–3 target categories below.</span>`;
      }
    });

    runBtn.addEventListener("click", async () => {
      const selected = Array.from(chipsEl.querySelectorAll(".cat-chip.on")).map((c) => c.dataset.catVal);
      if (customCat && customCat.value.trim()) {
        customCat.value.split(",").map((s) => s.trim()).filter(Boolean).forEach((s) => {
          if (!selected.includes(s)) selected.push(s);
        });
      }
      outEl.innerHTML = `<span class="muted small">Auditing listing architecture…</span>`;
      const r = await fetch("/api/launch-audit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          run_id: res.run_id,
          niche_label: label,
          app_name: nameIn.value,
          tagline: tagIn.value,
          categories: selected,
          pricing_mode: priceSel.value,
          has_beachhead: hasBeachhead,
        }),
      });
      const d = await r.json();
      if (!r.ok) { outEl.innerHTML = `<p class="error-inline">${esc(d.detail || "Audit failed")}</p>`; return; }
      const vCls = d.verdict === "READY TO SHIP" ? "tag-high" : d.verdict === "TUNE BEFORE LAUNCH" ? "tag-assume" : "tag-low";
      outEl.innerHTML = `
        <div class="audit-head">
          <div><span class="audit-score">${d.score}/100</span> <span class="tag ${vCls}">${esc(d.verdict)}</span></div>
          <span class="muted small">Ex-ante controllable score only</span>
        </div>
        <ul class="audit-checks">${(d.checks || []).map((c) => `
          <li class="st-${esc(c.status)}">
            <div class="audit-row"><b>${esc(c.label)}</b><span><span class="tag tag-measured">${esc(c.causal_tag)}</span> <b>${c.points}/${c.max_points}</b></span></div>
            <span class="muted">${esc(c.detail)}</span>
          </li>`).join("")}</ul>
        <p class="muted small" style="margin:4px 0 0">${esc(d.honesty_note || "")}</p>`;
      if (bpEl && (d.blueprint || d.moat_signals)) {
        bpEl.innerHTML = renderBlueprintHtml(d.blueprint, d.moat_signals);
        bindCopy(bpEl);
      }
    });
  }

  function jumpToNiche(label, res) {
    const target = (res.ranked || []).find((n) => n.label === label);
    if (!target) return;
    let cardEl = $("#cards").querySelector(`[data-niche-card="${CSS.escape(label)}"]`);
    if (!cardEl) {
      const targetLane = target.metrics && target.metrics.lane;
      if (targetLane && targetLane !== activeLane) {
        renderCards(res, targetLane);
        cardEl = $("#cards").querySelector(`[data-niche-card="${CSS.escape(label)}"]`);
      }
    }
    if (!cardEl) {
      // Niche is ranked beyond top-8 in its lane; render it cleanly at top of #cards
      const lo = Math.max(1, target.ev.mrr_p10 || 1);
      const hi = Math.max(lo * 2, target.ev.mrr_p90 || lo * 2);
      $("#cards").insertAdjacentHTML("afterbegin", card(target, res, lo, hi, target.ev.tier || ""));
      cardEl = $("#cards").querySelector(`[data-niche-card="${CSS.escape(label)}"]`);
      if (cardEl) {
        cardEl.querySelectorAll("[data-start-test]").forEach((b) => b.addEventListener("click", startTest));
        cardEl.querySelectorAll("[data-deepdive]").forEach((b) => b.addEventListener("click", () => runDeepDive(b)));
        cardEl.querySelectorAll(".launch-det").forEach((det) => wireLaunchDrawer(det, res));
      }
    }
    if (cardEl) {
      cardEl.scrollIntoView({ behavior: "smooth", block: "start" });
      const det = cardEl.querySelector(".launch-det");
      if (det && !det.open) det.open = true;
    }
  }

  function renderSuitesPanel(data, res) {
    const panel = $("#suites-panel");
    const body = $("#suites-body");
    const count = $("#suites-count");
    if (!panel || !body) return;
    if (!data || !data.suites || !data.suites.length) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");
    if (count) count.textContent = `${data.suites.length} persona suite${data.suites.length === 1 ? "" : "s"}`;
    const bhTag = data.has_beachhead
      ? `<span class="tag tag-high">Beachhead active (${data.beachhead_count})</span>`
      : `<span class="tag tag-assume">0 beachheads yet · start Free</span>`;
    body.innerHTML = `
      <div class="suites-status">
        <span>${bhTag} ${esc(data.beachhead_status || "")}</span>
      </div>
      <div class="suites-grid">${data.suites.map((s) => `
        <div class="suite-card">
          <div class="suite-head">
            <h4>${esc(s.persona)}</h4>
            <span class="muted small">${s.safe_count} Safe Entry · ${s.fast_build_count} 1–2d build</span>
          </div>
          <p class="muted small" style="margin:0"><b>Surface:</b> ${esc(s.surface)} · ${esc(s.cross_promo)}</p>
          <ol class="suite-seq">${s.sequence.map((st, idx) => `
            <li>
              <div class="suite-step">
                <span class="suite-role ${idx === 0 ? "bh" : ""}">${esc(st.role)} · #${st.rank} · ${esc(st.build_tier)}</span>
                <b>${esc(st.label)}</b>
                <span class="muted small">${esc(st.pricing_hint)}</span>
              </div>
              <button type="button" class="btn-ghost" data-jump-niche="${esc(st.label)}">Open</button>
            </li>`).join("")}</ol>
        </div>`).join("")}</div>
      <p class="muted small" style="margin:0">${esc(data.evidence_note || "")}</p>`;
    body.querySelectorAll("[data-jump-niche]").forEach((b) =>
      b.addEventListener("click", () => jumpToNiche(b.dataset.jumpNiche, res)));
  }

  let latestBlend = null;
  function renderBlendPanel(blend) {
    latestBlend = blend || latestBlend;
    const el = $("#blend-panel");
    if (!el) return;
    if (blindMode || !latestBlend || !latestBlend.items || latestBlend.items.length < 2) {
      el.classList.add("hidden");
      return;
    }
    const items = latestBlend.items.slice(0, 6);
    const dis = latestBlend.disagreements || [];
    el.classList.remove("hidden");
    el.innerHTML = `
      <h3>Blattberg–Hoch 50/50 Shortlist <span class="tag tag-high">50% model + 50% your blind rating</span></h3>
      <p class="muted small" style="margin:0 0 10px">Blattberg &amp; Hoch (<i>Management Science</i> 1990): combining an algorithmic base-rate score 50/50 with independent human judgment beats either alone.</p>
      <div class="table-wrap"><table class="data"><thead><tr><th>#</th><th>Niche</th><th>Your blind</th><th>Model</th><th>50/50 Blend</th><th>Exception check</th></tr></thead><tbody>` +
      items.map((it, i) => `<tr>
        <td class="num">${i + 1}</td>
        <td><b>${esc(it.label)}</b></td>
        <td class="num">${it.blind_score}/5 (${Math.round(it.human_pct * 100)}%)</td>
        <td class="num">#${it.rank} (${Math.round(it.model_pct * 100)}%)</td>
        <td class="num"><b>${Math.round(it.blend_score * 100)}%</b></td>
        <td class="wrap">${it.disagreement ? `<span class="tag tag-low">disagreement</span> <span class="small">${esc(it.disagreement)}</span>` : `<span class="muted small">aligned</span>`}</td>
      </tr>`).join("") + `</tbody></table></div>` +
      (dis.length ? `<p class="small" style="margin:8px 0 0"><b>${dis.length} model-vs-human exception${dis.length === 1 ? "" : "s"} flagged</b> — inspect before locking a 14-day test.</p>` : "");
  }

  function render(res) {
    current = res;
    blindMode = false;
    blindScores = {};
    latestBlend = null;
    activeLane = "all";
    $("#results").classList.remove("blind");
    if ($("#blend-panel")) $("#blend-panel").classList.add("hidden");
    if ($("#suites-panel")) $("#suites-panel").classList.add("hidden");
    const ln = res.lanes || {};
    const laneBar = res.lanes
      ? `<div class="lane-bar" role="group" aria-label="Filter niches by entry lane">
          <span class="muted small">View lane:</span>
          <button type="button" class="lane-pill on" data-lane="all">All top (${res.top.length})</button>
          <button type="button" class="lane-pill lane-safe" data-lane="safe_entry">Safe Entry (${ln.safe_entry || 0})</button>
          <button type="button" class="lane-pill lane-caution" data-lane="caution">Caution (${ln.caution || 0})</button>
          <button type="button" class="lane-pill lane-early" data-lane="early_wave">Early-Wave (${ln.early_wave || 0})</button>
        </div>`
      : "";
    const emptySafe = res.lanes && ln.safe_entry === 0 && res.n_passed > 0
      ? `<p class="muted small" style="margin-top:6px"><b>0 Safe Entry niches</b> cleared every structural check in this broad scan. Don't relax the gate — inspect Caution flags below, test an Early-Wave niche directly, or narrow with Focus.</p>` : "";
    $("#summary").innerHTML = `
      <div>
        <h2>${esc(res.label)}</h2>
        <div class="funnel"><b>${res.n_listings.toLocaleString()}</b> listings <span class="arrow">→</span>
          <b>${res.n_niches}</b> niches <span class="arrow">→</span> <b>${res.n_passed}</b> pass gates
          <span class="arrow">→</span> ranked by <b>${esc(res.assumptions.rank_by)}</b></div>
        ${laneBar}
        ${emptySafe}
      </div>
      <div class="funnel">${res.elapsed_s}s · ${esc(res.generated_at.replace("T", " ").replace("Z", " UTC"))} ·
        <button type="button" class="blind-btn" id="blind-toggle" title="Rule 20: hide ranks & EV while you rate each niche 1-5 independently">Blind review</button></div>
      ${diagnostics(res)}`;
    $("#blind-toggle").addEventListener("click", () => {
      blindMode = !blindMode;
      $("#results").classList.toggle("blind", blindMode);
      $("#blind-toggle").classList.toggle("on", blindMode);
      $("#blind-toggle").textContent = blindMode ? "Reveal ranks & EV" : "Blind review";
      renderBlendPanel();
    });
    $("#summary").querySelectorAll(".lane-pill").forEach((p) =>
      p.addEventListener("click", () => renderCards(res, p.dataset.lane)));

    renderCards(res, "all");
    if (res.run_id) {
      fetch(`/api/runs/${encodeURIComponent(res.run_id)}/blind`).then((r) => r.ok ? r.json() : null).then((d) => {
        if (!d || current !== res) return;
        blindScores = d.scores || {};
        if (Object.keys(blindScores).length) renderCards(res, activeLane);
        renderBlendPanel(d.blend);
      }).catch(() => {});
      fetch(`/api/runs/${encodeURIComponent(res.run_id)}/suites`).then((r) => r.ok ? r.json() : null).then((d) => {
        if (!d || current !== res) return;
        renderSuitesPanel(d, res);
      }).catch(() => {});
    }

    $("#ranked-count").textContent = res.ranked.length;
    const laneTag = (l) => l === "safe_entry" ? `<span class="tag tag-high">safe entry</span>` : l === "early_wave" ? `<span class="tag tag-measured">early-wave</span>` : l === "caution" ? `<span class="tag tag-assume">caution</span>` : "";
    $("#ranked-table").innerHTML = `<thead><tr><th>#</th><th>Niche</th><th>Lane</th><th>Demand</th><th>Displaceable</th><th>Momentum</th><th>Quality inc.</th><th>Entrants won</th><th>Odds</th><th>If it works</th><th>E[MRR] P25</th><th>Top-3</th><th>Conf.</th></tr></thead><tbody>` +
      res.ranked.map((n) => `<tr><td class="num">${n.ev.rank}</td><td>${esc(n.label)}</td><td>${laneTag(n.metrics.lane)}</td><td class="num">${num(n.metrics.demand)}</td>
        <td class="num">${pct(n.metrics.underserved_share)}</td><td class="num">${mom(n.metrics.momentum)}</td>
        <td class="num">${n.metrics.quality_count}</td><td class="num">${record(n.metrics.cohort)}</td><td class="num">${odds(n.ev.odds_p50)}</td>
        <td class="num">${usd(n.ev.if_works_mrr_p50)}</td><td class="num">${usd(n.ev.mrr_p25)}</td><td class="num">${pct(n.ev.top_k_stability)}</td><td>${conf(n.metrics.confidence)}</td></tr>`).join("") + "</tbody>";

    $("#killed-count").textContent = res.killed.length;
    $("#killed-table").innerHTML = `<thead><tr><th>Niche</th><th>Demand</th><th>Listings</th><th>Why it was killed</th></tr></thead><tbody>` +
      res.killed.map((n) => `<tr><td>${esc(n.label)}</td><td class="num">${num(n.metrics.demand)}</td><td class="num">${n.metrics.listings}</td>
        <td class="wrap">${n.gates_failed.map(esc).join("<br>")}</td></tr>`).join("") + "</tbody>";

    const a = res.assumptions, ec = a.economics;
    const tri = (t) => `${t[0]} / <b>${t[1]}</b> / ${t[2]}`;
    $("#assumptions").innerHTML = `
      <div class="assume"><h4>Monetization (P10 / P50 / P90)</h4>${Object.entries(ec.shared).map(([k, v]) => `${k}: ${tri(v)}`).join("<br>")}</div>
      ${a.traction ? `<div class="assume"><h4>Entrant odds (measured)</h4>success = ${esc(a.traction)}<br>recent entrant = added ${a.entrant_window_days[0]}–${a.entrant_window_days[1]} days ago<br>shrinkage strength k = ${a.prior_strength} expected successes (chosen by backtest)<br>closed = ≥${a.closed_niche.min_expected} expected successes, ≤${a.closed_niche.max_successes} observed</div>` : ""}
      <div class="assume"><h4>Quality incumbent</h4>${Object.entries(a.quality_definition).map(([k, v]) => `${k}: ${v}`).join("<br>")}</div>
      <div class="assume"><h4>Gates</h4>${Object.entries(a.gates).map(([k, v]) => `${k}: ${v}`).join("<br>")}</div>
      <div class="assume"><h4>Displaceable weight</h4>${Object.entries(a.displaceable_weight).map(([k, v]) => `${k}: ${v}`).join("<br>")}</div>
      <div class="assume"><h4>Durability penalty</h4>${Object.entries(a.platform_risk_penalty).map(([k, v]) => `${k}: ${v}`).join("<br>")}<br>simulations: ${a.simulations}<br>snapshot history: ${a.snapshot_runs_available ? "yes" : "first run"}</div>`;
    show("results");
    $("#results").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  const odds = (x) => (x == null ? "—" : x < 0.1 ? (x * 100).toFixed(1) + "%" : Math.round(x * 100) + "%");
  const record = (c) => (c ? `${c.successes}<span class="muted" style="font-size:.7em"> / ${c.entrants}</span>` : "—");

  function winners(c, unit) {
    if (!c || !c.winners || !c.winners.length) return "";
    return `<h3>Recent entrants who broke through</h3><table class="comp">${c.winners.map((w) => `<tr><td><a href="${esc(w.url)}" target="_blank" rel="noopener">${esc(w.title.slice(0, 56))}</a>
      ${w.paid === true ? `<span class="tag tag-measured">paid</span>` : w.paid === false ? `<span class="tag tag-assume">free</span>` : ""}
      ${w.added ? `<span class="muted small"> · added ${esc(w.added)}</span>` : ""}</td><td class="num">${num(w.demand)}</td><td class="num">${stars(w.rating)}</td></tr>`).join("")}</table>`;
  }

  function diagnostics(res) {
    if (!res.base_rates) return "";
    const br = res.base_rates, bt = res.backtest || {}, sb = res.size_bias || {}, oe = res.owner_effect || {};
    const f3 = (x) => (x == null ? "—" : (x >= 0 ? "+" : "") + x.toFixed(3));
    const ci = (c) => (c ? `${f3(c[0])}…${f3(c[1])}` : "—");
    const calTag = bt.calibration_status
      ? ` <span class="tag ${bt.calibration_status === "Calibrated" ? "tag-high" : "tag-assume"}">${esc(bt.calibration_status)}</span>` : "";
    const llTxt = bt.logloss_gain != null ? ` · Log-Loss gain ${f3(bt.logloss_gain)}` : "";
    const btTxt = bt.status === "ok"
      ? `<b class="${bt.skill ? "up" : "down"}">${bt.skill ? "niche history has measurable skill" : "no measurable niche skill"}</b>${calTag}: out-of-sample Brier skill ${f3(bt.brier_skill)} (${bt.ci_level || 90}% CI ${ci(bt.skill_ci)}${llTxt})
         <br><span class="muted small">AUC ${bt.auc != null ? bt.auc.toFixed(2) : "—"} vs ${bt.auc_age_only != null ? bt.auc_age_only.toFixed(2) : "—"} age-only · ${bt.entrants.toLocaleString()} entrants in ${bt.niches} niches${bt.publishers ? ` (${bt.publishers} publishers)` : ""}${bt.murphy_diagnosis ? ` · ${esc(bt.murphy_diagnosis)}` : ""}</span>`
      : `not enough history (${esc(bt.status || "n/a")})${calTag}`;
    const cr = br.crawl || {};
    const covTxt = cr.crawled
      ? `<b>${pct(cr.coverage)}</b> of listings read (${cr.crawled.toLocaleString()}${cr.reported_total ? ` of ${cr.reported_total.toLocaleString()} reported` : ""})
         <br><span class="muted small">${cr.demand_imputed ? `${cr.demand_imputed.toLocaleString()} usage counts filled from 7/90-day figures · ` : ""}${(br.unknown_demand_dropped || 0).toLocaleString()} with unknown usage dropped</span>`
      : `not measured`;
    const rg = res.regime;
    const rgTxt = rg ? `${esc(rg.note_rule || "")}<br><span class="muted small">${rg.status === "tracking"
        ? `tracking since ${esc(rg.baseline_date)} (${rg.days_tracked}d, ${rg.snapshots} snapshot${rg.snapshots === 1 ? "" : "s"})${rg.crowded ? ` · new entrants: crowded ${rg.crowded.reached_traction}/${rg.crowded.entrants}, other ${rg.other.reached_traction}/${rg.other.entrants}` : ""}${rg.note ? ` · ${esc(rg.note)}` : ""}`
        : esc(rg.status)}</span>` : "";
    const oeTxt = oe.verdict ? `${esc(oe.verdict)}` : "";
    const ts = res.tests, tc = ts && ts.calibration;
    const tsTxt = ts ? `${ts.counts.open} open · ${ts.counts.pass} passed · ${ts.counts.kill} killed${ts.counts.inconclusive ? ` · ${ts.counts.inconclusive} inconclusive` : ""}${ts.pace_per_month != null ? ` · ${ts.pace_per_month}/month` : ""}
       <br><span class="muted small">${tc.active ? `personal calibration active: ×${tc.multiplier} (${tc.observed} of ${tc.predicted} predicted reached traction)` : `personal calibration unlocks after ${tc.needed} passed tests with a traction follow-up (${tc.followups}/${tc.needed})`}</span>` : "";
    const tn = res.test_next && res.test_next[0];
    const tnTxt = tn ? `<b>${esc(tn.label)}</b><br><span class="muted small">Weitzman Pandora rule (wide upside beats dull safe bets when a test only costs 2 weeks)</span>` : "";
    const paidBase = br.paid_p_ref != null && br.paid_entrants
      ? `<br><span class="muted small">Paid-only newcomers: ${br.paid_successes}/${br.paid_entrants} won (${odds(br.paid_p_ref)} at 18m)</span>` : "";
    return `<div class="diag">
      <div><span class="k">Platform base rate</span>${br.successes ?? 0} of ${(br.entrants ?? 0).toLocaleString()} newcomers from the last 2 years reached traction; <b>${odds(br.p_ref)}</b> at 18m (${br.age_model === "isotonic_pava" ? "PAVA" : "buckets"})${paidBase}</div>
      <div><span class="k">Backtest (niche history → today)</span>${btTxt}</div>
      <div><span class="k">Size bias</span>corr(log demand, ranking) = <b>${sb.corr_log_demand != null ? sb.corr_log_demand.toFixed(2) : "—"}</b> ${sb.corr_odds != null ? `<br><span class="muted small">from odds ${sb.corr_odds.toFixed(2)} (should be ≈0) · from payoff ${sb.corr_payoff.toFixed(2)} (bigger niches pay more)</span>` : ""}</div>
      <div><span class="k">Data coverage</span>${covTxt}</div>
      ${rg ? `<div><span class="k">Rule change</span>${rgTxt}</div>` : (oeTxt ? `<div><span class="k">Platform owner effect</span>${oeTxt}</div>` : "")}
      ${tn ? `<div><span class="k">Test next (Pandora rule)</span>${tnTxt}</div>` : (ts ? `<div><span class="k">My tests</span>${tsTxt}</div>` : "")}
    </div>`;
  }

  const mom = (m) => (m == null ? "—" : `<span class="${m >= 1.05 ? "up" : m < 0.95 ? "down" : ""}">${m.toFixed(2)}×</span>`);
  const conf = (c) => `<span class="tag tag-${c.toLowerCase()}">${c}</span>`;

  function rangeBar(ev, lo, hi) {
    const L = Math.log(lo), H = Math.log(Math.max(hi, lo * 1.01));
    const x = (v) => Math.max(0, Math.min(100, ((Math.log(Math.max(v, lo)) - L) / (H - L)) * 100));
    return `<div class="range" aria-label="Expected MRR range">
      <div class="range-track"></div>
      <div class="range-band" style="left:${x(ev.mrr_p10)}%;width:${Math.max(1, x(ev.mrr_p90) - x(ev.mrr_p10))}%"></div>
      <div class="range-mark p25" style="left:${x(ev.mrr_p25)}%"><span>P25</span></div>
      <div class="range-mark p50" style="left:${x(ev.mrr_p50)}%"><span>P50</span></div>
    </div><div class="range-axis"><span>${usd(lo)}</span><span>log scale · shared across cards</span><span>${usd(hi)}</span></div>`;
  }

  function card(n, res, lo, hi, tier) {
    const m = n.metrics, e = n.ev, pb = n.playbook || {}, un = n.unmet_needs || {};
    const unit = res.unit;
    const isLlm = Boolean(un.llm_needs && un.llm_needs.length);
    const themes = isLlm
      ? un.llm_needs.map((t) => ({ theme: t.need, share: +t.share || 0, quotes: [t.quote] }))
      : (un.themes || []);
    const wa = un.workarounds;
    const waHtml = wa != null
      ? `<h3>Verified workarounds <span class="tag tag-measured">${wa.count} found</span></h3>` +
        (wa.count > 0
          ? wa.quotes.map((q) => `<p class="quote">“${esc(q)}”</p>`).join("")
          : `<p class="muted small">0 strict workarounds matched in recent reviews (plain complaints shown below).</p>`)
      : "";
    const extNote = un.external_walls_filtered ? ` · ${un.external_walls_filtered} external-wall filtered` : "";
    const momS = m.momentum == null ? "unmeasured" : (res.platform === "wordpress" ? "180d downloads vs median" : "recent users vs median");
    const growth = m.snapshot_growth != null ? `<div class="s">${m.snapshot_growth >= 0 ? "+" : ""}${pct(m.snapshot_growth)} since snapshot ${Math.round(m.snapshot_age_days)}d ago</div>` : `<div class="s">${momS}</div>`;
    const laneBadge = m.lane === "safe_entry" ? `<span class="tag tag-high">safe entry</span>`
      : m.lane === "early_wave" ? `<span class="tag tag-measured">early-wave</span>`
      : m.lane === "caution" ? `<span class="tag tag-assume" title="${esc((m.lane_reasons || []).join(", "))}">caution</span>` : "";
    const tnTag = e.test_next_rank != null ? `<span class="tag tn-tag ${e.test_next_rank <= 3 ? "tag-high" : "tag-measured"}" title="Weitzman Pandora's-box test order">test next #${e.test_next_rank}</span>` : "";
    const unstTag = m.unstable ? `<span class="tag tag-low" title="Appeared in top 10 in fewer than 3 of 5 random seeds">unstable</span>` : "";
    const engSub = res.active_ranker && res.active_ranker !== "engine" && e.engine_rank ? `<span class="stability">engine #${e.engine_rank}</span>` : "";
    const paidSub = m.cohort && m.cohort.paid_entrants != null ? ` · paid ${m.cohort.paid_successes}/${m.cohort.paid_entrants}` : "";
    const p1Sub = m.page1_newcomer_share_24m != null ? ` · Page-1 24m ${pct(m.page1_newcomer_share_24m)}` : "";
    const contSub = m.contestability ? ` · ${m.contestability.toLowerCase()}` : "";
    const swSub = m.switching_cost ? ` · switching: ${m.switching_cost.toLowerCase()} (est.)` : "";
    const repSub = un.vendor_response_rate != null ? ` · leader replies ${pct(un.vendor_response_rate)}` : "";
    const rankParts = [];
    if (m.top_grossing_count > 0) rankParts.push(`${m.top_grossing_count} top-grossing`);
    if (m.trending_count > 0) rankParts.push(`${m.trending_count} trending`);
    const atlRankSub = rankParts.length ? ` · ${rankParts.join(" · ")}` : "";
    const tgTag = m.top_grossing_count > 0
      ? `<span class="tag tag-measured" title="Official Atlassian Marketplace filter=top-grossing">${m.top_grossing_count} top-grossing</span>`
      : (m.trending_count > 0 ? `<span class="tag tag-measured" title="Official Atlassian Marketplace filter=trending">${m.trending_count} trending</span>` : "");
    const tierCls = tier === "Tier A" ? "tag-high" : tier === "Tier B" ? "tag-measured" : "tag-assume";
    const tierTxt = tier === "Tier A" ? "Tier A · Tied" : (tier || "");
    const tierTip = "Niche-selection AUC ceiling is ~0.65 — treat Tier A contenders as a tied pool; product wedge & execution decide the winner.";
    const buildBadge = m.buildability === "FAST"
      ? `<span class="tag tag-high" title="${esc(m.buildability_reason || "")}">1–2d build</span>`
      : m.buildability === "HEAVY"
      ? `<span class="tag tag-low" title="${esc(m.buildability_reason || "")}">heavy build</span>`
      : m.buildability === "MEDIUM"
      ? `<span class="tag tag-assume" title="${esc(m.buildability_reason || "")}">1w build</span>` : "";
    const freeSub = m.free_top5_share != null ? ` · ${Math.round(m.free_top5_share * 5)}/5 free` : "";
    const priceBadge = e.price_measured
      ? (m.price_min_25u != null && m.price_max_25u != null && m.price_max_25u > m.price_min_25u
        ? `<span class="tag tag-measured">price: $${Math.round(m.price_min_25u)}–$${Math.round(m.price_max_25u)}/mo (med $${Math.round(e.measured_price_25u)}${freeSub})</span>`
        : `<span class="tag tag-measured">measured price: $${Math.round(e.measured_price_25u)}/mo (25 seats${freeSub})</span>`)
        + ` <span class="tag tag-assume">paid-site share is an assumption</span>`
      : `<span class="tag tag-assume">revenue/user is an assumption</span>`;
    const bleedTag = un.bleeding_incumbents && un.sentiment_delta != null
      ? ` <span class="tag tag-low" title="Recent 180d rating ${un.recent_rating_180d}★ vs ${un.lifetime_rating}★ lifetime (${un.recent_reviews_180d} recent reviews)">Δ ${un.sentiment_delta.toFixed(1)}★ (180d)</span>` : "";
    return `<article class="card" data-niche-card="${esc(n.label)}">
      <div class="card-head">
        <div class="rank rank-wrap" title="${tierTip}">
          ${tierTxt ? `<span class="tag ${tierCls}">${esc(tierTxt)}</span>` : ""}
          <span class="rank-muted">#${e.rank}</span>
        </div>
        <div><h2 class="card-title">${esc(n.label)}</h2><p class="thesis">${esc(pb.thesis || "")}</p>
          <div class="blind-bar"><span class="muted small">Blind gap score (Rule 20):</span>
            ${[1, 2, 3, 4, 5].map((k) => `<button type="button" class="blind-btn" data-blind-score="${k}" data-label="${esc(n.label)}">${k}</button>`).join("")}
            <span class="muted small blind-saved"></span></div>
        </div>
        <div class="head-right">${laneBadge}${buildBadge}${tgTag}${tnTag}${unstTag}${conf(m.confidence)}<span class="tag tag-measured">measured</span>
          ${engSub}<span class="stability">top-3 in <b>${pct(e.top_k_stability)}</b> of sims</span></div>
      </div>
      <div class="metrics">
        <div class="metric"><div class="k">Demand</div><div class="v">${num(m.demand)}</div><div class="s">${esc(unit)}${atlRankSub}</div></div>
        <div class="metric"><div class="k">Displaceable</div><div class="v">${pct(m.underserved_share)}</div><div class="s">${num(m.displaceable_demand)} ${esc(unit.split(" ").pop())}${swSub}</div></div>
        <div class="metric"><div class="k">Momentum</div><div class="v">${mom(m.momentum)}</div>${growth}</div>
        <div class="metric"><div class="k">Quality incumbents</div><div class="v">${m.quality_count}<span class="muted" style="font-size:14px"> / ${m.listings}</span></div><div class="s">top-3 hold ${pct(m.top3_share)}${p1Sub}${contSub}</div></div>
        <div class="metric"><div class="k">Entrants who won</div><div class="v">${record(m.cohort)}</div><div class="s">${m.cohort && m.cohort.expected != null ? `vs ${m.cohort.expected.toFixed(1)} expected${paidSub}` : "no cohort data"}</div></div>
        <div class="metric"><div class="k">Platform risk</div><div class="v ${m.platform_risk === "LOW" ? "" : m.platform_risk === "HIGH" ? "down" : ""}">${m.platform_risk}</div><div class="s">${esc((m.platform_risk_terms || []).slice(0, 3).join(", ") || "no triggers")}</div></div>
      </div>
      <div class="ev">
        ${e.odds_p50 != null ? `<div class="ev-split">
          <div><span class="k">Odds of traction</span><b>${odds(e.odds_p50)}</b><span class="muted small">range ${odds(e.odds_p10)}–${odds(e.odds_p90)} · measured</span></div>
          <span class="times">×</span>
          <div><span class="k">MRR if it works</span><b>${usd(e.if_works_mrr_p50)}</b><span class="muted small">${usd(e.if_works_mrr_p10)}–${usd(e.if_works_mrr_p90)} · ${esc(e.payoff_source || "")}${e.exit_value_p50 ? ` · sale ≈ ${usd(e.exit_value_p50)} (3.9× profit · assumption)` : ""}</span></div>
        </div>` : ""}
        <div class="ev-top"><span class="ev-label">Expected MRR (risk-weighted) ${priceBadge}</span>
          <span class="ev-nums">P10 ${usd(e.mrr_p10)} · <b class="up">P25 ${usd(e.mrr_p25)}</b> · P50 ${usd(e.mrr_p50)} · P90 ${usd(e.mrr_p90)}</span></div>
        ${rangeBar(e, lo, hi)}
      </div>
      <div class="card-body">
        <div class="col">
          <h3>Wedge</h3><p class="wedge">${esc(pb.wedge || "")}</p>
          ${n.structural_gaps.length ? `<h3>Gap evidence</h3><ul class="gaps">${n.structural_gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
          ${waHtml}
          ${themes.length ? `<h3>Complaints in ${un.negative_reviews} fixable negative reviews${bleedTag} ${isLlm ? `<span class="tag tag-assume">LLM-inferred</span>` : ""}<span class="muted small">${extNote}${repSub}</span></h3>` +
            themes.slice(0, 3).map((t) => `<div class="theme"><div class="theme-head"><span>${esc(t.theme)}</span><span class="muted">${pct(t.share)}${t.apps_total >= 2 && t.apps_affected ? ` · ${t.apps_affected}/${t.apps_total} leaders` : ""}</span></div>
              <div class="bar"><i style="width:${Math.round(t.share * 100)}%"></i></div>${t.quotes && t.quotes[0] ? `<p class="quote">“${esc(t.quotes[0])}”</p>` : ""}</div>`).join("") : ""}
          ${n.flags.length ? `<h3>Flags</h3><ul class="flags">${n.flags.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
        </div>
        <div class="col">
          <h3>Incumbents</h3>
          <table class="comp">${n.competitors.map((c) => `<tr><td><a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.title.slice(0, 60))}</a><span class="st st-${c.status}">${c.status}</span></td>
            <td class="num">${num(c.demand)}</td><td class="num">${stars(c.rating)}${c.num_ratings ? ` <span class="muted">(${num(c.num_ratings)})</span>` : ""}</td></tr>`).join("")}</table>
          ${winners(m.cohort, unit)}
          <h3>14-day validation test</h3>
          <div class="test"><p>${esc(pb.test || "")}</p><p class="kill">${esc(pb.kill || "")}</p></div>
          <details class="launch-det" data-launch-det="${esc(n.label)}"><summary class="muted small" style="cursor:pointer;margin-top:10px">Launch &amp; Cold-Start Audit (v6.0 — Factors 2 &amp; 3 · Shelves, Pricing, Lead Users)</summary>
            <div class="launch-box">
              <div class="cat-chips"><span class="muted small">Open to load recommended winner shelves…</span></div>
              <div class="launch-grid">
                <input type="text" data-la-name placeholder="App Name — Exact Job Subtitle (e.g. SprintCap — Jira Sprint Capacity Planner)">
                <select data-la-price aria-label="Entry pricing mode">
                  <option value="free_beachhead">100% Free Beachhead (Shot #1)</option>
                  <option value="freemium_10_free">Freemium (Free ≤10 users)</option>
                  <option value="paid_only">Paid-only</option>
                </select>
              </div>
              <textarea rows="2" data-la-tagline placeholder="Specific tagline (≥80 chars): what exact workflow pain this fixes, for whom, and how fast..."></textarea>
              <div class="launch-grid">
                <input type="text" data-la-custom-cat placeholder="Optional extra categories/tags (comma-separated)">
                <button type="button" class="btn-ghost pass" data-la-run>Audit launch</button>
              </div>
              <div class="la-out"></div>
              <div class="la-bp"></div>
            </div></details>
          <details><summary class="muted small" style="cursor:pointer;margin-top:10px">If it passes: next 30 days</summary>
            <ol class="next">${(pb.if_pass_next_30d || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol></details>
          ${n.my_tests ? `<div class="mytest"><span class="k">Your tests here</span> odds ${odds(n.my_tests.prior)} → <b>${odds(n.my_tests.posterior)}</b>
            <span class="muted small">${n.my_tests.steps.map((s) => s.result === "pass" ? "passed" : "killed").join(", ") || "test open"}</span></div>` : ""}
          <div class="outcome">
            <button class="btn-ghost pass" data-start-test data-label="${esc(n.label)}">Start 14-day test</button>
            <button class="btn-ghost" type="button" data-deepdive="${esc(n.label)}">Buyer-intent &amp; 3 wedges</button>
            <span class="muted small">The card locks when you start, so the result can't be argued with later.</span>
          </div>
        </div>
      </div>
      <div class="deepdive hidden" data-dd-box="${esc(n.label)}"></div>
    </article>`;
  }

  function checkIntentWarn() {
    const v = ($("#t-metric") && $("#t-metric").value || "").toLowerCase();
    const hit = ["waitlist", "upvote", "survey", "likes"].find((w) => v.includes(w));
    $("#test-intent-warn").textContent = hit
      ? `Heads up (Rule 6): “${hit}” measures stated intent, not real behavior. With AI building an MVP in 1–2 days, prefer real installs or active usage.`
      : "";
  }
  if ($("#t-metric")) $("#t-metric").addEventListener("input", checkIntentWarn);

  let draftMeta = { p_prior: 0.05, if_works_mrr: 0.0 };
  let powerTimer = null;
  async function updateTestPower() {
    const box = $("#test-power-box");
    const f = $("#test-form");
    if (!box || !f) return;
    const thr = parseFloat(f.elements.threshold && f.elements.threshold.value);
    const ms = f.elements.min_sample && f.elements.min_sample.value !== "" ? parseFloat(f.elements.min_sample.value) : null;
    if (isNaN(thr) || thr <= 0) { box.classList.add("hidden"); return; }
    try {
      const r = await fetch("/api/tests/power", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ p_prior: draftMeta.p_prior, if_works_mrr: draftMeta.if_works_mrr, threshold: thr, min_sample: ms }),
      });
      if (!r.ok) return;
      const d = await r.json();
      const cls = d.verdict === "STRONG TEST" ? "tag-high" : d.verdict === "MODERATE" ? "tag-assume" : "tag-low";
      const stats = d.power != null
        ? ` · power <b>${Math.round(d.power * 100)}%</b> · false-pos <b>${(d.false_positive * 100).toFixed(1)}%</b> · odds swing <b>${odds(d.post_if_kill)}</b> (kill) ↔ <b>${odds(d.post_if_pass)}</b> (pass)${d.evsi_mrr > 0 ? ` · EVSI <b>$${Math.round(d.evsi_mrr)}/mo</b>` : ""}`
        : "";
      box.innerHTML = `<span class="tag ${cls}">${esc(d.verdict)}</span>${stats}<div class="muted small" style="margin-top:4px">${esc(d.note)}</div>`;
      box.classList.remove("hidden");
    } catch (_) {}
  }
  ["#t-thr", "#t-mins"].forEach((sel) => {
    if ($(sel)) $(sel).addEventListener("input", () => { clearTimeout(powerTimer); powerTimer = setTimeout(updateTestPower, 180); });
  });

  async function startTest(ev) {
    const btnEl = ev.currentTarget;
    const label = btnEl.dataset.label;
    const qs = new URLSearchParams({ run_id: current.run_id, label });
    if (btnEl.dataset.theory) qs.set("theory", btnEl.dataset.theory);
    if (btnEl.dataset.hypothesis) qs.set("hypothesis", btnEl.dataset.hypothesis);
    const r = await fetch(`/api/tests/draft?${qs.toString()}`);
    if (!r.ok) return fail("Couldn't draft a test: " + (await r.text()));
    const d = await r.json();
    const f = $("#test-form");
    $("#test-niche").textContent = label;
    $("#test-odds").textContent = odds(d.p_engine);
    draftMeta = { p_prior: d.p_engine || 0.05, if_works_mrr: d.if_works_mrr || 0.0 };
    ["theory", "hypothesis", "metric", "threshold", "deadline", "sample_metric", "min_sample", "ship_plan", "est_hours", "premortem"].forEach((k) => {
      if (f.elements[k]) f.elements[k].value = d[k] ?? "";
    });
    if (f.elements.p_user_pct) f.elements.p_user_pct.value = d.p_user != null ? Math.round(d.p_user * 100) : "";
    checkIntentWarn();
    f.dataset.label = label;
    $("#test-msg").textContent = "";
    $("#test-dialog").showModal();
    updateTestPower();
  }

  $("#test-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.currentTarget, el = f.elements;
    const ms = el.min_sample && el.min_sample.value !== "" ? parseFloat(el.min_sample.value) : null;
    const pu = el.p_user_pct && el.p_user_pct.value !== "" ? parseFloat(el.p_user_pct.value) / 100.0 : null;
    const eh = el.est_hours && el.est_hours.value !== "" ? parseFloat(el.est_hours.value) : null;
    const pm = el.premortem && el.premortem.value.trim() ? el.premortem.value.trim() : null;
    const body = { run_id: current.run_id, niche_label: f.dataset.label, theory: el.theory.value, hypothesis: el.hypothesis.value,
      metric: el.metric.value, threshold: parseFloat(el.threshold.value), deadline: el.deadline.value,
      sample_metric: el.sample_metric && el.sample_metric.value.trim() ? el.sample_metric.value.trim() : null,
      min_sample: ms, p_user: pu,
      ship_plan: el.ship_plan && el.ship_plan.value.trim() ? el.ship_plan.value.trim() : null, est_hours: eh,
      premortem: pm };
    const r = await fetch("/api/tests", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) { $("#test-msg").textContent = (await r.json()).detail || "Couldn't save"; return; }
    $("#test-dialog").close();
    openTests();
  });
  $("#test-cancel").onclick = () => $("#test-dialog").close();

  async function openTests() {
    const s = await (await fetch("/api/tests")).json(), c = s.calibration;
    const incTxt = s.counts.inconclusive ? ` · ${s.counts.inconclusive} inconclusive` : "";
    const brierTxt = s.personal_brier != null ? ` · Your Brier score: <b>${s.personal_brier.toFixed(3)}</b> (${s.personal_brier_n} scored)` : "";
    const head = `<p class="small">${s.counts.open} open · ${s.counts.pass} passed · ${s.counts.kill} killed${incTxt}${s.pace_per_month != null ? ` · ${s.pace_per_month} per month` : ""}${brierTxt}.
      ${c.active ? `Personal calibration is <b>active</b> (×${c.multiplier}).` : `Personal calibration unlocks after <b>${c.needed}</b> passed tests with a traction follow-up (${c.followups} so far). At ~2 tests a month, that's roughly a year.`}</p>
      <p class="muted small">A pass is assumed to happen ${Math.round(s.likelihoods.pass_if_success * 100)}% of the time when the niche is real and ${Math.round(s.likelihoods.pass_if_fail * 100)}% when it isn't (an assumption, not measured).</p>`;
    const row = (t) => {
      const post = t.niche_posterior;
      const status = t.status === "open" ? `<span class="tag ${t.overdue ? "tag-low" : "tag-assume"}">${t.overdue ? "overdue" : "open"}</span>`
        : t.status === "inconclusive" ? `<span class="tag tag-assume">inconclusive</span>`
        : `<span class="tag ${t.status === "pass" ? "tag-high" : "tag-low"}">${t.status === "pass" ? "passed" : "killed"}</span>`;
      let act = "";
      if (t.status === "open") act = `<div class="tact"><input type="number" step="any" placeholder="${esc(t.metric)}" data-val="${t.id}" aria-label="Result value">
          ${t.min_sample != null ? `<input type="number" step="any" placeholder="sample (${esc(t.sample_metric || "n")})" data-samp="${t.id}" aria-label="Sample reached">` : ""}
          <input type="number" step="0.5" placeholder="actual hrs" data-hrs="${t.id}" aria-label="Actual build hours" style="width:110px">
          <select data-cause="${t.id}" aria-label="If killed, primary cause">
            <option value="">cause if killed…</option>
            <option value="market">Market / Assumption</option>
            <option value="wedge">Product / Wedge</option>
            <option value="distribution">Distribution</option>
            <option value="execution">Execution / Bug</option>
            <option value="chance">Chance / Noise</option>
          </select>
          <input type="text" placeholder="notes (optional)" data-notes="${t.id}" aria-label="Notes"><button class="btn-ghost" data-close="${t.id}">Record result</button></div>`;
      else if (t.status === "pass" && t.traction == null) act = `<div class="tact"><span class="small">Did it reach traction later?</span>
          <button class="btn-ghost pass" data-trac="${t.id}" data-yes="1">Yes</button><button class="btn-ghost killb" data-trac="${t.id}" data-yes="0">No</button></div>`;
      else if (t.status === "pass") act = `<div class="small">Traction: <b>${t.traction ? "yes" : "no"}</b></div>`;
      const piv = t.pivots && t.pivots.length ? `<div class="small">Nearby niches to try next: ${t.pivots.map((p) => `<b>${esc(p.label)}</b> (#${p.rank}, odds ${odds(p.odds)})`).join(" · ")}</div>` : "";
      const minSTxt = t.min_sample != null ? ` · min sample ≥ ${t.min_sample} ${esc(t.sample_metric || "")}${t.sample_reached != null ? ` (reached <b>${t.sample_reached}</b>)` : ""}` : "";
      const puTxt = t.p_user != null ? ` · your odds ${odds(t.p_user)}` : "";
      const hrsTxt = t.est_hours != null ? ` · build est ${t.est_hours}h${t.actual_hours != null ? ` → actual <b>${t.actual_hours}h</b>` : ""}` : "";
      const shipTxt = t.ship_plan ? `<div class="muted small">Ship plan: ${esc(t.ship_plan)}</div>` : "";
      const pmTxt = t.premortem ? `<div class="muted small">Pre-mortem: ${esc(t.premortem)}</div>` : "";
      const causeTag = t.failure_cause ? ` <span class="tag tag-assume">cause: ${esc(t.failure_cause)}</span>` : "";
      const nextAct = t.next_action ? `<div class="next-act">${esc(t.next_action)}</div>` : "";
      return `<li class="trow"><div class="thead"><b>${esc(t.niche_label)}</b> ${status}${causeTag}
          <span class="tag ${t.intact ? "tag-measured" : "tag-low"}" title="Card hash ${esc(t.card_hash)}">${t.intact ? "locked ✓" : "edited!"}</span></div>
        <div class="small">${esc(t.hypothesis)}</div>${shipTxt}${pmTxt}
        <div class="muted small">pass if ≥ ${t.threshold} ${esc(t.metric)} by ${esc(t.deadline)}${minSTxt}${puTxt}${hrsTxt}${t.result_value != null ? ` · got <b>${t.result_value}</b>` : ""}
          ${post ? ` · odds ${odds(post.prior)} → <b>${odds(post.posterior)}</b>` : ""}</div>${nextAct}${act}${piv}</li>`;
    };
    $("#tests-body").innerHTML = head + (s.tests.length ? `<ul class="tests">${s.tests.map(row).join("")}</ul>`
      : `<p class="muted">No tests yet. Open a ranked niche and press “Start 14-day test”.</p>`)
      + `<div id="allocator-box" class="alloc-box"><span class="muted small">Loading Exploit-vs-Explore sprint allocator…</span></div>`;
    $("#tests-body").querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", async () => {
      const id = b.dataset.close, v = $(`[data-val="${id}"]`).value;
      if (v === "") return;
      const se = $(`[data-samp="${id}"]`);
      const sr = se && se.value !== "" ? parseFloat(se.value) : null;
      const he = $(`[data-hrs="${id}"]`);
      const ah = he && he.value !== "" ? parseFloat(he.value) : null;
      const ce = $(`[data-cause="${id}"]`);
      const fc = ce && ce.value ? ce.value : null;
      const r = await fetch(`/api/tests/${id}/result`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ value: parseFloat(v), sample_reached: sr, actual_hours: ah, failure_cause: fc, notes: $(`[data-notes="${id}"]`).value || null }) });
      if (!r.ok) alert((await r.json()).detail);
      openTests();
    }));
    $("#tests-body").querySelectorAll("[data-trac]").forEach((b) => b.addEventListener("click", async () => {
      await fetch(`/api/tests/${b.dataset.trac}/traction`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reached: b.dataset.yes === "1" }) });
      openTests();
    }));
    if (!$("#tests-dialog").open) $("#tests-dialog").showModal();

    // v7.0 Operations Research / RL — Thompson Sampling Exploit-vs-Explore Allocator
    const plat = (current && current.platform) || (s.tests[0] && s.tests[0].platform) || "atlassian";
    const rid = current && current.run_id ? `&run_id=${encodeURIComponent(current.run_id)}` : "";
    const drawAllocator = (al) => {
      const box = $("#allocator-box");
      if (!box || !al) return;
      const firstLive = (al.arms || []).find((a) => a.action === "EXPLOIT");
      const defName = (firstLive && firstLive.label) || (s.tests[0] && s.tests[0].niche_label) || "App #1";
      const defInst = firstLive && firstLive.inputs ? firstLive.inputs.installs : 0;
      const defRev = firstLive && firstLive.inputs ? firstLive.inputs.reviews : 0;
      const defSpr = firstLive && firstLive.inputs ? firstLive.inputs.sprints_spent : 1;
      const defAct = firstLive && firstLive.inputs && firstLive.inputs.d7_activation_pct != null ? firstLive.inputs.d7_activation_pct : "";
      const rCls = al.recommendation === "EXPLOIT" ? "tag-high" : "tag-measured";
      box.innerHTML = `
        <h3>Next 2-Week Sprint: Exploit vs. Explore <span class="tag ${rCls}">${esc(al.recommendation)}</span> <span class="tag tag-assume">Thompson Sampling · RL</span></h3>
        <p class="small" style="margin:0"><b>${esc(al.headline || "")}</b></p>
        ${(al.arms || []).length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Action</th><th>App / Niche</th><th>Win share</th><th>Odds</th><th>2-wk EV</th><th>Why</th></tr></thead><tbody>`
          + al.arms.map((a) => `<tr>
              <td><span class="tag ${a.action === "EXPLOIT" ? "tag-high" : "tag-measured"}">${esc(a.action)}</span></td>
              <td><b>${esc(a.label)}</b></td>
              <td class="num"><b>${Math.round(a.win_share * 100)}%</b></td>
              <td class="num">${odds(a.posterior_odds)}</td>
              <td class="num">${usd(a.expected_sprint_ev)}</td>
              <td class="wrap small">${esc(a.reason)}</td>
            </tr>`).join("") + `</tbody></table></div>` : ""}
        <div class="alloc-form">
          <label class="small muted">App <input type="text" data-al-name value="${esc(defName)}" placeholder="Live app name"></label>
          <label class="small muted">Installs <input type="number" min="0" data-al-inst value="${defInst}" style="width:76px"></label>
          <label class="small muted">Reviews <input type="number" min="0" data-al-rev value="${defRev}" style="width:62px"></label>
          <label class="small muted">Sprints <input type="number" min="1" data-al-spr value="${defSpr}" style="width:62px"></label>
          <label class="small muted">D7 % <input type="number" min="0" max="100" data-al-act value="${defAct}" placeholder="opt" style="width:68px"></label>
          <button type="button" class="btn-ghost pass" id="al-recalc">Re-allocate</button>
        </div>
        <p class="muted small" style="margin:0">${esc(al.honesty_note || "")}</p>`;
      const btn = $("#al-recalc");
      if (btn) btn.addEventListener("click", async () => {
        const nm = box.querySelector("[data-al-name]").value.trim() || defName;
        const inst = parseFloat(box.querySelector("[data-al-inst]").value || "0") || 0;
        const rev = parseInt(box.querySelector("[data-al-rev]").value || "0", 10) || 0;
        const spr = Math.max(1, parseInt(box.querySelector("[data-al-spr]").value || "1", 10) || 1);
        const actRaw = box.querySelector("[data-al-act]").value;
        const actVal = actRaw !== "" ? parseFloat(actRaw) : null;
        const r = await fetch("/api/allocator", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            platform: plat,
            run_id: (current && current.run_id) || null,
            live_apps: [{ name: nm, niche_label: nm, installs: inst, reviews: rev, sprints_spent: spr, d7_activation_pct: actVal }],
          }),
        });
        if (r.ok) drawAllocator(await r.json());
      });
    };
    fetch(`/api/allocator?platform=${encodeURIComponent(plat)}${rid}`)
      .then((r) => r.ok ? r.json() : null)
      .then((al) => { if (al) drawAllocator(al); })
      .catch(() => {});
  }

  async function openHistory() {
    const runs = await (await fetch("/api/runs")).json();
    $("#history-list").innerHTML = runs.length ? runs.map((r) => `<li><button data-run="${r.run_id}"><span>${esc(r.label)}</span>
      <span class="muted small">${new Date(r.ts * 1000).toLocaleString()} · ${r.n_listings.toLocaleString()} listings</span></button></li>`).join("")
      : `<li class="muted">No runs yet.</li>`;
    $("#history-list").querySelectorAll("[data-run]").forEach((b) => b.addEventListener("click", async () => {
      const res = await (await fetch("/api/runs/" + b.dataset.run)).json();
      $("#history-dialog").close(); hide("error"); render(res);
    }));
    $("#history-dialog").showModal();
  }

  async function openAccuracy() {
    const v = await (await fetch("/api/validation")).json();
    if (!v || !v.synthetic) {
      $("#accuracy-body").innerHTML = `<p class="muted">No accuracy report yet. Run <code>python -m app.validate</code> to test the engine.</p>`;
      $("#accuracy-dialog").showModal();
      return;
    }
    const badge = (p) => p === true ? `<span class="tag tag-high">pass</span>` : p === false ? `<span class="tag tag-low">fail</span>` : `<span class="tag tag-assume">waiting</span>`;
    const rows = [
      ["T1 Known-answer", v.synthetic],
      ["T2 Placebo (200×)", v.placebo],
      v.timetravel ? ["T3 Time machine (WP)", v.timetravel] : null,
      v.timetravel && v.timetravel.gates ? ["T3b Gate check", v.timetravel.gates] : null,
      v.stability && v.stability.wordpress ? ["T4 Stability (WP)", v.stability.wordpress] : null,
      v.stability && v.stability.apify ? ["T4 Stability (Apify)", v.stability.apify] : null,
      v.stability && v.stability.atlassian ? ["T4 Stability (Atlassian)", v.stability.atlassian] : null,
      v.audit && v.audit.wordpress ? ["T5 Data audit (WP)", v.audit.wordpress] : null,
      v.audit && v.audit.apify ? ["T5 Data audit (Apify)", v.audit.apify] : null,
      v.audit && v.audit.atlassian ? ["T5 Data audit (Atlassian)", v.audit.atlassian] : null,
      v.forecasts ? ["T6 Forecast ledger", v.forecasts] : null,
    ].filter(Boolean);

    let html = `<p class="muted small">Last checked ${esc((v.generated_at || "").replace("T", " ").replace("Z", " UTC"))}. Every test below uses real code and real data — bad results are shown as they are.</p>
      <div class="table-wrap"><table class="data acc-table"><thead><tr><th>Check</th><th>Verdict</th><th>What happened</th></tr></thead><tbody>` +
      rows.map(([lbl, r]) => `<tr><td><b>${esc(lbl)}</b></td><td>${badge(r.passed)}</td><td class="wrap">${esc(r.summary || "")}</td></tr>`).join("") +
      `</tbody></table></div>`;

    const tt = v.timetravel;
    if (tt && tt.rankers) {
      const names = [
        ["engine", "Engine (P25 EV)"],
        ["pandora", "Test next (Pandora)"],
        ["user_rule", "Your rule (demand ÷ comp)"],
        ["dawes_equal", "Dawes equal-weight"],
        ["demand_only", "Demand only"],
        ["random", "Random (floor)"],
      ].filter(([k]) => tt.rankers[k]);
      const maxX = Math.max(2.0, ...names.map(([k]) => Math.max(tt.rankers[k].top_lift || 0, (tt.rankers[k].top_lift_ci || [0, 0])[1] || 0))) * 1.1;
      const pctX = (x) => Math.max(0, Math.min(100, (x / maxX) * 100));
      html += `<h3 class="acc-h">Time machine: WordPress ${esc(tt.t0)} → ${esc(tt.t1)} (top-${tt.rankers.engine.top_k} lift vs average niche)</h3>
        <p class="muted small">1.0× = no better than picking at random. Higher is better; bars show 90% uncertainty range across niches.</p>
        <div class="tt-chart">` +
        names.map(([k, lbl]) => {
          const r = tt.rankers[k], ci = r.top_lift_ci || [r.top_lift, r.top_lift];
          const win = tt.recommended_ranker === k && k !== "random";
          return `<div class="tt-row">
            <div class="tt-lbl">${esc(lbl)}${win ? ` <span class="tag tag-measured">default</span>` : ""}</div>
            <div class="tt-track">
              <div class="tt-ref" style="left:${pctX(1.0)}%" title="1.0× random baseline"></div>
              <div class="tt-ci" style="left:${pctX(ci[0])}%;width:${Math.max(1, pctX(ci[1]) - pctX(ci[0]))}%"></div>
              <div class="tt-dot ${r.top_lift > 1 ? "up" : ""}" style="left:${pctX(r.top_lift)}%"></div>
            </div>
            <div class="tt-num"><b>${r.top_lift.toFixed(2)}×</b> <span class="muted small">(${ci[0].toFixed(2)}–${ci[1].toFixed(2)}) · ρ ${r.spearman.toFixed(2)}</span></div>
          </div>`;
        }).join("") + `</div>`;
      if (tt.caveats && tt.caveats.length) {
        html += `<p class="muted small" style="margin-top:8px"><b>Known leaks in T3:</b> ${tt.caveats.map(esc).join(" ")}</p>`;
      }
    }
    const fl = v.forecasts && v.forecasts.forecasts;
    if (fl && fl.length) {
      html += `<h3 class="acc-h">Frozen forward forecasts (T6)</h3><ul class="tests">` +
        fl.map((f) => `<li class="trow"><div class="thead"><b>${esc(f.platform)}</b> <span class="tag tag-assume">${esc(f.status)}</span>
          <span class="tag ${f.intact ? "tag-measured" : "tag-low"}">${f.intact ? "locked ✓" : "edited!"}</span>
          <span class="muted small">saved ${esc(f.created_date)} · 6m check ${esc(f.due_6m)} · 12m check ${esc(f.due_12m)}</span></div>
          <div class="small muted">Top 3 frozen: ${f.top3.map(esc).join(" · ")}</div></li>`).join("") + `</ul>`;
    }
    $("#accuracy-body").innerHTML = html;
    $("#accuracy-dialog").showModal();
  }

  function verdictTag(v) {
    if (v === "OPEN WEDGE") return `<span class="tag tag-high">open wedge</span>`;
    if (v === "BLOCKED") return `<span class="tag tag-low">free-info trap</span>`;
    if (v === "CROWDED") return `<span class="tag tag-low">crowded</span>`;
    return `<span class="tag tag-assume">caution</span>`;
  }

  function renderSupplyTable(rows) {
    if (!rows || !rows.length) return `<p class="muted small">No buyer queries expanded.</p>`;
    return `<div class="table-wrap"><table class="data"><thead><tr><th>Buyer query</th><th>Intent</th><th>Exact titles</th><th>Weak top-5</th><th>Total</th><th>Supply gate</th></tr></thead><tbody>` +
      rows.map((q) => `<tr>
        <td><b>${esc(q.query)}</b></td>
        <td><span class="muted small">${esc(q.intent.replace(/_/g, " "))}</span></td>
        <td class="num">${q.exact_title_matches}</td>
        <td class="num">${q.weak_top5} / 5</td>
        <td class="num">${num(q.total_results)}</td>
        <td class="wrap">${verdictTag(q.verdict)} <span class="muted small">${esc(q.reason)}</span></td>
      </tr>`).join("") + `</tbody></table></div>`;
  }

  function renderPainHtml(pain) {
    if (!pain) return "";
    const warns = pain.in_progress_warnings || [];
    const threads = pain.threads || [];
    const warnHtml = warns.length
      ? `<div class="dd-warn"><b>Live platform-landlord warning (${warns.length} ticket${warns.length === 1 ? "" : "s"} already In Progress):</b>
          <ul>${warns.map((w) => `<li><a href="${esc(w.url)}" target="_blank" rel="noopener"><b>${esc(w.key || "")}</b> ${esc(w.title)}</a>${w.votes != null ? ` (${w.votes} votes · ${esc(w.status)})` : ""}</li>`).join("")}</ul></div>`
      : "";
    const listHtml = threads.length
      ? `<ul class="dd-threads">${threads.map((t) => `<li>
          <div><a href="${esc(t.url)}" target="_blank" rel="noopener">${t.key ? `<code>${esc(t.key)}</code> ` : ""}${esc(t.title)}</a>
            ${t.workaround_cue ? ` <span class="tag tag-measured">workaround/switch cue</span>` : ""}
            <div class="muted small">${esc(t.source)}${t.status ? ` · ${esc(t.status)}` : ""}${t.updated ? ` · ${esc(t.updated)}` : ""}</div></div>
          <div class="num">${t.votes != null ? `<b>${t.votes}</b> <span class="muted small">${t.source === "GitHub Issues" ? "comments" : "votes"}</span>` : ""}</div>
        </li>`).join("")}</ul>`
      : `<p class="muted small">No open live buyer-pain threads matched these keywords right now.</p>`;
    return `${warnHtml}<div><h3>Clickable live buyer-pain outreach threads (${pain.total_open || threads.length} open)</h3>${listHtml}</div>`;
  }

  async function runDeepDive(btnEl) {
    const label = btnEl.dataset.deepdive;
    const cardEl = btnEl.closest(".card");
    const box = cardEl.querySelector(".deepdive");
    if (!box.classList.contains("hidden") && box.dataset.loaded === "1") {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML = `<p class="muted small">Querying live buyer-intent autocomplete, marketplace search supply gate &amp; live buyer-pain threads…</p>`;
    btnEl.disabled = true;
    try {
      const r = await fetch("/api/deepdive", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_id: current.run_id, niche_label: label }),
      });
      const d = await r.json();
      if (!r.ok) { box.innerHTML = `<p class="error-inline">${esc(d.detail || "Deep dive failed")}</p>`; return; }
      const wedgesHtml = (d.wedges || []).map((w) => `<div class="dd-wedge">
        <div><span class="tag tag-measured">Wedge ${w.slot} · ${esc(w.angle)}</span></div>
        <h4>${esc(w.title)}</h4>
        <p><b>Evidence:</b> ${esc(w.evidence)}</p>
        <p><b>1–2 day MVP:</b> ${esc(w.mvp_scope)}</p>
        <p class="muted"><b>Target query:</b> <code>${esc(w.target_query)}</code></p>
        <div class="dd-foot"><button type="button" class="btn-ghost pass" data-start-test data-label="${esc(label)}" data-theory="${esc(w.theory)}" data-hypothesis="${esc(w.hypothesis)}">Lock 14-day test for Wedge ${w.slot}</button></div>
      </div>`).join("");
      box.innerHTML = `
        <div class="dd-head">
          <h3 style="margin:0">Stage-2 Buyer-Intent Deep Dive <span class="tag tag-measured">live · isolated from T3/EV</span></h3>
          <span class="muted small">${esc(d.anti_leakage_note || "")}</span>
        </div>
        <div><h3>Live buyer queries &amp; marketplace supply gate</h3>${renderSupplyTable(d.queries)}</div>
        ${renderPainHtml(d.pain)}
        <div><h3>3 concrete product wedges (1–2 day AI build)</h3><div class="dd-wedges">${wedgesHtml}</div></div>`;
      box.dataset.loaded = "1";
      box.querySelectorAll("[data-start-test]").forEach((b) => b.addEventListener("click", startTest));
    } catch (err) {
      box.innerHTML = `<p class="error-inline">${esc(String(err))}</p>`;
    } finally {
      btnEl.disabled = false;
    }
  }

  if ($("#qa-form")) {
    $("#qa-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const platform = $("#qa-platform").value;
      const query = $("#qa-query").value.trim();
      const out = $("#qa-body");
      out.innerHTML = `<p class="muted small">Auditing live supply, Free-Info Traps &amp; open buyer-pain threads…</p>`;
      $("#qa-submit").disabled = true;
      try {
        const r = await fetch("/api/query-audit", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform, query }),
        });
        const d = await r.json();
        if (!r.ok) { out.innerHTML = `<p class="error-inline">${esc(d.detail || "Audit failed")}</p>`; return; }
        const p = d.primary;
        const top3 = (p.top_results || []).length
          ? `<ul class="gaps" style="margin-top:8px">${p.top_results.map((it) => `<li><a href="${esc(it.url)}" target="_blank" rel="noopener">${esc(it.title)}</a> · ${stars(it.rating)}${it.demand != null ? ` · ${num(it.demand)} installs/users` : ""}${it.weak ? ` <span class="st st-weak">weak/stale</span>` : ""}</li>`).join("")}</ul>`
          : "";
        out.innerHTML = `
          <div class="qa-primary">
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b>${esc(p.query)}</b> ${verdictTag(p.verdict)} <span class="muted small">${esc(p.intent.replace(/_/g, " "))}</span></div>
            <p class="small" style="margin:6px 0 0">${esc(p.reason)} · exact titles <b>${p.exact_title_matches}</b> · weak top-5 <b>${p.weak_top5}/5</b> · total results <b>${num(p.total_results)}</b></p>
            ${top3}
          </div>
          ${(d.related || []).length ? `<h3>Related commercial / switching queries</h3>${renderSupplyTable(d.related)}` : ""}
          <div style="margin-top:14px">${renderPainHtml(d.pain)}</div>`;
      } catch (err) {
        out.innerHTML = `<p class="error-inline">${esc(String(err))}</p>`;
      } finally {
        $("#qa-submit").disabled = false;
      }
    });
  }

  let arbTarget = "both";
  let arbShowContested = false;
  let arbShowMirages = false;
  let arbShowFreeBundles = false;
  let arbTab = "gaps";

  async function openArbitrage(
    target = arbTarget,
    refresh = false,
    includeContested = arbShowContested,
    showMirages = arbShowMirages,
    tab = arbTab,
    showFreeBundles = arbShowFreeBundles,
  ) {
    arbTarget = target;
    arbShowContested = includeContested;
    arbShowMirages = showMirages;
    arbTab = tab;
    arbShowFreeBundles = showFreeBundles;
    const dlg = $("#arbitrage-dialog");
    const box = $("#arb-body");
    if (!dlg || !box) return;
    if (!dlg.open) dlg.showModal();
    box.innerHTML = `<p class="muted small">${refresh ? "Re-crawling live HubSpot, Zoho CRM (1,255), Pipedrive (546), HubSpot pricingPlans &amp; Pipedrive KB (567)…" : "Loading Red-Team Hardened Zero-Mirage Arbitrage &amp; Wounded Incumbents…"}</p>`;
    try {
      const qs = `target=${encodeURIComponent(target)}&refresh=${refresh ? "true" : "false"}&include_contested=${includeContested ? "true" : "false"}&show_mirages=${showMirages ? "true" : "false"}&show_free_bundles=${showFreeBundles ? "true" : "false"}`;
      const r = await fetch("/api/arbitrage?" + qs);
      const d = await r.json();
      if (!r.ok) { box.innerHTML = `<p class="error-inline">${esc(d.detail || "Could not load arbitrage radar")}</p>`; return; }

      const cat = d.catalogs || {};
      const sm = d.summary || {};
      const stTag = (st, lbl) => {
        const cls = st === "wide_open" ? "tag-high" : st === "weak_field" ? "tag-assume" : "tag-low";
        return `<span class="tag ${cls}">${esc(lbl)}</span>`;
      };
      const mirTag = (nc) => {
        if (!nc) return "";
        const cls = nc.risk === "CLEAR" ? "tag-high" : nc.risk === "PARTIAL_NATIVE" ? "tag-assume" : "tag-low";
        return `<span class="tag ${cls}" title="${esc(nc.reason || "")}">${esc(nc.label || nc.risk)}</span>`;
      };
      const churnTag = (ch) => {
        if (!ch) return "";
        const isRec = ch.profile === "DAILY_RECURRING";
        return `<span class="tag ${isRec ? "tag-high" : "tag-assume"}" title="${esc(ch.pivot_tip || "")}">${esc(ch.label)}</span>`;
      };
      const priceTag = (pr) => {
        if (!pr || !pr.checked) return "";
        const cls = pr.is_free_only ? "tag-low" : pr.tier === "HIGH_ARPU_PAID" ? "tag-high" : "tag-measured";
        return `<span class="tag ${cls}" title="Verified live from HubSpot pricingPlans API">${esc(pr.label)}</span>`;
      };
      const storeBox = (name, ev, extraBadge = "") => {
        const hasRivals = (ev.rivals || []).length > 0;
        const nc = ev.native_check || null;
        const sdk = ev.sdk_check || null;
        const isMir = nc && nc.risk === "NATIVE_MIRAGE";
        const isSdkGap = sdk && sdk.feasible === false;
        const sdkBadge = sdk ? `<span class="tag ${isSdkGap ? "tag-low" : "tag-measured"}" title="${esc(sdk.reason || "")}">${esc(sdk.label)}</span>` : "";
        const kbLinks = nc && (nc.kb_articles || []).length
          ? `<div class="muted small" style="margin-top:2px">Official doc: ${nc.kb_articles.map((a) => `<a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)} ↗</a>`).join(" · ")}</div>`
          : "";
        const rivalsHtml = hasRivals
          ? `<ul class="arb-list">${ev.rivals.slice(0, 3).map((rv) => `<li><a href="${esc(rv.url)}" target="_blank" rel="noopener">${esc(rv.title)}</a> · ${stars(rv.rating)} (${rv.num_ratings} rev)${rv.pricing ? ` · ${esc(rv.pricing)}` : ""}</li>`).join("")}</ul>`
          : isMir
            ? `<p class="small" style="margin:2px 0 0;color:var(--rust)"><b>Native-Feature Mirage:</b> ${esc(nc.reason)}</p>`
            : isSdkGap
              ? `<p class="small" style="margin:2px 0 0;color:var(--rust)"><b>SDK Gap:</b> ${esc(sdk.reason)}</p>`
              : `<p class="small arb-empty"><b>0 matching apps found</b> across the full catalog — completely empty shelf!</p>`;
        return `<div class="arb-store ${(isMir || isSdkGap) ? "is-mirage" : ev.status === "wide_open" ? "is-open" : ""}">
          <div class="arb-store-head"><b>${esc(name)}</b> ${extraBadge} ${stTag(ev.status, ev.status_label)} ${mirTag(nc)} ${sdkBadge}</div>
          ${hasRivals ? `<p class="muted small" style="margin:2px 0 4px">${esc(ev.summary)}</p>` : ""}
          ${nc && nc.risk === "PARTIAL_NATIVE" ? `<p class="muted small" style="margin:0 0 2px">${esc(nc.reason)}</p>` : ""}
          ${rivalsHtml}
          ${kbLinks}
        </div>`;
      };

      const renderPitch = (p, prefix, idx) => `<details class="arb-pitch">
        <summary>Reverse-SaaS $${p.fixed_fee_usd || 500} Client Pitch &amp; ${esc(p.partner_directory_label || "Partner")} Email</summary>
        <div class="arb-pitch-body">
          <p class="muted small" style="margin:0">${esc(p.india_payout_note || "")} · <a href="${esc(p.partner_directory_url || "#")}" target="_blank" rel="noopener">Open ${esc(p.partner_directory_label || "Partner Directory")} ↗</a></p>
          <div class="bp-box">
            <div class="audit-row"><h4>Client Reverse-SaaS Pitch ($${p.fixed_fee_usd || 500} flat → keep IP)</h4><button type="button" class="btn-ghost" data-arb-copy="${prefix}-client-${idx}">Copy pitch</button></div>
            <div class="copy-box" data-arb-text="${prefix}-client-${idx}">${esc(p.client_pitch || "")}</div>
          </div>
          <div class="bp-box">
            <div class="audit-row"><h4>Agency / Solutions Partner Co-Sell Email (25% rev-share)</h4><button type="button" class="btn-ghost" data-arb-copy="${prefix}-partner-${idx}">Copy email</button></div>
            <div class="copy-box" data-arb-text="${prefix}-partner-${idx}">${esc(p.partner_pitch || "")}</div>
          </div>
        </div>
      </details>`;

      const gapsHtml = (d.gaps || []).map((g, idx) => {
        const bestLabel = g.best_store === "zoho" ? "Best target: Zoho CRM · India payouts" : "Best target: Pipedrive";
        const hsProof = (g.hubspot_apps || []).map((a) => `<li><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.name)}</a> · <b>${num(a.installs)} companies</b> · ${stars(a.rating)} (${a.num_ratings} rev)</li>`).join("");
        const ch = g.churn || {};
        const pr = g.hubspot_pricing || {};
        const bd = g.bundle_risk || {};
        return `<article class="arb-card">
          <div class="arb-head">
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <span class="arb-rank">#${idx + 1}</span>
              <h4>${esc(g.workflow_title)}</h4>
              ${priceTag(pr)}
              ${stTag(g.best_status, g.best_status_label)}
              ${churnTag(ch)}
              <span class="tag tag-measured">${esc(g.buildability)}</span>
              ${bd.is_bundle_piece ? `<span class="tag tag-low" title="${esc(bd.reason || "")}">${esc(bd.label)}</span>` : ""}
              ${g.agency_multiplier ? `<span class="tag tag-high" title="${esc(g.agency_note || "")}">Agency 10×</span>` : ""}
              ${g.three_crm_portable ? `<span class="tag tag-measured" title="${esc(g.portability_note || "")}">3-CRM portable</span>` : ""}
              <span class="tag tag-assume">${esc(bestLabel)}</span>
            </div>
            <div class="arb-hs-big"><b>${num(g.hubspot_installs)}</b><span>HubSpot companies</span></div>
          </div>
          <p class="small" style="margin:0;color:var(--ink-2)">${esc(g.workflow_desc)}</p>
          ${ch.profile === "ONE_TIME_CHURN_TRAP" ? `<p class="warn-inline"><b>Churn warning:</b> ${esc(ch.pivot_tip)}</p>` : ""}
          ${bd.is_bundle_piece ? `<p class="warn-inline"><b>Bundle warning:</b> ${esc(bd.reason)}</p>` : ""}
          <div class="arb-grid">
            <div class="arb-store">
              <div class="arb-store-head"><b>Proven HubSpot Demand</b> <span class="muted small">${g.hubspot_app_count} native app${g.hubspot_app_count === 1 ? "" : "s"}</span></div>
              <ul class="arb-list">${hsProof}</ul>
              <p class="muted small" style="margin:4px 0 0">${esc(g.build_why)}</p>
            </div>
            <div class="arb-twins">
              ${storeBox("Zoho CRM (350k+ cos)", g.zoho, `<span class="tag tag-measured">India billing</span>`)}
              ${storeBox("Pipedrive (100k+ cos)", g.pipedrive)}
            </div>
          </div>
          <div class="arb-verify-row">
            <button type="button" class="btn-ghost" data-arb-verify="${esc(g.workflow_title)}" data-arb-store="${esc(g.best_store)}" data-arb-vbox="gv-${idx}">Verify live Zoho Community pain &amp; official KB ↗</button>
            <div id="gv-${idx}" class="arb-verify-box hidden"></div>
          </div>
          ${renderPitch(g.pitch || {}, "gap", idx)}
        </article>`;
      }).join("");

      const velStrip = (d.zoho_category_velocity || []).length
        ? `<div class="arb-vel-strip"><b>Zoho CRM 2025–26 Paid Velocity:</b> ${(d.zoho_category_velocity || []).slice(0, 4).map((v) => `<span><b>${esc(v.category)}</b>: ${Math.round(v.paid_pct * 100)}% Paid · ${Math.round(v.recent_review_rate * 100)}% of 2025–26 launches reviewed (${v.recent_with_reviews}/${v.recent_2025_26})</span>`).join(" · ")}</div>`
        : "";

      const woundedHtml = (d.wounded_incumbents || []).map((w, idx) => {
        const ch = w.churn || {};
        const velTxt = w.category_velocity
          ? `${w.category}: ${Math.round(w.category_velocity.paid_pct * 100)}% Paid · ${Math.round(w.category_velocity.recent_review_rate * 100)}% recent review rate`
          : w.category;
        return `<article class="arb-card">
          <div class="arb-head">
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <span class="arb-rank">#${idx + 1}</span>
              <h4><a href="${esc(w.url)}" target="_blank" rel="noopener" style="color:inherit;text-decoration:none">${esc(w.title)} ↗</a></h4>
              <span class="tag tag-low">${w.rating.toFixed(2)}★ (${w.num_ratings} rev)</span>
              <span class="tag ${w.is_paid_incumbent ? "tag-high" : "tag-assume"}">${esc(w.wtp_label || w.pricing || "")}</span>
              ${churnTag(ch)}
              <span class="tag tag-measured">${esc(w.store_name)}${w.store === "zoho" ? " · India billing" : ""}</span>
              ${w.is_platform_sample ? `<span class="tag tag-assume">Legacy Zoho sample</span>` : ""}
              ${w.agency_multiplier ? `<span class="tag tag-high">Agency 10×</span>` : ""}
              ${w.three_crm_portable ? `<span class="tag tag-measured">3-CRM portable</span>` : ""}
            </div>
            <div class="arb-hs-big"><b>${w.rating.toFixed(2)}★</b><span>${w.num_ratings} angry reviews</span></div>
          </div>
          <p class="small" style="margin:0;color:var(--ink-2)">${esc(w.tagline)}</p>
          <p class="small" style="margin:0"><b>Why high-odds:</b> ${esc(w.why_safe)}${velTxt ? ` <span class="muted">(${esc(velTxt)})</span>` : ""}</p>
          <div class="arb-verify-row">
            <button type="button" class="btn-ghost" data-arb-verify="${esc(w.title.replace(/for zoho crm/i, "").trim())}" data-arb-store="${esc(w.store)}" data-arb-vbox="wv-${idx}">Verify live Zoho Community pain &amp; official KB ↗</button>
            <div id="wv-${idx}" class="arb-verify-box hidden"></div>
          </div>
          ${renderPitch(w.pitch || {}, "wnd", idx)}
        </article>`;
      }).join("");

      box.innerHTML = `
        <div class="arb-tabs">
          <button type="button" class="arb-tab ${tab === "gaps" ? "on" : ""}" data-arb-tab="gaps">1. Verified Paid Cross-CRM Gaps (${(d.gaps || []).length})</button>
          <button type="button" class="arb-tab ${tab === "wounded" ? "on" : ""}" data-arb-tab="wounded">2. Local Wounded Incumbents — Zoho &amp; Pipedrive (${(d.wounded_incumbents || []).length})</button>
        </div>
        <div class="arb-bar">
          <div class="arb-pills">
            <button type="button" class="lane-pill ${target === "both" ? "on" : ""}" data-arb-t="both">Both Stores</button>
            <button type="button" class="lane-pill lane-safe ${target === "zoho" ? "on" : ""}" data-arb-t="zoho">Zoho CRM · ${sm.zoho_wide_open || 0} empty / ${sm.zoho_weak || 0} weak</button>
            <button type="button" class="lane-pill lane-early ${target === "pipedrive" ? "on" : ""}" data-arb-t="pipedrive">Pipedrive · ${sm.pipedrive_wide_open || 0} empty / ${sm.pipedrive_weak || 0} weak</button>
          </div>
          <div class="arb-actions">
            ${tab === "gaps" ? `<label class="small muted" style="display:flex;align-items:center;gap:5px;cursor:pointer"><input type="checkbox" id="arb-fb" ${showFreeBundles ? "checked" : ""}> Show free/bundles (${sm.free_bundles_hidden || 0} hidden)</label>
            <label class="small muted" style="display:flex;align-items:center;gap:5px;cursor:pointer"><input type="checkbox" id="arb-mirages" ${showMirages ? "checked" : ""}> Show native mirages (${sm.mirages_detected || 0} caught)</label>
            <label class="small muted" style="display:flex;align-items:center;gap:5px;cursor:pointer"><input type="checkbox" id="arb-contested" ${includeContested ? "checked" : ""}> Show contested</label>` : ""}
            <button type="button" class="btn-ghost" id="arb-refresh">Refresh live catalogs</button>
          </div>
        </div>
        ${tab === "wounded" ? velStrip : ""}
        <p class="muted small" style="margin:0 0 12px">Scanned <b>${(cat.hubspot_total || 0).toLocaleString()}</b> HubSpot apps (${cat.hubspot_priced_checked || 0} live pricingPlans checked) · <b>${(cat.zoho_total || 0).toLocaleString()}</b> Zoho CRM · <b>${(cat.pipedrive_total || 0).toLocaleString()}</b> Pipedrive · <b>${(cat.pipedrive_kb_articles || 0).toLocaleString()}</b> Pipedrive KB docs. ${esc(d.honesty_note || "")}</p>
        <div class="arb-cards">${tab === "gaps" ? (gapsHtml || `<p class="muted">No uncontested paid non-mirage gaps found for this filter.</p>`) : (woundedHtml || `<p class="muted">No wounded native utilities found for this filter.</p>`)}</div>`;

      box.querySelectorAll("[data-arb-tab]").forEach((b) => b.addEventListener("click", () => openArbitrage(arbTarget, false, arbShowContested, arbShowMirages, b.dataset.arbTab, arbShowFreeBundles)));
      box.querySelectorAll("[data-arb-t]").forEach((b) => b.addEventListener("click", () => openArbitrage(b.dataset.arbT, false, arbShowContested, arbShowMirages, arbTab, arbShowFreeBundles)));
      const chkC = $("#arb-contested");
      if (chkC) chkC.addEventListener("change", () => openArbitrage(arbTarget, false, chkC.checked, arbShowMirages, arbTab, arbShowFreeBundles));
      const chkM = $("#arb-mirages");
      if (chkM) chkM.addEventListener("change", () => openArbitrage(arbTarget, false, arbShowContested, chkM.checked, arbTab, arbShowFreeBundles));
      const chkFB = $("#arb-fb");
      if (chkFB) chkFB.addEventListener("change", () => openArbitrage(arbTarget, false, arbShowContested, arbShowMirages, arbTab, chkFB.checked));
      const ref = $("#arb-refresh");
      if (ref) ref.addEventListener("click", () => openArbitrage(arbTarget, true, arbShowContested, arbShowMirages, arbTab, arbShowFreeBundles));
      box.querySelectorAll("[data-arb-copy]").forEach((b) => b.addEventListener("click", async () => {
        const key = b.dataset.arbCopy;
        const el = box.querySelector(`[data-arb-text="${key}"]`);
        if (!el) return;
        try {
          await navigator.clipboard.writeText(el.textContent || "");
          const old = b.textContent;
          b.textContent = "Copied ✓";
          setTimeout(() => { b.textContent = old; }, 1400);
        } catch (_) {}
      }));
      box.querySelectorAll("[data-arb-verify]").forEach((b) => b.addEventListener("click", async () => {
        const vEl = box.querySelector("#" + b.dataset.arbVbox);
        if (!vEl) return;
        vEl.classList.remove("hidden");
        vEl.innerHTML = `<span class="muted small">Querying live Zoho Official KB, Zoho Community threads &amp; Pipedrive KB…</span>`;
        b.disabled = true;
        try {
          const vr = await fetch(`/api/arbitrage/verify?query=${encodeURIComponent(b.dataset.arbVerify)}&store=${encodeURIComponent(b.dataset.arbStore || "zoho")}`);
          const vd = await vr.json();
          if (!vr.ok) { vEl.innerHTML = `<span class="error-inline">${esc(vd.detail || "Verify failed")}</span>`; return; }
          const comm = (vd.zoho_community || []).slice(0, 4);
          const zkb = (vd.zoho_kb || []).slice(0, 3);
          const pkb = (vd.pipedrive_kb || []).slice(0, 3);
          vEl.innerHTML = `
            <div class="arb-v-col">
              <b>Live Zoho Community Pain Threads (${comm.length})</b>
              ${comm.length ? `<ul class="arb-list">${comm.map((t) => `<li><a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.title)}</a> · <b>${t.comments} replies</b> · ${t.likes} likes (${esc(t.created)})${t.workaround_cue ? ` <span class="tag tag-high">workaround/code</span>` : ""}</li>`).join("")}</ul>` : `<p class="muted small" style="margin:2px 0 0">No matching Zoho Community threads returned for this exact phrase.</p>`}
            </div>
            <div class="arb-v-col">
              <b>Official Native KB Check (Zoho ${zkb.length} · Pipedrive ${pkb.length})</b>
              ${(zkb.length || pkb.length) ? `<ul class="arb-list">${zkb.map((a) => `<li><span class="tag tag-assume">Zoho KB</span> <a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a></li>`).join("")}${pkb.map((a) => `<li><span class="tag tag-low">Pipedrive KB</span> <a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a></li>`).join("")}</ul>` : `<p class="small arb-empty">No native KB articles matched — looks genuinely unbuilt natively!</p>`}
            </div>`;
        } catch (err) {
          vEl.innerHTML = `<span class="error-inline">${esc(String(err))}</span>`;
        } finally {
          b.disabled = false;
        }
      }));
    } catch (err) {
      box.innerHTML = `<p class="error-inline">${esc(String(err))}</p>`;
    }
  }
})();
