"""The demo vault's finalizer-stage content: what the canned model says when reconciliation,
entity synthesis, timeline de-duplication, request de-duplication and the briefing are asked.

Fictional throughout (see `demo_cast`). Per-document extraction content lives in `demo_docs_a` and
`demo_docs_b`; this module holds everything that needs the whole set of documents at once.
"""

from __future__ import annotations

# Candidate duplicate pairs the reconciler confirms: (id, id, id to keep, reason).
MERGES = [
    ("planning-and-procurement-committee", "planning-procurement-committee",
     "planning-and-procurement-committee",
     "Same standing committee of Council; the audit report writes 'and' as an ampersand."),
    ("port-calder-land-registry", "port-calder-land-registry-office", "port-calder-land-registry-office",
     "The same land registry; the audit report drops 'Office' from the name."),
]

# Contradictions the reconciler reports across documents: entity, label, then each side's value,
# document slug (the filename stem, as `write_vault._doc_slug` makes it) and page.
# `a_cite`/`b_cite` name a phrase of the fact each side comes from; the canned reconcile model
# returns that fact's short id (`a_fact`/`b_fact`), as the real one is asked to (D283).
CONTRADICTIONS = [
    dict(entity_id="lot-14-dockside-road", label="Purchase price of 14 Dockside Road",
         a_value="$3,900,000 (Report CR-2022-011, as approved by Council)", a_doc="council-minutes-2022-02-08",
         a_page=2, b_value="$4,350,000 (stated consideration, Instrument PC-447119)",
         b_doc="parcel-register-14-dockside-road", b_page=1,
         a_cite="Report CR-2022-011 recommended buying", b_cite="stated consideration of $4,350,000"),
    dict(entity_id="marcus-teague", label="Teague's authority on the transfer date",
         a_value="Resigned as director of 7714882 Holdings Ltd. effective January 15, 2022",
         a_doc="7714882-holdings-corporate-profile", a_page=2,
         b_value="Signed the February 28, 2022 transfer as Director of the vendor",
         b_doc="parcel-register-14-dockside-road", b_page=2,
         a_cite="records Marcus Teague's resignation", b_cite="executed for 7714882 Holdings Ltd. by Marcus Teague"),
    dict(entity_id="northgate-civil-works", label="Value of the Pier 9 contract",
         a_value="Not to exceed $48,600,000 (Council resolution)", a_doc="council-minutes-2022-04-26",
         a_page=2, b_value="Total Contract Price $52,340,000", b_doc="contract-c-2022-041-pier-9-servicing",
         b_page=2, a_cite="Report CR-2022-029 recommended awarding",
         b_cite="Total Contract Price is $52,340,000"),
    dict(entity_id="dana-whitcombe", label="Disclosure of the Whitcombe-Teague relationship",
         a_value="Says she disclosed it to the City Clerk in writing on April 11, 2022",
         a_doc="whitcombe-letter-to-integrity-commissioner", a_page=1,
         b_value="No declarations of pecuniary interest were made on April 26, 2022",
         b_doc="council-minutes-2022-04-26", b_page=1,
         a_cite="disclosed the relationship to the City Clerk",
         b_cite="No declarations of pecuniary interest were made at the April 26"),
    dict(entity_id="pier-9", label="Pier 9 berth permit expiry",
         a_value="Permits expire September 30, 2022 (staff report to Council)",
         a_doc="council-minutes-2022-04-26", a_page=2,
         b_value="Permits renewed March 3, 2022 for a term ending December 31, 2025",
         b_doc="harbour-authority-annual-report-2022", b_page=3,
         a_cite="berth permits expire on September 30, 2022", b_cite="renewed the Pier 9 berth permits"),
    dict(entity_id="city-of-port-calder", label="How the Pier 9 contract was procured",
         a_value="Awarded 'following a competitive process'", a_doc="news-release-pier-9-award", a_page=1,
         b_value="Not competitively procured; no justification on file",
         b_doc="city-auditor-procurement-review-ar-2023-04", b_page=2,
         a_cite="following a competitive process", b_cite="not competitively procured"),
    # Found only once the sample's waiting files are added (D307): the site meeting notes treat
    # paying Tideway directly as an open question a month after the register shows the City did.
    dict(entity_id="tideway-marine-services", label="Whether the City may pay Tideway directly",
         a_value="The City paid Tideway $1,640,000 directly on August 15, 2022",
         a_doc="capital-payment-register-2022", a_page=2,
         b_value="On September 14, 2022 the Contract Administrator had still to confirm whether direct "
                 "payment of Tideway's invoices is permitted",
         b_doc="site-meeting-notes-2022-09-14", b_page=1,
         a_cite="paid $1,640,000 directly to Tideway", b_cite="whether direct payment of Tideway"),
]

