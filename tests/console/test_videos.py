"""The page with the demo videos. The files here are only a few bytes."""

import pytest
from conftest import Desk
from fastapi.testclient import TestClient

from console import videos
from core.app import create_app


@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(videos, "FOLDER", tmp_path)
    return tmp_path


@pytest.fixture
def web(make_ctx, database, monkeypatch, folder):
    monkeypatch.setattr(database, "close", lambda: None)
    app = create_app(make_ctx(real=("console",), reviewer_login=True))
    with TestClient(app):
        yield Desk(app, "", "").web


def test_without_a_video_there_is_no_page_and_no_link(web):
    assert "Watch the videos" not in web.get("/ops").text and "<!--videos-->" not in web.get("/ops").text
    assert web.get("/videos", follow_redirects=False).headers["location"] == "/ops"  # the persona menus link to it
    for address in ("/videos/customer", "/videos/customer.mp4"):
        assert web.get(address).status_code == 404


def test_the_list_has_the_videos_that_are_there(web, folder):
    for name in ("customer", "manager"):
        (folder / f"{name}.mp4").write_bytes(b"0123456789")
    login = web.get("/ops").text
    assert 'href="/videos"><strong>Watch the videos' in login and "<!--" not in login
    page = web.get("/videos").text
    assert "<h1>Customer</h1>" in page and "<!--" not in page
    assert '<a href="/videos/customer" aria-current=page>' in page and '<a href="/videos/manager">' in page
    assert "/videos/overview" not in page and web.get("/videos/overview").status_code == 404
    assert "<h1>Manager</h1>" in web.get("/videos/manager").text


def test_a_viewer_can_jump_ahead(web, folder):
    (folder / "customer.mp4").write_bytes(b"0123456789")
    part = web.get("/videos/customer.mp4", headers={"range": "bytes=4-6"})
    assert (part.status_code, part.content, part.headers["content-type"]) == (206, b"456", "video/mp4")


def test_only_for_reviewers_and_only_known_names(app, desk, web, folder):
    (folder / "customer.mp4").write_bytes(b"0123456789")
    (folder / "other.mp4").write_bytes(b"0123456789")
    assert web.get("/videos/other").status_code == web.get("/videos/other.mp4").status_code == 404
    assert desk.web.get("/videos").status_code == desk.web.get("/videos/customer.mp4").status_code == 404
