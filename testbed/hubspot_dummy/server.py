"""The dummy HubSpot server: state, rules and routes.

What it models (each one is something the real connector depends on):
  * Bearer tokens tied to a portal (account) id and a set of private-app scopes; 401 for a bad token, 403 MISSING_SCOPES
    when the token lacks the scope, with HubSpot's error body (status, message, category, correlationId, errors/context).
  * CRM v3 objects: contacts, companies, deals, notes, calls, emails, meetings, tasks. GET / PATCH / DELETE (archive),
    batch/read (at most 100 ids, 207 with errors for missing ids), search, contacts/gdpr-delete (permanent).
  * Search: filterGroups are OR-ed, filters inside a group AND-ed; at most 5 groups, 6 filters a group, 18 in total;
    limit at most 200; paging by an opaque "after" cursor; 10,000 results at most; archived records never appear;
    operators EQ, NEQ, IN, NOT_IN, CONTAINS_TOKEN, NOT_CONTAINS_TOKEN, HAS_PROPERTY, NOT_HAS_PROPERTY, GT/GTE/LT/LTE.
    Text is matched token by token (HubSpot tokenises), see Tokeniser below.
  * Properties: only properties that exist can be written (400 PROPERTY_DOESNT_EXIST otherwise, as HubSpot does);
    custom ones are created with POST /crm/v3/properties/{type} (409 if it already exists).
    Reads return what was asked for plus hs_object_id, createdate and lastmodifieddate (as HubSpot does).
  * Archive (DELETE) puts the record in a recycling bin: gone from search, still readable with ?archived=true.
    GDPR delete removes the contact for good, drops its associations and blocklists its email.
  * v4 associations: GET /crm/v4/objects/{type}/{id}/associations/{toType}, limit at most 500, paged.
  * Rate limits: per token, a rolling 10-second burst (100 by default, HubSpot's Free/Starter private-app figure)
    with X-HubSpot-RateLimit-* headers, and search at 5 requests a second per account with no such headers.
    429 answers carry no Retry-After header unless asked (HubSpot's usually do not).
  * Chaos: a fraction of answers can be turned into 429 or 502 on purpose, from a fixed seed so runs repeat.
  * stale_search lists deleted records in search (index lag); reject_filters answers 400 to CONTAINS_TOKEN on those properties (default: email bodies, as real HubSpot does).
  * Batch archive and batch update (100 ids a call). `unreadable` types answer 403 MISSING_SCOPES to every call.
  * Read-only properties (system, calculated, hs_email_optout) answer 400 READ_ONLY_VALUE, as HubSpot does. Addresses are
    stored in lower case. POST /communication-preferences/v4/statuses/{email}/unsubscribe-all?channel=EMAIL opts out.
  * GET /crm/v3/properties/{type}: every property with its read-only flag (used to cut a held copy down to a whitelist).
  * GET /account-info/v3/details with the portal id, used by the connector's "is this really the sandbox" check.
  * /__dummy/... control routes (no auth, local only): request log, state, reset.
"""

from __future__ import annotations

import copy
import functools
import json
import random
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

OBJECT_TYPES = ("contacts", "companies", "deals", "notes", "calls", "emails", "meetings", "tasks")
ACTIVITY_TYPES = ("notes", "calls", "emails", "meetings", "tasks")