# Entity synthesis: id -> (summary, analysis). Only entities that recur across documents get one.
SYNTHESIS = {
    "dana-whitcombe": (
        "Dana Whitcombe is the Ward 4 city councillor who chairs the Planning and Procurement Committee. She "
        "moved both Council motions at the centre of this investigation: the February 8, 2022 purchase of 14 "
        "Dockside Road and the April 26, 2022 award of the Pier 9 contract {{voted 8 to 3}}{{voted 7 to 3}}. Meridian's lobbyist reported three "
        "contacts with her between November 2021 and April 2022 {{reported a meeting with Councillor Dana Whitcombe about}}"
        "{{reported a meeting with Whitcombe about procurement}}, and she is the sister-in-law of Marcus "
        "Teague, the former director of the company that sold the City the property {{is her brother-in-law}}.",
        "The minutes of both meetings ([[documents/council-minutes-2022-02-08|February 8]], "
        "[[documents/council-minutes-2022-04-26|April 26]]) record no declaration of interest. Whitcombe's "
        "own [[documents/whitcombe-letter-to-integrity-commissioner|letter to the Integrity Commissioner]] "
        "says she disclosed the family relationship to the City Clerk on April 11, 2022 and was told it was "
        "on file {{because the Clerk advised her}}; the Clerk's record of that disclosure has not been seen. The "
        "[[documents/city-auditor-procurement-review-ar-2023-04|City Auditor]] flagged the absence of a "
        "recorded conflict, and the Integrity Commissioner's inquiry (IC-2022-07) is still open."),
    "marcus-teague": (
        "Marcus Teague was the first director and president of 7714882 Holdings Ltd., the numbered company "
        "that bought 14 Dockside Road in April 2021 and sold it to the City ten months later. The registry "
        "records his resignation effective January 15, 2022, when Meridian's chief executive replaced him "
        "{{records Marcus Teague's resignation}}. He "
        "is the brother-in-law of Councillor Dana Whitcombe.",
        "The [[documents/parcel-register-14-dockside-road|land title]] shows Teague signing the February 28, "
        "2022 transfer to the City as a director {{executed for 7714882 Holdings Ltd. by Marcus Teague}}, six weeks after the registry's "
        "[[documents/7714882-holdings-corporate-profile|Notice of Change]] says he resigned. Either the "
        "filing or the transfer is wrong about who could bind the company that day."),
    "7714882-holdings-ltd": (
        "7714882 Holdings Ltd. is a numbered company incorporated March 9, 2021. It bought 14 Dockside Road "
        "from the Estate of Albert Kessler for $1,150,000 {{transferred 14 Dockside Road to 7714882 Holdings Ltd. for $1,150,000}} "
        "and sold it to the City of Port Calder on February 28, 2022 for $4,350,000 {{stated consideration of $4,350,000}}{{City paid $4,350,000 to 7714882}}. In January 2022 its director changed from Marcus Teague to Meridian chief "
        "executive Tomasz Wieczorek and its registered office moved to Meridian's address.",
        "The company held the property for about ten months and resold it at roughly 3.8 times its cost, to a "
        "buyer whose price was nearly three times the City's own appraisal. The registry records no "
        "beneficial owner {{does not record the beneficial owners}}."),
    "lot-14-dockside-road": (
        "14 Dockside Road (Lot 14, Plan DP-2217) is the last privately held parcel on the Pier 9 approach. The "
        "Estate of Albert Kessler held it from 1987 until April 2021; 7714882 Holdings Ltd. owned it until the "
        "City bought it on February 28, 2022.",
        "Three prices circulate: $1,420,000 (the December 2021 appraisal {{market value of 14 Dockside Road at $1,420,000}}, released in "
        "[[documents/foi-response-lot-14-appraisal|January 2023]]), $3,900,000 (what "
        "[[documents/council-minutes-2022-02-08|Council approved]]) and $4,350,000 (the "
        "[[documents/parcel-register-14-dockside-road|land title]] and the City's own payment on March 4, "
        "2022 {{City paid $4,350,000 to 7714882}}). Council was told an appraisal supported its price {{described as the amount supported}}; the "
        "appraisal says otherwise {{not derived from the released appraisal}}."),
    "northgate-civil-works": (
        "Northgate Civil Works Ltd. is the Port Calder contractor that won the $48,600,000 Pier 9 marine "
        "servicing contract (C-2022-041) without a public tender {{no public call for tenders}}. It is a wholly owned subsidiary of "
        "Meridian Shoreline Developments Inc., shares Meridian's building at 410 Wharf Street, and was paid "
        "$23,120,000 in four progress payments by September 30, 2022 {{totalled $23,120,000 over four}}.",
        "The executed [[documents/contract-c-2022-041-pier-9-servicing|contract price]] is $52,340,000, which "
        "is $3,740,000 more than [[documents/council-minutes-2022-04-26|Council approved]]. A "
        "[[documents/citizens-v-city-reasons-for-judgment|court]] set the award aside as to unperformed work "
        "on November 30, 2023, and Northgate intervened in that case. Council's April 2022 vote was taken "
        "without being told of the Meridian link."),
    "meridian-shoreline-developments": (
        "Meridian Shoreline Developments Inc. is a Port Calder developer led by chief executive Tomasz "
        "Wieczorek. It has retained Strathmore Public Affairs to lobby the City since October 4, 2021 on the "
        "Harbourfront Lands, including the City's purchase of 14 Dockside Road and the Pier 9 servicing "
        "contract, and it owns Northgate Civil Works, the contractor that won that contract. Blackwater "
        "Capital Partners holds 35 percent of Meridian.",
        "Meridian's chief executive became director of 7714882 Holdings six weeks before it sold the City "
        "the property Meridian had [[documents/lobbyist-registration-lr-2021-0377|registered to lobby the "
        "City to buy]], and witnessed the [[documents/contract-c-2022-041-pier-9-servicing|Pier 9 contract]] "
        "for its subsidiary. The common thread is control of both sides of two City transactions."),
    "tomasz-wieczorek": (
        "Tomasz Wieczorek is chief executive officer of Meridian Shoreline Developments Inc. He became "
        "director and president of 7714882 Holdings Ltd. on January 15, 2022 and witnessed the Pier 9 "
        "contract for Northgate on May 17, 2022.",
        None),
    "strathmore-public-affairs": (
        "Strathmore Public Affairs Inc. is the lobbying firm registered (LR-2021-0377) to lobby the City for "
        "Meridian Shoreline Developments Inc. Its senior partner, Helen Okafor-Reyes, addressed Council in "
        "support of the Pier 9 award on April 26, 2022.",
        None),
    "helen-okafor-reyes": (
        "Helen Okafor-Reyes is the senior partner at Strathmore Public Affairs Inc. and Meridian's registered "
        "lobbyist. She reported meetings or calls with Councillor Whitcombe on November 17, 2021, February "
        "2, 2022 and April 12, 2022, met Procurement Director Leonard Pike on April 14, 2022, and spoke to "
        "Council on April 26, 2022.",
        "The first two contacts with Whitcombe bracket the February 8 vote on 14 Dockside Road; the third "
        "came a week before the committee recommended the Pier 9 award."),
    "leonard-pike": (
        "Leonard Pike is the City's Director of Procurement and Real Property. He authored the reports "
        "recommending the purchase of 14 Dockside Road and the sole-source award of the Pier 9 contract, and "
        "approved every payment in the 2022 capital register under delegated authority.",
        "Pike told Council that staff knew of no conflict affecting Northgate, and that the Pier 9 berth "
        "permits would expire in September 2022; the Harbour Authority had already renewed them to 2025. He "
        "met Meridian's lobbyist on April 14, 2022, twelve days before the vote. In his management response "
        "to the [[documents/city-auditor-procurement-review-ar-2023-04|auditor's report]] he disputes the "
        "findings on the procurement method and the property price."),
    "city-of-port-calder": (
        "The City of Port Calder bought 14 Dockside Road in February 2022 and awarded the Pier 9 marine "
        "servicing contract in April 2022. Its auditor, its Harbour Authority partner and a court have each "
        "documented departures from the procurement by-law in those two transactions.",
        "The City's [[documents/news-release-pier-9-award|May 2022 news release]] described the award as "
        "following a competitive process; the [[documents/city-auditor-procurement-review-ar-2023-04|auditor]] "
        "found it was not."),
    "port-calder-city-council": (
        "Port Calder City Council approved the purchase of 14 Dockside Road by an 8 to 3 vote on February 8, "
        "2022 and the Pier 9 award by 7 to 3 on April 26, 2022. In November 2023 a court ordered it to "
        "reconsider the award.",
        None),
    "planning-and-procurement-committee": (
        "The Planning and Procurement Committee is the standing committee of Council, chaired by Dana "
        "Whitcombe, that reviewed and recommended both the 14 Dockside Road purchase (January 31, 2022) and "
        "the Pier 9 award (April 19, 2022).",
        None),
    "pier-9": (
        "Pier 9 is the working berth on Calder Harbour whose approach channel, quay wall and underground "
        "servicing are the subject of Contract C-2022-041. The Harbour Authority holds the water lot and "
        "permits; the City manages the works.",
        "The urgency given for skipping a tender, berth permits expiring on September 30, 2022, does not "
        "survive the [[documents/harbour-authority-annual-report-2022|Harbour Authority's own record]] of a "
        "renewal to December 31, 2025."),
    "port-calder-harbour-authority": (
        "The Port Calder Harbour Authority operates Calder Harbour, declared the 38-acre Harbourfront Lands "
        "surplus in June 2019, issues the Pier 9 berth permits and contributed $6,200,000 to the Pier 9 "
        "shoreline works.",
        None),
    "tideway-marine-services": (
        "Tideway Marine Services Ltd. owns the Dredge Calder Princess and dredged the Pier 9 approach "
        "channel from June to November 2022 as Northgate's subcontractor. The City nonetheless paid it "
        "$1,640,000 directly on August 15, 2022.",
        "A direct City payment to a subcontractor is unexplained; neither the subcontract nor the invoice "
        "has been seen."),
    "harbourline-engineering": (
        "Harbourline Engineering Inc. is the City's Contract Administrator for the Pier 9 works, certifying "
        "Northgate's progress claims, and was paid $610,500 for Phase 2 design services in early 2022.",
        None),
    "macaskill-rowe-appraisals": (
        "Macaskill & Rowe Appraisals Ltd. prepared the only independent appraisal of 14 Dockside Road on file: "
        "$1,420,000 as of December 10, 2021, in a report marked for internal budgeting only. The City paid "
        "it $18,500 on January 31, 2022.",
        None),
    "anita-sandhu": (
        "Anita Sandhu is Port Calder's City Clerk and access coordinator. She signed the Pier 9 contract and "
        "represented the City on the 14 Dockside Road transfer, and issued the January 2023 decision "
        "releasing the appraisal. Councillor Whitcombe says she gave the Clerk a written disclosure on "
        "April 11, 2022.",
        None),
    "robert-delacroix": (
        "Robert Delacroix is the Mayor of Port Calder. He presided over both Council meetings, signed the "
        "Pier 9 contract and announced the award, calling it a landmark investment.",
        None),
    "410-wharf-street": (
        "410 Wharf Street is the Port Calder office address shared by Meridian Shoreline Developments "
        "(Suite 1200), Northgate Civil Works (Suite 1100) and, from January 2022, the registered office of "
        "7714882 Holdings Ltd.",
        "A shared address is the plainest documentary link among the three companies."),
    "harbourfront-lands": (
        "The Harbourfront Lands are 38 acres of former rail yard and bulk terminal that the Harbour "
        "Authority declared surplus in June 2019. Their redevelopment is the subject of Meridian's "
        "lobbying and of the City's 2022 capital program.",
        None),
    "calder-citizens-for-open-government": (
        "Calder Citizens for Open Government is a community group chaired by Samir Haddad. It complained to "
        "the Integrity Commissioner on July 8, 2022 and won a judicial review of the Pier 9 award in "
        "November 2023.",
        None),
    "integrity-commissioner-inquiry-ic-2022-07": (
        "Integrity Commissioner Inquiry IC-2022-07 examines the complaint, filed July 8, 2022, that "
        "Councillor Whitcombe had an undeclared conflict in the Pier 9 award. The Commissioner gave notice "
        "on July 20, 2022; Whitcombe answered by letter on August 2, 2022.",
        "The Superior Court expressly left the conflict question to this inquiry; no decision has been "
        "published."),
    "victor-anand": (
        "Victor Anand is a Port Calder city councillor from Ward 2. He seconded both motions at the centre of "
        "this investigation, the February 8, 2022 purchase of 14 Dockside Road and the April 26, 2022 Pier 9 "
        "award, each moved by Dana Whitcombe.",
        None),
    "nadia-ferreira": (
        "Nadia Ferreira is the Ward 1 councillor who voted against the 14 Dockside Road purchase and asked "
        "staff for a report on the City's real property disclosure practices. She was absent for the Pier 9 "
        "vote on April 26, 2022.",
        None),
    "ben-oyelaran": (
        "Ben Oyelaran is the Ward 6 councillor who twice asked questions staff could not satisfy: why the "
        "appraisal of 14 Dockside Road was not attached to the report, and whether the Pier 9 contractor was "
        "affiliated with parties lobbying the City. He voted against both motions.",
        None),
    "calder-harbour": (
        "Calder Harbour is the working port on which the Pier 9 works are being carried out. The Port Calder "
        "Harbour Authority operates it.",
        None),
    "port-calder-city-hall": (
        "Port Calder City Hall at 1 Civic Square houses Council Chamber, where the February 8 and April 26, "
        "2022 meetings were held, and the offices of the City Clerk and the Procurement and Real Property "
        "division.",
        None),
    "port-calder-land-registry-office": (
        "The Port Calder Land Registry Office keeps the parcel register for 14 Dockside Road. The City "
        "Auditor cites its record of the $4,350,000 sale price against the $3,900,000 in Council's minutes.",
        None),
    "dredge-calder-princess": (
        "The Dredge Calder Princess is a dredging vessel owned by Tideway Marine Services and used on the "
        "Pier 9 approach channel in 2022.",
        None),
    "ministry-of-municipal-affairs": (
        "The Provincial Ministry of Municipal Affairs contributed $9,000,000 to the Pier 9 programme in "
        "September 2022 under the Waterfront Infrastructure Program.",
        None),
    "office-of-the-integrity-commissioner": (
        "The Office of the Integrity Commissioner, led by Elaine Fortier, investigates complaints about "
        "councillors' conduct, including IC-2022-07, and told the City Auditor of the family link between "
        "Whitcombe and Teague.",
        None),
}

