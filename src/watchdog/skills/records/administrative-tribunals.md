---
description: a decision, order, or ruling from a quasi-judicial administrative tribunal (human rights in housing or services, competition, privacy, energy, utility, and similar government-created bodies) that is not a court, a labour arbitration, an immigration body, or a professional licensing panel; for employment discrimination or harassment decisions use `labour-arbitration`, for environmental assessment and review-panel decisions use `environmental-filings`, for the FOI response package itself use `foi-responses`
---
# Domain knowledge — Administrative tribunal records

This skill is loaded by Watchdog when the document type is a decision, order, or ruling from a quasi-judicial administrative tribunal that is not a court of law, not a labour or employment arbitration (covered by `labour-arbitration`), not an immigration body (covered by `immigration-refugee`), and not a professional licensing panel (covered by `professional-licensing` or `healthcare-licensing`). Environmental assessment and review-panel decisions are covered by `environmental-filings`. Administrative tribunals are government-created bodies with statutory powers to hear disputes and make binding decisions.

---

## Document types covered

- Human rights tribunal decisions (discrimination in housing, services, facilities — not employment, which is `labour-arbitration`)
- Competition tribunal decisions and consent agreements
- Expropriation boards and compensation decisions
- Privacy commissioner investigation reports and orders
- Information commissioner orders (access to information appeals — for the response package to a specific access request, see `foi-responses`)
- Liquor, cannabis, and gaming authority decisions
- Financial services regulatory tribunal decisions (securities, banking, insurance regulators sitting quasi-judicially)
- Agricultural review boards and supply management tribunal decisions
- Transportation authority decisions (rail, road — aviation is `aircraft-logs`)
- Utility and rate regulation board decisions
- In Canada: Canadian Human Rights Tribunal; Canadian Radio-television and Telecommunications Commission (CRTC); National Energy Board / Canada Energy Regulator; Competition Tribunal; Office of the Privacy Commissioner orders; provincial human rights tribunals; Ontario's Landlord and Tenant Board, Ontario Energy Board
- In the US: Federal Communications Commission (FCC) adjudications; Federal Energy Regulatory Commission (FERC) orders; state public utilities commissions; state human rights agencies
- In the UK: Competition and Markets Authority (CMA) decisions; Information Commissioner's Office (ICO) enforcement notices; First-tier Tribunal (General Regulatory Chamber); Upper Tribunal

---

## Fields to extract

| Field | What to look for |
|-------|-----------------|
| **Tribunal name** | The full legal name of the body |
| **Case / file number** | The reference number assigned to the matter |
| **Complainant / applicant** | Name and any identifying role (individual, corporation, government body) |
| **Respondent** | Who the complaint is against |
| **Representatives** | Name and organization for the individual representing the applicant and respondent, if any |
| **Decision date** | When the decision or order was issued |
| **Decision-maker(s)** | Name(s) and title(s) of the adjudicator(s) or panel members |
| **Enabling statute** | The legislation under which the tribunal derives its jurisdiction |
| **Outcome** | Complaint upheld/dismissed; order granted/refused; application allowed/denied |
| **Remedy or order** | What the tribunal directed the respondent to do |
| **Compliance deadline** | When the order must be implemented |
| **Costs** | Whether costs were awarded and to whom |

---

## Red flags — what to look for

### Jurisdictional issues

- **Challenges to jurisdiction** — a respondent arguing the tribunal has no authority to hear the case could signal they believe the underlying complaint has merit. Jurisdictional challenges that succeed can bury a meritorious complaint in delay.
- **Statute cited and any jurisdiction dispute** — the enabling statute the complainant cites shapes what remedies are available. Record the statute cited and any dispute the parties raise over which statute or forum governs the matter.
- **Prior complaints dismissed for procedural reasons** — a complainant who filed the same or similar complaint and had it dismissed for timeliness or jurisdictional reasons without a hearing on the merits.

### Competition and regulatory

- **Consent agreements** — when a regulator settles with a company rather than proceeding to a full hearing, the consent agreement will contain useful admissions of fact.
- **Undertakings in lieu of divestiture** — in merger reviews, an undertaking (behavioural remedy) instead of a structural one (forced sale) is a weaker outcome that may signal regulatory capture or inadequate enforcement.
- **Market definition disputes** — in competition matters, how the market is defined largely determines whether anticompetitive conduct is found. Record how the market is defined and what the respondent claims falls outside that definition.

### Human rights

- **Systemic findings** — a human rights decision finding systemic discrimination (affecting a class of people, not just the individual complainant) carries far more significance than an individual finding. The named complainant may be one of hundreds.
- **Comparator selection** — in some cases, human rights complaints may identify a comparator group.
- **Order with a remedy that depends on enforcement** — a human rights order imposing compensation, reinstatement, or a policy change is only as strong as its enforcement, and tribunals often lack enforcement tools and rarely monitor compliance. Record the remedy and any deadline as stated; whether the respondent complied is a lead to check later, not something the order itself shows.

### Privacy and information

- **Orders ignored** — privacy and access-to-information orders issued by commissioners are sometimes ignored, requiring the complainant to go to court for enforcement. Note the order and any compliance deadline. Where the decision itself refers to earlier orders against the same respondent, record them as stated — that is the pattern; otherwise log a lead to check whether earlier orders against this respondent went unenforced.
- **Findings of systemic failure** — a commissioner finding that an organization had no breach response plan, inadequate data retention policies, or systemic privacy failures.
- **Third-party disclosure** — access-to-information decisions where a third party (usually a company) objected to the disclosure of records about its activities and lost.

