r"""webapp_audit_ui.py -- the BROWSER pass of the web app audit (see webapp_audit.py): every control on the page, driven in a real browser in each
interface mode.  Two things are checked for each control: it does what a person expects (value kept, state toggles, the right request leaves the page
with the value in it), and the page raised no error.  A control is CLAIMED only when this pass really drove it."""
from __future__ import annotations

import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import webapp_audit as W  # noqa: E402

P = "ui"
DRIVEN: set[str] = set()
SOURCE_OF_MODE = {"padb_r": "padbloader", "padbloader": "padb_r"}      # mode -> the source that is OFF in it


def ck(area, name, ok, detail=""):
    W.check(P, area, name, ok, detail)


class Page:
    """One page in one mode, with the requests it makes and the errors it raises recorded."""

    def __init__(self, browser, base, mode):
        self.mode = mode
        self.ctx = browser.new_context(accept_downloads=False)
        self.pg = self.ctx.new_page()
        self.pg.set_default_timeout(4000)
        self.errors: list[str] = []
        self.requests: list[dict] = []
        self.dialogs: list[str] = []
        self.pg.on("pageerror", lambda e: self.errors.append(str(e)))
        self.pg.on("console", lambda m: self.errors.append("console: " + m.text) if m.type == "error" and "favicon" not in m.text and "Failed to load resource" not in m.text else None)
        self.refused: list[str] = []
        self.pg.on("response", lambda r: self.refused.append("%d %s" % (r.status, re.sub(r"^https?://[^/]+", "", r.url))) if 400 <= r.status < 500 else None)
        self.pg.on("response", lambda r: self.errors.append("HTTP %d %s" % (r.status, re.sub(r"^https?://[^/]+", "", r.url))) if r.status >= 500 else None)
        self.prompt_answer = ""
        self.pg.on("dialog", lambda d: (self.dialogs.append(d.message), d.accept(self.prompt_answer) if d.type == "prompt" else d.accept()))
        self.pg.on("request", lambda r: self.requests.append({"method": r.method, "path": re.sub(r"^https?://[^/]+", "", r.url), "body": r.post_data or ""})
                   if "/api/" in r.url else None)
        self.pg.goto(base)
        self.pg.wait_for_timeout(1200)
        self.open_details()

    def open_details(self):
        self.pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")

    def mark(self):
        return len(self.requests), len(self.errors)

    def since(self, mk):
        return self.requests[mk[0]:], self.errors[mk[1]:]

    def req(self, mk, path, method=None):
        for r in self.requests[mk[0]:]:
            if r["path"].split("?")[0] == path and (method is None or r["method"] == method):
                return r
        return None

    def body(self, r):
        try:
            return json.loads(r["body"]) if r and r["body"] else {}
        except ValueError:
            return {}

    def visible(self, cid):
        return self.pg.evaluate("(id) => { const e = document.getElementById(id); return !!e && !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length); }", cid)

    def close(self):
        self.ctx.close()


def controls(inv):
    return {k.split(":", 1)[1]: v for k, v in inv["controls"].items()}


def hidden_expected(pg, cid, mode):
    """Is this control inside a block the interface mode switches off?"""
    off = SOURCE_OF_MODE.get(mode)
    if not off:
        return False
    return pg.evaluate("(a) => { const e = document.getElementById(a[0]); const b = e && e.closest('[data-source=\"' + a[1] + '\"]'); return !!b; }", [cid, off])


SAMPLE = {"text": "audit-value", "number": "7", "date": "2026-11-01", "time": "03:30"}


def drive_generic(p: Page, cid, tag, typ):
    """Set the control, read it back, restore nothing.  Returns None, or why it failed."""
    el = p.pg.locator("#" + cid)
    mk = p.mark()
    try:
        return _drive(p, el, cid, tag, typ, mk)
    except Exception as exc:   # noqa: BLE001 -- a control that cannot be driven is a finding with the reason
        return "could not drive: " + str(exc).splitlines()[0][:200]