# Entity synthesis once the sample's waiting files are added (D307): id -> (a phrase of the new
# fact that selects it, summary, analysis). Used in place of `SYNTHESIS` when the entity's facts
# include that phrase.
SYNTHESIS_LATER = {
    "tideway-marine-services": (
        "asked that its next invoice",
        "Tideway Marine Services Ltd. owns the Dredge Calder Princess and dredged the Pier 9 approach "
        "channel from June to November 2022 as Northgate's subcontractor. The City paid it $1,640,000 "
        "directly on August 15, 2022 {{paid $1,640,000 directly to Tideway}}, and at a September 14 site "
        "meeting Tideway asked that its next invoice go to the City directly {{asked that its next invoice}}.",
        "The site meeting treated direct payment as an open question, with the Contract Administrator to "
        "confirm whether it is permitted {{whether direct payment of Tideway}}, a month after the City had "
        "already paid Tideway that way. Neither the subcontract nor the invoice has been seen."),
}

# Two briefings, one per ingest batch: the early run covers four documents from the City's side of
# the story; the main run adds the registry, lobbying, audit and court records that connect them.
# Each `account` part is (heading or None, text), as `schemas.BRIEFING` has it. `changes` (D509)
# compares the new records with the first four, whose facts the prompt shows as KNOWN BEFORE.
BRIEFINGS = {
    "early": {
        "headline": "The City paid far more for 14 Dockside Road than its own appraisal said the land was worth",
        "account": [
            (None,
             "These four documents are the City's own record of two waterfront deals: buying the lot at "
             "14 Dockside Road, and hiring Northgate Civil Works to service Pier 9.\n\n"
             "An appraisal released under access to information put the lot's market value at $1,420,000 "
             "{{market value of 14 Dockside Road at $1,420,000}}. The City's payment register shows it paid "
             "$4,350,000 {{City paid $4,350,000 to 7714882}}.\n\n"
             "The Pier 9 contract is priced at $52,340,000 {{Total Contract Price is $52,340,000}}, which is "
             "$3,740,000 more than the City announced. It also names Northgate's owner, Meridian Shoreline "
             "Developments. The announcement does not."),
        ],
        "not_shown": [
            "Who owns the numbered company that sold the lot.",
            "Whether Council knew Northgate belonged to Meridian when it approved the contract.",
        ],
        "next_steps": [
            "Get the seller's corporate profile and the lot's title history, which would show who gained from the price.",
            "Ask the City for the second valuation of the lot, which it says it cannot find.",
            "Ask why the City paid Tideway Marine Services directly when Tideway works for Northgate.",
        ],
    },
    # The sample's waiting files, once the reporter adds them (D307).
    "waiting": {
        "headline": "The City paid a Pier 9 subcontractor directly a month before anyone confirmed it could",
        "account": [
            (None,
             "These are two working records from the Pier 9 job: a third change order, and notes from a site "
             "meeting on September 14, 2022.\n\n"
             "At the meeting, Tideway Marine Services, which dredges for Northgate, asked to send its next "
             "invoice to the City instead {{asked that its next invoice}}. The Contract Administrator was "
             "still to confirm whether that is allowed {{whether direct payment of Tideway}}. The payment "
             "register already in this investigation shows the City had paid Tideway $1,640,000 directly on "
             "August 15.\n\n"
             "The change order adds $1,180,000 for quay-wall piling. Leonard Pike, the City's procurement "
             "director, approved it {{approved Change Order 3}}, and no other approval appears on it."),
        ],
        "not_shown": [
            "How much of the contract's $3,740,000 contingency allowance is left after three change orders.",
        ],
        "next_steps": [
            "Ask the City for Change Orders 1 and 2 and the running total against the allowance.",
            "Ask Harbourline Engineering whether it ever confirmed that Tideway could be paid directly, and when.",
        ],
    },
    "main": {
        "headline": "Meridian was on both sides of the City's land purchase and its Pier 9 contract",
        "account": [
            (None,
             "These ten records connect the two deals. Meridian Shoreline Developments owns Northgate, which won "
             "the Pier 9 contract without a tender. Meridian's chief executive, Tomasz Wieczorek, also became "
             "the director of 7714882 Holdings, which sold the City 14 Dockside Road, weeks before the sale "
             "{{records Marcus Teague's resignation}}."),
            ("The councillor",
             "The director Wieczorek replaced, Marcus Teague, is Councillor Dana Whitcombe's brother-in-law "
             "{{is her brother-in-law}}. Whitcombe moved both motions, which passed 8 to 3 and 7 to 3 "
             "{{voted 8 to 3}}{{voted 7 to 3}}. In a letter to the Integrity Commissioner, Whitcombe says she "
             "told the Clerk about the connection. The minutes of the two meetings record no disclosure."),
            ("What Council was told",
             "Council approved $3,900,000 for the lot, and the City paid $450,000 more "
             "{{could not reconcile the Land Registry}}. Staff said the Pier 9 berth permits were about to "
             "expire {{berth permits expire on September 30, 2022}}. They had been renewed to 2025 seven weeks "
             "before the vote {{renewed the Pier 9 berth permits}}."),
            ("How it ended",
             "The City Auditor made five findings against the procurement. In November 2023 a court set the "
             "Pier 9 award aside for the work not yet done."),
        ],
        "changes": [
            "The appraisal already here put the lot at $1,420,000 {{market value of 14 Dockside Road at $1,420,000}}. "
            "Council was told an appraisal supported $3,900,000 {{described as the amount supported}}. The one the "
            "City released does not.",
            "The earlier documents left open whether Council knew Northgate belonged to Meridian. Asked about "
            "affiliations before the vote, the procurement director said only that Northgate was a local firm in good "
            "standing {{asked by Councillor Oyelaran}}.",
        ],
        "story_ideas": [
            "The City paid about three times its own appraisal to a company tied to a voting councillor's family "
            "{{City paid $4,350,000 to 7714882}}{{is her brother-in-law}}. Still to confirm: who owned the company, "
            "and what the councillor told the Clerk.",
        ],
        "not_shown": [
            "Who owns 7714882 Holdings: the registry does not record it {{does not record the beneficial owners}}.",
            "Whether the City appealed the court's decision.",
        ],
        "next_steps": [
            "Get the Clerk's record of the April 11, 2022 disclosure Whitcombe describes, which would settle the "
            "conflict between the letter and the minutes.",
            "Ask the City how the land transfer came to be signed by Teague as a director, six weeks after his resignation.",
            "Check the court file for a notice of appeal.",
        ],
    },
}

