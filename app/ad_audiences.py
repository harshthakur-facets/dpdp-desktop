"""Ad platforms (Google, LinkedIn, Meta): the erasure steps a person does by hand, tracked here.

Why manual: Facets has no reviewed connector to any ad account yet, and who runs the ads is still to be confirmed. Until
then the desk does the one part it can reach and tracks the rest:

  1. Source list first. Ad audiences are refreshed from HubSpot lists. If the person stays on a synced list, the next
     sync puts them straight back. So the person's contacts are taken off every ad-sync list in HubSpot during erase
     (held contacts stay in HubSpot, restricted, so this matters even though they are not deleted). A store that cannot
     do this gets an open manual task for it instead.
  2. One tracked task per platform: refresh or delete the audience there. A platform task cannot be marked done while
     the source step is open.
  3. An erasure request cannot be closed while any of these tasks is open. Each finished task records who did it, when,
     and a short note of what was done (no email addresses in the note).

What each platform allows (checked 2026-12-21; confirm before relying on it):
  Google    Customer Match lists: remove the person (Audience manager upload "remove", or the API's OfflineUserDataJob
            remove operation; jobs can take 6+ hours). Website remarketing lists built from the tag have NO per-person
            delete: membership only ends when the list's membership duration runs out (max 540 days). Record the
            duration in the note.
  LinkedIn  A contact-list (CSV) audience cannot be edited per person: re-upload the list without the person, or delete
            the audience. Streamed (DMP API) audiences can remove a person. LinkedIn deletes uploaded list data within
            30 days and unused audiences within 90.
  Meta      Customer-list custom audiences: remove the person (Ads Manager or DELETE /{audience_id}/users; it can also
            remove from every custom audience in the ad account). Website (pixel) audiences expire with their retention
            window (max 180 days).
"""

from __future__ import annotations

from app import db

PLATFORMS = {
    "google": ("Google Ads", [
        "Open Google Ads > Tools > Audience manager > Your data segments.",
        "For each Customer Match list fed from HubSpot: remove the person (upload a remove file, or let the next HubSpot "
        "sync run now that they are off the source list, and check the list size dropped).",
        "Website remarketing lists cannot remove one person: note each list's membership duration (max 540 days) in the note.",
    ]),
    "linkedin": ("LinkedIn Campaign Manager", [
        "Open Campaign Manager > Plan > Audiences.",
        "For each contact-list audience: re-upload the list without the person (or let the HubSpot sync refresh it), or "
        "delete the audience if it is no longer used.",
        "Streamed (API) audiences: confirm the person was removed. Note which audiences were checked.",
    ]),
    "meta": ("Meta Ads Manager", [
        "Open Ads Manager > Audiences.",
        "For each customer-list custom audience: remove the person (or let the HubSpot sync refresh it), and check the size.",
        "Website (pixel) audiences expire with their retention window (max 180 days): note the window.",
    ]),
}
SOURCE = "hubspot_source"
SOURCE_STEPS = ["In HubSpot, take the person's contact(s) off every list that syncs to an ad platform "
                "(Marketing > Lists, filter by the person's record), and turn off ad sync on any held contact."]
# Other manual steps a connector can ask for during erase, tracked the same way (keyed by the connector's task name).
EXTRA = {
    "hubspot_optout": ("HubSpot: opt the held contact out of all email", [
        "HubSpot does not let an app set the email opt-out directly. Open the held contact (tagged 'Erasure Desk hold').",
        "Unsubscribe it from all email (contact record > Communication subscriptions > Opt out of all email), "
        "or switch on ERASURE_DESK_HUBSPOT_OPTOUT=api with the communication_preferences.write scope.",
    ]),
}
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
                     (rid, SOURCE, "HubSpot: take the person off ad-sync lists", None,
                      "done" if source_done else "open", db.now(),
                      AUTO_ACTOR if source_done else None, db.now() if source_done else None, source_note or None))
    elif source_done and prev[SOURCE]["status"] == "open":
        conn.execute("UPDATE manual_tasks SET status='done', done_by=?, done_at=?, note=? WHERE id=?",
                     (AUTO_ACTOR, db.now(), source_note, prev[SOURCE]["id"]))
    for p, (title, _) in PLATFORMS.items():
        if p not in prev:
            conn.execute("INSERT INTO manual_tasks (request_id, platform, title, in_source, status, created_at) VALUES (?,?,?,?,?,?)",
                         (rid, p, f"{title}: refresh or delete the audience", platforms_in[p], "open", db.now()))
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
    rows = [dict(r) for r in conn.execute("SELECT * FROM manual_tasks WHERE request_id = ?", (rid,))]
    for r in rows:
        p = r["platform"]
        r["steps"] = SOURCE_STEPS if p == SOURCE else PLATFORMS[p][1] if p in PLATFORMS else EXTRA.get(p, ("", []))[1]
    return sorted(rows, key=lambda r: order.get(r["platform"], 9))


def open_count(conn, rid: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM manual_tasks WHERE request_id = ? AND status = 'open'", (rid,)).fetchone()[0]


def complete(conn, task_id: int, actor: str, note: str, outcome: str = "done") -> None:
    """A named person records that a task was done (or does not apply, e.g. Facets runs no ads on that platform)."""
    from app.erasure import RESERVED_APPROVERS
    t = conn.execute("SELECT * FROM manual_tasks WHERE id = ?", (task_id,)).fetchone()
    if t is None:
        raise TaskError("no such task")
    if t["status"] != "open":
        raise TaskError("this task is already recorded")
    if outcome not in ("done", "not_applicable"):
        raise TaskError("outcome must be 'done' or 'not_applicable'")
    actor = (actor or "").strip().lower()
    if not actor or actor in RESERVED_APPROVERS or actor == AUTO_ACTOR:
        raise TaskError("say who did it: a named person")
    note = (note or "").strip()
    if len(note) < MIN_NOTE:
        raise TaskError(f"write at least {MIN_NOTE} characters on what was done (which audiences, list duration)")
    if "@" in note:
        raise TaskError("leave email addresses out of the note: it is kept with the request")
    if t["platform"] in PLATFORMS:
        src = conn.execute("SELECT status FROM manual_tasks WHERE request_id = ? AND platform = ?",
                           (t["request_id"], SOURCE)).fetchone()
        if src is not None and src["status"] == "open":
            raise TaskError("take the person off the HubSpot source lists first, or the next sync adds them back")
    conn.execute("UPDATE manual_tasks SET status = ?, done_by = ?, done_at = ?, note = ? WHERE id = ?",
                 (outcome, actor, db.now(), note[:300], task_id))
    db.audit(conn, t["request_id"], actor, "manual_task_recorded", {"platform": t["platform"], "outcome": outcome})
    conn.commit()
