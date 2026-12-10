(function () {
  const api = "/api/journals";
  const title = "区段日志提交";

  async function refreshCommitCard() {
    const page = await SM.get(api + "/page");
    const card = page.commit_card || {};
    const lock = page.run_lock || {};
    const box = document.getElementById("commit-card-box");
    const banner = document.getElementById("commit-lock-banner");
    const light = document.getElementById("commit-light");
    box.className = "card " + (card.light === "go" ? "go" : "blocked");
    SM.renderLockBanner(banner, lock, {
      lockedHead: "PUN-RUN 运行中 · 禁止提交假绿，口径按冻结粒度",
      openHead: "打洞已闭洞 · 可按正式口径推进提交",
      openReason: card.reason || ""
    });
    SM.renderMeter(document.getElementById("commit-meter"), card.progress_pct, card.locked);
    document.getElementById("commit-meter-text").textContent =
      "打洞收口 " + (card.closed_punches || 0) + " / " + (card.total_punches || 0)
      + "（" + (card.progress_pct ?? 0) + "%），已提交日志 " + (card.committed_journals || 0) + " 条";
    // 两种页态互斥：运行中只留拒绝态，闭洞后只留可推进绿灯，运行徽与收口徽不并写
    if (card.light === "go") {
      light.innerHTML = "<span class='chip ok'>" + card.light_text + "</span> <span class='muted'>" + card.reason + "</span>";
    } else {
      light.innerHTML = "<span class='chip warn'>" + card.light_text + "</span> <span class='muted'>" + card.reason + "</span>";
    }
    // 表单里的「已提交」选项在活跑期禁用，从交互上先挡一道；后端仍是硬闸门
    const sel = document.querySelector("#action-form select[name='status']");
    if (sel) {
      Array.prototype.forEach.call(sel.options, (opt) => {
        if (opt.value === "已提交") opt.disabled = !!card.locked;
      });
    }
    return card;
  }

  async function refresh() {
    await refreshCommitCard();
    const rows = await SM.get(api);
    SM.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "jrn_code"]);
    const sum = await SM.get(api + "/summary");
    const bundle = await SM.get(api + "/bundle");
    const page = await SM.get(api + "/page");
    document.getElementById("summary-box").textContent = JSON.stringify({
      summary: sum,
      page: page,
      commit_card: page.commit_card,
      bundle_head: (bundle.lines || []).slice(0, 2)
    }, null, 2);
  }
  function bind() {
    SM.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => SM.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await SM.post(api, body);
        SM.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { SM.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await SM.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        SM.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { SM.flash(ex, true); }
    };

    const bp = document.getElementById("btn-probe");
    if (bp) bp.onclick = async () => {
      try {
        const out = await SM.post("/api/map/apply", {
          capacity: document.getElementById("apply-cap").value,
          ops: document.getElementById("apply-ops").value
        });
        document.getElementById("probe-out").textContent = JSON.stringify(out, null, 2);
      } catch (ex) { SM.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await SM.boot(title); await refresh(); }
      catch (e) { SM.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