# The story so far (D510), written once there is a second batch. `matters` parts are (heading, text);
# the last is added only once the sample's waiting files are in.
STORY = {
    "headline": "One developer was behind both the land Port Calder bought above its appraised value and the Pier 9 contract",
    "summary": "This investigation follows two waterfront deals the City of Port Calder made in 2022: buying the lot at 14 "
               "Dockside Road, and hiring Northgate Civil Works for Pier 9 without a tender. Records from the City, its "
               "Auditor and the companies registry show the same developer, Meridian Shoreline Developments, behind both. "
               "The documents do not show who gained from the land price.",
    "matters": [
        ("The land deal",
         "The City paid $4,350,000 for the lot in February 2022 {{stated consideration of $4,350,000}}. Its own appraisal put "
         "the market value at $1,420,000 {{market value of 14 Dockside Road at $1,420,000}}, and Council had approved "
         "$450,000 less than was paid {{could not reconcile the Land Registry}}. The seller was a numbered company. Weeks "
         "before the sale, Meridian's chief executive, Tomasz Wieczorek, replaced Marcus Teague as its director "
         "{{records Marcus Teague's resignation}}."),
        ("The Pier 9 contract",
         "Council gave the work to Northgate, which Meridian owns, without calling for tenders. Staff said the berth "
         "permits were about to expire {{berth permits expire on September 30, 2022}}, but they had been renewed seven "
         "weeks before {{renewed the Pier 9 berth permits}}. In November 2023 a court set the award aside for the work "
         "not yet done."),
        ("The councillor",
         "Councillor Dana Whitcombe moved both motions {{voted 8 to 3}}{{voted 7 to 3}}. Teague is Whitcombe's "
         "brother-in-law {{is her brother-in-law}}. The Integrity Commissioner has opened an inquiry."),
    ],
    "waiting": ("Payments to a subcontractor",
                "Tideway Marine Services, which dredges for Northgate, asked in September 2022 to bill the City directly "
                "{{asked that its next invoice}}. The City had already paid it that way in August. No document shows who "
                "allowed it."),
    "disputed": [
        "Whitcombe says she told the Clerk in writing about the family connection before the Pier 9 vote. The minutes "
        "record no disclosure {{no member declared a pecuniary interest at the february 8}}.",
        "The City announced a competitive process for Pier 9. Its Auditor found none.",
    ],
    "missing": [
        "Who owns 7714882 Holdings: the registry does not record it {{does not record the beneficial owners}}.",
        "Whether the City appealed the court's decision.",
        "Who approved paying more for the lot than Council had authorized.",
    ],
    "story_ideas": [
        "The City paid three times its own appraisal to a company tied to a voting councillor's family. Still to confirm: "
        "who owned the company, and what the councillor told the Clerk.",
    ],
}