# The default (HubSpot-defined) properties the dummy knows for each type. Writing any other name needs it created first.
BUILTIN_PROPS = {
    "contacts": {"email", "firstname", "lastname", "phone", "mobilephone", "jobtitle", "company", "city", "state", "country",
                 "website", "lifecyclestage", "hs_email_optout", "hs_additional_emails", "hs_marketable_status",
                 "hs_linkedin_url", "hubspot_owner_id", "hs_searchable_calculated_phone_number"},
    "companies": {"name", "domain", "city", "country", "industry", "phone", "hubspot_owner_id"},
    "deals": {"dealname", "amount", "dealstage", "pipeline", "closedate", "hubspot_owner_id"},
    "notes": {"hs_note_body", "hs_timestamp", "hubspot_owner_id", "hs_attachment_ids"},
    "calls": {"hs_call_body", "hs_call_title", "hs_call_to_number", "hs_call_from_number", "hs_call_duration",
              "hs_call_recording_url", "hs_timestamp", "hubspot_owner_id"},
    "emails": {"hs_email_subject", "hs_email_text", "hs_email_html", "hs_email_headers", "hs_email_direction",
               "hs_timestamp", "hubspot_owner_id"},
    "meetings": {"hs_meeting_title", "hs_meeting_body", "hs_meeting_start_time", "hs_meeting_end_time",
                 "hs_internal_meeting_notes", "hs_timestamp", "hubspot_owner_id"},
    "tasks": {"hs_task_subject", "hs_task_body", "hs_task_status", "hs_task_priority", "hs_timestamp", "hubspot_owner_id"},
}
SYSTEM_PROPS = {"hs_object_id", "createdate", "lastmodifieddate", "hs_lastmodifieddate", "hs_createdate"}
# hs_email_optout is set by HubSpot from the person's subscription status; writing it answers 400 "read only property"
# (seen on a real developer test account, 21 Dec 2026). Opt-outs go through the communication preferences API instead.
READ_ONLY_PROPS = SYSTEM_PROPS | {"hs_searchable_calculated_phone_number", "hs_email_optout"}
LOWERCASED_PROPS = {"email", "hs_additional_emails"}  # real HubSpot stores addresses in lower case
OPTOUT_SCOPES = ["communication_preferences.write", "communication_preferences.statuses.batch.write"]
DEFAULT_RETURNED = {"contacts": ["email", "firstname", "lastname"], "companies": ["name", "domain"],
                    "deals": ["dealname", "amount", "dealstage"], "notes": [], "calls": [], "emails": [], "meetings": [],
                    "tasks": []}


def _scope(otype: str, kind: str) -> list[str]:
    """Scopes that are each enough for a call (HubSpot lists them as alternatives). Activities accept the contacts scope,
    which is what HubSpot's reference lists and what private apps can usually get (granular activity scopes are gated)."""
    if otype in ACTIVITY_TYPES:
        return [f"crm.objects.{otype}.{kind}", f"crm.objects.contacts.{kind}"]
    return [f"crm.objects.{otype}.{kind}"]


# The scopes a private app for the Erasure Desk would ask for. See README "Scopes to ask HubSpot for".
READ_SCOPES = {"crm.objects.contacts.read", "crm.objects.companies.read", "crm.objects.deals.read"}
WRITE_SCOPES = {"crm.objects.contacts.write", "crm.schemas.contacts.write"}

TOKENS = {  # token -> (portal id, scopes). All invented.
    "dummy-sandbox-full": (90000001, READ_SCOPES | WRITE_SCOPES),
    "dummy-sandbox-optout": (90000001, READ_SCOPES | WRITE_SCOPES | {"communication_preferences.write"}),
    "dummy-sandbox-readonly": (90000001, READ_SCOPES),
    "dummy-production": (12345678, READ_SCOPES | WRITE_SCOPES),  # a "different account": writes must be refused by the app
}


def _store(name: str, value):
    if value is None:
        return None
    return str(value).lower() if name in LOWERCASED_PROPS else str(value)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


class Tokeniser:
    """How CONTAINS_TOKEN sees text. HubSpot does not publish its tokeniser.
    'words' (default): splits on spaces and on punctuation that does not occur inside an email address, so a full
    address is one token. 'strict': also splits on '@' and '.', the pessimistic case where searching a note body for a
    full email address finds nothing (searching its pieces, asha AND rao AND example AND com, still does).
    Run the end-to-end check under both to see the difference."""

    def __init__(self, mode: str = "words"):
        if mode not in ("words", "strict"):
            raise ValueError("tokeniser mode must be 'words' or 'strict'")
        self.mode = mode

    def tokens(self, text: str) -> list[str]:
        text = re.sub(r"<[^>]+>", " ", str(text or ""))  # note bodies are HTML; tags are not words
        text = text.lower()
        if self.mode == "strict":
            return [t for t in re.split(r"[^a-z0-9]+", text) if t]
        return [t.strip(".-_") for t in re.findall(r"[a-z0-9@._+\-]+", text) if t.strip(".-_")]

    def matches(self, text: str, needle: str) -> bool:
        want = [needle.lower().strip()]  # the searched value is one token; in 'strict' text an address never is one
        have = self.tokens(text)
        if not want:
            return False
        for w in want:
            if "*" in w:
                rx = re.compile("^" + re.escape(w).replace(r"\*", ".*") + "$")
                if not any(rx.match(t) for t in have):
                    return False
            elif w not in have:
                return False
        return True


