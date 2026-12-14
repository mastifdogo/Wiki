"""Tests against the real services. None of them runs unless asked for.

    WIKI_LIVE_DOCWIKI=1       the checks from the dms-api skill, against the
                              DMS named by DMS_URL, DMS_TOKEN and
                              DMS_CA. Free: status, search, one document.
                              One request is sent with a wrong token.
    WIKI_LIVE_DOCWIKI_PAID=1  in addition (both flags): one question and one
                              summary. Each costs the DMS owner money.
                              WIKI_LIVE_SUMMARY_TAG names the tag to summarise.
    WIKI_LIVE_CLAUDE=1        reads tests/fixtures/recipe-card.jpg (a made-up
                              recipe) with the Claude API, using
                              ANTHROPIC_API_KEY. Costs a cent or so.

The wiki only reads from DMS, so nothing is uploaded or changed there.
"""
import os

import pytest

FLAG = os.environ.get("WIKI_LIVE_DOCWIKI") == "1"
PAID = FLAG and os.environ.get("WIKI_LIVE_DOCWIKI_PAID") == "1"
CLAUDE = os.environ.get("WIKI_LIVE_CLAUDE") == "1"
# Read now: the ordinary fixtures clear these so that no other test can reach a real DMS.
# The dms-api skill's names; the old DOCWIKI_* ones are still read.
REAL = {f"DMS_{n}": os.environ.get(f"DMS_{n}", "") or os.environ.get(f"DOCWIKI_{n}", "")
        for n in ("URL", "TOKEN", "CA")}
API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

docwiki_live = pytest.mark.skipif(not FLAG, reason="set WIKI_LIVE_DOCWIKI=1 to test against a real DMS")
docwiki_paid = pytest.mark.skipif(
    not PAID, reason="set WIKI_LIVE_DOCWIKI=1 and WIKI_LIVE_DOCWIKI_PAID=1: ask and summaries cost money")
claude_live = pytest.mark.skipif(not CLAUDE, reason="set WIKI_LIVE_CLAUDE=1 to read the fixture photo with Claude")


@pytest.fixture()
def live(con, monkeypatch):
    missing = [name for name, value in REAL.items() if not value]
    assert not missing, f"set {', '.join(missing)} for the live DMS test"
    for name, value in REAL.items():
        monkeypatch.setenv(name, value)
    return con


@docwiki_live
def test_status_with_the_root_and_the_certificate_error_without(live, monkeypatch, tmp_path):
    from wiki.docwiki import connection
    st = connection.status(live, max_age=0, deep=True)
    assert st.get("api_version"), st
    assert REAL["DMS_URL"].startswith("https://")
    assert not connection.root_changed(st), "the saved root is not the one DMS reports"
    # Without the root: the certificate error, not "unreachable" and not a token error.
    # (Holds unless DMS's certificate is from an authority the system already trusts.)
    monkeypatch.setenv("DMS_CA", str(tmp_path / "no-such-file.crt"))
    with pytest.raises(connection.Unavailable) as e:
        connection.status(live, max_age=0)
    assert e.value.problem.kind == "certificate" and e.value.problem.causes


@docwiki_live
def test_a_wrong_token_is_one_clear_error_and_no_retry(live, monkeypatch):
    from wiki.docwiki import connection
    from wiki.docwiki.dms_client import DMS
    sent = []
    real = DMS._request

    def counting(self, *args, **kwargs):
        sent.append(args)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(DMS, "_request", counting)
    monkeypatch.setenv("DMS_TOKEN", "dwk_this-token-is-wrong-on-purpose")
    with pytest.raises(connection.Unavailable) as e:
        connection.status(live, max_age=0)
    assert e.value.problem.kind == "token"
    assert len(sent) == 1
    # And the wiki does not ask again until the owner acts.
    with pytest.raises(connection.Unavailable):
        connection.status(live, max_age=0)
    assert len(sent) == 1


@docwiki_live
def test_search_returns_documents_and_a_document_has_text(live):
    from wiki.docwiki import connection, mirror
    result = mirror.sync(live)
    assert result.get("ok"), result
    assert mirror.count(live) > 0, "this DMS has no documents to test with"
    doc_id = live.execute("SELECT id FROM documents ORDER BY id DESC LIMIT 1").fetchone()[0]
    doc = connection.call(live, lambda dw: dw.document(doc_id))
    assert doc["id"] == doc_id and isinstance(doc.get("pages"), list)
    if doc.get("status") == "done":
        assert any((page.get("text") or "").strip() for page in doc["pages"]), "no page has text"
    word = next((w for w in (doc.get("title") or "").split() if len(w) > 3), "")
    if word:
        found = connection.call(live, lambda dw: list(dw.documents(q=word, max_results=5)))
        assert found, f"a search for {word!r} found nothing"


@docwiki_paid
def test_ask_once(live):
    from wiki.docwiki import ask
    row = ask.ask(live, "What is the most recent document about?")
    assert row["status"] in ask.STATUSES and row["status"] != "error", dict(row)
    if row["status"] == "answered":
        assert row["answer"].strip()
    # Asking again uses what was saved: nothing more is sent.
    assert ask.saved_answer(live, "what is the most recent document about?")["id"] == row["id"]


@docwiki_paid
def test_summary_once(live):
    from wiki.docwiki import drafts
    tag = os.environ.get("WIKI_LIVE_SUMMARY_TAG", "")
    if not tag:
        pytest.skip("set WIKI_LIVE_SUMMARY_TAG to a tag with a few documents")
    draft = drafts.request(live, "tag", tag)
    assert draft["status"] == "unchecked" and draft["markdown"].strip()


@claude_live
def test_reads_the_fixture_photo(con, monkeypatch):
    assert API_KEY, "set ANTHROPIC_API_KEY for the live extraction test"
    monkeypatch.setenv("ANTHROPIC_API_KEY", API_KEY)
    from pathlib import Path

    from wiki import jobs
    from wiki.extract import imports
    photo = (Path(__file__).parent / "fixtures" / "recipe-card.jpg").read_bytes()
    import_id = imports.create_from_files(con, [("recipe-card.jpg", photo)])
    imports.process(con, jobs.claim(con))
    imp = imports.get(con, import_id)
    assert imp["status"] == "ready", (imp["status"], imp["error"], imp["wait_reason"])
    text = imp["result_json"].lower()
    assert "lemon rice" in text and "butter" in text and "simmer" in text
    assert 0 < imports.spent_this_month(con) < 0.25
