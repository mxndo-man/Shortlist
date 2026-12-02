import hashlib
from functools import cache

from django.contrib.staticfiles import finders


@cache
def _fingerprint(path):
    """The first 10 hex digits of a static file's SHA-256, or "0" if it's missing.

    Read once per process: gunicorn restarts on every deploy, so a new CSS file gets a new
    fingerprint exactly when it goes live.
    """
    found = finders.find(path)
    if not isinstance(found, str):  # None (missing) or a list (find(all=True) only)
        return "0"
    with open(found, "rb") as file:
        return hashlib.sha256(file.read()).hexdigest()[:10]


def asset_versions(request):
    """{{ css_version }} and {{ landing_css_version }} for the stylesheet links.

    Cloudflare and browsers keep CSS for hours, so the link must change whenever the file
    does: tailwind.css?v=<fingerprint>. A changed file means a new address, so nobody sees
    new pages with old styles after a deploy.
    """
    return {
        "css_version": _fingerprint("css/tailwind.css"),
        "landing_css_version": _fingerprint("css/landing.css"),
    }