def _drive(p, el, cid, tag, typ, mk):
    if not el.is_enabled():
        return "SKIP:disabled in this state"
    if tag == "select":
        opts = p.pg.evaluate("(id) => [...document.getElementById(id).options].map(o => o.value)", cid)
        for v in opts:
            el.select_option(v)
            if p.pg.evaluate("(id) => document.getElementById(id).value", cid) != v:
                return "select %s: option %r did not stick" % (cid, v)
        if opts:
            el.select_option(opts[0])
    elif typ == "checkbox":
        el.check()
        if not el.is_checked():
            return "checkbox did not check"
        el.uncheck()
        if el.is_checked():
            return "checkbox did not uncheck"
    elif tag in ("input", "textarea") and typ in ("text", "number", "date", "time", "textarea", ""):
        v = SAMPLE.get(typ, "audit-value")
        el.fill(v)
        if el.input_value() != v:
            return "value %r was not kept (got %r)" % (v, el.input_value())
        el.fill("")
    else:
        return "no generic driver for %s/%s" % (tag, typ)
    _reqs, errs = p.since(mk)
    return ("page error: " + errs[0][:200]) if errs else None


def start_server(sb):
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, sb.web.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d/" % srv.server_port


def reset_world(sb):
    """A clean Data folder with the synthetic world again (the server cases leave things behind)."""
    for q in sb.data.iterdir():
        shutil.rmtree(q, ignore_errors=True) if q.is_dir() else q.unlink()
    with sb.web._jobs_lock:
        sb.web._jobs.clear()
    import webapp_audit_cases as C
    C.seed(sb)


def pass_visibility_and_generic(p: Page, inv, mode):
    ctl = controls(inv)
    for cid, tag in sorted(ctl.items()):
        typ = p.pg.evaluate("(id) => { const e = document.getElementById(id); return e ? (e.type || '') : null; }", cid)
        if typ is None:
            ck("present", "control %s exists on the page in mode %s" % (cid, mode), False, "no element with that id")
            continue
        vis = p.visible(cid)
        off = hidden_expected(p.pg, cid, mode)
        if off:
            ck("mode", "[%s] %s belongs to a switched-off source and is not visible" % (mode, cid), not vis)
            DRIVEN.add(cid) if False else None
            continue
        if not vis:
            continue                      # revealed later by a flow (a modal, a drop result): driven there
        if cid == "interfaceMode":
            continue                      # changing it reloads the page into the other mode: driven by drive_interface_selector
        if tag in ("input", "select", "textarea") and typ != "file":
            why = drive_generic(p, cid, tag, typ)
            if why and why.startswith("SKIP:"):
                W.info(P, "generic", "[%s] %s not driven" % (mode, cid), why[5:])
                continue
            ck("generic", "[%s] %s keeps what is set and raises no error" % (mode, cid), why is None, why)
            if why is None and mode == "both":
                DRIVEN.add(cid)


def drive_interface_selector(sb, p: Page, base):
    """Each option: choose it, the page saves it and reloads into that mode; the page carries the mode and the config holds it."""
    import padb_interface as pi
    for m in pi.MODES:
        with p.pg.expect_navigation():
            p.pg.locator("#interfaceMode").select_option(m)
        p.pg.wait_for_timeout(800)
        got = p.pg.evaluate("() => document.body.dataset.mode")
        ck("selector", "choosing %s saves it and reloads into it" % m, got == m and pi.get_mode() == m and p.pg.locator("#interfaceMode").input_value() == m, (got, pi.get_mode()))
    DRIVEN.add("interfaceMode")
    with p.pg.expect_navigation():
        p.pg.locator("#interfaceMode").select_option("both")
    p.pg.wait_for_timeout(500)
    p.open_details()


def pass_ui(sb):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        W.info(P, "env", "UI pass skipped", "playwright is not installed: the controls are not driven")
        return "skipped"
    import padb_interface as pi
    reset_world(sb)
    inv = W.inventory(sb.web)
    srv, base = start_server(sb)
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:   # noqa: BLE001
                W.info(P, "env", "UI pass skipped", "no browser could be started: %s" % exc)
                return "skipped"
            for mode in pi.MODES:
                sb.client.post("/api/interface-mode", json={"mode": mode})
                p = Page(browser, base, mode)
                try:
                    ck("load", "[%s] the page loads with no error" % mode, not p.errors, p.errors[:2])
                    pass_visibility_and_generic(p, inv, mode)
                    if mode == "both":
                        drive_interface_selector(sb, p, base)
                        import webapp_audit_ui_flows as F
                        F.run_flows(sb, p, inv, base)
                    ck("end", "[%s] no page error during the whole pass" % mode, not p.errors, p.errors[:3])
                    if p.refused:
                        W.info(P, "end", "[%s] requests the server refused (4xx) during the pass" % mode, "; ".join(sorted(set(p.refused))))
                finally:
                    p.close()
            browser.close()
    finally:
        srv.shutdown()
        sb.client.post("/api/interface-mode", json={"mode": "both"})
    return "ran"
