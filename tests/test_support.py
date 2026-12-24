"""Whether model prose is borne out by the facts it cites (`pipeline/support.py`, D506)."""

from watchdog.pipeline import support


def fact(text, *, ref="aaaa", **more):
    return {"id": f"fact:v1:0000000000:{ref}00000000", "fact": text, "note": "documents/a", "page": 2,
            "title": "Contract file", "entities": [], **more}


def check(text, facts, **kw):
    refs = {f"f:{ref}": f["id"] for ref, f in facts.items()}
    return support.check_claims(text, refs, {f["id"]: f for f in facts.values()}.get, **kw)


def test_a_figure_the_cited_fact_lacks_is_marked():
    facts = {"aaaa": fact("The contract was awarded to Pike Marine for $48,600,000.")}
    out = check("The mayor received $9.9 million in cash [f:aaaa].", facts)
    assert out.endswith("*(check: “9.9 million” is not in the cited fact)*")
    assert "check:" not in check("Pike Marine was awarded $48,600,000 [f:aaaa].", facts)


def test_rounding_and_simple_sums_are_allowed():
    facts = {"aaaa": fact("Two transfers were made: $250,000 and $180,000.", ref="aaaa"),
             "bbbb": fact("The debt was $509,834.21, or 60.7% of the loan.", ref="bbbb")}
    for ok in ("About $510,000 was owed [f:bbbb].", "It was 61% of the loan [f:bbbb].",
               "More than $500,000 was owed [f:bbbb].", "The transfers came to $430,000 [f:aaaa].",
               "The 2 transfers were made [f:aaaa]."):
        assert check(ok, facts) == ok
    assert "check:" in check("About $710,000 was owed [f:bbbb].", facts)


def test_a_figure_printed_in_thousands_is_the_same_amount():
    facts = [{"fact": "The loan rose from $25,000 thousand to $35,000 thousand."}]
    assert support.unsupported("The loan was raised to $35 million.", facts) == []
    assert support.unsupported("The loan was raised to $45 million.", facts) == ["45 million"]


def test_dates_are_checked_against_the_fact_and_its_document():
    facts = {"aaaa": fact("Council approved the sale.", date="2022-02-08", doc_date="2022-03-01")}
    for ok in ("Council approved it on February 8, 2022 [f:aaaa].", "It was approved in February 2022 [f:aaaa].",
               "It was approved in 2022 [f:aaaa]."):
        assert check(ok, facts) == ok
    assert "“February 9, 2022”" in check("Council approved it on February 9, 2022 [f:aaaa].", facts)
    assert "“2021”" in check("It was approved in 2021 [f:aaaa].", facts)


def test_file_numbers_and_addresses_are_not_figures():
    facts = {"aaaa": fact("The city bought the Dockside Road property.")}
    text = "The city bought 14 Dockside Road under C-2022-041 [f:aaaa]."
    assert check(text, facts) == text


def test_a_name_none_of_the_facts_use_is_marked():
    ents = {"e1": {"name": "Leonard Pike", "aliases": ["Len Pike"]}}
    facts = {"aaaa": fact("The director signed the order.", entities=["e1"])}
    ok = "The director, Leonard Pike, signed the order [f:aaaa]."
    assert check(ok, facts, entities=ents) == ok
    assert "“Marcus Teague”" in check("The order was signed by Marcus Teague [f:aaaa].", facts, entities=ents)


def test_a_sentence_whose_citations_are_all_gone_says_so():
    stats = {}
    out = check("The bank approved it [f:dead]. No source is claimed here.", {"aaaa": fact("x")}, stats=stats)
    assert out == "The bank approved it [f:dead]. *(check: source not found)* No source is claimed here."
    assert stats == {"checked": 1, "flagged": 1}


def test_another_fact_about_the_same_thing_completes_the_citation():
    facts = {"aaaa": fact("Northgate won the marine servicing contract.", ref="aaaa"),
             "bbbb": fact("The marine servicing contract was priced at $48,600,000.", ref="bbbb"),
             "cccc": fact("The province granted $7,000,000 to a museum.", ref="cccc")}
    assert check("Northgate won the $48,600,000 marine servicing contract [f:aaaa].", facts) == \
        "Northgate won the $48,600,000 marine servicing contract [f:aaaa][f:bbbb]."
    # A real figure from an unrelated fact is not a source for this sentence.
    assert "check:" in check("Northgate won the $7,000,000 marine servicing contract [f:aaaa].", facts)


def test_sentences_keep_company_names_and_the_text_whole():
    text = ("Northgate Ltd. was paid by Mr. Pike. It left [f:aaaa]. “It ended.” Then nothing\n\n- One\n- Two")
    parts = support.sentences(text)
    assert "".join(parts) == text
    assert [p.strip() for p in parts[:4]] == ["Northgate Ltd. was paid by Mr. Pike.", "It left [f:aaaa].",
                                              "“It ended.”", "Then nothing"]


def test_a_document_summary_cites_the_facts_it_restates():
    facts = [fact("Council voted 8 to 3 to buy 14 Dockside Road for $3,900,000.", ref="aaaa", page=3),
             fact("No member declared a pecuniary interest.", ref="bbbb", page=4)]
    out = support.source_summary("Council voted 8 to 3 to buy 14 Dockside Road for $3,900,000. "
                                 "The weather was mild throughout the evening. The price rose to $5,100,000.", facts)
    first, rest = out.split(" The weather")
    assert first == ("Council voted 8 to 3 to buy 14 Dockside Road for $3,900,000 "
                     "([[documents/a#^f-aaaa00000000|p. 3]]).")
    assert rest.startswith(" was mild throughout the evening. The price")
    assert "“5,100,000” is not in any fact recorded from this document" in rest


def test_a_disputed_fact_shows_in_the_summary_that_restates_it():
    facts = [fact("Council voted 8 to 3 to buy the wharf property.", mark={"status": "disputed"}, basis="inferred")]
    out = support.source_summary("Council voted 8 to 3 to buy the wharf property.", facts)
    assert "|p. 2, inferred, disputed]]" in out
