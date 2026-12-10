(function () {
  const api = "/api/punches";
  const title = "打洞回收";

  function renderPunchTable(el, rows, lock) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = "<p class='muted'>暂无数据</p>"; return; }
    const head = ["id", "punch_code", "ext_code", "hole_lba", "hole_len", "status", "actor", "运行操作"];
    const body = rows.map((row) => {
      const running = String(row.status || "") === "运行中";
      const runBtn = "<button type='button' class='mini-btn run' data-act='run' data-id='" + row.id + "'"
        + (running ? " disabled" : "") + ">置运行中</button>";
      const closeBtn = "<button type='button' class='mini-btn close' data-act='close' data-id='" + row.id + "'"
        + (running ? "" : " disabled") + ">收口已打洞</button>";
      return "<tr data-id='" + row.id + "'>"
        + ["id", "punch_code", "ext_code", "hole_lba", "hole_len"].map((k) => "<td>" + SM.cell(k, row[k]) + "</td>").join("")
        + "<td>" + SM.chipForStatus(row.status) + "</td>"
        + "<td>" + (row.actor || "") + "</td>"
        + "<td>" + runBtn + " " + closeBtn + "</td>"
        + "</tr>";
    }).join("");
    el.innerHTML = "<table><thead><tr>" + head.map((h) => "<th>" + h + "</th>").join("")
      + "</tr></thead><tbody>" + body + "</tbody></table>";
  }

  async function refreshLock() {
    const lock = await SM.runLock();
    SM.renderLockBanner(document.getElementById("run-lock-banner"), lock, {
      lockedHead: "运行锁 PUN-RUN · 打洞进行中，对齐粒度已冻结",
      openHead: "无运行锁 · 打洞流水未占用"
    });
    SM.renderMeter(document.getElementById("run-meter"), lock.progress_pct, lock.locked);
    document.getElementById("run-meter-text").textContent =
      "已闭洞 " + (lock.closed_punches || 0) + " / 共 " + (lock.total_punches || 0)
      + " 条，进度 " + (lock.progress_pct ?? 0) + "%；运行中 " + (lock.running_count || 0) + " 条"
      + (lock.locked ? "（运行中徽与收口绿灯不会并写）" : "（闭洞后才亮可推进绿灯）");
    return lock;
  }

  async function refresh() {
    const lock = await refreshLock();
    const rows = await SM.get(api);
    renderPunchTable(document.getElementById("data-table"), rows.items || [], lock);
    const sum = await SM.get(api + "/summary");
    const bundle = await SM.get(api + "/bundle");
    const page = await SM.get(api + "/page");
    document.getElementById("summary-box").textContent = JSON.stringify({
      summary: sum,
      page: page,
      run_lock: page.run_lock,
      bundle_head: (bundle.lines || []).slice(0, 2)
    }, null, 2);
  }

  async function setStatus(id, status) {
    try {
      await SM.post(api + "/" + id + "/status", { status: status });
      SM.flash(status === "运行中" ? "已置运行中，PUN-RUN 运行锁挂上" : "已收口，运行锁按剩余运行行重新计算", false);
      await refresh();
    } catch (ex) { SM.flash(ex, true); }
  }

  function bind() {
    SM.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => SM.flash(e, true));
    document.getElementById("data-table").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-act]");
      if (!btn || btn.disabled) return;
      const id = btn.getAttribute("data-id");
      if (btn.getAttribute("data-act") === "run") return setStatus(id, "运行中");
      return setStatus(id, "已打洞");
    });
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
        const out = await SM.post("/api/map/punch", {
          ext_start: document.getElementById("ext-start").value,
          ext_len: document.getElementById("ext-len").value,
          hole_start: document.getElementById("hole-start").value,
          hole_len: document.getElementById("hole-len").value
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