### Utility and rate regulation

- **Cross-subsidization findings** — a utility regulator finding that one class of ratepayers is subsidizing another may be politically significant and affect different communities differently.
- **Deferral accounts** — utilities sometimes defer costs to later rate applications. Accumulated deferral accounts represent future rate increases that are not visible in the current rate.

---

## Jurisdiction terminology

| Term | Jurisdiction | Meaning |
|------|-------------|---------|
| **Tribunal** | Universal | A quasi-judicial body with statutory authority to resolve disputes and make binding orders |
| **Adjudicator** | Universal | The decision-maker in a tribunal hearing |
| **Panel** | Universal | Multiple adjudicators hearing a matter together |
| **Complainant** | Universal | The person or organization that filed the complaint |
| **Respondent** | Universal | The person or organization against whom the complaint is made |
| **Mediation/conciliation** | Universal | An informal dispute resolution step before a formal hearing |
| **Summary dismissal** | Universal | Dismissal of a complaint without a full hearing |
| **Systemic remedy** | Universal | An order requiring organization-wide change rather than just relief for the individual complainant |
| **Consent agreement** | Universal | A negotiated settlement with the regulator, often containing admissions of fact |
| **CRTC** | Canada | Canadian Radio-television and Telecommunications Commission |
| **CER** | Canada | Canada Energy Regulator (formerly National Energy Board) |
| **CHRT** | Canada | Canadian Human Rights Tribunal |
| **CMA** | UK | Competition and Markets Authority |
| **ICO** | UK | Information Commissioner's Office |
| **FCC** | US | Federal Communications Commission |
| **FERC** | US | Federal Energy Regulatory Commission |

---

## Relationships to extract from administrative tribunal records

1. **Person / Organization → Proceeding**: Complainant, Applicant, Respondent, Intervener, Counsel
2. **Decision-maker → Proceeding**: Member or panel that decided the matter
3. **Decision-maker → Organization**: Prior appointments or affiliations the document states

Record these as facts, tagged with the entities they concern, not as relationships:

- What the respondent was ordered to do or pay
- The enabling statute and section the tribunal relied on
- Any earlier finding, order or consent agreement against the respondent that this decision mentions, with its date

---

## What investigators typically miss

1. **The minority dissent** — where a panel is split, the dissenting reasons often identify weaknesses in the majority's analysis.
2. **Consent agreements are not victories** — a consent agreement between a regulator and a company is often framed as an enforcement success, but the agreed-upon facts may represent only a fraction of what investigators found. The investigation report behind a consent agreement is a separate document and may be obtainable via FOI.
3. **Intervenor lists** — many tribunals allow third parties to intervene. Who intervened and on which side reveals the industry and advocacy landscape around the issue.
4. **Costs awards against complainants** — in some tribunals, an unsuccessful complainant can be ordered to pay the respondent's costs. This can have a chilling effect; a pattern of cost awards in a particular tribunal could be a systemic issue.
5. **Compliance monitoring** — an order to do something does not mean it was done. Some regulators have a compliance monitoring or follow-up process; the compliance record is as important as the order itself.
6. **The complaint that triggered the proceeding** — the formal decision rarely reproduces the original complaint in full. The original filing, available separately, may contain more specific factual allegations than what appears in the decision.
7. **Reconsideration and appeal decisions** — a significant percentage of tribunal decisions are reconsidered or appealed. The decision you have may have been overturned or modified by a subsequent proceeding.

---

## Sources and further reading

### Official and regulatory

- [CanLII — Canadian Legal Information Institute](https://www.canlii.org/) — Free, searchable database of decisions from Canadian courts and federal and provincial administrative tribunals, updated within two business days of issuance. The primary public access point for tribunal decisions in Canada.
- [Canadian Human Rights Tribunal — Decisions Search](https://www.chrt-tcdp.gc.ca/en/human-rights/search-human-rights-decisions) — Searchable database of CHRT decisions, with links to Federal Court and Supreme Court decisions that have interpreted the Canadian Human Rights Act.
- [UK Courts and Tribunals Judiciary — Tribunals Overview](https://www.judiciary.uk/about-the-judiciary/who-are-the-judiciary/judicial-roles/tribunals/) — Official description of the UK two-tier tribunal structure (First-tier and Upper Tribunal), chamber organization, and jurisdiction.
- [FCC — Enforcement Actions Database](https://www.fcc.gov/enforcement/orders) — Searchable archive of Federal Communications Commission adjudications, consent decrees, and enforcement orders.

### Practitioner and public interest

- [Council of Canadian Administrative Tribunals (CCAT)](https://www.ccat-ctac.org/) — National non-profit that supports and trains tribunal members across Canada; its resources and the *Canadian Journal of Administrative Law and Practice* are key references for tribunal practice.
- [Canadian Institute for the Administration of Justice (CIAJ)](https://ciaj-icaj.ca/en/) — Bilingual judicial education and research organization that publishes papers and proceedings on administrative law; the administrative law section of its library covers procedural fairness, consent agreements, and systemic remedies.

### Journalism resources

- [CanLII — Ontario Tribunals](https://www.canlii.org/en/on/) — Ontario-specific entry point for OLRB, CHRT, Ontario Energy Board, and other provincial tribunal decisions; useful starting point for cross-referencing a respondent's tribunal history.
