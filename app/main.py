"""Erasure Desk: web dashboard.

Run:  uvicorn app.main:app --reload   then open http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import threading
import time
from contextlib import asynccontextmanager

from app import ad_audiences, audit_view, automation, data_map, db, erasure, holds, mailbox, vault, wording
from app import report as report_mod
from app.discovery import run_discovery
from app import retention_policy
from app.connectors import ALL_CONNECTORS, mode_label
from app.discovery import run_discovery
from app.scanners import free_text, personal_data, retention, vendors


templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals["days_left"] = db.days_left


def _nicedate(value) -> str:
    """2027-12-21 -> 21 Dec 2027 (anything that is not a date is returned as it is)."""
    from datetime import date as _d
    try:
        d = _d.fromisoformat(str(value)[:10])
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return str(value or "")


templates.env.filters["nicedate"] = _nicedate
templates.env.globals["today_iso"] = lambda: __import__("datetime").date.today().isoformat()

WHY = {"email": "Their email address", "email_variant": "A close spelling of their email",
       "secondary_email": "Their other email address", "phone": "Same phone number",
       "association": "Linked to one of their records", "text": "Their email is in the text",
       "text_variant": "A close spelling of their email is in the text", "name_text": "Their name is in the text",
       "phone_text": "Their phone number is in the text", "name": "Same name", "alias": "Linked by their email",
       "account": "Same account", "detail": "A detail you gave"}
STORE_NAMES = {"hubspot": "HubSpot", "clickup": "ClickUp", "smartlead": "Smartlead", "praxis": "Praxis"}
templates.env.filters["store"] = lambda n: STORE_NAMES.get(n, (n or "").capitalize())
templates.env.filters["why"] = lambda m: WHY.get(m or "", (m or "").replace("_", " ").capitalize())


def _mode_tag() -> dict:
    """The tag in the top bar: says LIVE (and which account) when any store is real, MOCK DATA otherwise."""
    live = [mode_label(c)["label"] for c in ALL_CONNECTORS if mode_label(c)["live"]]
    if live:
        return {"live": True, "text": " · ".join(live)}
    return {"live": False, "text": "MOCK DATA · NO REAL SYSTEMS"}


templates.env.globals["mode_tag"] = _mode_tag
templates.env.globals["signed_in"] = db.SIGNED_IN.get
templates.env.globals["who"] = lambda r: __import__("app.search_input", fromlist=["label"]).label(r)


def _chip(r, held: int) -> tuple[str, str]:
    """A request's status in two words, for the home page: (css class, text)."""
    st = r["status"]
    if st == "closed":
        return ("held", f"done, {held} held") if held else ("done", "done")
    if r["needs_attention"]:
        return ("person", "needs a person")
    if r["request_type"] == "unclear":
        return ("person", "type unclear")
    if st in ("received", "verified"):
        return ("wait", "not searched")
    if st == "discovered":
        return ("review", "needs review" if r["request_type"] == "erasure" else "ready to send")
    if st == "approved":
        return ("review", "approved")
    if st == "erased":
        return ("held", f"{held} held, to close") if held else ("done", "erased, to close")
    return ("wait", st)


def _plan(items) -> dict:
    """The one-line plan for the summary card, from the ticked records."""
    ticked = [i for i in items if i["include_item"]]
    moved = [i for i in ticked if i["action"] == "hold" and i.get("moves")]
    hold = [i for i in ticked if i["action"] == "hold" and not i.get("moves")]
    parts = []
    if moved:
        mdates = sorted({i["hold_until"] for i in moved if i["hold_until"]})
        when = (f"until {_nicedate(mdates[0])}" if len(mdates) == 1 else
                f"between {_nicedate(mdates[0])} and {_nicedate(mdates[-1])}" if mdates else "")
        where = sorted({STORE_NAMES.get(i["store"], i["store"]) for i in moved})
        parts.append(f"move {len(moved)} to the vault {when} (removed from {', '.join(where)} now)".replace("  ", " "))
    dates = sorted({i["hold_until"] for i in hold if i["hold_until"]})
    if hold:
        when = (f"until {_nicedate(dates[0])}" if len(dates) == 1 else
                f"between {_nicedate(dates[0])} and {_nicedate(dates[-1])}" if dates else "")
        parts.append(f"hold {len(hold)} in place {when}".strip())
        stuck = sorted({i["store"] for i in hold if not i["lockable"]})
        if stuck:
            n = sum(1 for i in hold if not i["lockable"])
            parts[-1] += f" ({n} cannot be locked in {', '.join(STORE_NAMES.get(x, x) for x in stuck)}, so they stay visible until then)"
    red = sum(1 for i in ticked if i["action"] == "redact")
    dele = sum(1 for i in ticked if i["action"] == "delete")
    if red:
        parts.append(f"cut them out of {red}")
    if dele:
        parts.append(f"delete {dele}")
    if not parts:
        text = "nothing is ticked, so nothing will change"
    else:
        text = ", ".join(parts) + (". Nothing is destroyed today" if not dele else "")
    stores = sorted({STORE_NAMES.get(i["store"], i["store"]) for i in items if i["confidence"] != "low"}) or \
        sorted({STORE_NAMES.get(i["store"], i["store"]) for i in items})
    return {"text": text, "stores": f"{len(stores)} store{'' if len(stores) == 1 else 's'} ({', '.join(stores)})"}


