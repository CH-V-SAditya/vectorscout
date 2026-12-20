"""Phase 9: images published with cited sources, fetched for `doc` through the fetch layer (fake web)."""

from __future__ import annotations

import io
import re
from pathlib import Path

import httpx
import pytest

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.rendering.model import Output, Paragraph, Source

from conftest import course_shell

BLOG = "https://blog.example.org/posts/attention"
IMAGE = "https://cdn.example.org/img/attention.png"


def png(size=(40, 30), color=(30, 80, 160)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def built(monkeypatch):
    seen: list[dict] = []
    import vectorscout.documents.build as build

    real = build.build_pdf

    def capture(data, assets, out_file):
        seen.append(data)
        return real(data, assets, out_file)

    monkeypatch.setattr(build, "build_pdf", capture)
    return seen


def cited_post(shell, url: str = BLOG, image: str | None = IMAGE) -> None:
    """A stored blog post with an image, cited by the session's last output."""
    shell.services.graph.knowledge.store_documents(
        [SourceDocument(kind="blog_post", title="Attention, explained", url=url, publisher="Example Blog",
                        abstract="Attention lets each token look at the others.", image_url=image)],
        None, "test", embed=False)
    out = Output(command="learn", title="attention", subject="attention",
                 blocks=[Paragraph("Each token looks at the others [S1].")],
                 sources=[Source("S1", "Attention, explained", url, publisher="Example Blog")])
    shell.state.last_output = out.finalize()


def make(shell, line: str = 'doc "With image"') -> Output:
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    return step.output


def figures(data: dict) -> list[dict]:
    return [f for s in data["sections"] for p in s["parts"] if p["type"] == "output" for f in p["figures"]]


def image_requests(web) -> list[httpx.Request]:
    return [r for r in web.requests if r.url.host == "cdn.example.org" and r.url.path != "/robots.txt"]


def test_a_cited_sources_image_is_fetched_once_and_captioned_with_its_source(search_shell, web, built):
    web.add(IMAGE, httpx.Response(200, content=png(), headers={"content-type": "image/png"}))
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    out = make(shell)
    assert "1 image" in out.blocks[1].text
    [figure] = figures(built[-1])
    caption = figure["caption"]
    assert "Attention, explained" in caption[0]["t"] and "Example Blog" in caption[0]["t"]
    assert caption[-1] == {"c": 1}, "the caption cites the source's bibliography entry"
    assert figure["link"] == BLOG
    [request] = image_requests(web)
    assert request.headers["user-agent"].startswith("VectorScout/") and "image/" in request.headers["accept"]
    log = shell.db.conn.execute("SELECT COUNT(*) FROM fetch_log WHERE url = ?", (IMAGE,)).fetchone()[0]
    assert log == 1, "image requests are logged like every other fetch"

    make(shell, 'doc "Again"')
    assert len(image_requests(web)) == 1, "the second document uses the saved copy"
    assert len(list((shell.settings.home / "documents" / ".images").glob("*.png"))) == 1


def test_robots_txt_can_forbid_an_image(search_shell, web, built):
    web.add("https://cdn.example.org/robots.txt", httpx.Response(200, text="User-agent: *\nDisallow: /img/\n"))
    web.add(IMAGE, httpx.Response(200, content=png(), headers={"content-type": "image/png"}))
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    out = make(shell)
    assert image_requests(web) == [] and figures(built[-1]) == []
    assert re.search(r"1 image\(s\) left out: cdn\.example\.org: the robots\.txt .* does not allow it",
                     out.blocks[-1].text)


@pytest.mark.parametrize(("response", "reason"), [
    (httpx.Response(404, text="gone"), "HTTP 404"),
    (httpx.Response(200, text="<html>not an image</html>", headers={"content-type": "text/html"}),
     "did not send an image"),
    (httpx.Response(200, content=b"\x89PNG broken", headers={"content-type": "image/png"}), "not a readable image"),
])
def test_a_missing_or_broken_image_is_left_out_and_the_document_still_builds(search_shell, web, built, response,
                                                                              reason):
    web.add(IMAGE, response)
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    out = make(shell)
    assert figures(built[-1]) == [] and Path(out.blocks[0].text).is_file()
    assert reason in out.blocks[-1].text
    assert not list((shell.settings.home / "documents" / ".images").glob("*.png")), "nothing broken is kept"


def test_large_images_are_scaled_down_and_other_formats_become_png(search_shell, web, built):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (3200, 1600), (200, 40, 40)).save(buffer, format="JPEG")
    web.add(IMAGE, httpx.Response(200, content=buffer.getvalue(), headers={"content-type": "image/jpeg"}))
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    make(shell)
    [saved] = (shell.settings.home / "documents" / ".images").glob("*.png")
    with Image.open(saved) as img:
        assert img.format == "PNG" and max(img.size) == 1600


