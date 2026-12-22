"""A local Praxis TEST database: a real MongoDB on this machine, filled with INVENTED people.

    python -m testbed.praxis_local up        # start mongod (127.0.0.1 only, login required), create users, seed
    python -m testbed.praxis_local reset     # put the fake data back to its seeded state (after an erase test)
    python -m testbed.praxis_local noise     # load this machine's Claude Code session logs as other people's sessions
    python -m testbed.praxis_local down      # stop it (data is kept); add --wipe to delete the data as well

Needs a mongod binary: $PRAXIS_TEST_MONGOD, or one unpacked under testbed/work/mongodb/*/bin/, or one on PATH.
Everything lives in testbed/work/praxis_mongo/ (gitignored): data, log, pid and the generated logins (mode 600).

Two logins, like a real setup should have:
    reader   read-only on the test database: enough to search
    eraser   read and write on the test database only

Safety: this file never takes a host or a URI. It only ever connects to 127.0.0.1 on PORT, and only touches DB_NAME.

The noise is real text from ~/.claude/projects, read only and copied into the local test database under invented owners.
It never leaves this machine, nothing prints its content, and it is removed with `noise --clear` or `down --wipe`.

Document shapes follow the Praxis (agent-factory) stores: ObjectId ids, real datetimes, files in GridFS 'artifact_fs'.
CASES is the answer key used by testbed/praxis_hunt.py.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = ROOT / "work" / "praxis_mongo"
LOGINS = HOME / "logins.json"
PIDFILE = HOME / "mongod.pid"
PORT = 27117
DB_NAME = "praxis_erasure_test"

#   must_find  the desk must list these          low_only  only as an unticked "possible" match
#   must_not   never listed, unchanged by erase  known_gap personal data the connector is not expected to find today
CASES = {
    "asha": {
        "email": "asha.rao@example.com",
        "why": "two organisations, mixed-case addresses, files, old and new audit rows, an agent acting as her, lookalikes",
        "must_find": ["users/asha", "organization_memberships/asha_acme", "organization_memberships/asha_beta",
                      "sessions/asha_1", "sessions/asha_2", "sessions/asha_upper", "sessions/dina_as_asha",
                      "artifacts/asha_report", "artifacts/asha_csv", "agent_memories/asha_own", "agent_memories/asha_agent",
                      "session_feedback/asha_1", "session_feedback/asha_upper",
                      "cli_gateway_audit/asha_new", "cli_gateway_audit/asha_old", "cli_gateway_audit/asha_upper"],
        "low_only": ["users/asha_plus"],
        "must_not": ["users/masha", "users/asha_co", "users/asha_nodot", "users/asha_namesake", "users/dina",
                     "organization_memberships/masha", "sessions/masha_1", "sessions/dina_1", "artifacts/dina_notes", "artifacts/dina_shared_file",
                     "agent_memories/org_runbook", "agent_memories/masha_own", "session_feedback/dina_1",
                     "cli_gateway_audit/dina_1", "cli_gateway_audit/masha_1", "cli_gateway_audit/already_held"],
        "known_gap": ["agent_memories/dina_mentions_asha", "agent_memories/org_mentions_asha",
                      "sessions/dina_mentions_asha", "cli_gateway_audit/dina_args_asha"],
    },
    "vikram": {
        "email": "vikram.iyer@example.org",
        "why": "sessions and files only, no user account",
        "must_find": ["sessions/vikram_1", "artifacts/vikram_file", "cli_gateway_audit/vikram_1"],
        "low_only": [], "must_not": ["users/dina", "sessions/dina_1"], "known_gap": [],
    },
    "priya": {   # the same address exists in the HubSpot TEST account (testbed/hubspot_live_seed.py), to search both at once
        "email": "priya.nair@example.com", "why": "one person in both Praxis and the HubSpot test account",
        "must_find": ["users/priya", "organization_memberships/priya", "sessions/priya_1", "artifacts/priya_file",
                      "agent_memories/priya_own", "session_feedback/priya_1", "cli_gateway_audit/priya_1"],
        "low_only": [], "must_not": ["users/priya_co"], "known_gap": [],
    },
    "nobody": {"email": "no.such.person@example.com", "why": "someone Praxis does not know",
               "must_find": [], "low_only": [], "must_not": [], "known_gap": []},
}


def build() -> tuple[dict, dict]:
    """(collection -> {key: document}, artifact key -> file bytes). Ids are fixed, so a reset gives the same pointers."""
    from bson import ObjectId
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ago = lambda d: now - timedelta(days=d)  # noqa: E731
    n = iter(range(1, 10_000))
    oid = lambda: ObjectId(f"{0xE5A5E:08x}{next(n):016x}")  # noqa: E731
    docs: dict = {c: {} for c in ("users", "organization_memberships", "sessions", "agent_memories", "session_feedback",
                                  "artifacts", "cli_gateway_audit", "raptor_command_log", "tool_executions",
                                  "repository_access_logs")}
    files: dict = {}

    def user(k, email, name, org="org-acme"):
        docs["users"][k] = {"_id": oid(), "email": email, "username": None, "name": name, "organization_id": org,
                            "account_status": "active", "seated": True, "preferences": {}, "created_at": ago(500), "updated_at": ago(9)}

    def member(k, email, org="org-acme"):
        docs["organization_memberships"][k] = {"_id": oid(), "organization_id": org, "user_email": email, "role": "member",
                                               "status": "active", "credit_limit": None, "created_at": ago(500), "updated_at": ago(500)}

    def session(k, email, text, days, acting=None):
        docs["sessions"][k] = {"_id": oid(), "session_id": f"test-{k}", "history": [{"role": "user", "content": text}],
                               "ctx": {"state": {}}, "agent_name": "sre", "user_info": {"user_id": "auth-" + k, "email": email},
                               "organization": {"id": "org-acme", "name": "Acme (fake)"}, "ui_events": [], "title": text[:40],
                               "created_at": ago(days + 1), "updated_at": ago(days), "is_deleted": False,
                               "shared_with_org": False, "a2a_acting_user_email": acting}

    def memory(k, email, content, audience="user"):
        docs["agent_memories"][k] = {"_id": oid(), "organization_id": "org-acme", "user_id": email, "agent_id": None,
                                     "title": content[:30], "slug": k, "content": content, "summary": content[:60],
                                     "audience": audience, "tags": [], "source_session_id": None, "is_active": True,
                                     "created_at": ago(60), "updated_at": ago(60), "last_accessed_at": None, "access_count": 0}

    def feedback(k, email, sess):
        docs["session_feedback"][k] = {"_id": oid(), "session_id": f"test-{sess}", "user_id": email, "agent_name": "sre",
                                       "rating": 3, "turn_count": 4, "timestamp": ago(40), "organization_id": "org-acme", "metadata": {}}

    def audit(k, email, days, args=None, **extra):
        docs["cli_gateway_audit"][k] = {"_id": oid(), "ts": ago(days), "organization_id": "org-acme", "user_email": email,
                                        "api_key_id": "key-fake", "mcp": "k8s", "fn": "list_clusters", "http_status": 200,
                                        "tool_is_error": False, "latency_ms": 42, "args": args or {}, "error_summary": None, **extra}

    def artifact(k, sess, by, body):
        files[k] = body.encode()
        docs["artifacts"][k] = {"_id": oid(), "organization_id": "org-acme", "agent_id": "sre", "source": "chat",
                                "schedule_id": None, "session_id": f"test-{sess}", "created_by": by, "name": k, "version": 1,
                                "format": "markdown", "size_bytes": len(files[k]), "content_ref": str(oid()), "created_at": ago(30)}

    A = "asha.rao@example.com"
    user("asha", A, "Asha Rao")
    user("asha_plus", "asha.rao+ops@example.com", "Asha Rao")
    user("masha", "masha.rao@example.com", "Masha Rao")
    user("asha_co", "asha.rao@example.co", "Asha R")
    user("asha_nodot", "asharao@example.com", "A Shaarao")
    user("asha_namesake", "a.rao77@example.net", "Asha Rao")
    user("dina", "dina.shah@example.com", "Dina Shah")
    member("asha_acme", A)
    member("asha_beta", A, "org-beta")
    member("masha", "masha.rao@example.com")
    session("asha_1", A, "Debug the ingress on staging", 20)
    session("asha_2", A, "Monthly cost report", 300)
    session("asha_upper", "Asha.Rao@Example.com", "Rotate the staging certificate", 5)
    session("masha_1", "masha.rao@example.com", "Scale the queue workers", 12)
    session("dina_1", "dina.shah@example.com", "Helm upgrade", 15)
    session("dina_as_asha", "dina.shah@example.com", "Delegated run", 7, acting=A)
    session("dina_mentions_asha", "dina.shah@example.com", f"Please give {A} access to staging", 8)
    session("vikram_1", "vikram.iyer@example.org", "Why is the build slow", 33)
    memory("asha_own", A, "Prefers kubectl over the console")
    memory("asha_agent", A, "Works mornings, India time", "agent_user")
    memory("masha_own", "masha.rao@example.com", "Owns the queue service")
    memory("org_runbook", None, "Restart the ingress before paging", "org")
    memory("org_mentions_asha", None, f"Ask {A} before touching staging", "org")
    memory("dina_mentions_asha", "dina.shah@example.com", f"Reports to {A}")
    feedback("asha_1", A, "asha_1")
    feedback("asha_upper", "Asha.Rao@Example.com", "asha_upper")
    feedback("dina_1", "dina.shah@example.com", "dina_1")
    artifact("asha_report", "asha_1", A, "# Ingress report\nPrepared for Asha Rao (fake)")
    artifact("asha_csv", "asha_2", A, "month,cost\n2026-01,100")
    artifact("dina_notes", "dina_1", "dina.shah@example.com", "# Helm notes")
    artifact("dina_shared_file", "dina_as_asha", "dina.shah@example.com", "# Dina's own file")
    P = "priya.nair@example.com"
    user("priya", P, "Priya Nair")
    user("priya_co", "priya.nair@example.co", "Priya Nair")
    member("priya", P)
    session("priya_1", P, "Why did the deploy fail", 18)
    memory("priya_own", P, "Leads the platform team")
    feedback("priya_1", P, "priya_1")
    artifact("priya_file", "priya_1", P, "# Deploy notes")
    audit("priya_1", P, 16)
    artifact("vikram_file", "vikram_1", "vikram.iyer@example.org", "# Build timing")
    audit("asha_new", A, 25)
    audit("asha_old", A, 400)
    audit("asha_upper", "Asha.Rao@Example.com", 6)
    audit("asha_args", A, 3, {"namespace": "staging", "owner": A})
    audit("masha_1", "masha.rao@example.com", 11)
    audit("dina_1", "dina.shah@example.com", 14)
    audit("dina_args_asha", "dina.shah@example.com", 13, {"grant_to": A})
    audit("vikram_1", "vikram.iyer@example.org", 32)
    audit("already_held", "pseud:0123456789abcdef0123", 90, restricted=True, active=False,
          keep_until=(now + timedelta(days=275)).date().isoformat())
    # More people who also exist in the HubSpot test account. Added last, so the ids of everyone above stay the same.
    for k, email, name, days in (("zoe", "zoe.nunez@example.com", "Zoë Núñez", (6, 30)),
                                 ("arjun", "arjun.customer@example.com", "Arjun Mehta", (3, 14, 50)),
                                 ("kiran", "kiran.heavy@example.com", "Kiran Heavy", (1,))):
        user(k, email, name)
        member(k, email)
        for i, d in enumerate(days, 1):
            session(f"{k}_{i}", email, f"{name.split()[0]}'s question {i} about the cluster", d)
        artifact(f"{k}_file", f"{k}_1", email, f"# Notes for {name} (fake)")
        audit(f"{k}_1", email, days[0])
    memory("zoe_own", "zoe.nunez@example.com", "Works from Sevilla")
    memory("arjun_own", "arjun.customer@example.com", "Asked about invoices")
    feedback("arjun_1", "arjun.customer@example.com", "arjun_1")
    # A look-alike namesake: another person with almost the same name and address.
    user("zoe_namesake", "zoe.nunez@example.org", "Zoe Nunez")
    session("zoe_namesake_1", "zoe.nunez@example.org", "Austin build is slow", 11)
    # Priya's other address (a secondary email on her HubSpot contact).
    session("priya_alt", "p.nair@example.net", "Sent from my other address", 27)
    # Command, tool-run and access logs. Added last, for the same reason.
    def command(k, email, sess, days, text="raptor get projects", stderr=None):
        docs["raptor_command_log"][k] = {"_id": oid(), "executed_at": ago(days), "organization_id": "org-acme", "user_email": email,
                                         "session_id": f"test-{sess}" if sess else None, "command": text, "command_key": "get",
                                         "success": stderr is None, "exit_code": int(stderr is not None), "stderr": stderr,
                                         "error": None, "latency_ms": 90}

    def tool_run(k, days, error=None):   # no person field: exactly as Praxis writes it
        docs["tool_executions"][k] = {"_id": oid(), "executed_at": ago(days), "organization_id": "org-acme", "tool_id": "t-k8s",
                                      "tool_name": "kubectl", "agent_id": "sre", "agent_name": "sre", "success": error is None,
                                      "duration_ms": 120, "error_summary": error}

    def access(k, email, days, error=None):
        docs["repository_access_logs"][k] = {"_id": oid(), "repository_id": "repo-fake", "user_email": email, "pat_id": "pat-fake",
                                             "has_access": error is None, "error_message": error, "checked_at": ago(days)}

    command("asha_own", A, "asha_1", 20)
    command("asha_upper", "Asha.Rao@Example.com", "asha_upper", 5)
    command("asha_noemail", None, "asha_2", 45)
    command("dina_mentions_asha", "dina.shah@example.com", "dina_1", 14, f"raptor add user {A}", f"Error: {A} already exists")
    command("dina_plain", "dina.shah@example.com", "dina_1", 14)
    command("masha_own", "masha.rao@example.com", "masha_1", 12, "raptor add user masha.rao@example.com")
    command("dina_noemail", None, "dina_1", 15)
    command("priya_own", P, "priya_1", 18)
    command("vikram_own", "vikram.iyer@example.org", "vikram_1", 33)
    tool_run("mentions_asha", 9, f"403: {A} may not list pods")
    tool_run("mentions_masha", 9, "403: masha.rao@example.com may not list pods")
    tool_run("plain", 4)
    access("asha_own", A, 50)
    access("dina_own", "dina.shah@example.com", 50)
    return docs, files


for _k, _email, _records in (
        ("zoe", "zoe.nunez@example.com", "users organization_memberships sessions/1 sessions/2 artifacts/file agent_memories/own cli_gateway_audit/1"),
        ("arjun", "arjun.customer@example.com", "users organization_memberships sessions/1 sessions/2 sessions/3 artifacts/file agent_memories/own session_feedback/1 cli_gateway_audit/1"),
        ("kiran", "kiran.heavy@example.com", "users organization_memberships sessions/1 artifacts/file cli_gateway_audit/1")):
    CASES[_k] = {"email": _email, "why": "also in the HubSpot test account", "low_only": [], "known_gap": [],
                 "must_not": ["users/zoe_namesake", "sessions/zoe_namesake_1"],
                 "must_find": [f"{r.split('/')[0]}/{_k}" + (f"_{r.split('/')[1]}" if "/" in r else "") for r in _records.split()]}
CASES["priya"]["known_gap"].append("sessions/priya_alt")   # under her other address: only a linked (jumping) search reaches it
CASES["asha"]["must_find"].append("cli_gateway_audit/asha_args")
CASES["asha"]["must_find"] += ["raptor_command_log/asha_own", "raptor_command_log/asha_upper", "raptor_command_log/asha_noemail",
                               "raptor_command_log/dina_mentions_asha", "tool_executions/mentions_asha",
                               "repository_access_logs/asha_own"]
CASES["asha"]["must_not"] += ["raptor_command_log/dina_plain", "raptor_command_log/dina_noemail", "raptor_command_log/masha_own",
                              "tool_executions/mentions_masha", "tool_executions/plain", "repository_access_logs/dina_own"]
CASES["priya"]["must_find"].append("raptor_command_log/priya_own")
CASES["vikram"]["must_find"].append("raptor_command_log/vikram_own")


def pointer(key: str, docs: dict) -> str:
    coll, k = key.split("/", 1)
    d = docs[coll][k]
    return f"praxis:{coll}/{d['session_id'] if coll == 'sessions' else d['_id']}"


def uri(login: str) -> str:
    if not LOGINS.exists():
        sys.exit("The test database is not set up. Run: python -m testbed.praxis_local up")
    pw = json.loads(LOGINS.read_text())[login]
    source = "admin" if login == "admin" else DB_NAME
    return f"mongodb://{login}:{pw}@127.0.0.1:{PORT}/?authSource={source}&directConnection=true"


def client(login: str):
    from pymongo import MongoClient
    return MongoClient(uri(login), serverSelectionTimeoutMS=3000, tz_aware=False)


def load(db) -> dict:
    """Puts the fake people back; the noise is left alone. `db` must be the test database."""
    import gridfs
    from bson import ObjectId
    if db.name != DB_NAME:
        raise RuntimeError(f"refusing to load fake data into '{db.name}'")
    docs, files = build()
    for coll in docs:
        db[coll].delete_many({"noise": {"$ne": True}})
    for coll in ("artifact_fs.files", "artifact_fs.chunks"):   # the noise has no files
        db[coll].delete_many({})
    bucket = gridfs.GridFSBucket(db, bucket_name="artifact_fs")
    for k, body in files.items():
        bucket.upload_from_stream_with_id(ObjectId(docs["artifacts"][k]["content_ref"]), f"artifact_{k}_v1", body)
    for coll, rows in docs.items():
        db[coll].insert_many(list(rows.values()))
    db["sessions"].create_index("session_id", unique=True)
    return {c: len(r) for c, r in docs.items()}


# Invented owners of the noise. The first ones look like the people being searched for, and are not them.
NOISE_PEOPLE = ["asha.rao1@example.com", "xasha.rao@example.com", "rao.asha@example.com", "asha.rao@example.com.example.net",
                "asha_rao@example.com", "asha.raov@example.com", "vikram.iyer@example.com", "vikramiyer@example.org",
                "v.iyer@example.org", *[f"noise.person{i:02d}@example.net" for i in range(1, 32)]]
LOGS = Path.home() / ".claude" / "projects"


def noise(clear: bool) -> None:
    """Each log file becomes one session (raw log + parsed messages), each tool call in it one gateway audit row."""
    db = client("eraser")[DB_NAME]
    for coll in ("sessions", "cli_gateway_audit"):
        db[coll].delete_many({"noise": True})
    if clear:
        return print("noise removed")
    counts = {"sessions": 0, "messages": 0, "cli_gateway_audit": 0, "skipped": 0}
    for n, path in enumerate(sorted(LOGS.rglob("*.jsonl"))):
        raw = path.read_text(errors="replace")
        when = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        owner, history, rows = NOISE_PEOPLE[n % len(NOISE_PEOPLE)], [], []
        for line in raw.splitlines():
            try:
                msg = json.loads(line).get("message")
            except (ValueError, AttributeError):
                continue
            if not isinstance(msg, dict) or "role" not in msg:
                continue
            history.append({"role": msg["role"], "content": json.dumps(msg.get("content"))})
            for part in msg["content"] if isinstance(msg.get("content"), list) else []:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    # arguments as text: their own keys may hold characters Mongo treats specially
                    rows.append({"ts": when, "organization_id": "org-noise", "user_email": owner, "api_key_id": "key-noise", "mcp": "noise",
                                 "fn": str(part.get("name")), "http_status": 200, "tool_is_error": False, "latency_ms": 1,
                                 "args": {"input": json.dumps(part.get("input"))}, "error_summary": None, "noise": True})
        doc = {"session_id": f"noise-{n:04d}", "history": history, "sdk_session_jsonl": raw, "agent_name": "noise",
               "user_info": {"user_id": f"noise-{n}", "email": owner}, "title": f"noise {n}", "created_at": when, "updated_at": when,
               "is_deleted": False, "a2a_acting_user_email": None, "noise": True}
        if len(raw.encode()) + sum(len(h["content"].encode()) for h in history) > 15_000_000:   # Mongo's limit is 16 MB
            doc["history"] = []
        try:
            db["sessions"].insert_one(doc)
            if rows:
                db["cli_gateway_audit"].insert_many(rows)
        except Exception as e:  # noqa: BLE001 - say which kind, never the content
            counts["skipped"] += 1
            print("skipped one log:", type(e).__name__)
            continue
        counts["sessions"] += 1
        counts["messages"] += len(history)
        counts["cli_gateway_audit"] += len(rows)
    print("noise loaded:", counts)


def _mongod() -> str:
    own = os.environ.get("PRAXIS_TEST_MONGOD")
    found = [own] if own else [str(p) for p in sorted((ROOT / "work" / "mongodb").glob("*/bin/mongod"))]
    binary = found[-1] if found else shutil.which("mongod")
    if not binary or not Path(binary).exists():
        sys.exit("No mongod found. Unpack MongoDB under testbed/work/mongodb/, or set PRAXIS_TEST_MONGOD.")
    return binary


def _pid() -> int | None:
    """The pid of OUR mongod, or None. Checked against the running command, so a reused pid is never signalled."""
    if not PIDFILE.exists() or not PIDFILE.read_text().strip():
        return None
    pid = int(PIDFILE.read_text())
    cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    return pid if str(HOME) in cmd else None


def up() -> None:
    from pymongo import MongoClient
    (HOME / "data").mkdir(parents=True, exist_ok=True)
    os.chmod(HOME, 0o700)
    if _pid() is None:
        log = open(HOME / "stdout.log", "ab")
        subprocess.Popen([_mongod(), "--dbpath", str(HOME / "data"), "--port", str(PORT), "--bind_ip", "127.0.0.1", "--auth",
                          "--logpath", str(HOME / "mongod.log"), "--logappend", "--pidfilepath", str(PIDFILE)],
                         stdout=log, stderr=log, start_new_session=True)
    plain = MongoClient("127.0.0.1", PORT, directConnection=True, serverSelectionTimeoutMS=30_000)
    plain.admin.command("ping")
    for _ in range(50):          # the ping must have been answered by our own process, not by another one on this port
        if _pid() is not None:
            break
        time.sleep(0.1)
    else:
        sys.exit(f"Something else is answering on port {PORT}, or mongod did not start: see {HOME / 'mongod.log'}")
    if not LOGINS.exists():
        pw = {u: secrets.token_urlsafe(24) for u in ("admin", "reader", "eraser")}
        fd = os.open(LOGINS, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(pw, f)
        plain.admin.command("createUser", "admin", pwd=pw["admin"], roles=["root"])   # allowed once, from localhost
        tdb = client("admin")[DB_NAME]
        tdb.command("createUser", "reader", pwd=pw["reader"], roles=[{"role": "read", "db": DB_NAME}])
        tdb.command("createUser", "eraser", pwd=pw["eraser"], roles=[{"role": "readWrite", "db": DB_NAME}])
    reset()
    print(f"Praxis test database is up on 127.0.0.1:{PORT} (db {DB_NAME}).")


def reset() -> None:
    print("seeded:", load(client("eraser")[DB_NAME]))


def down(wipe: bool) -> None:
    pid = _pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if _pid() is None:
                break
            time.sleep(0.1)
        else:
            sys.exit("mongod is still stopping; nothing was deleted")
    if wipe and HOME.exists():
        shutil.rmtree(HOME)
    print("stopped" + (" and deleted" if wipe else ""))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["up", "reset", "noise", "down"])
    ap.add_argument("--wipe", action="store_true")
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args()
    {"up": up, "reset": reset, "noise": lambda: noise(a.clear), "down": lambda: down(a.wipe)}[a.command]()


if __name__ == "__main__":
    main()
