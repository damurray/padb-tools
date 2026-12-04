"""Purpose profiles: an optional checklist panel for the assessment page (docs/V4_PLAN.md section 7, item 7g).

    section, script, problems = build_workflow(cfg)  # html == "" when no purpose is set

A profile says what an assessment is FOR (NPI, Production, Case study, Onboarding) and in which order to read the page's sections,
with a line on what to look for in each and the cautions that belong to the purpose. It is guidance only: it ANNOTATES the page,
never changes a number, verdict, recommendation or decision (no decision / statistics module imports this one; two builds of the same
job, with and without a purpose, embed identical data). Imports only json / html.

A `purpose_file` (JSON {"profiles": {name: {title, goal, steps:[{section, look}], cautions:[...]}}}) is merged over the defaults;
an invalid entry is ignored with a warning.
"""
from __future__ import annotations

import html
import json

SECTIONS = ("Scenario", "Yield per slice", "Recommendations", "Sanity checks", "Sample size", "Process capability",
            "Spec suggestion", "Drift and stability", "Gondor evidence", "Export")
MAX_STEPS = 12
MAX_TEXT = 400


def _p(title, goal, steps, cautions):
    return {"title": title, "goal": goal, "steps": [{"section": s, "look": l} for s, l in steps], "cautions": list(cautions)}


DEFAULTS = {
    "NPI": _p("New product introduction", "Decide whether the proposed spec is supportable with the few units built so far.",
              [("Yield per slice", "Unit yield and its interval per slice; wide intervals mean too few units to conclude."),
               ("Sample size", "How many more units the target yield needs."),
               ("Spec suggestion", "The tightest spec the target yield supports, with the guard you chose."),
               ("Process capability", "Cpk lower bound against the target; low n gives a wide interval."),
               ("Drift and stability", "A trend over run date points at the setup, not the product."),
               ("Recommendations", "Re-run / remove / keep proposals; nothing changes until approved."),
               ("Gondor evidence", "Station, test code and firmware facts for each flagged unit."),
               ("Export", "Download the decisions and run the apply command.")],
              ["With a small number of units each removal flatters the yield: state how many were removed.",
               "A suggested spec is a starting point for review, not a release decision."]),
    "Production": _p("Production", "Check that a released spec still holds and that failing units are explained.",
                     [("Yield per slice", "Compare against the released yield; note inconclusive slices."),
                      ("Drift and stability", "Trend or failures piled on one station or date."),
                      ("Process capability", "Cpk lower bound against the target."),
                      ("Gondor evidence", "Station, code and firmware facts for each flagged unit."),
                      ("Recommendations", "Re-run first; remove only with a stated reason."),
                      ("Sanity checks", "Removal share per slice and other warnings.")],
                     ["A released spec is not changed from this page.", "Flags are pointers, uncorrected for the number of tests."]),
    "Case study": _p("Case study", "Describe what the data shows about a failure without concluding a cause.",
                     [("Sanity checks", "Read the warnings before the numbers."),
                      ("Drift and stability", "Is there a trend or a station / date concentration?"),
                      ("Gondor evidence", "What the run history says about each flagged unit."),
                      ("Recommendations", "Re-run proposals come first."),
                      ("Yield per slice", "Yield as collected and cleaned."),
                      ("Export", "Download the decisions.")],
                     ["Describe, do not conclude: the page shows association, not cause."]),
    "Onboarding": _p("Site onboarding", "Judge whether a new station or site behaves like the reference.",
                     [("Drift and stability", "Station concentration of failing units."),
                      ("Yield per slice", "Yield per slice and condition."),
                      ("Sanity checks", "Removal share and other warnings."),
                      ("Process capability", "Cpk lower bound against the target."),
                      ("Gondor evidence", "Station, code and firmware facts for flagged units.")],
                     ["A new station has few runs: treat small differences as inconclusive."]),
}


def _txt(v, what, problems, where):
    if not isinstance(v, str) or not v.strip() or len(v) > MAX_TEXT:
        problems.append("warning: purpose %s ignored: %s must be 1-%d characters of text" % (where, what, MAX_TEXT))
        return None
    return v.strip()


def validate_profile(name, prof, problems):
    """-> a clean profile or None (problems gets a warning)."""
    w = repr(name)
    if not isinstance(prof, dict):
        problems.append("warning: purpose %s ignored: not an object" % w)
        return None
    title, goal = _txt(prof.get("title"), "title", problems, w), _txt(prof.get("goal"), "goal", problems, w)
    if title is None or goal is None:
        return None
    st = prof.get("steps")
    if not isinstance(st, list) or not st or len(st) > MAX_STEPS:
        problems.append("warning: purpose %s ignored: steps must be a list of 1-%d" % (w, MAX_STEPS))
        return None
    steps, cautions = [], []
    for i, s in enumerate(st):
        if not isinstance(s, dict) or s.get("section") not in SECTIONS:
            problems.append("warning: purpose %s ignored: step %d names no page section (one of: %s)" % (w, i + 1, ", ".join(SECTIONS)))
            return None
        look = _txt(s.get("look"), "step %d text" % (i + 1), problems, w)
        if look is None:
            return None
        steps.append({"section": s["section"], "look": look})
    ca = prof.get("cautions", [])
    if not isinstance(ca, list) or len(ca) > MAX_STEPS:
        problems.append("warning: purpose %s ignored: cautions must be a list" % w)
        return None
    for c in ca:
        c = _txt(c, "caution", problems, w)
        if c is None:
            return None
        cautions.append(c)
    return {"title": title, "goal": goal, "steps": steps, "cautions": cautions}


