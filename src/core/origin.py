"""Did our own page send this request? For every form and button that changes something."""

from urllib.parse import urlsplit

from fastapi import Request


def same_origin(request: Request) -> bool:
    """A second guard beside SameSite=Strict, which treats another port on the same machine as the same site.
    Browsers say where a request came from in Sec-Fetch-Site. Origin cannot be relied on here: the app sends
    `Referrer-Policy: no-referrer`, so our own pages post with `Origin: null`."""
    site = request.headers.get("sec-fetch-site")
    if site:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    return origin in (None, "null") or urlsplit(origin).netloc == request.headers.get("host")