def _done(items) -> dict:
    """What happened, in short plain sentences."""
    n = lambda *r: [i for i in items if i["result"] in r]  # noqa: E731
    moved = n("vaulted")
    held = [i for i in items if i["result"] == "held" or (i["result"] == "manual_task" and i["action"] == "hold")]
    count = lambda xs: f"{len(xs)} record{'' if len(xs) == 1 else 's'}"  # noqa: E731

    def until(xs):
        d = sorted({i["hold_until"] for i in xs if i["hold_until"]})
        return "" if not d else f" until {_nicedate(d[0])}" if len(d) == 1 else f" until {_nicedate(d[0])} to {_nicedate(d[-1])}"

    bits = []
    if n("deleted", "already_gone"):
        bits.append(f"{count(n('deleted', 'already_gone'))} deleted.")
    if moved:
        bits.append(f"{count(moved)} removed. A locked copy is kept{until(moved)}, then deleted.")
    if held:
        bits.append(f"{count(held)} kept where {'it is' if len(held) == 1 else 'they are'}{until(held)}, then deleted.")
    if n("redacted"):
        bits.append(f"Email and phone taken out of {count(n('redacted'))}.")
    if n("skipped_by_reviewer"):
        bits.append(f"{count(n('skipped_by_reviewer'))} not erased (unticked).")
    return {"text": " ".join(bits) or "Nothing needed changing."}


# Automatic mailbox polling: set ERASURE_DESK_POLL_SECONDS=60 to check the DPO mailbox every minute.
def _poll_loop(seconds: int):
    while True:
        try:
            mailbox.poll_once()
            with db.connect() as conn:
                holds.run_due(conn)
                vault.expire_due(conn)
        except Exception:
            pass
        time.sleep(seconds)


@asynccontextmanager
async def lifespan(_app):
    seconds = int(os.environ.get("ERASURE_DESK_POLL_SECONDS", "0") or 0)
    if seconds > 0:
        threading.Thread(target=_poll_loop, args=(seconds,), daemon=True).start()
    yield


app = FastAPI(title="Erasure Desk", lifespan=lifespan)

# Who is using the dashboard. Replaced by real sign-in later.
OPERATOR = os.environ.get("ERASURE_DESK_OPERATOR", "operator")
# The dashboard asks for a name before it shows anything, so every step in the audit trail has one. It is not a password
# sign-in: it records what the person says their name is.
NAME_COOKIE = "erasure_desk_name"


def operator() -> str:
    return db.SIGNED_IN.get() or OPERATOR


@app.middleware("http")
async def who_is_this(request: Request, call_next):
    name = " ".join(unquote(request.cookies.get(NAME_COOKIE, "")).split())[:60]
    if not name and request.url.path != "/who" and os.environ.get("ERASURE_DESK_REQUIRE_NAME", "1") != "0":
        nxt = request.url.path if request.method == "GET" else "/"
        return RedirectResponse(f"/who?next={quote(nxt)}", status_code=303)
    token = db.SIGNED_IN.set(name or None)
    cause = db.TRIGGER.set(_trigger(request) or None)
    try:
        return await call_next(request)
    finally:
        db.TRIGGER.reset(cause)
        db.SIGNED_IN.reset(token)


# what the person did to cause an entry, by the address they used (request numbers taken out)
TRIGGERS = {
    ("POST", "/requests"): "Find or Erase pressed on the home page", ("POST", "/requests/#/approve"): "Approve pressed",
    ("POST", "/requests/#/verify"): "Identity check recorded", ("POST", "/requests/#/discover"): "Search again pressed",
    ("POST", "/requests/#/erase"): "Erase pressed", ("POST", "/requests/#/close"): "Close request pressed",
    ("POST", "/requests/#/type"): "Request type set", ("POST", "/requests/#/aliases"): "Another email added",
    ("POST", "/requests/#/resolve"): "Flag cleared on the request page", ("POST", "/requests/#/tasks/#"): "Hand task recorded",
    ("GET", "/requests/#"): "Request page opened", ("GET", "/requests/#/records/#"): "View record pressed",
    ("GET", "/audit.csv"): "Download CSV pressed", ("POST", "/mailbox/poll"): "Check mailbox pressed",
    ("POST", "/holds/run-due"): "Run due holds pressed", ("POST", "/holds/#/freeze"): "Freeze pressed",
    ("POST", "/holds/#/extend"): "Extend pressed", ("POST", "/vault/request"): "Vault access asked for",
    ("POST", "/vault/#/decide"): "Vault decision recorded", ("POST", "/vault/#/read"): "Vault read pressed",
    ("POST", "/demo/reset"): "Demo reset pressed", ("POST", "/who"): "Name entered",
}


