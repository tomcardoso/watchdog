---
description: an aircraft registration, flight log, airworthiness record, ADS-B flight track, safety investigation report, or similar aviation document
---
# Domain knowledge — Aircraft logs and aviation records

This skill is loaded by Watchdog when the document type is an aircraft registration, flight log, airworthiness record, ADS-B flight track, safety investigation report, or similar aviation document.

---

## Document types covered

- Aircraft registration database entries (Transport Canada, FAA, EASA, CASA, CAAC, etc.)
- Aircraft maintenance records and technical logs
- ADS-B flight tracking data (FlightAware, FlightRadar24, ADS-B Exchange)
- National aviation safety investigation reports (TSB, NTSB, AAIB, ATSB, etc.)
- Aviation occurrence reporting system records
- Air operator certificate (AOC) records
- Airworthiness directives (ADs) and service bulletins
- Airport landing fee records and flight manifests (where available)
- Private aviation charter records
- Pilot certification records
- In Canada: CADORS records; Civil Aircraft Register; Transport Canada airworthiness records
- In the US: FAA aircraft registration records; FAA Airmen Inquiry records; NTSB accident reports; ASRS confidential reports

---

## Fields to extract

| Field | What to look for |
|-------|-----------------|
| **Registration mark** | The national prefix and alphanumeric identifier (e.g. C-FXXX in Canada, N-number in the US, G- in UK, VH- in Australia) |
| **Aircraft type / model** | Manufacturer, model, and series |
| **Serial number** | The manufacturer's serial number — uniquely identifies the airframe |
| **Owner of record** | Legal registered owner (individual, company, or trust) |
| **Operator** | The entity operating the aircraft (may differ from owner) |
| **Certificate of airworthiness status** | Whether the aircraft is currently airworthy |
| **Date of manufacture** | Age of the airframe |
| **Engine type(s)** | Engine manufacturer, model, and count |
| **Flight date / route** | For flight tracking: departure and arrival airports and times |
| **Altitude and ground speed** | From ADS-B data |
| **Incident type** | Category of occurrence (accident, incident, serious incident) |
| **Injuries / fatalities** | For accidents: persons killed or injured |
| **Probable cause** | Investigative authority's finding of probable cause |

---

## Red flags — what to look for

### Ownership and registration

- **Aircraft registered to a numbered company or trust** — obfuscates the beneficial owner. Record the registered company as a lead for a corporate registry search.
- **Registration address that doesn't match the operator** — an aircraft registered at a law firm or accountant's address, or a PO box.
- **Lien on aircraft title** — an aircraft with an unregistered or unpaid lien may be operating under financial stress.
- **Registration lapsed or suspended** — an aircraft being flown without a valid registration is operating illegally.
- **Foreign-registered aircraft used domestically** — note where the registration jurisdiction differs from the aircraft's stated home base or operator location; routine domestic operation under another country's registration may be a way to avoid local oversight or for tax purposes. Log a lead to check the usage pattern.
- **Aircraft registered in a low-disclosure jurisdiction** — note registration in a jurisdiction known for tax or ownership advantages (Delaware, Isle of Man, Cayman Islands, or similar) while the aircraft operates elsewhere; log a lead to investigate the beneficial ownership.

### Flight patterns (ADS-B tracking)

- **Regular flights between a politician's home city and a location connected to a donor, lobbyist, or business associate** — the flight path is the connection.
- **Flights that land at private airports, airstrips, or FBOs** — private airports don't have the same public records as commercial airports; the flight track may show landings at locations not otherwise documented.
- **Emergency transponder codes visible in ADS-B data** — 7500 (hijack), 7600 (radio failure), 7700 (general emergency).
- **Disappearing from ADS-B coverage** — some aircraft operators block their ADS-B position from aggregators like FlightAware. ADS-B Exchange does not honor these blocks; it is the most complete public ADS-B source.
- **High-frequency flights to a single destination** — a private aircraft making repeated flights to a specific location (a resort, a corporate headquarters, a foreign city) establishes a relationship.
- **Flights at unusual hours** — late-night or early-morning flights by government or corporate aircraft may indicate urgency or a desire for reduced scrutiny.

### Maintenance and airworthiness

- **Outstanding airworthiness directives** — note any airworthiness directive the maintenance record lists as outstanding or not yet complied with; an applicable AD left uncomplied is a safety violation.
- **Maintenance performed by an uncertified organization** — aircraft maintenance must be performed by an approved maintenance organization. Maintenance records referencing uncertified organizations are irregular.
- **Long gap in maintenance log entries** — an aircraft with no log entries for an extended period may have had maintenance performed off-record or may have been flown without required inspections.

### Incidents and accidents

- **Safety investigation reports** — national aviation safety authorities (TSB in Canada, NTSB in the US, AAIB in the UK, ATSB in Australia, BEA in France) assign investigators to significant aviation occurrences. Final reports include factual findings, safety analysis, and safety recommendations.
- **Probable cause findings involving maintenance or design** — a systemic cause (not just pilot error) may implicate the manufacturer, maintenance organization, or operator.

---

## Terminology

