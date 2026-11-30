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

  document.querySelectorAll(".chip").forEach((c) =>
    c.addEventListener("click", () => { $("#url-input").value = c.dataset.url; $("#focus-input").value = ""; form.requestSubmit(); }));
  $("#method-btn").onclick = () => $("#method-dialog").showModal();
  $("#history-btn").onclick = openHistory;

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

  function render(res) {
    current = res;
    $("#summary").innerHTML = `
      <div>
        <h2>${esc(res.label)}</h2>
        <div class="funnel"><b>${res.n_listings.toLocaleString()}</b> listings <span class="arrow">→</span>
          <b>${res.n_niches}</b> niches <span class="arrow">→</span> <b>${res.n_passed}</b> pass gates
          <span class="arrow">→</span> ranked by <b>${esc(res.assumptions.rank_by)}</b></div>
      </div>
      <div class="funnel">${res.elapsed_s}s · ${esc(res.generated_at.replace("T", " ").replace("Z", " UTC"))}</div>
      ${diagnostics(res)}`;

    const top = res.top;
    if (!top.length) {
      $("#cards").innerHTML = `<div class="error">Every niche failed a gate. That's a finding: this scope looks saturated or shrinking. Open “Killed by gates” to see why.</div>`;
    } else {
      const lo = Math.max(1, Math.min(...top.map((n) => n.ev.mrr_p10)));
      const hi = Math.max(...top.map((n) => n.ev.mrr_p90));
      $("#cards").innerHTML = top.map((n) => card(n, res, lo, hi)).join("");
      $("#cards").querySelectorAll("[data-outcome]").forEach((b) => b.addEventListener("click", logOutcome));
    }

    $("#ranked-count").textContent = res.ranked.length;
    $("#ranked-table").innerHTML = `<thead><tr><th>#</th><th>Niche</th><th>Demand</th><th>Displaceable</th><th>Momentum</th><th>Quality inc.</th><th>Entrants won</th><th>Odds</th><th>If it works</th><th>E[MRR] P25</th><th>Top-3</th><th>Conf.</th></tr></thead><tbody>` +
      res.ranked.map((n) => `<tr><td class="num">${n.ev.rank}</td><td>${esc(n.label)}</td><td class="num">${num(n.metrics.demand)}</td>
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
      ${w.added ? `<span class="muted small"> · added ${esc(w.added)}</span>` : ""}</td><td class="num">${num(w.demand)}</td><td class="num">${stars(w.rating)}</td></tr>`).join("")}</table>`;
  }

  function diagnostics(res) {
    if (!res.base_rates) return "";
    const br = res.base_rates, bt = res.backtest || {}, sb = res.size_bias || {};
    const btTxt = bt.status === "ok"
      ? `<b class="${bt.brier_skill > 0 ? "up" : "down"}">${bt.brier_skill > 0 ? "beats" : "does not beat"}</b> an age-only baseline (Brier skill ${bt.brier_skill.toFixed(3)}, AUC ${bt.auc != null ? bt.auc.toFixed(2) : "—"} vs ${bt.auc_age_only != null ? bt.auc_age_only.toFixed(2) : "—"} age-only, ${bt.entrants.toLocaleString()} entrants)`
      : `not enough history (${esc(bt.status || "n/a")})`;
    return `<div class="diag">
      <div><span class="k">Platform base rate</span>${br.successes ?? 0} of ${(br.entrants ?? 0).toLocaleString()} entrants from the last 2 years reached traction; <b>${odds(br.p_ref)}</b> of those aged 1–2 years did</div>
      <div><span class="k">Backtest</span>niche track record from 2–4 years ago, predicting today's entrants, ${btTxt}</div>
      <div><span class="k">Size bias</span>corr(log demand, ranking) = <b>${sb.corr_log_demand != null ? sb.corr_log_demand.toFixed(2) : "—"}</b> ${sb.corr_odds != null ? `<br><span class="muted small">from odds ${sb.corr_odds.toFixed(2)} (should be ≈0) · from payoff ${sb.corr_payoff.toFixed(2)} (bigger niches pay more)</span>` : ""}</div>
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
      <div class="range-mark" style="left:${x(ev.mrr_p50)}%"><span>P50</span></div>
    </div><div class="range-axis"><span>${usd(lo)}</span><span>log scale · shared across cards</span><span>${usd(hi)}</span></div>`;
  }

  function card(n, res, lo, hi) {
    const m = n.metrics, e = n.ev, pb = n.playbook || {}, un = n.unmet_needs || {};
    const unit = res.unit;
    const themes = (un.llm_needs && un.llm_needs.length)
      ? un.llm_needs.map((t) => ({ theme: t.need, share: +t.share || 0, quotes: [t.quote] }))
      : (un.themes || []);
    const momS = m.momentum == null ? "unmeasured" : (res.platform === "wordpress" ? "180d downloads vs median" : "recent users vs median");
    const growth = m.snapshot_growth != null ? `<div class="s">${m.snapshot_growth >= 0 ? "+" : ""}${pct(m.snapshot_growth)} since snapshot ${Math.round(m.snapshot_age_days)}d ago</div>` : `<div class="s">${momS}</div>`;
    return `<article class="card">
      <div class="card-head">
        <div class="rank">${e.rank}</div>
        <div><h2 class="card-title">${esc(n.label)}</h2><p class="thesis">${esc(pb.thesis || "")}</p></div>
        <div class="head-right">${conf(m.confidence)}<span class="tag tag-measured">measured</span>
          <span class="stability">top-3 in <b>${pct(e.top_k_stability)}</b> of sims</span></div>
      </div>
      <div class="metrics">
        <div class="metric"><div class="k">Demand</div><div class="v">${num(m.demand)}</div><div class="s">${esc(unit)}</div></div>
        <div class="metric"><div class="k">Displaceable</div><div class="v">${pct(m.underserved_share)}</div><div class="s">${num(m.displaceable_demand)} ${esc(unit.split(" ").pop())}</div></div>
        <div class="metric"><div class="k">Momentum</div><div class="v">${mom(m.momentum)}</div>${growth}</div>
        <div class="metric"><div class="k">Quality incumbents</div><div class="v">${m.quality_count}<span class="muted" style="font-size:14px"> / ${m.listings}</span></div><div class="s">top-3 hold ${pct(m.top3_share)}</div></div>
        <div class="metric"><div class="k">Entrants who won</div><div class="v">${record(m.cohort)}</div><div class="s">${m.cohort && m.cohort.expected != null ? `vs ${m.cohort.expected.toFixed(1)} expected for their age` : "no cohort data"}</div></div>
        <div class="metric"><div class="k">Platform risk</div><div class="v ${m.platform_risk === "LOW" ? "" : m.platform_risk === "HIGH" ? "down" : ""}">${m.platform_risk}</div><div class="s">${esc((m.platform_risk_terms || []).slice(0, 3).join(", ") || "no triggers")}</div></div>
      </div>
      <div class="ev">
        ${e.odds_p50 != null ? `<div class="ev-split">
          <div><span class="k">Odds of traction</span><b>${odds(e.odds_p50)}</b><span class="muted small">range ${odds(e.odds_p10)}–${odds(e.odds_p90)} · measured</span></div>
          <span class="times">×</span>
          <div><span class="k">MRR if it works</span><b>${usd(e.if_works_mrr_p50)}</b><span class="muted small">${usd(e.if_works_mrr_p10)}–${usd(e.if_works_mrr_p90)} · ${esc(e.payoff_source || "")}</span></div>
        </div>` : ""}
        <div class="ev-top"><span class="ev-label">Expected MRR (risk-weighted) <span class="tag tag-assume">revenue/user is an assumption</span></span>
          <span class="ev-nums">P10 ${usd(e.mrr_p10)} · <b class="up">P25 ${usd(e.mrr_p25)}</b> · P50 ${usd(e.mrr_p50)} · P90 ${usd(e.mrr_p90)}</span></div>
        ${rangeBar(e, lo, hi)}
      </div>
      <div class="card-body">
        <div class="col">
          <h3>Wedge</h3><p class="wedge">${esc(pb.wedge || "")}</p>
          ${n.structural_gaps.length ? `<h3>Gap evidence</h3><ul class="gaps">${n.structural_gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
          ${themes.length ? `<h3>Complaints in ${un.negative_reviews} recent negative reviews ${un.method && un.method.includes("llm") ? "(LLM-grouped)" : ""}</h3>` +
            themes.slice(0, 3).map((t) => `<div class="theme"><div class="theme-head"><span>${esc(t.theme)}</span><span class="muted">${pct(t.share)}</span></div>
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
          <details><summary class="muted small" style="cursor:pointer;margin-top:10px">If it passes: next 30 days</summary>
            <ol class="next">${(pb.if_pass_next_30d || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol></details>
          <div class="outcome"><span class="muted small">Log result →</span>
            <button class="btn-ghost pass" data-outcome="pass" data-label="${esc(n.label)}" data-rank="${e.rank}" data-p50="${e.mrr_p50}">Passed</button>
            <button class="btn-ghost killb" data-outcome="kill" data-label="${esc(n.label)}" data-rank="${e.rank}" data-p50="${e.mrr_p50}">Killed</button>
          </div>
        </div>
      </div>
    </article>`;
  }

  async function logOutcome(ev) {
    const b = ev.currentTarget;
    const observed = prompt(`Observed value for “${b.dataset.label}” (e.g. installs / users / pre-orders in 14 days):`, "");
    if (observed === null) return;
    const notes = prompt("Notes (optional):", "") || null;
    const r = await fetch("/api/outcomes", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_id: current.run_id, niche_label: b.dataset.label, predicted_rank: +b.dataset.rank,
        predicted_mrr_p50: +b.dataset.p50, verdict: b.dataset.outcome, observed_value: parseFloat(observed) || null, notes }) });
    const j = await r.json();
    b.parentElement.innerHTML = `<span class="muted small">Logged ✓ · calibration set: ${Object.entries(j.summary).map(([k, v]) => `${v} ${k}`).join(", ")}</span>`;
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
})();
