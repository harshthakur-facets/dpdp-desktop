# Brief for counsel: held copies and backups (DPDP erasure tool)

Dec 18, 2026 · @harsh

## Context

When a person asks Facets to erase their data, our tool does not delete at once. It takes the record out of active use and keeps a restricted copy until one year after the record’s own date, then a timer deletes it. We built it this way on our reading of DPDP Rule 8(3) (personal data, traffic data and logs kept at least one year from the date of processing). Billing and tax records are kept at least 8 financial years, and the longest period wins.

A held copy is **restricted, not anonymised**: the data inside it is unchanged. Only the vault can open it, and that needs a separate higher approver. The three questions below decide whether that is enough. Everything is a technical reading, not legal advice, and every number needs your confirmation.

## Three questions for counsel

1. **What may the retained copy contain?** Rule 8(3) says to retain the data. May we keep the full record, or must we strip everything not needed as evidence (for example, keep only the log row with a hashed identity, and drop names, messages and files)? Today a held contact, session or note is kept whole.
2. **How must it be protected?** Is restriction plus vault-only access (a second approver, field-level reads, access logged) enough? Or must the copy be encrypted, moved to a separate store, or have its access reported to anyone?
3. **Does a redacted shared note need a restricted copy?** When a person is mentioned in someone else’s note (a sales note naming two people), we redact their email and phone from the note and keep it. Must we also keep a restricted copy of the original for a year? Names in free text are not removed automatically; a person edits them by hand. Is that acceptable?

If time allows, two more: whether a customer’s billing contact record may be held 8 years because its invoices are (we do this now), and who counts as the “higher authority” for the vault.

## What we do until counsel answers

The safe default stays: restricted copy, sealed, vault-only access with a higher approver, deletion by the timer on the exact date. A hold can be frozen by any named person if a dispute or investigation needs the record, and only a vault approver can release it. Nothing is deleted without a named human’s final approval. If counsel asks for stricter handling (for example, stripping fields from the held copy), we change the tool and re-run the same tests.

## Backups

The tool does not edit backups. It treats them the usual way: they expire on their normal schedule, and a restore must replay erasures first.

- **Built:** after a restore, `app.restore` scans every store, hashes each email and matches it against the suppression list (hashes of erased people). Each match opens a new erasure request that waits for a person’s approval. It matches emails only, not phones or names.
- **To confirm with ops, per system (HubSpot, Praxis MongoDB, Smartlead, ClickUp, billing):** how long backups are kept, and who can restore. If any backup is kept a year or more, the answer to “how long until an erased person is fully gone” is that long, and counsel should hear it.
- **To confirm with counsel:** whether “put beyond use until the backup expires” is acceptable, and the longest backup retention we may tell a person about.
