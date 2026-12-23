---
description: a statement of claim, affidavit, judgment, court order, or similar civil legal proceeding record; for bankruptcy or receivership orders use `bankruptcy`, for administrative tribunal decisions use `administrative-tribunals`
---
# Domain knowledge — Court documents

Loaded by Watchdog when the document type is a statement of claim, affidavit, judgment, court order, or similar legal proceeding record.

---

## Document types covered

- Statements of claim and defence (or complaints and answers)
- Affidavits and sworn declarations
- Court orders and injunctions
- Judgments (trial and appellate)
- Notices of motion and motion records
- Deposition and examination transcripts
- Certificates of pending litigation (the court-issued certificate — the copy registered on title is covered by `real-estate`)
- Writs of execution

(Bankruptcy orders and receiving orders are covered by `bankruptcy`; tribunal decisions by `administrative-tribunals`.)

---

## Fields to extract

| Field | What to look for |
|-------|-----------------|
| **Court file number** | Unique identifier for the proceeding — appears at the top of every document (called a "docket number" in US federal and most state courts) |
| **Court and jurisdiction** | Which court and country/province/state |
| **Parties** | Full legal name of every plaintiff, defendant, applicant, respondent |
| **Counsel** | Lawyers for each party — name, firm, and which party they represent |
| **Court staff** | Judges, justices of the peace, magistrates, clerks, bailiffs, court reporters, etc. |
| **Date of document** | Date the document was sworn, issued, or filed |
| **Relief sought** | What the plaintiff/applicant is asking the court to do |
| **Monetary amounts** | All dollar figures — damages claimed, amounts in dispute, costs awarded |
| **Addresses** | All addresses referenced — residential, business, registered |
| **Properties** | Any real property described, including legal description |

---

## Red flags

### Party patterns

- **Other proceedings mentioned** — where this document refers to another case involving one of its parties, record the case, its court and file number, and the party's part in it; log a lead to obtain that file.
- **Director or officer named personally** — piercing the corporate veil is significant; it means a court found or a plaintiff alleges personal liability.
- **Party described as "also known as"** — AKAs in court documents are legally significant and should be captured as aliases.
- **Amended pleadings** — where the document is marked as amended, record that and the date of the amendment. Where it shows its own changes (underlined additions, struck-out text), record any party, allegation or amount added or removed. Log a lead to compare it with the original.

### Monetary patterns

- **Claim far exceeding apparent company size** — a large claim against a company with modest revenue raises questions about either the claim or the company's solvency.
- **Costs awards** — a costs award against a party may signal the court found their position frivolous or their conduct improper.
- **Prejudgment interest claimed from a very early date** — indicates long-running dispute or early notice of the issue.

### Procedural red flags

- **Default judgment** — the defendant never responded. Either they couldn't be found, couldn't afford counsel, did not want to respond or knew they had no defence.
- **Consent order or consent judgment** — the parties agreed. Read the terms carefully: these may contain non-disclosure or non-disparagement terms that are worth noting.
- **Proceeding struck or dismissed for delay** — plaintiff abandoned the case after starting it. Why?
- **Case transferred between courts or jurisdictions** — may indicate forum shopping.
- **Case removed from state to federal court (US)** — a defendant removing a case based on diversity of citizenship or a federal question is a strategic choice; note the stated basis for removal.
- **Sealing order or publication ban** — something in this case cannot be reported. The existence of the order is itself newsworthy.

---

## Terminology

| Term | Meaning |
|------|---------|
| **Statement of claim** | Document that starts a lawsuit; sets out the plaintiff's allegations and damages sought (called "complaint" in the US) |
| **Statement of defence** | The defendant's response (called "answer" in the US) |
| **Affidavit** | A sworn written statement; the deponent swears it is true |
| **Deponent** | The person who swears an affidavit |
| **Exhibits** | Documents attached to an affidavit and referred to in it |
| **Cross-examination** | Questioning a deponent on their affidavit |
| **Interlocutory order** | An order made during the proceeding, before final judgment |
| **Injunction** | A court order requiring someone to do or not do something |
| **Mareva injunction** | Freezes assets pending judgment — very significant |
| **Anton Piller order** | Allows a party to enter premises and seize evidence without notice (called a "search order" in some jurisdictions) |
| **Summary judgment** | Judgment without a full trial, where there is no genuine issue requiring trial |
| **Without prejudice** | Communications made in settlement discussions; generally not admissible |
| **Costs** | Court's award of legal fees, usually against the losing party |
| **Certificate of pending litigation (CPL)** | Registered against a property to signal a lawsuit affecting title |
| **Docket** | US term for the court's official log of filings and proceedings in a case |
| **Discovery** | Pre-trial exchange of evidence between parties (documents, depositions, interrogatories) |
| **Motion to dismiss** | A request to end a case before trial, typically for failure to state a valid claim |
| **Removal** | Moving a case from state to federal court, based on diversity of citizenship or a federal question (US) |
| **Multidistrict litigation (MDL)** | US federal procedure consolidating similar civil cases from different districts before one judge for pre-trial proceedings |
| **Class action** | A lawsuit brought by a representative plaintiff on behalf of a larger group with similar claims |

