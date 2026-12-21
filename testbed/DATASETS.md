# Public datasets used by the testbed

Only synthetic, openly licensed text is used, and only to fill note / call / email / task bodies of invented people in a
HubSpot developer test account (`testbed/hubspot_live_seed.py`). Rows are fetched on demand through Hugging Face's
datasets-server and cached in `testbed/data/` (gitignored); nothing from them is committed. Any address or number found
in the text is replaced before upload.

| Dataset | Licence | What it gives | Link |
|---|---|---|---|
| sutro/synthetic-customer-support-dialogues-20k | MIT | LLM-generated support dialogues (the PII-stripped `new_customer_support_dialogue` column) | https://huggingface.co/datasets/sutro/synthetic-customer-support-dialogues-20k |
| cngchis/Support-Ticket-Router-12K-Cleaned | Apache-2.0 | short synthetic support-ticket lines (task subjects, email subjects) | https://huggingface.co/datasets/cngchis/Support-Ticket-Router-12K-Cleaned |
| Faker (Python package) | MIT | names in several locales (accents, Devanagari, Japanese), cities | https://github.com/joke2k/faker |

Looked at and **not** used: ai4privacy/pii-masking-300k/400k (licence forbids uploading to databases without a written
licence), and any scraped or leaked email corpus (real people's data).

Faker is a testbed-only dependency: `pip install "Faker==37.*"`.
