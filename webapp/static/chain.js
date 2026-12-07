/* The dependency chain of operations: Source -> Dataset -> Plots -> Assessment -> Derived outputs -> Publish share.
   Read-only helper. It (1) draws a strip of the six stages, (2) tags each panel with what it reads and what it makes,
   (3) highlights those stages while the pointer or keyboard focus is on a panel or button, and (4) shows where the one
   ticked job stands (/api/chain). It never changes a job, a setting or a result.                                   */
(function () {
  "use strict";
  const STAGES = [
    { id: "source",  label: "Source",         sub: "pod / parquet" },
    { id: "dataset", label: "Dataset",        sub: "CSV / parquet" },
    { id: "plots",   label: "Plots",          sub: "interactive views" },
    { id: "assess",  label: "Assessment",     sub: "optional: yield report" },
    { id: "derived", label: "Derived",        sub: "optional: bundle, checks" },
    { id: "publish", label: "Publish share",  sub: "optional: copy to the share" },
  ];
  const LABEL = Object.fromEntries(STAGES.map(s => [s.id, s.label]));
  const SEL = "[data-chain-reads],[data-chain-writes]";
  const OPTIONAL = { assess: 1, derived: 1, publish: 1 };
  const STATE_TEXT = { built: "built", stale: "out of date", missing: "not yet", na: "not used by this job",
                       configured: "location set", off: "off" };
  let strip = null, which = null, lastPath = null;

  const list = v => (v || "").split(",").map(x => x.trim()).filter(Boolean);
  const names = ids => ids.map(i => LABEL[i] || i);

  function build() {
    strip = document.getElementById("chainStrip");
    if (!strip) return false;
    let h = '<div class="chain-title">How the operations connect</div><div class="chain-row">';
    STAGES.forEach((s, i) => {
      if (i) h += '<span class="chain-arrow" aria-hidden="true">&rarr;</span>';
      h += '<div class="chain-stage" data-stage="' + s.id + '" tabindex="0">' +
           '<div class="chain-name">' + s.label + '</div><div class="chain-sub">' + s.sub + '</div>' +
           '<div class="chain-state" data-state="unknown"></div></div>';
    });
    h += '</div><div class="chain-legend"><span class="chain-key chain-key-read"></span> reads (needs) ' +
         '<span class="chain-key chain-key-write"></span> makes / changes ' +
         '<span id="chainWhich" class="chain-which"></span></div>' +
         '<div id="chainNote" class="chain-note" aria-live="polite"></div>';
    strip.innerHTML = h;
    which = document.getElementById("chainWhich");
    return true;
  }

  function tagPanels() {
    document.querySelectorAll(SEL).forEach(el => {
      const r = names(list(el.dataset.chainReads)), w = names(list(el.dataset.chainWrites));
      const text = "Needs: " + (r.join(", ") || "nothing") + "  |  Makes: " + (w.join(", ") || "no data object") +
                   (el.dataset.chainNote ? "  --  " + el.dataset.chainNote : "");
      const h2 = el.matches("section,details") ? el.querySelector("h2") : null;
      if (h2) {
        const host = h2.closest("summary") || h2;
        const tag = document.createElement("div");
        tag.className = "chain-tag";
        tag.innerHTML = "<b>Needs:</b> " + (r.join(", ") || "nothing") + " &nbsp;<b>Makes:</b> " + (w.join(", ") || "no data object") +
                        (el.dataset.chainNote ? " &mdash; <i>" + el.dataset.chainNote.replace(/</g, "&lt;") + "</i>" : "");
        host.insertAdjacentElement("afterend", tag);
      } else {
        el.title = (el.title ? el.title + "\n\n" : "") + "Chain -- " + text;
      }
    });
  }

  function hostOf(target) {
    if (!target || !target.closest) return null;
    const lab = target.closest("label");            // a label counts as the control inside it, before any panel around both
    return (lab && lab.querySelector(SEL)) || target.closest(SEL) || null;
  }

  function clear() {
    strip.querySelectorAll(".chain-stage").forEach(e => e.classList.remove("hl-read", "hl-write"));
    const n = document.getElementById("chainNote");
    if (n) n.textContent = "";
  }

  function light(host) {
    clear();
    if (!host) return;
    const r = list(host.dataset.chainReads), w = list(host.dataset.chainWrites);
    strip.querySelectorAll(".chain-stage").forEach(e => {
      const id = e.dataset.stage;
      if (r.indexOf(id) >= 0) e.classList.add("hl-read");
      if (w.indexOf(id) >= 0) e.classList.add("hl-write");
    });
    const n = document.getElementById("chainNote");
    if (n) n.textContent = "Needs: " + (names(r).join(", ") || "nothing") + "  |  Makes: " + (names(w).join(", ") || "no data object") +
                           (host.dataset.chainNote ? "  --  " + host.dataset.chainNote : "");
  }

  function setStates(stages, name) {
    strip.querySelectorAll(".chain-stage").forEach(e => {
      const s = stages && stages[e.dataset.stage];
      const box = e.querySelector(".chain-state");
      box.dataset.state = s ? s.state : "unknown";
      box.textContent = s ? (s.state === "missing" && OPTIONAL[e.dataset.stage] ? "not run (optional)" : (STATE_TEXT[s.state] || s.state)) : "";
      box.title = s ? s.detail : "";
      e.dataset.state = s ? s.state : "unknown";
      if (OPTIONAL[e.dataset.stage]) e.dataset.optional = "1";
    });
    if (which) which.textContent = name || "";
  }

  async function refresh() {
    if (!strip) return;
    let paths = [];
    try { paths = typeof selectedJobPaths === "function" ? selectedJobPaths() : []; } catch (e) { paths = []; }
    if (paths.length !== 1) {
      lastPath = null;
      setStates(null, paths.length ? paths.length + " jobs ticked -- tick just one to see where it stands" :
                                     "Tick one job in the Jobs table to see where it stands");
      return;
    }
    lastPath = paths[0];
    try {
      const r = await fetch("/api/chain?path=" + encodeURIComponent(lastPath));
      const j = await r.json();
      if (lastPath !== paths[0]) return;
      if (!r.ok) { setStates(null, j.error || "unavailable"); return; }
      setStates(j.stages, j.name + " (" + j.kind + " job)");
    } catch (e) { setStates(null, "state unavailable"); }
  }

  function init() {
    if (!build()) return;
    tagPanels();
    document.addEventListener("mouseover", e => light(hostOf(e.target)));
    document.addEventListener("focusin", e => light(hostOf(e.target)));
    document.addEventListener("mouseout", e => { if (!e.relatedTarget) clear(); });
    const jt = document.getElementById("jobsTable");
    if (jt) jt.addEventListener("change", () => setTimeout(refresh, 0));
    ["selectAllRunnableBtn", "selectFilteredBtn", "refreshJobsBtn"].forEach(id => {
      const b = document.getElementById(id);
      if (b) b.addEventListener("click", () => setTimeout(refresh, 400));
    });
    setInterval(() => { if (lastPath && !document.hidden) refresh(); }, 15000);
    refresh();
    window.PADB_chain = { refresh: refresh, light: light, clear: clear, stages: STAGES.map(s => s.id) };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