def _trigger(request: Request) -> str:
    path = "/".join("#" if part.isdigit() else part for part in request.url.path.split("/"))
    return TRIGGERS.get((request.method, path), "Repo scan pressed" if path.startswith("/scans/") else "")


def _local(path: str) -> str:
    return path if path.startswith("/") and not path.startswith("//") and "\\" not in path else "/"


@app.get("/who", response_class=HTMLResponse)
def who_page(request: Request, next: str = "/", error: str = ""):
    return templates.TemplateResponse(request, "who.html", {"next": _local(next), "error": error})


@app.post("/who")
def who_set(name: str = Form(""), next: str = Form("/")):
    name = " ".join(name.split())[:60]
    if len(name) < 2 or name.lower() in erasure.RESERVED_APPROVERS:
        return RedirectResponse(f"/who?next={quote(_local(next))}&error=1", status_code=303)
    with db.connect() as conn:
        db.audit(conn, None, name, "signed_in")
        conn.commit()
    resp = RedirectResponse(_local(next), status_code=303)
    resp.set_cookie(NAME_COOKIE, quote(name), max_age=60 * 60 * 12, samesite="lax", httponly=True)
    return resp

# Local repo copies the scanners read. Override with ERASURE_DESK_REPOS="path1:path2".
DEFAULT_REPOS = [
    "~/Desktop/dpdp-audit-saas-cp",
    "~/Desktop/agent-factory-audit-1797421027/repo",
    "~/Desktop/outrider-review-1797421303/outrider",
]
SCANNERS = {"personal_data": personal_data.scan, "vendors": vendors.scan, "retention": retention.scan,
            "free_text": free_text.scan}


def repo_roots() -> list[str]:
    env = os.environ.get("ERASURE_DESK_REPOS")
    paths = env.split(":") if env else DEFAULT_REPOS
    return [str(Path(p).expanduser()) for p in paths if Path(p).expanduser().is_dir()]


def back(rid: int, error: Optional[str] = None):
    url = f"/requests/{rid}" + (f"?error={error}" if error else "")
    return RedirectResponse(url, status_code=303)


# ---------- requests ----------

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT r.*, (SELECT COUNT(*) FROM manifest_items m WHERE m.request_id = r.id) AS found "
            "FROM requests r ORDER BY r.id DESC"
        ).fetchall()
        held = dict(conn.execute("SELECT request_id, COUNT(*) FROM holds GROUP BY request_id").fetchall())
    rows = [{**dict(r), "chip": _chip(r, held.get(r["id"], 0))} for r in rows]
    return templates.TemplateResponse(request, "index.html", {
        "open_requests": [r for r in rows if r["status"] != "closed"],
        "done_requests": [r for r in rows if r["status"] == "closed"][:20],
        "polled": request.query_params.get("polled")})


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    with db.connect() as conn:
        suppressed = conn.execute("SELECT COUNT(*) FROM suppression").fetchone()[0]
    labels = [(c, mode_label(c)) for c in ALL_CONNECTORS]
    return templates.TemplateResponse(request, "settings.html", {
        "connectors": labels, "any_mock": any(not m["live"] and hasattr(c, "reset") for c, m in labels),
        "suppressed": suppressed, "source": mailbox.get_source().label, "operator": OPERATOR,
        "bulk_limit": erasure.BULK_LIMIT})


@app.get("/requests/new", response_class=HTMLResponse)
def new_request_form(request: Request):
    return templates.TemplateResponse(request, "new.html", {})


