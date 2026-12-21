"""Phase 11: one scripted research session end to end, through the real shell (web and model faked).

A learner creates a path and a session, collects papers, learns, maps, expands, checks an idea, takes a lesson,
writes a note, makes a PDF of the session, and checks keys and usage. Every step must succeed, the session must
record exactly the research steps, and nothing may leave the fakes.
"""

from __future__ import annotations

from vectorscout.rendering.render import to_plain
from vectorscout.report import usage_report

from conftest import WIKI, research_model, wiki_page

SCRIPT = [
    "path create study",
    "session new week1",
    'search "quantization"',
    'learn "quantization"',
    'foundation "quantization"',
    'expand "quantization"',
    'whatif "quantization of attention heads"',
    'teach "quantization"',
    "continue",
    "stop",
    'note "Try 4-bit weights next."',
    "key status",
    "doc session",
]
RECORDED = ["search", "learn", "foundation", "expand", "whatif", "teach", "continue", "stop", "doc"]


def test_a_scripted_research_session(search_shell, web, settings):
    web.add(WIKI, wiki_page)
    model = research_model()
    shell, buffer = search_shell(ai=model)
    for line in SCRIPT:
        result = shell.handle(line)
        assert result is not None and result.status in ("ok", "partial"), (line, buffer.getvalue()[-1500:])
    text = buffer.getvalue()
    for broken in ("failed unexpectedly", "Traceback", "not shown", "Could not plan", "No answer this time"):
        assert broken not in text, broken

    conn = shell.db.conn
    commands = [r[0] for r in conn.execute(
        "SELECT s.command FROM entry_steps s JOIN session_entries e ON e.id = s.entry_id ORDER BY e.seq")]
    assert commands == RECORDED, "each research step once, in order"
    notes = conn.execute("SELECT count(*) FROM session_entries WHERE kind = 'note'").fetchone()[0]
    assert notes == 1, "the note is its own entry; `key` and `path` are never recorded"

    pdfs = list((settings.home / "documents").glob("*.pdf"))
    assert len(pdfs) == 1 and pdfs[0].stat().st_size > 1000

    rejected = conn.execute("SELECT command FROM usage_log WHERE command LIKE '%:ai' AND status != 'ok'").fetchall()
    assert rejected == [], "every model answer passed its check first time"
    report = to_plain(usage_report(conn, 1))
    for template in ("search", "learn", "expand", "whatif", "plan", "teach"):
        assert template in report, report
    assert len(model.calls) >= 6
    assert all(r.url.host in {"en.wikipedia.org", "export.arxiv.org", "api.semanticscholar.org",
                              "www.wikidata.org"} for r in web.requests), {r.url.host for r in web.requests}