def load_profiles(path=None):
    """-> (profiles, problems): the defaults, with the valid entries of `path` merged over them."""
    prof, problems = dict(DEFAULTS), []
    if path:
        try:
            with open(path, encoding="utf-8-sig") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            return prof, ["warning: purpose_file %s not used: %s" % (path, exc)]
        pr = doc.get("profiles") if isinstance(doc, dict) else None
        if not isinstance(pr, dict):
            return prof, ["warning: purpose_file %s not used: no \"profiles\" object" % path]
        for k, v in pr.items():
            c = validate_profile(k, v, problems)
            if c is not None:
                prof[str(k)] = c
    return prof, problems


def find(profiles, name):
    for k in profiles:
        if k.lower() == str(name).strip().lower():
            return k
    return None


def build_workflow(cfg):
    """-> (section_html, script_html, problems). Both are "" unless the job sets a known `purpose`. The script goes after the page's own scripts."""
    name = cfg.get("purpose")
    if name is None or str(name).strip() == "":
        return "", "", []
    profiles, problems = load_profiles(cfg.get("purpose_file"))
    key = find(profiles, name)
    if key is None:
        return "", "", problems + ["warning: purpose %r is not defined (known: %s); no workflow panel" % (name, ", ".join(sorted(profiles)))]
    p, e = profiles[key], html.escape
    items = "".join('<li><label><input type="checkbox" class="wf_done" data-i="%d"> <a href="#" class="wf_go" data-sec="%s">%s</a></label> '
                    '<span class="mut">%s</span><div class="wf_live mut" data-sec="%s"></div></li>'
                    % (i, e(s["section"], True), e(s["section"]), e(s["look"]), e(s["section"], True)) for i, s in enumerate(p["steps"]))
    cau = "".join("<li>%s</li>" % e(c) for c in p["cautions"])
    out = ('<section id="workflow" data-purpose="%s"><h2>Workflow: %s</h2><div class="mut">%s</div><ol>%s</ol>%s'
           '<div class="mut">Guidance only: this list never changes a number, a verdict or a decision.</div></section>'
           % (e(key, True), e(p["title"]), e(p["goal"]), items, ('<ul class="wf_caution">%s</ul>' % cau) if cau else ""))
    return out, "<script>" + _JS + "</script>", problems


_JS = r"""(function(){
var root=document.getElementById('workflow');if(!root)return;
var M=window.ASSESS_META||{},KEY='padb_assess_wf:'+(M.state_key||'')+':'+root.getAttribute('data-purpose');
function load(){try{return JSON.parse(localStorage.getItem(KEY)||'{}')||{};}catch(e){return {};}}
function save(o){try{localStorage.setItem(KEY,JSON.stringify(o));}catch(e){}}
var st=load();
Array.prototype.forEach.call(root.querySelectorAll('.wf_done'),function(c){
  c.checked=!!st[c.getAttribute('data-i')];
  c.addEventListener('change',function(){var o=load();o[c.getAttribute('data-i')]=c.checked?1:0;save(o);});
});
function h2(sec){var a=document.querySelectorAll('h2');for(var i=0;i<a.length;i++){if(a[i].textContent===sec)return a[i];}return null;}
Array.prototype.forEach.call(root.querySelectorAll('.wf_go'),function(a){
  a.addEventListener('click',function(ev){ev.preventDefault();var h=h2(a.getAttribute('data-sec'));if(h&&h.scrollIntoView)h.scrollIntoView();});
});
function live(){
  var A=window.PADB_ASSESS,out={};
  try{
    var le=A&&A.last&&A.last();
    if(le&&le.slices){
      var n=le.slices.length,inc=0,f=0;
      le.slices.forEach(function(s){if(s.inconclusive)inc++;if(s.cleaned&&s.cleaned.units_fail>0)f++;});
      out['Yield per slice']=n+' slice(s); '+inc+' inconclusive (too few units); '+f+' with at least one failing unit after approved removals';
    }
    var D=window.ASSESS_DECISIONS||[],c={remove:0,rerun:0,keep:0},ap=0;
    D.forEach(function(d){if(c.hasOwnProperty(d.action))c[d.action]++;if(d.approved)ap++;});
    out['Recommendations']=c.remove+' remove, '+c.rerun+' re-run, '+c.keep+' keep as built; '+ap+' approved';
    var dr=A&&A.drift&&A.drift();
    if(dr&&dr.summary){var s=dr.summary;out['Drift and stability']=s.flagged+' flagged of '+s.tested+' slice(s) tested ('+s.tests+' tests; about '+(Math.round(s.expected_by_chance*100)/100)+' expected by chance)';}
    var ev=A&&A.evidence&&A.evidence();
    if(ev){var w=ev.rows.filter(function(r){return r.facts.length;}).length;out['Gondor evidence']=ev.rows.length+' flagged unit(s); '+w+' with facts; '+ev.requests.length+' still to look up';}
  }catch(e){}
  Array.prototype.forEach.call(root.querySelectorAll('.wf_live'),function(d){var t=out[d.getAttribute('data-sec')];d.textContent=t||'';});
}
var tm=null;function later(){if(tm)clearTimeout(tm);tm=setTimeout(live,50);}
['click','change','input'].forEach(function(e){document.addEventListener(e,later,true);});
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',live);else live();
})();"""