@app.post("/requests")
def create_request(email: str = Form(""), phone: str = Form(""), request_type: str = Form("access"),
                   channel: str = Form("dashboard"), more: str = Form(""), why: str = Form("")):
    """One click: creates the request and searches EVERY store straight away. Searching is read-only, so it needs no identity
    check; that check (and a different person's approval) stands in front of hold, delete and handing over."""
    # The one box takes an email, a phone number, a name, or any mix (app/search_input.py). The first email is the
    # request's own; further emails are searched as the same person (the operator typed them for this person).
    from app import search_input
    got = search_input.parse("\n".join([email, phone, more]))
    if not (got["emails"] or got["phones"] or got["names"] or got["details"]):
        return RedirectResponse("/?error=type an email, a phone number, a name or another detail", status_code=303)
    with db.connect() as conn:
        primary = got["emails"][0] if got["emails"] else ""
        rid = db.create_request(conn, primary, got["phones"][0] if got["phones"] else "", channel, request_type, operator(),
                                asked_because=why.strip()[:200])
        if got["emails"][1:]:
            conn.execute("UPDATE requests SET aliases = ? WHERE id = ?", (",".join(got["emails"][1:]), rid))
            db.audit(conn, rid, operator(), "search_terms_given", {"extra_emails": len(got["emails"]) - 1})
        more_phones = [search_input.det.make("phone", p) for p in got["phones"][1:]]
        if got["names"] or got["details"] or more_phones:
            db.set_seeds(conn, rid, names=got["names"], actor=operator(), details=got["details"] + more_phones)
        conn.commit()
        if request_type in ("access", "erasure"):
            try:
                run_discovery(conn, rid, operator())
            except Exception as e:   # a store failing must not lose the request: say so on its page
                db.flag(conn, rid, f"the search did not finish ({type(e).__name__}): search again")
                conn.commit()
    return back(rid)


@app.post("/mailbox/poll")
def mailbox_poll():
    counts = mailbox.poll_once()
    with db.connect() as conn:
        db.audit(conn, None, operator(), "mailbox_checked")
        conn.commit()
    summary = ", ".join(f"{k} {v}" for k, v in counts.items()) or "no new emails"
    return RedirectResponse(f"/?polled={summary}", status_code=303)


@app.post("/requests/{rid}/resolve")
def resolve(rid: int, note: str = Form("")):
    with db.connect() as conn:
        automation.resolve(conn, rid, operator(), note)
    return back(rid)


@app.get("/requests/{rid}/report", response_class=HTMLResponse)
def report(request: Request, rid: int):
    """Plain record of one request: what was found, deleted, held until when, redacted, and left for a person."""
    with db.connect() as conn:
        if db.get_request(conn, rid) is None:
            raise HTTPException(404)
        rep = report_mod.build(conn, rid)
    return templates.TemplateResponse(request, "report.html", {"rep": rep, "req": rep["request"], "s": rep["sections"]})


@app.get("/requests/{rid}/report.md")
def report_md(rid: int):
    from fastapi.responses import PlainTextResponse
    with db.connect() as conn:
        if db.get_request(conn, rid) is None:
            raise HTTPException(404)
        text = report_mod.to_markdown(report_mod.build(conn, rid))
    return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="request-{rid}-report.md"'})


@app.post("/requests/{rid}/aliases")
def add_alias(rid: int, alias: str = Form(...), proof: str = Form("")):
    """A person confirms another address is the same individual, then the search runs again with it."""
    with db.connect() as conn:
        try:
            db.add_alias(conn, rid, alias, proof, operator())
            run_discovery(conn, rid, operator())
        except ValueError as e:
            return RedirectResponse(f"/requests/{rid}?error={e}", status_code=303)
    return RedirectResponse(f"/requests/{rid}", status_code=303)


def _chain(row) -> list:
    """The hops that led to a record, as plain lines: [{'text': ..., 'score': ...}]."""
    try:
        return json.loads(row["hops"]) if row["hops"] else []
    except ValueError:
        return []


