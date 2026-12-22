"""Retention policy: how long each kind of record must be kept, and what happens to it.

Source: "Data retention schedule (DPDP)" in the project files. A technical summary, NOT legal advice:
every number below must be confirmed by counsel or an accountant before real use.

Rules the code follows (schedule v3, 18 Dec 2026):
  - DPDP Rule 8(3): ALL personal data, traffic data and processing logs are kept at least 1 year from the date of
    processing, even after an erasure request. So nothing about a person is deleted at once, apart from the exception below.
  - On a request, the record is removed from active use and HELD: restricted, given an end date, then deleted by the timer.
  - Where the schedule has no longer period, a record falls in "personal_data": restricted copy until 1 year after
    it was last processed.
  - EXCEPTION, chosen by harsh on 22 Dec 2026 and still to be checked with counsel: Praxis accounts, memberships, sessions,
    files, memories and feedback ("erase_now") are deleted at once, with no copy. This departs from the first rule above.
  - Where two periods apply, the longest wins.
  - The period runs from the record's own date (when the log line or invoice was created), not from the request.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# class -> (minimum days, basis)
POLICY = {
    "personal_data": (365, "DPDP Rule 8(3): personal data kept at least 1 year from last processing, restricted, then erased"),
    "erase_now": (0, "Praxis personal data: erased at once, no copy. Departs from Rule 8(3) as read above; confirm with counsel"),
    "processing_log": (365, "DPDP Rules 6(1)(e) and 8(3): at least 1 year from the date of processing"),
    "billing": (8 * 365, "Companies Act s.128(5): at least 8 financial years (GST: 72 months from annual return due date)"),
    "tax": (8 * 365, "Companies Act s.128(5) and Income-tax Act 2025 s.62: at least 8 financial years"),
    "breach_record": (365, "Practical choice: at least 1 year (Rule 7 sets no period; related logs Rule 6(1)(e))"),
}
KNOWN_CLASSES = set(POLICY)


def planned_action(action: str, retention_class: str) -> str:
    """Every class is held (Rule 8(3)) except "erase_now", which is deleted at once. A redact stays a redact: the person is removed from a SHARED record
    that belongs to someone else, which is never hidden or deleted as a whole. Open question for counsel:
    whether a redacted mention also needs a restricted copy."""
    if retention_class not in POLICY:
        raise ValueError(f"unknown retention class: {retention_class}")
    if action == "redact":
        return "redact"
    return "delete" if retention_class == "erase_now" else "hold"


def hold_until(retention_class: str, record_date: str | None, now: datetime | None = None) -> str:
    """ISO date when a held record may be deleted. Unknown class or no date: be safe and count from today."""
    if retention_class not in POLICY:
        raise ValueError(f"unknown retention class: {retention_class}")
    now = now or datetime.now(timezone.utc)
    start = now
    if record_date:
        try:
            start = datetime.fromisoformat(record_date.replace("Z", "+00:00"))
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
        except ValueError:
            start = now
    end = start + timedelta(days=POLICY[retention_class][0])
    return max(end, now).date().isoformat()  # an expired period means: due now, never in the past


def basis(retention_class: str) -> str:
    return POLICY.get(retention_class, (0, "unknown class"))[1]
