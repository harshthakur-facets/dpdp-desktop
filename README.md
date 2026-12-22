# Erasure Desk

A local prototype for handling data requests under India's DPDP Act: find a person's data, get a named approval, erase or
hold it, and keep an audit trail. Tested only on invented data and test accounts. Not legal advice.

## Quick start

Needs Python 3.9 or newer. No accounts or tokens.

```bash
git clone https://github.com/harshthakur-facets/dpdp-desktop.git
cd dpdp-desktop
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000, type `asha.rao@example.com` and press **Erase**. You see the plan first; nothing changes until
you approve it.

## Documents

- [Data map](docs/data-map.md): where Facets may hold personal data, and open decisions (also a tab in the app)
- [How it works](docs/how-it-works.md): the flow, safety checks, holds, audit trail
- [Connectors](docs/connectors.md): HubSpot, Praxis, mocks and the DPO mailbox
- [Test setups](docs/test-setups.md): HubSpot test account, Praxis test database, fake data
- [Research](docs/research/): DPDP plan, code audits, retention schedule, questions for counsel

Run tests with `pytest -q`. Code from elsewhere is listed in [NOTICE.md](NOTICE.md).

## Before using it on real data

- There is no real sign-in: keep it on your own machine.
- Praxis data is deleted at once with no held copy. **Counsel has not signed this off**, nor the retention periods.
- It has never run against production. Smartlead, ClickUp and billing are mocks.
- Changing a live system is off by default ([how to turn it on](docs/connectors.md)).
- The audit tamper check can be beaten by someone who can rewrite both the database and its `.checkpoints` file.