def test_uncited_sources_bring_no_images_and_at_most_six_are_fetched(search_shell, web, built):
    shell = course_shell(search_shell, 0)
    knowledge = shell.services.graph.knowledge
    posts = [SourceDocument(kind="blog_post", title=f"Post {i}", url=f"https://blog.example.org/p/{i}",
                            publisher="Example Blog", abstract=f"Post number {i}.",
                            image_url=f"https://cdn.example.org/img/{i}.png") for i in range(8)]
    knowledge.store_documents(posts, None, "test", embed=False)
    for i in range(8):
        web.add(f"https://cdn.example.org/img/{i}.png",
                httpx.Response(200, content=png(color=(i * 20, 0, 0)), headers={"content-type": "image/png"}))
    cites = " ".join(f"[S{i + 1}]" for i in range(7))  # post 7 is listed but never cited
    shell.state.last_output = Output(
        command="learn", title="posts", subject="posts", blocks=[Paragraph(f"Many posts {cites}.")],
        sources=[Source(f"S{i + 1}", p.title, p.url, publisher=p.publisher) for i, p in enumerate(posts)],
    ).finalize()
    make(shell)
    assert len(figures(built[-1])) == 6
    fetched = {r.url.path for r in image_requests(web)}
    assert len(fetched) == 6 and "/img/7.png" not in fetched


def test_offline_documents_use_saved_images_only(search_shell, web, built):
    web.add(IMAGE, httpx.Response(200, content=png(), headers={"content-type": "image/png"}))
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    make(shell)
    web.routes.clear()
    web.add(IMAGE, httpx.ConnectError("offline"))
    make(shell, 'doc "Offline"')
    assert len(figures(built[-1])) == 1, "the saved copy is used without the network"


# -- review findings (2026-12-20): size and time are bounded while fetching ----------------------------


def test_an_oversized_image_is_refused_without_reading_it_whole(search_shell, web, built, monkeypatch):
    import vectorscout.fetch.pipeline as pipeline

    monkeypatch.setattr(pipeline, "IMAGE_MAX_BYTES", 1_000)
    sent: list[int] = []

    def chunks():
        for _ in range(100):  # 100 kB, sent without a Content-Length
            sent.append(1)
            yield b"\x00" * 1_000

    web.add(IMAGE, lambda req: httpx.Response(200, content=chunks(), headers={"content-type": "image/png"}))
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    out = make(shell)
    assert "larger than" in out.blocks[-1].text and figures(built[-1]) == []
    assert len(sent) <= 3, "reading stopped once the body passed the limit"


def test_a_declared_length_over_the_limit_is_refused_before_the_body(search_shell, web, built, monkeypatch):
    import vectorscout.fetch.pipeline as pipeline

    monkeypatch.setattr(pipeline, "IMAGE_MAX_BYTES", 1_000)
    web.add(IMAGE, httpx.Response(200, content=b"\x00" * 5_000, headers={"content-type": "image/png"}))
    shell = course_shell(search_shell, 0)
    cited_post(shell)
    assert "larger than" in make(shell).blocks[-1].text


def test_no_time_left_means_no_request(search_shell, web):
    shell = course_shell(search_shell, 0)
    from vectorscout.fetch.pipeline import ImageUnavailable

    with pytest.raises(ImageUnavailable, match="out of time"):
        shell.services.graph.fetch.fetch_image(IMAGE, seconds=0)
    assert image_requests(web) == [] and not any(r.url.path == "/robots.txt" for r in web.requests)


def test_each_image_gets_only_the_time_left_in_the_documents_budget(search_shell, tmp_path):
    from vectorscout.workflows.doc import IMAGE_SECONDS, DocWorkflow, Scope

    shell = course_shell(search_shell, 0)
    knowledge = shell.services.graph.knowledge
    posts = [SourceDocument(kind="blog_post", title=f"Post {i}", url=f"https://blog.example.org/t/{i}",
                            publisher="Blog", abstract=f"Post {i}.", image_url=f"https://cdn.example.org/t/{i}.png")
             for i in range(3)]
    knowledge.store_documents(posts, None, "test", embed=False)
    now = [0.0]
    given: list[float] = []

    class SlowHost:
        def fetch_image(self, url: str, seconds: float) -> bytes:
            given.append(seconds)
            now[0] += 4.0  # each download takes 4 s
            return png()

    out = Output(command="learn", title="t", subject="t", blocks=[Paragraph("A [S1] B [S2] C [S3].")],
                 sources=[Source(f"S{i + 1}", p.title, p.url) for i, p in enumerate(posts)]).finalize()
    flow = DocWorkflow(None, knowledge, SlowHost(), tmp_path, clock=lambda: now[0])
    res = flow.make(Scope("line"), "Timed", line_outputs=[out], last_output=None, path_id=None, path_name=None)
    assert given == [IMAGE_SECONDS, IMAGE_SECONDS - 4.0], "the second gets what the first left"
    assert res.images == 2 and res.skipped_images == ["cdn.example.org: out of time"]


def test_the_fetch_log_keeps_thirty_days(search_shell):
    """DATABASE.md §12 retention: older rows go when the fetch stack is built (the dead-code check found the
    pruning function was never called)."""
    shell, _ = search_shell()
    shell.handle("path list")
    conn = shell.db.conn
    conn.execute("INSERT INTO fetch_log (host, url, status, bytes, not_modified, duration_ms, started_at) "
                 "VALUES ('old.example', 'https://old.example/', 200, 1, 0, 1, '2020-01-01T00:00:00.000Z')")
    conn.execute("INSERT INTO fetch_log (host, url, status, bytes, not_modified, duration_ms) "
                 "VALUES ('new.example', 'https://new.example/', 200, 1, 0, 1)")
    assert shell.services.graph is not None  # builds the stack
    hosts = {r[0] for r in conn.execute("SELECT host FROM fetch_log")}
    assert "old.example" not in hosts and "new.example" in hosts
