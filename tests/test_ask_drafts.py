"""Ask and draft pages, against the fake DocWiki. The fake counts every call
to ask and summaries: they must happen only when the button is pressed."""
import re

from conftest import save


def answer(status="answered", **kw):
    base = {"id": 7, "status": status, "answer": "", "note": "", "cited": [], "retrieved": [],
            "withheld_local_only": 0}
    base.update(kw)
    return base


WATER = {"id": 1, "title": "Water invoice, March 2024", "document_date": "2024-03-14", "tags": ["housing"],
         "local_only": False, "updated_at": "2024-03-15T10:00:00Z", "links": {"web": "/documents/1"}}


def ask(client, question, **data):
    return client.post("/ask", data={"question": question, **data}, follow_redirects=True)


def test_nothing_is_asked_by_opening_pages(client, linked, con):
    from wiki.docwiki import mirror
    for path in ("/ask", "/drafts", "/docs", "/doc/1", "/search?q=water", "/settings/docwiki", "/drafts?kind=tag&value=housing"):
        assert client.get(path).status_code == 200
    mirror.sync(con)
    assert linked.ask_calls == [] and linked.summary_calls == []
    page = client.get("/ask").text
    assert "Nothing is asked until you press the button" in page and "costs a little" in page


def test_answered_with_citations_note_and_no_html(client, linked):
    linked.ask_result = answer(
        answer="The charge is **87.40 euros** [[doc:1]], see also [[doc:1|the March bill]]. <script>alert(1)</script> Ref 4[?]71.",
        note="This answer names only one source.", cited=[WATER], withheld_local_only=1)
    r = ask(client, "How much was the water invoice in March?")
    assert r.status_code == 200 and 'data-status="answered"' in r.text
    assert "<strong>87.40 euros</strong>" in r.text
    assert '<a class="wikilink doclink" href="/doc/1">Water invoice, March 2024 (2024-03-14)</a>' in r.text
    assert '<a class="wikilink doclink" href="/doc/1">the March bill</a>' in r.text
    assert "<script>alert" not in r.text and "&lt;script&gt;" in r.text         # raw HTML is text
    assert "4[?]71" in r.text                                                   # [?] left as it is
    assert "Note from DocWiki:</strong> This answer names only one source." in r.text
    assert "1 matching document was not given to Claude because it is marked local only" in r.text
    assert "Sources cited" in r.text and "not checked by a person" in r.text
    assert 'name="q" value=""' in r.text                                        # the search box is left alone
    assert linked.ask_calls == ["How much was the water invoice in March?"]


def test_the_same_question_is_not_paid_for_twice(client, linked):
    linked.ask_result = answer(answer="It was 87.40 euros [[doc:1]].", cited=[WATER])
    ask(client, "How much was the water invoice?")
    r = ask(client, "  how much was the WATER invoice? ")                       # the same question, typed differently
    assert len(linked.ask_calls) == 1
    assert "nothing was asked or charged now" in r.text and "87.40 euros" in r.text
    assert "How much was the water invoice?" in client.get("/ask").text         # in the history
    r = ask(client, "How much was the water invoice?", again="yes")             # asking again is a choice
    assert len(linked.ask_calls) == 2 and "costs again" in r.text


def test_not_found_and_no_match_are_answers_not_errors(client, linked):
    linked.ask_result = answer("not_found", answer="The documents mention water but no price.", retrieved=[WATER])
    r = ask(client, "What did the plumber charge?")
    assert 'data-status="not_found"' in r.text and "Not in your documents" in r.text
    assert "The documents mention water but no price." in r.text and "Documents that matched" in r.text
    assert "dwproblem" not in r.text

    linked.ask_result = answer("no_match")
    r = ask(client, "Who won the cup in 1966?")
    assert 'data-status="no_match"' in r.text and "nothing was sent to Claude" in r.text
    assert "dwproblem" not in r.text
    n = len(linked.ask_calls)
    ask(client, "Who won the cup in 1966?")                                     # kept: not asked again
    assert len(linked.ask_calls) == n


def test_documents_only_when_the_cap_is_reached(client, linked):
    linked.claude = "cap"
    assert "spending limit for Claude is reached" in client.get("/ask").text
    linked.ask_result = answer("documents_only", retrieved=[WATER], note="Spend cap reached.")
    r = ask(client, "How much was the water invoice?")
    assert 'data-status="documents_only"' in r.text and "there is no written answer" in r.text
    assert 'href="/doc/1"' in r.text and "Spend cap reached." in r.text
    assert "Save as page" not in r.text
    linked.ask_result = answer(answer="87.40 euros [[doc:1]].", cited=[WATER])
    r = ask(client, "How much was the water invoice?")                          # not final: asking again is free of the "again" step
    assert len(linked.ask_calls) == 2 and 'data-status="answered"' in r.text


def test_refused_and_error(client, linked):
    linked.ask_result = answer("refused")
    assert "Claude declined to answer" in ask(client, "Something refused").text
    linked.ask_result = answer("error", note="The Claude API timed out.")
    r = ask(client, "Something broken")
    assert 'data-status="error"' in r.text and "The Claude API timed out." in r.text
    linked.ask_result = answer("something_new")                                 # a status this wiki does not know
    assert 'data-status="error"' in ask(client, "Something odd").text