class ApiError(Exception):
    def __init__(self, status: int, category: str, message: str, context: Optional[dict] = None, headers=None):
        self.status, self.category, self.message, self.context, self.headers = status, category, message, context, headers or {}


class DummyHubSpot:
    def __init__(self, seed=None, burst_limit: int = 100, search_per_second: int = 5, chaos: float = 0.0,
                 chaos_seed: int = 7, send_retry_after: bool = False, tokeniser: str = "words",
                 tokens: Optional[dict] = None, clock=time.monotonic, unreadable: tuple = (),
                 stale_search: bool = False, reject_filters: tuple = ("hs_email_text", "hs_email_html")):
        self.lock = threading.RLock()
        self.burst_limit, self.search_per_second = burst_limit, search_per_second
        self.chaos, self.send_retry_after = chaos, send_retry_after
        self.rng = random.Random(chaos_seed)
        self.tok = Tokeniser(tokeniser)
        self.tokens = dict(tokens or TOKENS)
        self.clock = clock
        self.stale_search = stale_search   # the search index still lists deleted records (seen for 10+ minutes on a real account)
        self.reject_filters = set(reject_filters)   # property names whose filters answer 400, as HubSpot does for some text properties
        self.unreadable = set(unreadable)   # object types the token may not read at all (as a missing granular scope does)
        self._seed = seed
        self.reset()

    # --- state ------------------------------------------------------------------------------------------------------
    def reset(self) -> None:
        with self.lock:
            from testbed.hubspot_dummy.seed import build
            self.objects: dict[str, dict[str, dict]] = {t: {} for t in OBJECT_TYPES}
            self.assoc: dict[tuple[str, str], set] = {}  # (type, id) -> {(toType, toId)}
            self.custom_props: dict[str, set] = {t: set() for t in OBJECT_TYPES}
            self.blocklist: set[str] = set()
            self.optouts: set[str] = set()
            self.gdpr_deleted: list[str] = []
            self.ghosts: dict[str, list] = {t: [] for t in OBJECT_TYPES}   # permanently deleted, still in a stale search index
            self.log: list[dict] = []
            self.hits: dict[str, deque] = {}
            self.search_hits: dict[int, deque] = {}
            self.throttled = 0
            self._next_id = 5000
            (self._seed or build)(self)

    def new_id(self) -> str:
        self._next_id += 1
        return str(self._next_id)

    def add(self, otype: str, props: dict, oid: Optional[str] = None, created: Optional[str] = None) -> str:
        oid = oid or self.new_id()
        created = created or _now_iso()
        unknown = set(props) - self.known_props(otype)
        if unknown:
            raise ValueError(f"seed uses unknown {otype} properties {sorted(unknown)}")
        self.objects[otype][oid] = {"id": oid, "properties": {k: _store(k, v) for k, v in props.items()},
                                    "createdAt": created, "updatedAt": created, "archived": False}
        return oid

    def link(self, a_type: str, a_id: str, b_type: str, b_id: str) -> None:
        self.assoc.setdefault((a_type, a_id), set()).add((b_type, b_id))
        self.assoc.setdefault((b_type, b_id), set()).add((a_type, a_id))

    def known_props(self, otype: str) -> set:
        return BUILTIN_PROPS[otype] | self.custom_props[otype]

    def computed(self, otype: str, rec: dict) -> dict:
        p = dict(rec["properties"])
        p["hs_object_id"] = rec["id"]
        p["createdate"] = rec["createdAt"]
        p["lastmodifieddate" if otype == "contacts" else "hs_lastmodifieddate"] = rec["updatedAt"]
        if otype == "contacts":  # HubSpot keeps a digits-only, no-country-code copy of the phone numbers for search
            p["hs_searchable_calculated_phone_number"] = " ".join(
                _digits(p.get(k) or "")[-10:] for k in ("phone", "mobilephone") if _digits(p.get(k) or "")) or None
        return p

    def shape(self, otype: str, rec: dict, wanted: Optional[list]) -> dict:
        allp = self.computed(otype, rec)
        names = list(wanted) if wanted else DEFAULT_RETURNED[otype]
        names = [n for n in names if n in allp or n in self.known_props(otype) or n in SYSTEM_PROPS]
        names += [n for n in ("createdate", "hs_object_id", "lastmodifieddate" if otype == "contacts" else "hs_lastmodifieddate")
                  if n not in names]
        out = {"id": rec["id"], "properties": {n: allp.get(n) for n in names}, "createdAt": rec["createdAt"],
               "updatedAt": rec["updatedAt"], "archived": rec["archived"]}
        if rec["archived"]:
            out["archivedAt"] = rec.get("archivedAt")
        return out

    # --- checks -----------------------------------------------------------------------------------------------------
    def auth(self, request: Request) -> tuple[str, int, set]:
        h = request.headers.get("authorization", "")
        if not h.lower().startswith("bearer ") or h[7:].strip() not in self.tokens:
            raise ApiError(401, "INVALID_AUTHENTICATION",
                           "Authentication credentials not found. This API supports OAuth 2.0 authentication and you can "
                           "find more details at https://developers.hubspot.com/docs/methods/auth/oauth-overview")
        token = h[7:].strip()
        portal, scopes = self.tokens[token]
        return token, portal, set(scopes)

    def need(self, scopes: set, any_of: list[str]) -> None:
        if not scopes & set(any_of):
            raise ApiError(403, "MISSING_SCOPES", "This app hasn't been granted all required scopes to make this call. "
                           "Read more about required scopes here: https://developers.hubspot.com/scopes.",
                           {"requiredGranularScopes": any_of})

    def rate(self, token: str, portal: int, is_search: bool) -> dict:
        now = self.clock()
        q = self.hits.setdefault(token, deque())
        while q and now - q[0] >= 10:
            q.popleft()
        headers = {"X-HubSpot-RateLimit-Max": str(self.burst_limit), "X-HubSpot-RateLimit-Interval-Milliseconds": "10000"}
        if len(q) >= self.burst_limit:
            self.throttled += 1
            raise ApiError(429, "RATE_LIMITS", "You have reached your ten_secondly_rolling limit.",
                           headers={**headers, "X-HubSpot-RateLimit-Remaining": "0", **self._retry(10 - (now - q[0]))},
                           context={"policyName": ["TEN_SECONDLY_ROLLING"]})
        if is_search:
            sq = self.search_hits.setdefault(portal, deque())
            while sq and now - sq[0] >= 1:
                sq.popleft()
            if len(sq) >= self.search_per_second:
                self.throttled += 1
                raise ApiError(429, "RATE_LIMITS", "You have reached your secondly limit.", headers=self._retry(1 - (now - sq[0])),
                               context={"policyName": ["SECONDLY"]})
            sq.append(now)
            headers = {}  # search answers do not carry the standard rate-limit headers
        q.append(now)
        if headers:
            headers["X-HubSpot-RateLimit-Remaining"] = str(self.burst_limit - len(q))
        return headers

    def _retry(self, seconds: float) -> dict:
        return {"Retry-After": str(max(1, int(seconds + 0.999)))} if self.send_retry_after else {}

    def maybe_chaos(self) -> None:
        if self.chaos and self.rng.random() < self.chaos:
            if self.rng.random() < 0.5:
                self.throttled += 1
                raise ApiError(429, "RATE_LIMITS", "You have reached your secondly limit.", context={"policyName": ["SECONDLY"]})
            raise ApiError(502, "BAD_GATEWAY", "Bad gateway (injected by the dummy)")

    def get_live(self, otype: str, oid: str, archived: bool = False) -> dict:
        rec = self.objects.get(otype, {}).get(str(oid))
        if rec is None or rec["archived"] != archived:
            raise ApiError(404, "OBJECT_NOT_FOUND", "resource not found")
        return rec

    def check_writable(self, otype: str, props: dict) -> None:
        ro = [k for k in props if k in READ_ONLY_PROPS]
        if ro:
            raise ApiError(400, "VALIDATION_ERROR", "Property values were not valid: " + ", ".join(
                f'{{"isValid":false,"message":"\\"{k}\\" is a read only property; its value cannot be set.","error":"READ_ONLY_VALUE","name":"{k}"}}'
                for k in ro))
        bad = [k for k in props if k not in self.known_props(otype)]
        if bad:
            raise ApiError(400, "VALIDATION_ERROR", "Property values were not valid: " + ", ".join(
                f'{{"isValid":false,"message":"Property \\"{k}\\" does not exist","error":"PROPERTY_DOESNT_EXIST","name":"{k}"}}'
                for k in bad))

    # --- search -----------------------------------------------------------------------------------------------------
    def search(self, otype: str, body: dict) -> dict:
        groups = body.get("filterGroups") or []
        limit = body.get("limit", 10)
        if not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ApiError(400, "VALIDATION_ERROR", "limit must be between 1 and 200")
        if len(groups) > 5 or any(len(g.get("filters", [])) > 6 for g in groups) or sum(len(g.get("filters", [])) for g in groups) > 18:
            raise ApiError(400, "VALIDATION_ERROR", "Too many filters: at most 5 filterGroups, 6 filters each, 18 in total")
        for g in groups:
            for f in g.get("filters", []):
                if f.get("propertyName") in self.reject_filters and f.get("operator") == "CONTAINS_TOKEN":
                    raise ApiError(400, "VALIDATION_ERROR", f"Cannot filter on property '{f.get('propertyName')}' with operator "
                                   f"{f.get('operator')}")
                if f.get("propertyName") not in self.known_props(otype) | SYSTEM_PROPS:
                    raise ApiError(400, "VALIDATION_ERROR", f"There was a problem with the request: property "
                                   f"{f.get('propertyName')!r} does not exist")
        start = int(body.get("after") or 0)
        if start + limit > 10000:
            raise ApiError(400, "VALIDATION_ERROR", "Search results are limited to 10,000; page further with filters")
        rows = []
        pool = list(self.objects[otype].values()) + (self.ghosts[otype] if self.stale_search else [])
        for rec in sorted(pool, key=lambda r: int(r["id"])):
            if rec["archived"] and not self.stale_search:
                continue
            p = self.computed(otype, rec)
            if not groups or any(all(self._match(p.get(f["propertyName"]), f) for f in g.get("filters", [])) for g in groups):
                rows.append(rec)
        page = rows[start:start + limit]
        out = {"total": len(rows), "results": [self.shape(otype, r, body.get("properties")) for r in page]}
        if start + limit < len(rows):
            nxt = str(start + limit)
            out["paging"] = {"next": {"after": nxt, "link": f"?after={nxt}"}}
        return out

    def _match(self, value, f: dict) -> bool:
        op, want = f.get("operator", "EQ"), f.get("value")
        v = None if value is None else str(value)
        if op == "HAS_PROPERTY":
            return bool(v)
        if op == "NOT_HAS_PROPERTY":
            return not v
        if op in ("EQ", "NEQ"):
            same = v is not None and want is not None and v.lower() == str(want).lower()
            return same if op == "EQ" else not same
        if op in ("IN", "NOT_IN"):
            inside = v is not None and v.lower() in [str(x).lower() for x in f.get("values", [])]
            return inside if op == "IN" else not inside
        if op in ("CONTAINS_TOKEN", "NOT_CONTAINS_TOKEN"):
            hit = v is not None and want is not None and self.tok.matches(v, str(want))
            return hit if op == "CONTAINS_TOKEN" else not hit
        if op in ("GT", "GTE", "LT", "LTE"):
            if v is None:
                return False
            a, b = (float(v), float(want)) if re.fullmatch(r"-?\d+(\.\d+)?", v) and re.fullmatch(r"-?\d+(\.\d+)?", str(want)) else (v, str(want))
            return {"GT": a > b, "GTE": a >= b, "LT": a < b, "LTE": a <= b}[op]
        raise ApiError(400, "VALIDATION_ERROR", f"Unsupported operator {op}")

    # --- deletes ----------------------------------------------------------------------------------------------------
    def archive(self, otype: str, oid: str) -> None:
        rec = self.get_live(otype, oid)
        rec["archived"], rec["archivedAt"] = True, _now_iso()
        for other in self.assoc.pop((otype, oid), set()):
            self.assoc.get(other, set()).discard((otype, oid))

    def gdpr_delete(self, body: dict) -> None:
        if "objectId" not in body:
            raise ApiError(400, "VALIDATION_ERROR", "objectId is required")
        key = str(body["objectId"])
        if body.get("idProperty") == "email":
            match = [r for r in self.objects["contacts"].values() if (r["properties"].get("email") or "").lower() == key.lower()]
            if not match:
                self.blocklist.add(key.lower())  # HubSpot: an unknown address is blocklisted
                return
            key = match[0]["id"]
        rec = self.objects["contacts"].get(key)
        if rec is None:
            raise ApiError(404, "OBJECT_NOT_FOUND", "resource not found")
        email = (rec["properties"].get("email") or "").lower()
        if email:
            self.blocklist.add(email)
        # What happens to activities follows HubSpot's help page "Understand restorable and permanent contact deletions"
        # (read 21 Dec 2026), taken pessimistically: notes, emails and meetings that hang only off this contact are
        # deleted; calls and tasks stay, without the contact association; anything also on a company or deal stays there.
        for other in self.assoc.pop(("contacts", key), set()):
            links = self.assoc.get(other, set())
            links.discard(("contacts", key))
            otype, oid = other
            if otype in ("notes", "emails", "meetings") and not links:
                self.objects[otype].pop(oid, None)
                self.assoc.pop(other, None)
        self.ghosts["contacts"].append(copy.deepcopy(rec))
        del self.objects["contacts"][key]  # gone for good, also from the recycling bin
        self.gdpr_deleted.append(key)

    def snapshot(self) -> dict:
        with self.lock:
            return {"objects": copy.deepcopy(self.objects), "blocklist": sorted(self.blocklist),
                    "gdpr_deleted": list(self.gdpr_deleted),
                    "custom_props": {k: sorted(v) for k, v in self.custom_props.items()}, "throttled": self.throttled}


