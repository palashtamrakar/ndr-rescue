"""The page with the demo videos, for reviewers (REVIEWER_LOGIN). It needs no login.

To add a video, put it at `web/videos/<name>.mp4`, with a name from VIDEOS. A video with no file is not on the page.
With no file at all there is no page and no link to it on the login page, and the persona menus lead to the desk.
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from core.context import Context

WEB = Path(__file__).parent / "web"
FOLDER = WEB / "videos"
VIDEOS = {  # in the order of the list: title, what it shows
    "overview": ("Overview", "The problem, how it works, and what is tested"),
    "customer": ("Customer", "New time, address, language, paying online and STOP"),
    "ops-worker": ("Ops worker", "Taking over a chat, booking, a possible STOP and a call"),
    "manager": ("Manager", "The numbers, the full history and the STOP rules"),
}


def ready() -> list[str]:
    return [name for name in VIDEOS if (FOLDER / f"{name}.mp4").is_file()]


def link() -> str:
    """For the login page. Empty while there is no video."""
    if not ready():
        return ""
    return '<a class="watch" href="/videos"><strong>Watch the videos</strong> <span>An overview, and one for each persona</span></a>'


def router(ctx: Context, headers: dict[str, str]) -> APIRouter:
    pages = APIRouter()

    def known(name: str) -> None:
        if not ctx.settings.reviewer_login or name not in ready():
            raise HTTPException(404, "Not found")

    @pages.get("/videos")
    def first() -> Response:
        if ctx.settings.reviewer_login and not ready():
            return RedirectResponse("/ops", status_code=303)
        return page(next(iter(ready()), ""))

    @pages.get("/videos/{name}.mp4")
    def video(name: str) -> Response:
        known(name)  # a FileResponse can also send a part, so that a viewer can jump ahead
        return FileResponse(FOLDER / f"{name}.mp4", media_type="video/mp4", headers={"Cache-Control": "public, max-age=3600"})

    @pages.get("/videos/{name}")
    def page(name: str) -> Response:
        known(name)
        title, shows = VIDEOS[name]
        items = "\n".join(
            f'<li><a href="/videos/{n}"{" aria-current=page" if n == name else ""}><strong>{VIDEOS[n][0]}</strong> <span>{VIDEOS[n][1]}</span></a></li>'
            for n in ready()
        )
        html = (WEB / "videos.html").read_text(encoding="utf-8")
        for mark, text in (("name", name), ("title", title), ("shows", shows), ("items", items)):
            html = html.replace(f"<!--{mark}-->", text)  # only fixed words go in
        return HTMLResponse(html, headers=headers)

    return pages