def test_wiki_matches_are_shown_beside_and_labelled(client, linked):
    save(client, "Garden", "The water butt holds 200 litres.")
    linked.ask_result = answer(answer="87.40 euros [[doc:1]].", cited=[WATER])
    r = ask(client, "How much was the water invoice?")
    beside = r.text.split('aria-labelledby="own"')[1]
    assert 'href="/p/garden"' in beside and "not part of the answer" in beside
    assert 'href="/p/garden"' not in r.text.split('aria-labelledby="own"')[0]


def test_save_as_page_opens_the_editor(client, linked):
    linked.ask_result = answer(answer="It was 87.40 euros [[doc:1]].", cited=[WATER], note="One source.")
    r = ask(client, "How much was the water invoice?")
    qid = re.search(r'action="/ask/(\d+)/page"', r.text).group(1)
    r = client.post(f"/ask/{qid}/page")
    assert r.status_code == 200 and 'name="title" value="How much was the water invoice"' in r.text
    assert "**Question:** How much was the water invoice?" in r.text and "[[doc:1]]" in r.text
    assert "Note from DocWiki: One source." in r.text and "Not checked by a person" in r.text
    assert client.get("/p/how-much-was-the-water-invoice").status_code == 404   # not a page until saved


def test_ask_failures_keep_their_kind(client, linked):
    linked.token = "revoked"
    r = ask(client, "How much was the water invoice?")
    assert 'data-kind="token"' in r.text
    r = ask(client, "Another question entirely?")
    assert linked.bad_tokens == 1                                               # stopped, not retried
    assert "Asked before" not in client.get("/ask").text                        # nothing was saved


def test_ask_needs_docwiki(client):
    assert "Connect DocWiki" in client.get("/ask").text
    r = ask(client, "How much was the water invoice?")
    assert 'data-kind="not_connected"' in r.text


# ---------------------------------------------------------------- drafts

def test_summary_is_an_unchecked_draft_until_accepted(client, linked, con):
    r = client.post("/drafts", data={"kind": "tag", "value": "housing"}, follow_redirects=True)
    assert linked.summary_calls == [{"kind": "tag", "value": "housing"}]
    assert "Written by Claude, unchecked" in r.text and "Papers about housing" in r.text
    assert "Note from DocWiki:</strong> Written from 1 documents." in r.text
    assert "claude-sonnet-5-5" in r.text and "summary.v1" in r.text
    assert '<a class="wikilink doclink" href="/doc/1">Water invoice, March 2024 (2024-03-14)</a>' in r.text
    # Not a page: no address, not in search, no backlink from it.
    assert client.get("/p/housing").status_code == 404
    assert 'href="/p/housing"' not in client.get("/search?q=papers").text
    assert "None yet" in client.get("/doc/1").text.split('id="cited"')[1]
    assert "written by Claude, unchecked" in client.get("/drafts").text

    r = client.post("/drafts/1", data={"title": "Housing papers", "body": "Edited. See [[doc:1]].", "action": "keep"})
    assert "still unchecked" in r.text and client.get("/p/housing-papers").status_code == 404

    r = client.post("/drafts/1", data={"title": "Housing papers", "body": "Edited. See [[doc:1]].",
                                        "tags": "house", "action": "accept"})
    assert r.status_code == 303 and r.headers["location"] == "/p/housing-papers"
    page = client.get("/p/housing-papers").text
    assert "Edited." in page and "Where this page came from" in page
    assert "claude-sonnet-5-5" in page and "summary.v1" in page and "Written from 1 documents." in page
    assert 'href="/p/housing-papers"' in client.get("/doc/1").text              # now it cites the document
    assert client.get("/drafts/1", follow_redirects=False).headers["location"] == "/p/housing-papers"
    d = con.execute("SELECT * FROM drafts").fetchone()
    assert d["status"] == "accepted" and "Papers about housing" in d["original"]
    assert len(linked.summary_calls) == 1                                       # looking and editing asked nothing more


def test_summary_when_the_cap_is_reached(client, linked):
    linked.claude = "cap"
    assert "Claude is not available there right now" in client.get("/drafts").text
    r = client.post("/drafts", data={"kind": "tag", "value": "housing"})
    assert r.status_code == 503 and "spending limit for Claude is reached" in r.text and "Nothing was written" in r.text
    assert 'data-kind="later"' in r.text
    assert "Drafts waiting" in r.text and "unchecked</span>" not in r.text


def test_summary_other_refusals(client, linked):
    r = client.post("/drafts", data={"kind": "tag", "value": "no-such-tag"})
    assert r.status_code == 400 and "No documents to summarise" in r.text
    r = client.post("/drafts", data={"kind": "weather", "value": "x"})
    assert r.status_code == 400 and len(linked.summary_calls) == 1
    linked.force = 403                                                          # a read-only token
    r = client.post("/drafts", data={"kind": "tag", "value": "housing"})
    assert 'data-kind="refused"' in r.text and "read-only token" in r.text


def test_discarded_draft_is_gone(client, linked):
    client.post("/drafts", data={"kind": "tag", "value": "housing"})
    client.post("/drafts/1", data={"title": "x", "body": "y", "action": "discard"})
    assert "unchecked</span>" not in client.get("/drafts").text
    assert client.get("/drafts/1", follow_redirects=False).headers["location"] == "/drafts"