# Timeline events that restate one another when they land on the same date: any two events on a date
# that each contain a phrase from the same group are the same fact. Identical text always matches.
DEDUP_GROUPS = [
    ["voted 7 to 3", "approved the award on april 26"],
    ["permits were renewed", "renewed the pier 9 berth permits"],
    ["4,350,000 for 14 dockside road", "transferred 14 dockside road to the city"],
    ["notice about the complaint", "opened inquiry ic-2022-07"],
]

# A month-dated event restating a day-dated one (coarse phrase, precise phrase).
PRECISION_PAIRS = [("begin in june 2022", "mobilization under the contract begins")]

# Document requests that ask for the same thing in different words.
REQUEST_GROUPS = [
    ["subcontract between northgate", "northgate's subcontract"],
    ["competitive-process"],
]

# Likely sources of document requests that name the same place (D334), as a careful model would
# group them: the City's procurement office under its short name and under its division's name.
# The clerk, the finance department and the City itself stay apart.
SOURCE_GROUPS = [("procurement and real property", "City Procurement and Real Property")]

# Relationship wordings that name the same relationship (D291), as a careful model would group them:
# the judgment calls Marisol Fernandes counsel for the citizens' group, the councillor's letter its
# lawyer. The canned model keeps every other pair holding two wordings in the story apart (a
# director and a president, a subsidiary and an affiliate, an owner and an operator, a contract
# award and a payment); a partner and a senior partner, which the prompt now lets a model group,
# are also left apart here so the demo shows one grouping.
RELATIONSHIP_GROUPS = [("counsel for", "lawyer for")]


