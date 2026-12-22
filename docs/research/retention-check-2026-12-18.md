# Retention schedule v2: verification against primary sources (18 Dec 2026)

Summary: the two rows that carry the DPDP weight (1-year logs, CERT-In 180 days) are correct. Two things need fixing before anyone relies on the document: (1) the "No legal minimum (DPDP)" page and the note "Anything not listed has no legal minimum" contradict DPDP Rule 8(3), which puts a 1-year minimum on all personal data processed, not only logs; (2) the finance rows understate the minimum. Companies Act s.128(5) says "not less than eight financial years", so "up to 8 years" and "roughly 6 to 8 years" should read "at least 8 financial years". The 13 May 2027 start date is correct but is not in the PDF.

## Row-by-row

| # | Row | PDF says | Verified value | Source | Verdict |
|---|-----|----------|----------------|--------|---------|
| 1 | Personal data, traffic data, logs of processing | 1 year, DPDP Rules 6 and 8 | At least 1 year **from the date of processing**, then erase unless another law requires longer | DPDP Rules 2025 (G.S.R. 846(E), 13 Nov 2025) Rule 6(1)(e) and Rule 8(3), purposes in Seventh Schedule | **Correct.** Optional: cite "Rule 6(1)(e), 8(3)" and add "from date of processing" |
| 2 | Security/system logs of ICT systems | 180 days, within India, CERT-In 2022 | Rolling 180 days, kept within Indian jurisdiction | CERT-In Directions of 28 Apr 2022 under IT Act s.70B(6), direction (iv) | **Correct.** Note: if Facets counts as a cloud service provider under the same directions, subscriber/KYC records must be kept **5 years after the subscription ends**. Ask counsel; consider a row |
| 3 | Invoices, payment, billing | "About 6 years for GST, up to 8 years for company books" | GST: until **72 months from the due date of the annual return** for that year (e.g. FY 2026-27 return due 31 Dec 2027, so keep to 31 Dec 2033), longer if under appeal or investigation. Companies Act: **not less than 8 financial years** | CGST Act s.36; Companies Act 2013 s.128(5) | **Wrong as worded.** "Up to 8" reads as a ceiling, but 8 years is the floor. "About 6 years" understates GST (about 7.75 years from the start of the FY). Change to: "At least 8 financial years (Companies Act s.128(5)); GST: 72 months from annual return due date (CGST s.36)" |
| 4 | Tax and accounting records | "Roughly 6 to 8 years", Income Tax Act, Companies Act | Company books: **at least 8 financial years**. Income tax: 6 years from end of the relevant assessment year (Income Tax Dept guidance). Since 1 Apr 2026 the period is prescribed under **Income-tax Act 2025 s.62(3)(d)**; exact 2026 rule number not confirmed | Companies Act s.128(5); Income-tax Act 2025 s.62 | **Understated.** The minimum for a company is 8 years. Change to "At least 8 financial years" and cite "Income-tax Act 2025" rather than the old Act |
| 5 | Proof of consent and notices | As long as processing lasts plus a margin, s.6(10) | The Act sets no fixed period. s.6(10) only puts the burden of proof on the fiduciary. Consent logs are also covered by the 1-year rule in row 1. (The 7-year period in First Schedule Part B applies only to registered Consent Managers) | DPDP Act 2023 s.6(10); Rules 8(3), First Schedule | **Correct** (policy choice, not a statutory number) |
| 6 | Breach records | Suggest at least 1 year, "Rule 7, practical choice" | Rule 7 sets no retention period. The related logs fall under Rule 6(1)(e)/8(3) (1 year) and CERT-In (180 days) | DPDP Rules 2025 Rule 7, 6(1)(e) | **Acceptable** since it's labelled a practical choice. Better source: "No fixed period; Rule 6(1)(e) logs 1 year" |
| 7 | Employee records | Varies, several years | Too vague to verify. Payroll entries are part of the books, so they need 8 years | Companies Act s.128(5); labour law periods not checked | **Unverifiable as written.** HR/counsel should fill in |

## Page 2 and notes: the real error

- Page 1 note "Anything not listed has no legal minimum, so delete it when the user asks" and page 2 heading "No legal minimum (DPDP)" are **wrong under Rule 8(3)**. That rule says a Data Fiduciary must retain "such personal data, associated traffic data and other logs of the processing" for at least one year from the date of processing. The Rule 8 illustration applies this even after the user deletes their account. The PDF's own row 1 says "personal data", so pages 1 and 2 contradict each other.
- Affected items where Facets is the fiduciary: Praxis transcripts and memories, HubSpot/Outrider prospect contacts, support tickets and Slack Connect messages.
- Customer files in S3 and Terraform state: Facets is likely the processor here. The customer's contract and instructions govern, and Rule 8(3) applies to processing "by the fiduciary or its processor".
- Suggested wording: change the heading to "No minimum beyond the DPDP 1-year rule". For each item: "On request, remove from active use immediately; keep a restricted copy until 1 year after it was last processed (Rule 8(3)), then erase." Change the page 1 note to: "Anything not listed: keep at least 1 year from last processing (Rule 8(3)), then delete."
- Get counsel to confirm this reading. Commentators (e.g. Khaitan & Co) read Rule 8(3) as covering all personal data. Its interaction with erasure requests is still untested.

## Compliance start date: 13 May 2027

**Correct.** The Rules were published as G.S.R. 846(E) on 13 Nov 2025. Rule 1(4) brings Rules 3, 5-16, 22 and 23 into force 18 months after publication, which is 13 May 2027. Rule 4 (Consent Managers) took effect 13 Nov 2026, and Rules 1, 2 and 17-21 on publication. The date does not appear in either PDF version, so add it.

## Sources
- DPDP Rules 2025 text: https://dpdpa.com/DPDP_Rules_2025_English_only.pdf (PIB backgrounder: https://pib.gov.in/PressReleasePage.aspx?PRID=2190655)
- Khaitan & Co ERGO on the Rules (commencement, Rule 8(3) scope): https://www.khaitanco.com/sites/default/files/2025-11/ERGO%20-%20Digital%20Personal%20%20Data%20Protection%20Rules%20-%2015%20November%202025.pdf
- SFLC.in comments: https://sflc.in/sflc-ins-initial-comments-on-the-digital-personal-data-protection-rules-2025/
- CERT-In directions page: https://www.cert-in.org.in/Directions70B.jsp ; PIB: https://pib.gov.in/PressReleasePage.aspx?PRID=1820904 ; ISOC summary: https://www.internetsociety.org/wp-content/uploads/2022/06/IIB-India-CERT-In-Directions-2022.pdf
- CGST Act s.36: https://www.cggst.com/uploads/document/1753689053-section-36.pdf
- Companies Act s.128: https://www.advocatekhoj.com/library/bareacts/companies2013/128.php
- Income Tax Dept, maintenance of books: https://www.incometaxindia.gov.in/w/maintenance-of-books-of-accounts ; Income-tax Act 2025 s.62: https://www.aubsp.com/income-tax-act-2025-section-62/

This is a technical check, not legal advice.