@app.get("/requests/{rid}", response_class=HTMLResponse)
def request_detail(request: Request, rid: int, error: Optional[str] = None):
    with db.connect() as conn:
        req = db.get_request(conn, rid)
        if req is None:
            raise HTTPException(404)
        items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ? ORDER BY store, record_type", (rid,)).fetchall()
        guard = erasure.guard_status(conn, rid)
        tasks = ad_audiences.tasks(conn, rid)
        ve = erasure.verified_event(conn, rid)
        verified = ({"by": ve["actor"], "at": ve["at"][:16].replace("T", " "),
                     "method": (json.loads(ve["detail"]).get("method") if ve["detail"] else "")} if ve else None)
        searched = conn.execute("SELECT 1 FROM audit_events WHERE request_id = ? AND action = 'jump_ran' LIMIT 1", (rid,)).fetchone() is not None
        if searched and items and req["status"] == "discovered" and not conn.execute(
                "SELECT 1 FROM audit_events WHERE request_id = ? AND action = 'plan_shown' AND id > "
                "(SELECT MAX(id) FROM audit_events WHERE request_id = ? AND action = 'jump_ran')", (rid, rid)).fetchone():
            db.audit(conn, rid, operator(), "plan_shown", {"records": len(items)})   # once per search
            conn.commit()
        trail = audit_view.timeline(conn, rid)
        ticked = [it for it in items if it["include_item"]]
        exact_only = bool(ticked) and all(it["confidence"] != "low" and it["matched_on"] in ("email", "text", "association", "secondary_email")
                                           for it in ticked)
        hold_dates = sorted({it["hold_until"] for it in items if it["action"] == "hold" and it["hold_until"]})
        prior_holds = conn.execute(
            "SELECT h.store, h.pointer, h.hold_until, h.request_id FROM holds h JOIN requests r ON r.id = h.request_id "
            "WHERE lower(r.email) = lower(?) AND h.status = 'held' AND h.request_id != ? ORDER BY h.hold_until",
            (req["email"], rid)).fetchall() if req["email"] else []
        per_store = []
        counts = {}
        for it in items:
            counts.setdefault(it["store"], [0, 0])
            counts[it["store"]][0] += 1
            counts[it["store"]][1] += 1 if it["confidence"] == "low" else 0
        for c in ALL_CONNECTORS:
            n, low = counts.get(c.name, [0, 0])
            per_store.append({"name": c.name, "label": mode_label(c)["label"], "found": n, "possible": low})
    by_store = {c.name: c for c in ALL_CONNECTORS}

    def _lockable(r) -> bool:
        c = by_store.get(r["store"])
        try:
            return True if c is None else bool(c.can_lock(r["pointer"]))
        except Exception:
            return True
    from app.connectors.base import Connector as _Base

    def _moves(r) -> bool:   # cheap check for the page (no store calls): would a hold move this record into the vault?
        c = by_store.get(r["store"])
        return (r["action"] == "hold" and c is not None and getattr(c, "can_erase", False) and "#" not in r["pointer"]
                and type(c).can_vault is not _Base.can_vault
                and os.environ.get("ERASURE_DESK_HOLD_IN", "vault").strip().lower() != "store")
    items = [{**dict(r), "chain": _chain(r), "lockable": _lockable(r), "moves": _moves(r)} for r in items]
    contact_url = next((u for u in (_link(by_store, i) for i in items if i["record_type"] == "contact") if u), None)
    for i in items:
        i["ref"] = i["pointer"].split("/", 1)[-1].split("#")[0]
        i["link"] = _link(by_store, i)
        # calls, notes and the like have no page of their own: they are listed on the person's contact page
        i["via_contact"] = contact_url if i["store"] == "hubspot" and not i["link"] else None
        i["plain"] = wording.describe(i, STORE_NAMES.get(i["store"], i["store"].capitalize()))
        i["why"] = wording.why(i)
    reviewing = req["status"] == "discovered" and req["request_type"] == "erasure" and searched
    cannot_see = list(guard["notes"]) + [guard["notice"]] if searched else []
    return templates.TemplateResponse(request, "request.html", {
        "req": req, "items": items, "reviewing": reviewing, "cannot_see": cannot_see,
        "strong": [i for i in items if i["confidence"] != "low"], "possible": [i for i in items if i["confidence"] == "low"],
        "plan": _plan(items), "done": _done(items), "prior_holds": prior_holds, "holds_order": wording.ORDER, "searched_by": __import__("app.search_input", fromlist=["searched_by"]).searched_by(req), "trail": trail, "error": error, "operator": OPERATOR, "guard": guard, "tasks": tasks,
        "verified": verified, "searched": searched, "per_store": per_store,
        "remembered_approver": db.SIGNED_IN.get() or request.cookies.get("erasure_desk_approver", ""),
        "identity_suggestion": ("The requester's address matches every ticked record exactly" if exact_only else ""),
        "hold_dates": hold_dates,
        "erase_label": "Erase" + ("" if any(mode_label(c)["live"] for c in ALL_CONNECTORS) else " (mock)"),
        "stores_note": "; ".join(f"{c.name}: {mode_label(c)['label']}" for c in ALL_CONNECTORS)})


def _link(by_store, item):
    c = by_store.get(item["store"])
    try:
        return c.web_link(item["pointer"]) if c is not None else None
    except ValueError:
        return None


