(function () {
  const api = "/api/extents";
  const title = "区段分配";

  async function refreshGrainDrawer() {
    const policy = await SM.get("/api/alignment/policy");
    const lock = policy.run_lock || {};
    const locked = !!lock.locked;
    SM.renderLockBanner(document.getElementById("grain-lock-banner"), lock, {
      lockedHead: "PUN-RUN 运行中 · 策略抽屉已冻结，禁止改参",
      openHead: "无运行锁 · 可按流程申请改写粒度",
      openReason: "闭洞状态下允许改参，仍需通过版本争用与账实对账"
    });
    document.getElementById("grain-extent").value = policy.extent_grain;
    document.getElementById("grain-punch").value = policy.punch_grain;
    document.getElementById("grain-rev").textContent = String(policy.revision);
    const fieldset = document.getElementById("grain-fieldset");
    const note = document.getElementById("grain-frozen-note");
    const btn = document.getElementById("btn-grain-save");
    fieldset.disabled = locked;
    if (locked) {
      note.textContent = "冻结粒度 区段 " + policy.extent_grain + " / 打洞 " + policy.punch_grain
        + " 扇区。拒因：" + (policy.change_reject_reason || "打洞流水运行中");
      btn.disabled = true;
    } else {
      note.textContent = "当前未冻结；改写后既有区段与打洞必须在新粒度下全部仍对齐，否则后端拒绝。";
      btn.disabled = false;
    }
    return policy;
  }

  async function refresh() {
    const policy = await refreshGrainDrawer();
    const rows = await SM.get(api);
    SM.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "ext_code"]);
    const sum = await SM.get(api + "/summary");
    const bundle = await SM.get(api + "/bundle");
    const page = await SM.get(api + "/page");
    document.getElementById("summary-box").textContent = JSON.stringify({
      summary: sum,
      page: page,
      alignment_policy: policy,
      bundle_head: (bundle.lines || []).slice(0, 2)
    }, null, 2);
  }

  function bind() {
    SM.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => SM.flash(e, true));
    document.getElementById("grain-form").onsubmit = async (e) => {
      e.preventDefault();
      const body = {
        extent_grain: document.getElementById("grain-extent").value,
        punch_grain: document.getElementById("grain-punch").value,
        revision: document.getElementById("grain-rev").textContent
      };
      try {
        await SM.post("/api/alignment/change", body);
        SM.flash("正式粒度已改写，版本号已推进", false);
        await refresh();
      } catch (ex) {
        SM.flash(ex, true);
        await refreshGrainDrawer();
      }
    };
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
        const out = await SM.post("/api/map/probe", { text: document.getElementById("probe-text").value });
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
