"""Ad platforms (LinkedIn, Meta, Google, OpenAI): the erasure steps a person does by hand, tracked here.

What is known (from the person who runs the ads, as relayed by harsh on 2026-12-21):
  * Ads run, or ran, on LinkedIn (about a month, still running), Meta, OpenAI (about 7 days, shut) and Google (about 10
    days, shut). Two campaigns on each: India and US.
  * They target high and medium ICP-fit ACCOUNTS (companies) chosen from Outrider's research, filtered by department and
    seniority above manager. The audiences are STATIC company lists, exported from HubSpot and uploaded once, never
    refreshed. An earlier campaign used a dynamic list synced to HubSpot (company or contact based: unknown).
  * No names, emails or phone numbers are held in the ad platforms; only aggregate clicks and per-company impressions.
  * There is no opt-out procedure, and nobody has asked for one.
So for a person's erasure the ad platforms should hold nothing personal. The desk keeps a light safeguard anyway, because
that is a statement about today, not a guarantee, and a contact-based list could exist (the old dynamic one, or a future
one):

  1. HubSpot source list. If any HubSpot list that feeds ads is contact-based, the person is taken off it during erase
     (held contacts stay in HubSpot, restricted, so this matters even when nothing is deleted). A store that cannot do
     this gets an open manual task. With company lists only, a person records "company lists only".
  2. One tracked task per platform. The usual answer is "company lists only": check whether the person's COMPANY is on
     an uploaded list (it is the company that is targeted; no person-level delete is needed) and that no list holds
     names, emails or phones. If a contact-based list is found, remove the person and record "done".
  3. An erasure request cannot be closed while any of these tasks is open. Each task records who, when and a short note
     (no email addresses in the note).

Separate from any one person: the uploaded company lists stay on each platform until deleted. The Google, OpenAI and Meta
campaigns are shut, so their lists can be deleted now; LinkedIn's when its campaign ends (see the data map).

What each platform allows (checked 2026-12-21; confirm before relying on it):
  Google    Customer Match lists: remove the person (Audience manager upload "remove", or the API's OfflineUserDataJob
            remove operation; jobs can take 6+ hours). Website remarketing lists built from the tag have NO per-person
            delete: membership only ends when the list's membership duration runs out (max 540 days). Record the
            duration in the note.
  LinkedIn  A contact-list (CSV) audience cannot be edited per person: re-upload the list without the person, or delete
            the audience. Streamed (DMP API) audiences can remove a person. LinkedIn deletes uploaded list data within
            30 days and unused audiences within 90. Company-list audiences hold no person.
  Meta      Customer-list custom audiences: remove the person (Ads Manager or DELETE /{audience_id}/users; it can also
            remove from every custom audience in the ad account). Website (pixel) audiences expire with their retention
            window (max 180 days).
  OpenAI    Not checked: how a list is removed or what it keeps is unknown. Ask the ad owner.
"""

from __future__ import annotations

import os

from app import db


def enabled() -> bool:
    """Closed for now (2026-12-21): the ad platforms hold company-level lists only, no names, emails or phones, so an
    erasure opens no ad tasks and nothing here blocks closing. Switch back on with ERASURE_DESK_AD_TASKS=1 if a
    contact-based list or person-level ad data is ever found."""
    return os.environ.get("ERASURE_DESK_AD_TASKS", "0").strip().lower() in ("1", "true", "on", "yes")


def _ad_keys() -> set:
    return set(PLATFORMS) | {SOURCE}

COMPANY_ONLY = ("Company-level lists only: the platform shows ads to companies (and a seniority filter), so it holds no "
                "personal data about this person. Check that the person's company is on an uploaded list, and that no "
                "list holds names, emails or phone numbers.")