@app.get("/requests/{rid}/records/{item_id}", response_class=HTMLResponse)
def view_record(request: Request, rid: int, item_id: int):
    """One record as its store has it right now, read only, so a person can check it before erasing and see that it is
    gone after. Records kept under a lock are not shown (they are read only through a vault request)."""
    from app import details
    with db.connect() as conn:
        req = db.get_request(conn, rid)
        item = conn.execute("SELECT * FROM manifest_items WHERE id = ? AND request_id = ?", (item_id, rid)).fetchone()
        if req is None or item is None:
            raise HTTPException(404)
        c = {x.name: x for x in ALL_CONNECTORS}.get(item["store"])
        locked = conn.execute("SELECT hold_until FROM holds WHERE pointer = ? AND status = 'held' AND COALESCE(kept_in, 'store') "
                              "!= 'vault'", (item["pointer"],)).fetchone()
        rec, problem = None, ""
        if c is None:
            problem = "This system is not connected."
        elif not locked:
            try:
                rec = c.view(item["pointer"])
            except Exception as e:
                problem = f"It could not be read ({type(e).__name__}). Try again."
        fields = []
        for k, v in sorted((rec or {}).items()):
            if k in ("restricted", "active", "keep_until") or v in (None, "", [], {}, "0", "false"):
                continue
            # HubSpot's own bookkeeping (dozens of counters and ids) is left out; what people wrote is kept
            if ("analytics" in k or k.startswith("all_") or
                    (k.startswith("hs_") and not k.endswith(("body", "title", "subject", "_text", "timestamp", "emails")))):
                continue
            text = v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)
            if details.is_secret(k, text):
                text = "(hidden: looks like a password or key)"
            fields.append((k.replace("hs_", "").replace("_", " "), text[:600] + ("…" if len(text) > 600 else "")))
        db.audit(conn, rid, operator(), "record_viewed", {"pointer": item["pointer"], "found": rec is not None})
        conn.commit()
    plain = wording.describe(dict(item), STORE_NAMES.get(item["store"], item["store"].capitalize()))
    return templates.TemplateResponse(request, "record.html", {
        "req": req, "item": item, "plain": plain, "fields": fields, "found": rec is not None, "locked": locked,
        "problem": problem, "ref": item["pointer"].split(":", 1)[-1]})


@app.post("/requests/{rid}/tasks/{tid}")
def record_task(rid: int, tid: int, done_by: str = Form(""), note: str = Form(""), outcome: str = Form("done")):
    with db.connect() as conn:
        t = conn.execute("SELECT request_id FROM manual_tasks WHERE id = ?", (tid,)).fetchone()
        if t is None or t["request_id"] != rid:
            raise HTTPException(404)
        try:
            ad_audiences.complete(conn, tid, done_by, note, outcome)
        except ad_audiences.TaskError as e:
            return back(rid, str(e))
    return back(rid)


@app.post("/requests/{rid}/type")
def set_type(rid: int, request_type: str = Form(...)):
    if request_type not in ("access", "erasure"):
        raise HTTPException(400)
    with db.connect() as conn:
        req = db.get_request(conn, rid)
        if req is None:
            raise HTTPException(404)
        changed = req["request_type"] != request_type
        conn.execute("UPDATE requests SET request_type = ? WHERE id = ?", (request_type, rid))
        db.audit(conn, rid, operator(), "type_set", {"type": request_type})
        conn.commit()
        if (changed or not req["approved_hash"]) and req["status"] in ("received", "verified", "discovered"):
            run_discovery(conn, rid, operator())   # the plan depends on the type (show vs hold): search again at once
    return back(rid)


def _refused(conn, rid, step: str, why) -> None:
    db.audit(conn, rid, operator(), "step_refused", {"step": step, "why": str(why)[:240]})
    conn.commit()


def _step(rid, fn, *args):
    with db.connect() as conn:
        try:
            fn(conn, rid, *args)
        except erasure.StepError as e:
            _refused(conn, rid, fn.__name__.replace("_", " "), e)
            return back(rid, str(e))
    return back(rid)


@app.post("/requests/{rid}/verify")
def verify(rid: int, method: str = Form("")):
    return _step(rid, erasure.verify_identity, operator(), method)


@app.post("/requests/{rid}/discover")
def discover(rid: int):
    with db.connect() as conn:
        req = db.get_request(conn, rid)
        if req is None:
            raise HTTPException(404)
        try:
            run_discovery(conn, rid, operator())
        except Exception as e:
            db.flag(conn, rid, f"the search did not finish ({type(e).__name__}): search again")
            conn.commit()
            return back(rid, f"the search did not finish ({type(e).__name__}): try again")
    return back(rid)


