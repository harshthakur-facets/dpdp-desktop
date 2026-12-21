# What came from where

| Part | Source | Licence | How it is used |
| --- | --- | --- | --- |
| `app/vendored/facets_redaction.py` | Facets agent-factory, `entities/task_dag/redaction.py` | Facets internal | Copied unchanged. Masks secrets before text is shown, stored or sent anywhere. |
| `app/connectors/praxis_mongo.py` | Facets agent-factory stores (`session_store_mongo.py`, `memory_store.py`, `artifact_store.py`, `session_feedback_store.py`, `cli_gateway_audit_store.py`, `user_model.py`, `organization_membership_model.py`) | Facets internal | Collection names, person fields and delete semantics read from these files. No code copied. |
| Retention scanner idea, `purge_expired` semantics | Facets agent-factory | Facets internal | 90-day TTLs found by the retention scanner come from `raptor_command_log_store.py` and `tool_execution_store.py`. |
| `app/pii.py` | [Microsoft Presidio](https://github.com/microsoft/presidio) | MIT | Optional library. Finds names, emails, phones and IDs in free text. |
| `app/assist.py` | [Anthropic API](https://docs.anthropic.com) | Commercial terms | Optional, off by default. Reads DPO emails after masking. |
| Connector shape (discover, erase, verify) and the HubSpot object list | [Fides by Ethyca](https://github.com/ethyca/fides) | Apache 2.0 | Design reference only so far. Any code copied later goes in `app/vendored/` with its licence header. |
| Code scan for data types and third parties | [Bearer CLI](https://docs.bearer.com) | Check before reuse | Not used yet. Planned as a separate command whose report we display. |