## Court hierarchy examples

**Canada (Ontario):** Ontario Court of Justice → Superior Court of Justice → Divisional Court → Court of Appeal for Ontario → Supreme Court of Canada

**Federal Court (Canada):** Federal Court → Federal Court of Appeal → Supreme Court of Canada

**United States (federal):** US District Court → US Court of Appeals (Circuit) → US Supreme Court

**United States (state, general pattern):** Trial court (named Circuit Court, Superior Court, District Court, or — confusingly, in New York — "Supreme Court") → intermediate appellate court (where one exists) → state court of last resort (called the Court of Appeals in New York, the Supreme Court in most other states)

**United Kingdom:** Magistrates Court / County Court → High Court → Court of Appeal → UK Supreme Court

**Australia:** Magistrates/Local Court → District/County Court → Supreme Court → Court of Appeal → High Court of Australia

---

## Relationships to extract

1. **Person / Company → Address**: All addresses in pleadings — these may be the only record of a party's address at a specific point in time
2. **Person / Company → Proceeding**: Plaintiff, Defendant, Applicant, Respondent, Deponent, Third Party
3. **Lawyer → Person / Company**: Counsel for that party
4. **Lawyer → Proceeding**: Counsel, and for whom
5. **Judge → Proceeding**: The judge or judges handling the matter
6. **Proceeding → Property**: Property that is the subject of the proceeding

Record these as facts, tagged with the entities they concern, not as relationships:

- Each transaction alleged in the claim: the amounts, dates and parties

---

## What investigators typically miss

1. **The exhibit list in affidavits** — affidavits attach documents as exhibits. Those documents may be more important than the affidavit itself. Note every exhibit described, even if you don't have the actual exhibit.
2. **Third-party claims** — a defendant can sue a third party they claim is responsible. This is a separate claim embedded in the same file.
3. **Counterclaims** — the defendant may be suing the plaintiff back. Always check whether a statement of defence includes a counterclaim.
4. **The date of service vs. the date of filing** — a document filed on one date may have been served on a different date. The gap can be significant.
5. **Clients switching representation mid-proceeding** — indicates something changed in the relationship between the client and their lawyer. Worth noting.
6. **The litigation history of key parties** — a search for the party's name in court records may reveal a pattern across multiple proceedings: a serial litigant, or a company repeatedly sued for non-payment, breach of contract or regulatory violations.

---

## Sources and further reading

### Official and regulatory
- [PACER — Public Access to Court Electronic Records](https://pacer.uscourts.gov/) — the official US federal court records system covering all district, bankruptcy, and appellate courts
- [US Courts — A Journalist's Guide to the Federal Courts: Accessing Court Documents](https://www.uscourts.gov/data-news/reports/handbooks-manuals/a-journalists-guide-federal-courts/accessing-court-documents-journalists-guide) — official guidance on public access to federal court records
- [CanLII — Canadian Legal Information Institute](https://www.canlii.org/) — free access to Canadian court decisions, tribunal rulings, statutes, and regulations across all jurisdictions
- [BAILII — British and Irish Legal Information Institute](https://www.bailii.org/) — free UK and Irish case law and legislation

### Practitioner and public interest
- [Reporters Committee for Freedom of the Press — Open Courts Compendium](https://www.rcfp.org/open-courts-compendium/) — state-by-state and federal guide to court access rights for journalists, including sealing orders and publication bans (US-focused)
- [CourtListener / RECAP Archive](https://www.courtlistener.com/recap/) — free searchable archive of PACER documents operated by the non-profit Free Law Project; many documents available at no cost that would otherwise require PACER fees