def make_app(hs: Optional[DummyHubSpot] = None) -> FastAPI:
    hs = hs or DummyHubSpot()
    app = FastAPI(title="Dummy HubSpot (invented data)", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hs = hs

    def err(e: ApiError) -> JSONResponse:
        body = {"status": "error", "message": e.message, "correlationId": str(uuid.uuid4()), "category": e.category}
        if e.context:
            body["errors"] = [{"message": e.message, "context": e.context}]
            body["context"] = e.context
        return JSONResponse(body, status_code=e.status, headers=e.headers)

    @app.middleware("http")
    async def gate(request: Request, call_next):
        if request.url.path.startswith("/__dummy/"):
            return await call_next(request)
        raw = await request.body()
        entry = {"method": request.method, "path": request.url.path, "query": dict(request.query_params),
                 "auth": request.headers.get("authorization", "")[:7], "body": raw.decode("utf-8", "replace")[:4000]}
        with hs.lock:
            hs.log.append(entry)
            try:
                token, portal, scopes = hs.auth(request)
                hs.maybe_chaos()
                headers = hs.rate(token, portal, request.url.path.endswith("/search"))
            except ApiError as e:
                entry["status"] = e.status
                return err(e)
        request.state.scopes, request.state.portal = scopes, portal
        resp = await call_next(request)
        entry["status"] = resp.status_code
        for k, v in headers.items():
            resp.headers[k] = v
        return resp

    async def body_of(request: Request) -> dict:
        raw = await request.body()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise ApiError(400, "VALIDATION_ERROR", "Invalid input JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "VALIDATION_ERROR", "Invalid input JSON")
        return data

    def otype_ok(otype: str) -> None:
        if otype not in OBJECT_TYPES:
            raise ApiError(400, "VALIDATION_ERROR", f"Unable to infer object type from: {otype}")
        if otype in hs.unreadable:
            hs.need(set(), [f"crm.objects.{otype}.read"])   # always refuses, with HubSpot's MISSING_SCOPES body

    def wrap(fn):
        @functools.wraps(fn)  # keeps the signature so FastAPI still sees the path parameters
        async def inner(request: Request, **kw):
            try:
                return await fn(request, **kw)
            except ApiError as e:
                return err(e)
        return inner

    @app.get("/account-info/v3/details")
    @wrap
    async def account(request: Request):
        return {"portalId": request.state.portal, "accountType": "DEVELOPER_TEST", "timeZone": "Asia/Kolkata",
                "companyCurrency": "INR", "additionalCurrencies": [], "utcOffset": "+05:30", "utcOffsetMilliseconds": 19800000,
                "uiDomain": "app.hubspot.com", "dataHostingLocation": "na1"}

    @app.post("/communication-preferences/v4/statuses/{subscriber}/unsubscribe-all")
    @wrap
    async def unsubscribe_all(request: Request, subscriber: str):
        """Opt an address out of all email. HubSpot then shows hs_email_optout as true on the contact."""
        hs.need(request.state.scopes, OPTOUT_SCOPES)
        if request.query_params.get("channel") != "EMAIL":
            raise ApiError(400, "VALIDATION_ERROR", "channel must be EMAIL")
        addr = subscriber.strip().lower()
        hs.optouts.add(addr)
        for r in hs.objects["contacts"].values():
            if (r["properties"].get("email") or "") == addr:
                r["properties"]["hs_email_optout"] = "true"
        return {"subscriberIdString": addr, "statuses": [], "channel": "EMAIL"}

    @app.post("/crm/v3/objects/contacts/gdpr-delete")
    @wrap
    async def gdpr(request: Request):
        hs.need(request.state.scopes, _scope("contacts", "write"))
        hs.gdpr_delete(await body_of(request))
        return Response(status_code=204)

    @app.post("/crm/v3/objects/{otype}/search")
    @wrap
    async def search(request: Request, otype: str):
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "read"))
        return hs.search(otype, await body_of(request))

    @app.post("/crm/v3/objects/{otype}/batch/read")
    @wrap
    async def batch_read(request: Request, otype: str):
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "read"))
        body = await body_of(request)
        inputs = body.get("inputs") or []
        if len(inputs) > 100:
            raise ApiError(400, "VALIDATION_ERROR", "Batch input is limited to 100 records")
        archived = request.query_params.get("archived") == "true"
        started = _now_iso()
        results, missing = [], []
        for i in inputs:
            rec = hs.objects[otype].get(str(i.get("id")))
            if rec is None or rec["archived"] != archived:
                missing.append(str(i.get("id")))
            else:
                results.append(hs.shape(otype, rec, body.get("properties")))
        out = {"status": "COMPLETE", "results": results, "startedAt": started, "completedAt": _now_iso()}
        if missing:
            out.update(numErrors=1, errors=[{"status": "error", "category": "OBJECT_NOT_FOUND",
                                             "message": "Could not get some " + otype + " objects, they may be deleted or not exist.",
                                             "context": {"ids": missing}}])
            return JSONResponse(out, status_code=207)
        return out

    @app.get("/crm/v3/objects/{otype}/{oid}")
    @wrap
    async def get_one(request: Request, otype: str, oid: str):
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "read"))
        archived = request.query_params.get("archived") == "true"
        props = [p for p in (request.query_params.get("properties") or "").split(",") if p]
        return hs.shape(otype, hs.get_live(otype, oid, archived), props)

    @app.patch("/crm/v3/objects/{otype}/{oid}")
    @wrap
    async def patch(request: Request, otype: str, oid: str):
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "write"))
        body = await body_of(request)
        props = body.get("properties") or {}
        rec = hs.get_live(otype, oid)
        hs.check_writable(otype, props)
        rec["properties"].update({k: _store(k, v) for k, v in props.items()})
        rec["updatedAt"] = _now_iso()
        return hs.shape(otype, rec, list(props))

    @app.delete("/crm/v3/objects/{otype}/{oid}")
    @wrap
    async def delete(request: Request, otype: str, oid: str):
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "write"))
        hs.archive(otype, oid)
        return Response(status_code=204)

    @app.post("/crm/v3/objects/{otype}/batch/archive")
    @wrap
    async def batch_archive(request: Request, otype: str):
        """At most 100 ids. Ids that do not exist (or are already archived) are skipped silently, as HubSpot does: 204."""
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "write"))
        inputs = (await body_of(request)).get("inputs") or []
        if len(inputs) > 100:
            raise ApiError(400, "VALIDATION_ERROR", "inputs: size must be between 1 and 100")
        for i in inputs:
            rec = hs.objects.get(otype, {}).get(str(i.get("id")))
            if rec is not None and not rec["archived"]:
                hs.archive(otype, str(i["id"]))
        return Response(status_code=204)

    @app.post("/crm/v3/objects/{otype}/batch/update")
    @wrap
    async def batch_update(request: Request, otype: str):
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "write"))
        inputs = (await body_of(request)).get("inputs") or []
        if len(inputs) > 100:
            raise ApiError(400, "VALIDATION_ERROR", "inputs: size must be between 1 and 100")
        out = []
        for i in inputs:
            props = i.get("properties") or {}
            hs.check_writable(otype, props)
            rec = hs.get_live(otype, str(i.get("id")))
            rec["properties"].update({k: _store(k, v) for k, v in props.items()})
            rec["updatedAt"] = _now_iso()
            out.append(hs.shape(otype, rec, list(props)))
        return {"status": "COMPLETE", "results": out}

    @app.get("/crm/v4/objects/{otype}/{oid}/associations/{to_type}")
    @wrap
    async def associations(request: Request, otype: str, oid: str, to_type: str):
        otype_ok(otype)
        otype_ok(to_type)
        hs.need(request.state.scopes, _scope(otype, "read"))
        try:
            limit = int(request.query_params.get("limit", 500))
        except ValueError:
            raise ApiError(400, "VALIDATION_ERROR", "limit must be a number")
        if not 1 <= limit <= 500:
            raise ApiError(400, "VALIDATION_ERROR", "limit must be between 1 and 500")
        hs.get_live(otype, oid)
        ids = sorted((int(i) for t, i in hs.assoc.get((otype, oid), set()) if t == to_type))
        start = int(request.query_params.get("after") or 0)
        page = ids[start:start + limit]
        type_id = {"notes": 202, "calls": 194, "emails": 198, "meetings": 200, "tasks": 204, "companies": 279, "deals": 4}.get(to_type, 1)
        out = {"results": [{"toObjectId": i, "associationTypes": [{"category": "HUBSPOT_DEFINED", "typeId": type_id, "label": None}]}
                           for i in page]}
        if start + limit < len(ids):
            out["paging"] = {"next": {"after": str(start + limit), "link": None}}
        return out

    @app.get("/crm/v3/properties/{otype}")
    @wrap
    async def list_properties(request: Request, otype: str):
        """Every property of a type, with HubSpot's read-only flag (system and calculated ones cannot be written)."""
        otype_ok(otype)
        hs.need(request.state.scopes, _scope(otype, "read") + [f"crm.schemas.{otype}.read"])
        names = sorted(hs.known_props(otype) | SYSTEM_PROPS)
        return {"results": [{"name": n, "label": n, "hubspotDefined": n not in hs.custom_props[otype],
                             "calculated": n in READ_ONLY_PROPS,
                             "modificationMetadata": {"archivable": n not in BUILTIN_PROPS[otype], "readOnlyDefinition": True,
                                                      "readOnlyValue": n in READ_ONLY_PROPS}} for n in names]}

    @app.post("/crm/v3/properties/{otype}")
    @wrap
    async def create_property(request: Request, otype: str):
        otype_ok(otype)
        hs.need(request.state.scopes, [f"crm.schemas.{otype}.write"])
        body = await body_of(request)
        missing = [k for k in ("name", "label", "type", "fieldType", "groupName") if not body.get(k)]
        if missing:
            raise ApiError(400, "VALIDATION_ERROR", f"missing {', '.join(missing)}")
        name = body["name"]
        if name in hs.known_props(otype):
            raise ApiError(409, "OBJECT_ALREADY_EXISTS", f"A property named '{name}' already exists.")
        hs.custom_props[otype].add(name)
        return JSONResponse({**body, "hidden": False, "modificationMetadata": {"archivable": True, "readOnlyDefinition": False},
                             "createdAt": _now_iso(), "updatedAt": _now_iso(), "hubspotDefined": False}, status_code=201)

    # --- control routes (not HubSpot) -------------------------------------------------------------------------------
    @app.get("/__dummy/log")
    async def get_log():
        with hs.lock:
            return list(hs.log)

    @app.get("/__dummy/state")
    async def get_state():
        return hs.snapshot()

    @app.post("/__dummy/reset")
    async def do_reset():
        hs.reset()
        return {"ok": True}

    @app.api_route("/{rest:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
    async def fallback(rest: str):
        return err(ApiError(404, "NOT_FOUND", f"The dummy does not model /{rest} (HubSpot may; the connector should not call it)"))

    return app