PLATFORMS = {
    "google": ("Google Ads (campaign shut)", [
        COMPANY_ONLY,
        "If you find a Customer Match list built from contacts: Audience manager > Your data segments, remove the person "
        "(upload a remove file) and check the list size dropped. Record 'Done'.",
        "Website remarketing lists cannot remove one person: note each list's membership duration (max 540 days).",
    ]),
    "linkedin": ("LinkedIn Campaign Manager (campaign running)", [
        COMPANY_ONLY,
        "If you find a contact-list audience: Plan > Audiences, re-upload the list without the person or delete the "
        "audience. Streamed (API) audiences: confirm the person was removed. Record 'Done'.",
    ]),
    "meta": ("Meta Ads Manager (campaign shut)", [
        COMPANY_ONLY,
        "If you find a customer-list custom audience built from contacts: Ads Manager > Audiences, remove the person and "
        "check the size. Record 'Done'.",
        "Website (pixel) audiences expire with their retention window (max 180 days): note the window.",
    ]),
    "openai": ("OpenAI Ads (campaign shut)", [
        COMPANY_ONLY,
        "How OpenAI's ads manager removes a person from a list is not known. If a contact-based list exists, ask the ad "
        "owner how to remove them and record what was done.",
    ]),
}
SOURCE = "hubspot_source"
SOURCE_STEPS = ["Current ad lists are static company lists exported from HubSpot, so nothing here usually applies: record "
                "'Company lists only'.",
                "If any HubSpot list that feeds an ad platform is contact-based (the earlier dynamic list may have been), take "
                "the person's contact(s) off it (Marketing > Lists, filter by the person's record) and turn off ad sync on any "
                "held contact. Record 'Done'."]
# Other manual steps a connector can ask for during erase, tracked the same way (keyed by the connector's task name).
EXTRA = {
    "hubspot_optout": ("HubSpot: opt the held contact out of all email", [
        "HubSpot does not let an app set the email opt-out directly. Open the held contact (tagged 'Erasure Desk hold').",
        "Unsubscribe it from all email (contact record > Communication subscriptions > Opt out of all email), "
        "or switch on ERASURE_DESK_HUBSPOT_OPTOUT=api with the communication_preferences.write scope.",
    ]),
}
# done: removed from a contact-based list. company_lists_only: only company-level lists, nothing personal held.
# not_applicable: no campaign or account on that platform.
OUTCOMES = ("done", "company_lists_only", "not_applicable")
AUTO_ACTOR = "erasure-desk"
MIN_NOTE = 10



class TaskError(ValueError):
    pass


def _owned_pointers(items) -> dict:
    """Ticked, non-redact items per store: the person's own records, the ones whose list memberships matter."""
    out: dict[str, list] = {}
    for it in items:
        if it["include_item"] and it["action"] != "redact":
            out.setdefault(it["store"], []).append(it["pointer"])
    return out


def handle_sources(conn, rid: int, items, connectors: dict) -> dict:
    """Step 1, run during erase before the records are acted on. Takes the person off every ad-sync list in the stores
    that can do it, and opens the tracked tasks. Safe to run again (an erase that failed verification is re-run)."""
    owned = _owned_pointers(items)
    if not owned:
        return {}
    platforms_in: dict[str, str] = {p: "unknown" for p in PLATFORMS}
    source_done, source_note, removed = False, "", {}
    # Every store that holds ad-sync lists is checked, even if the person has no record there (then nothing is removed).
    supported = [c for c in connectors.values() if getattr(c, "audience_lists", None)]
    for c in supported:
        mine = owned.get(c.name, [])
        member = c.audience_lists(mine)                    # {platform: [list ids]} for these records, before removal
        for p in PLATFORMS:
            if platforms_in[p] != "yes":
                platforms_in[p] = "yes" if member.get(p) else "no"
        removed[c.name] = c.remove_from_audience_lists(mine)
    if supported:
        source_done = True
        n = sum(sum(v.values()) for v in removed.values())
        source_note = f"removed automatically from {n} ad-sync list membership(s)" if n else "was on no ad-sync list"
    prev = {r["platform"]: r for r in conn.execute("SELECT * FROM manual_tasks WHERE request_id = ?", (rid,))}
    if SOURCE not in prev:
        conn.execute("INSERT INTO manual_tasks (request_id, platform, title, in_source, status, created_at, done_by, done_at, note) "
                     "VALUES (?,?,?,?,?,?,?,?,?)",
                     (rid, SOURCE, "HubSpot: take the person off any contact-based ad list", None,
                      "done" if source_done else "open", db.now(),
                      AUTO_ACTOR if source_done else None, db.now() if source_done else None, source_note or None))
    elif source_done and prev[SOURCE]["status"] == "open":
        conn.execute("UPDATE manual_tasks SET status='done', done_by=?, done_at=?, note=? WHERE id=?",
                     (AUTO_ACTOR, db.now(), source_note, prev[SOURCE]["id"]))
    for p, (title, _) in PLATFORMS.items():
        if p not in prev:
            conn.execute("INSERT INTO manual_tasks (request_id, platform, title, in_source, status, created_at) VALUES (?,?,?,?,?,?)",
                         (rid, p, f"{title}: check for personal data in the audience", platforms_in[p], "open", db.now()))
        elif prev[p]["in_source"] == "unknown" and platforms_in[p] != "unknown":
            conn.execute("UPDATE manual_tasks SET in_source = ? WHERE id = ?", (platforms_in[p], prev[p]["id"]))
    db.audit(conn, rid, AUTO_ACTOR, "ad_audiences_prepared",
             {"source_removed": source_done, "memberships_removed": removed, "on_source_lists": platforms_in})
    return platforms_in