@app.post("/requests/{rid}/approve")
async def approve(request: Request, rid: int):
    """The final human step. The page's press-and-hold button (or its checkbox alternative) confirms who and how many, so
    nothing is typed; the typed form still works. Approval is recorded first, then (for the hold button) the erase runs:
    it searches again and stops if anything changed. Ticked records only, approver different from the operator."""
    form = await request.form()
    try:
        include = [int(x) for x in form.getlist("include")]
    except ValueError:
        return back(rid, "tick the records to act on")
    with db.connect() as conn:
        req = db.get_request(conn, rid)
        if req is None:
            raise HTTPException(404)
        confirm = str(form.get("confirm", ""))
        if confirm in ("hold", "checkbox"):
            typed, count = req["email"], len(include)
        else:
            typed = str(form.get("typed_email", ""))
            try:
                count = int(form.get("confirm_count", ""))
            except ValueError:
                return back(rid, "tick the records to act on and confirm how many")
        approver = str(form.get("approver", "")).strip()
        method = str(form.get("identity_method", "")).strip()
        if method and not erasure.is_verified(conn, rid) and approver:
            try:   # the identity check sits next to the button: recorded as the approver's own, then approval goes on
                erasure.verify_identity(conn, rid, approver.lower(), method)
            except erasure.StepError:
                pass   # the approval below reports whatever is still missing
        try:
            erasure.approve(conn, rid, approver, OPERATOR, typed, include, count, reason=str(form.get("reason", "")),
                            ack_gaps=bool(form.get("ack_gaps")), second_approver=str(form.get("second_approver", "")),
                            confirmed_by=confirm or "typed")
        except erasure.StepError as e:
            return back(rid, str(e))
        err = None
        if form.get("then_erase"):
            try:
                erasure.erase(conn, rid, operator())
            except erasure.StepError as e:
                _refused(conn, rid, "erase", e)
                err = str(e)
    resp = back(rid, err)
    resp.set_cookie("erasure_desk_approver", approver, max_age=60 * 60 * 12, samesite="lax", httponly=True)   # remembered for the day
    return resp


@app.post("/requests/{rid}/erase")
def erase(rid: int):
    return _step(rid, erasure.erase, operator())


@app.post("/requests/{rid}/close")
def close(rid: int):
    return _step(rid, erasure.close, operator())


@app.get("/holds", response_class=HTMLResponse)
def holds_page(request: Request):
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM holds ORDER BY status, hold_until").fetchall()
    with db.connect() as conn2:
        soon = len(holds.due_soon(conn2))
    return templates.TemplateResponse(request, "holds.html", {"soon": soon, "holds": rows, "today": db.now()[:10],
                                                              "policy": retention_policy.POLICY})


@app.post("/holds/{hold_id}/freeze")
def holds_freeze(hold_id: int, reason: str = Form("")):
    with db.connect() as conn:
        try:
            holds.freeze(conn, hold_id, reason, operator())
        except ValueError as e:
            return RedirectResponse(f"/holds?error={e}", status_code=303)
    return RedirectResponse("/holds?ran=frozen", status_code=303)


@app.post("/holds/run-due")
def holds_run_due():
    with db.connect() as conn:
        counts = holds.run_due(conn)
        db.audit(conn, None, operator(), "holds_run", {"deleted": counts["deleted"], "by_hand": counts["manual"]})
        conn.commit()
    return RedirectResponse(f"/holds?ran=deleted {counts['deleted']}, manual {counts['manual']}", status_code=303)


@app.post("/holds/{hid}/extend")
def holds_extend(hid: int, until: str = Form(...), reason: str = Form("")):
    with db.connect() as conn:
        try:
            holds.extend(conn, hid, until, reason, operator())
        except ValueError as e:
            return RedirectResponse(f"/holds?error={e}", status_code=303)
    return RedirectResponse("/holds", status_code=303)


@app.post("/demo/reset")
def demo_reset():
    for c in ALL_CONNECTORS:
        if hasattr(c, "reset"):
            c.reset()
    with db.connect() as conn:
        db.audit(conn, None, operator(), "demo_reset")
        conn.commit()
    return RedirectResponse("/", status_code=303)


# ---------- audit trail ----------

def _audit_filters(request: Request) -> dict:
    # the person is chosen by a scrambled key, so no personal data is ever put in the address
    return {k: request.query_params.get(k, "").strip() for k in ("request", "person", "store", "action", "approver")}