# Which of Review's items are worth the reporter's time (D492): phrases that name one item, its
# place, and for the list its title and reason. Every other item is `other`.
REVIEW_PLACES: list[tuple] = [
    (("conflict about", "how the pier 9 contract was procured"), "worth",
     "Was the Pier 9 contract ever put out to competition, as the City said",
     "The City's own audit found no competitive process and no justification on file, so the public statement may be false."),
    (("conflict about", "permit expiry"), "worth",
     "Council was told the Pier 9 permits were about to expire after they had been renewed",
     "The expiry was the reason given for skipping a tender. Knowing who had the renewal would show whether staff misinformed Council."),
    (("conflict about", "teague's authority"), "worth",
     "Marcus Teague signed the Dockside Road transfer weeks after he is recorded as resigning",
     "It would settle who controlled the company that sold the property to the City."),
    (("conflict about", "purchase price of 14 dockside road"), "worth",
     "The land register shows a higher price for 14 Dockside Road than Council approved",
     "The gap is $450,000, and no document in hand explains who approved it."),
    (("conflict about", "disclosure of the whitcombe-teague relationship"), "worth",
     "Did Councillor Whitcombe disclose the family connection before the Pier 9 vote",
     "She says she did in writing; the minutes show no declaration. The Clerk's records would settle it."),
    (("document:", "behind the august 15, 2022 payment"), "worth",
     "Get the approval behind the City's $1,640,000 payment to Northgate's subcontractor",
     "A direct payment to a subcontractor needs an explanation, and the memo would name who approved it."),
    (("notes: written while reading", "ask whether the city appealed"), "worth",
     "Did the City appeal the ruling that set the Pier 9 award aside",
     "It decides whether the ruling is the last word. The deadline to appeal was December 2023."),
]