def add_extra(conn, rid: int, key: str) -> None:
    """Opens one of the EXTRA tasks for a request (once)."""
    title, _ = EXTRA[key]
    conn.execute("INSERT OR IGNORE INTO manual_tasks (request_id, platform, title, in_source, status, created_at) "
                 "VALUES (?,?,?,?,?,?)", (rid, key, title, None, "open", db.now()))
    db.audit(conn, rid, AUTO_ACTOR, "manual_task_opened", {"task": key})


def tasks(conn, rid: int) -> list[dict]:
    order = {SOURCE: 0, "google": 1, "linkedin": 2, "meta": 3}
    rows = [dict(r) for r in conn.execute("SELECT * FROM manual_tasks WHERE request_id = ?", (rid,))
            if enabled() or r["platform"] not in _ad_keys()]
    for r in rows:
        p = r["platform"]
        r["steps"] = SOURCE_STEPS if p == SOURCE else PLATFORMS[p][1] if p in PLATFORMS else EXTRA.get(p, ("", []))[1]
    return sorted(rows, key=lambda r: order.get(r["platform"], 9))


def open_count(conn, rid: int) -> int:
    """Open tasks that stop a request closing. Ad tasks count only while they are switched on (see enabled())."""
    return sum(1 for r in conn.execute("SELECT platform FROM manual_tasks WHERE request_id = ? AND status = 'open'", (rid,))
               if enabled() or r["platform"] not in _ad_keys())


def complete(conn, task_id: int, actor: str, note: str, outcome: str = "done") -> None:
    """A named person records that a task was done (or does not apply, e.g. Facets runs no ads on that platform)."""
    from app.erasure import RESERVED_APPROVERS
    t = conn.execute("SELECT * FROM manual_tasks WHERE id = ?", (task_id,)).fetchone()
    if t is None:
        raise TaskError("no such task")
    if t["status"] != "open":
        raise TaskError("this task is already recorded")
    if outcome not in OUTCOMES:
        raise TaskError("outcome must be one of: " + ", ".join(OUTCOMES))
    actor = (actor or "").strip().lower()
    if not actor or actor in RESERVED_APPROVERS or actor == AUTO_ACTOR:
        raise TaskError("say who did it: a named person")
    note = (note or "").strip()
    if len(note) < MIN_NOTE:
        raise TaskError(f"write at least {MIN_NOTE} characters on what was done (which audiences, list duration)")
    if "@" in note:
        raise TaskError("leave email addresses out of the note: it is kept with the request")
    if t["platform"] in PLATFORMS and outcome == "done":   # removing a person from a contact list: source list first
        src = conn.execute("SELECT status FROM manual_tasks WHERE request_id = ? AND platform = ?",
                           (t["request_id"], SOURCE)).fetchone()
        if src is not None and src["status"] == "open":
            raise TaskError("take the person off the HubSpot source lists first, or the next sync adds them back")
    conn.execute("UPDATE manual_tasks SET status = ?, done_by = ?, done_at = ?, note = ? WHERE id = ?",
                 (outcome, actor, db.now(), note[:300], task_id))
    db.audit(conn, t["request_id"], actor, "manual_task_recorded", {"platform": t["platform"], "outcome": outcome})
    conn.commit()