@app.get("/audit", response_class=HTMLResponse)
def audit_page(request: Request):
    f = _audit_filters(request)
    with db.connect() as conn:
        entries, options, check = audit_view.rows(conn, **f), audit_view.choices(conn), db.check_audit_log(conn)
    try:
        page = max(1, int(request.query_params.get("page", 1)))
    except ValueError:
        page = 1
    per = 200
    from urllib.parse import urlencode
    view = "table" if request.query_params.get("view") == "table" else "story"
    with db.connect() as conn:
        waiting = audit_view.todo(conn)
        told = audit_view.stories(conn, entries) if view == "story" else []
    return templates.TemplateResponse(request, "audit.html", {
        "view": view, "todo": waiting, "stories": told,
        "entries": entries[(page - 1) * per:page * per], "total": len(entries), "page": page,
        "pages": max(1, -(-len(entries) // per)), "f": f, "options": options, "check": check,
        "query": urlencode({k: v for k, v in f.items() if v})})


@app.get("/audit.csv")
def audit_csv(request: Request):
    from fastapi.responses import PlainTextResponse
    with db.connect() as conn:
        entries = audit_view.rows(conn, **_audit_filters(request))
        text = audit_view.to_csv(conn, entries)
        db.audit(conn, None, operator(), "audit_exported", {"rows": len(entries)})
        conn.commit()
    return PlainTextResponse(text, media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="audit-trail-{db.now()[:10]}.csv"'})


# ---------- data map ----------

@app.get("/data-map", response_class=HTMLResponse)
def data_map_page(request: Request):
    live = {c.name for c in ALL_CONNECTORS}
    labels = {c.name: mode_label(c)["label"] for c in ALL_CONNECTORS}
    totals = {l: sum(st["counts"][l] for st in data_map.STORES) for l in "viu"}
    return templates.TemplateResponse(request, "data_map.html", {
        "stores": data_map.STORES, "decisions": data_map.DECISIONS, "live": live, "labels": labels, "groups": data_map.GROUPS,
        "fields": data_map.FIELDS, "totals": totals})


# ---------- scanners ----------

@app.get("/scans", response_class=HTMLResponse)
def scans(request: Request):
    with db.connect() as conn:
        latest = {}
        for kind in SCANNERS:
            row = conn.execute("SELECT * FROM scan_runs WHERE kind = ? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
            if row:
                latest[kind] = {"at": row["at"], "roots": json.loads(row["roots"]), "results": json.loads(row["results"])}
    return templates.TemplateResponse(request, "scans.html", {"latest": latest, "roots": repo_roots(),
                                                              "defaults": DEFAULT_REPOS})


@app.post("/scans/{kind}")
def run_scan(kind: str):
    if kind not in SCANNERS:
        raise HTTPException(404)
    roots = repo_roots()
    results = SCANNERS[kind](roots)
    with db.connect() as conn:
        conn.execute("INSERT INTO scan_runs (kind, roots, at, results) VALUES (?,?,?,?)",
                     (kind, json.dumps(roots), db.now(), json.dumps(results)))
        db.audit(conn, None, operator(), "scan_ran", {"kind": kind, "repos": len(roots)})
        conn.commit()
    return RedirectResponse(f"/scans#{kind}", status_code=303)


# --- Locked vault: held records are sealed; release needs a request and a higher authority ---------------------------
@app.get("/vault", response_class=HTMLResponse)
def vault_page(request: Request):
    with db.connect() as conn:
        vault.expire_due(conn)
        reqs = conn.execute("SELECT v.*, h.pointer, h.retention_class, h.request_id AS erasure_id FROM vault_requests v "
                            "JOIN holds h ON h.id = v.hold_id ORDER BY v.id DESC").fetchall()
        held = conn.execute("SELECT id, pointer, retention_class, hold_until FROM holds WHERE status = 'held' ORDER BY id").fetchall()
    return templates.TemplateResponse(request, "vault.html", {"reqs": reqs, "held": held, "max_hours": vault.MAX_HOURS,
        "has_approvers": bool(vault._roles("ERASURE_DESK_VAULT_APPROVERS"))})


@app.post("/vault/request")
def vault_request(hold_id: int = Form(...), requester: str = Form(...), legal_basis: str = Form(...),
                  scope: str = Form(...), hours: int = Form(24)):
    with db.connect() as conn:
        try:
            vault.request_access(conn, hold_id, requester, legal_basis, scope, hours)
        except vault.VaultError as e:
            return RedirectResponse(f"/vault?error={e}", status_code=303)
    return RedirectResponse("/vault?ok=request filed, waiting for a vault approver", status_code=303)


@app.post("/vault/{vid}/decide")
def vault_decide(vid: int, approver: str = Form(...), decision: str = Form(...), note: str = Form(""),
                 narrow_to: str = Form("")):
    with db.connect() as conn:
        try:
            vault.decide(conn, vid, approver, decision == "approve", note, narrow_to)
        except vault.VaultError as e:
            return RedirectResponse(f"/vault?error={e}", status_code=303)
    return RedirectResponse("/vault?ok=decision recorded", status_code=303)


@app.post("/vault/{vid}/read", response_class=HTMLResponse)
def vault_read(request: Request, vid: int, reader: str = Form(...)):
    from app.connectors import ALL_CONNECTORS
    with db.connect() as conn:
        try:
            result = vault.read(conn, vid, reader, {c.name: c for c in ALL_CONNECTORS})
        except vault.VaultError as e:
            return RedirectResponse(f"/vault?error={e}", status_code=303)
    return templates.TemplateResponse(request, "vault_read.html", {"vid": vid, "result": result})
