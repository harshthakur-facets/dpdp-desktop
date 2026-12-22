"""Praxis command, access and tool-run logs: found by person, held without the identity, or the address taken out."""

from app.connectors.praxis_mongo import PraxisMongoConnector, pseudonym

A = "asha.rao@example.com"


def _with_logs() -> PraxisMongoConnector:
    c = PraxisMongoConnector()
    c.db["raptor_command_log"].insert_many([
        {"_id": "cmd-own", "user_email": "Asha.Rao@Example.com", "session_id": "s-100", "command": f"raptor add user {A}"},
        {"_id": "cmd-noemail", "user_email": None, "session_id": "s-100", "command": "raptor get projects"},
        {"_id": "cmd-other", "user_email": "dina@example.com", "session_id": "s-200", "stderr": f"Error: {A} exists"},
        {"_id": "cmd-clean", "user_email": None, "session_id": "s-200", "command": "raptor get projects"}])
    c.db["tool_executions"].insert_many([
        {"_id": "run-named", "tool_name": "kubectl", "error_summary": f"403 for {A}."},
        {"_id": "run-lookalike", "tool_name": "kubectl", "error_summary": "403 for m" + A},
        {"_id": "run-plain", "tool_name": "kubectl", "error_summary": None}])
    c.db["repository_access_logs"].insert_one({"_id": "acc-1", "user_email": A, "error_message": None})
    return c


def _logs(c) -> dict:
    return {f.pointer.split("/", 1)[1]: f for f in c.discover(A)
            if f.pointer.split("/")[0] in ("praxis:raptor_command_log", "praxis:tool_executions", "praxis:repository_access_logs")}


def test_command_access_and_tool_logs_are_found():
    found = _logs(_with_logs())
    assert {k: f.action for k, f in found.items()} == {
        "cmd-own": "delete", "cmd-noemail": "delete", "acc-1": "delete", "cmd-other": "redact", "run-named": "redact"}
    assert {f.retention_class for f in found.values()} == {"processing_log"}


def test_own_log_rows_are_held_without_the_identity():
    c = _with_logs()
    for rid in ("cmd-own", "cmd-noemail"):
        assert c.lock(f"praxis:raptor_command_log/{rid}", A, "2027-06-01") == "held"
    own, bare = (c.db["raptor_command_log"].find_one({"_id": i}) for i in ("cmd-own", "cmd-noemail"))
    assert own["user_email"] == pseudonym(A) and own["command"] == f"raptor add user {pseudonym(A)}"
    assert bare["user_email"] is None and bare["restricted"]   # no identity is invented for a row that had none
    assert not {"cmd-own", "cmd-noemail"} & set(_logs(c))


def test_someone_elses_log_row_only_loses_the_address():
    c = _with_logs()
    assert c.erase("praxis:tool_executions/run-named", "redact", A, None) == "redacted"
    assert c.erase("praxis:raptor_command_log/cmd-other", "redact", A, None) == "redacted"
    assert c.db["tool_executions"].find_one({"_id": "run-named"})["error_summary"] == "403 for [redacted]."
    other = c.db["raptor_command_log"].find_one({"_id": "cmd-other"})
    assert other["user_email"] == "dina@example.com" and other["stderr"] == "Error: [redacted] exists"


def test_a_session_waits_for_its_unnamed_command_rows():
    assert "praxis:raptor_command_log/cmd-noemail" in _with_logs().children("praxis:sessions/s-100")