| Term | Meaning |
|------|---------|
| **ADS-B** | Automatic Dependent Surveillance–Broadcast — the transponder system that broadcasts an aircraft's GPS position; the basis of public flight tracking |
| **ADS-B Exchange** | A community-run ADS-B aggregator that does not honor operator blocking requests — the most complete public source |
| **FlightAware / FlightRadar24** | Commercial ADS-B aggregators that honor operator blocking |
| **AOC** | Air Operator Certificate — the certificate required to operate a commercial air service |
| **AMO** | Approved Maintenance Organization — an organization certified to perform aircraft maintenance |
| **AD** | Airworthiness Directive — a mandatory inspection or modification order issued by a regulatory authority |
| **FBO** | Fixed Base Operator — a commercial operation at an airport providing fuel, hangars, and services; often used by private aviation |
| **METAR / NOTAM** | Meteorological Aerodrome Reports / Notices to Air Missions — The official localized weather observations and critical airspace alerts active at the time of a flight |
| **VFR / IFR** | Visual Flight Rules / Instrument Flight Rules — the operating conditions under which a flight is conducted |
| **Squawk code** | A four-digit transponder code that identifies an aircraft to ATC; 7700 signals an emergency |
| **C-registration** | Canadian civil aircraft registration prefix — most Canadian civil aircraft are registered with C-F or C-G prefixes |
| **N-number** | US aircraft registration prefix — all US civil aircraft have an N-number |
| **CADORS** | Civil Aviation Daily Occurrence Reporting System — Transport Canada's public database of aviation incidents |
| **TSB** | Transportation Safety Board of Canada — investigates aviation, rail, marine, and pipeline accidents |
| **NTSB** | National Transportation Safety Board — the US equivalent |
| **AAIB** | Air Accidents Investigation Branch — UK aviation safety authority |
| **ATSB** | Australian Transport Safety Bureau |
| **FAA Registry** | The US database of all registered N-number aircraft — publicly searchable at registry.faa.gov |
| **Civil Aircraft Register (Canada)** | Transport Canada's database of all registered Canadian civil aircraft — publicly searchable at tc.canada.ca |

---

## Relationships to extract from aviation records

1. **Aircraft → Owner**: Registered owner (individual or company) with registration dates
2. **Aircraft → Operator**: Operating entity if different from owner
3. **Person → Aircraft**: Pilot, where the record names one

Record these as facts, tagged with the entities they concern, not as relationships:

- Each tracked flight: route, date, time and altitude
- Each safety occurrence: date, location and finding
- Pilot certificates and ratings, with their dates

---

## What investigators typically miss

1. **The beneficial owner vs. the registered owner** — a trust, LLC, or numbered company holds the registration. The real owner is found by piercing the corporate structure. In the US, the FAA registry sometimes shows a trustee address (Wilmington, DE is a common giveaway for Delaware trust structures).
2. **ADS-B Exchange for unblocked tracking** — commercial flight trackers honor requests by operators to suppress their position data. ADS-B Exchange, run by volunteers, does not. It is the authoritative source for confirming a flight that was blocked on FlightAware.
3. **Historical flight data** — ADS-B Exchange and other databases retain months to years of historical position data. Subpoenaed government aircraft logs can be cross-checked against public ADS-B records.
4. **The maintenance logbook** — for an accident, the maintenance logbook is the most important document after the safety investigation report. It shows the history of the airframe and any prior issues.
5. **Lien and registration history** — the FAA Aircraft Registry includes lien filings and historical registration data. A chain of ownership through multiple shell companies is a red flag for financial irregularity or asset concealment.
6. **Correlation with other records** — an aircraft flight to a destination on a specific date, cross-referenced with a hotel record, calendar entry, or expense report for the same date, creates a corroborated fact. The flight track alone is evidence of opportunity.
7. **An operator's prior safety record** — occurrence reporting systems are public and searchable by operator, but a single report won't show the pattern. An operator with multiple prior incidents becomes visible only by searching across occurrences, or by comparing against prior incidents.

---

## Sources and further reading

### Official and regulatory
- [Transport Canada — Canadian Civil Aircraft Registry (CCARCS)](https://wwwapps.tc.gc.ca/saf-sec-sur/2/ccarcs-riacc/RchSimp.aspx) — Transport Canada's searchable database of all registered Canadian civil aircraft; search by registration mark, serial number, or owner name
- [FAA — Aircraft Registry (registry.faa.gov)](https://registry.faa.gov/aircraftinquiry) — The US Federal Aviation Administration's public aircraft inquiry system; searchable by N-number, serial number, or owner; includes lien filings and historical registration data
- [TSB Canada — Air transportation safety investigations and reports](https://www.tsb.gc.ca/eng/rapports-reports/aviation/index.html) — Transportation Safety Board of Canada's public index of aviation occurrence investigations from 1990 to present; includes final reports with factual findings, safety analysis, and probable cause determinations
- [NTSB — Aviation Investigation Search](https://www.ntsb.gov/Pages/AviationQueryv2.aspx) — National Transportation Safety Board's searchable database of US civil aviation accidents and incidents from 1962 to present; includes full investigation reports and the CAROL case analysis tool
- [Transport Canada — CADORS (Civil Aviation Daily Occurrence Reporting System)](https://wwwapps.tc.gc.ca/saf-sec-sur/2/cadors-screaq/m.aspx?lang=eng) — Transport Canada's public database of aviation occurrences involving Canadian-registered aircraft and Canadian airports; searchable by operator, aircraft type, aerodrome, and date range

### Practitioner and public interest
- [ADS-B Exchange — About](https://www.adsbexchange.com/about/) — Community-run ADS-B aggregator that does not honor operator blocking requests; the most complete public source for flight position data including aircraft whose operators have suppressed their tracks on commercial flight trackers
