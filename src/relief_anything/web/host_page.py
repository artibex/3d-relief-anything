"""Page for a browser that opens the app under a name it does not allow yet.

Usage: ``return host_page.response()``. The text is fixed: no script, nothing from
the request, and one style block that the content policy names by its hash.
"""
from __future__ import annotations

import base64  # hash in the policy
import hashlib  # hash of the style block

from starlette.responses import HTMLResponse  # answer format

from relief_anything.web.errors import STATUS_BY_CODE

# Large type, black on white or white on black, narrow enough to read on a desktop.
STYLE = """
:root { color-scheme: light dark; font-size: 125%; }
body { margin: 0; padding: 1.25rem; background: #ffffff; color: #000000;
  font-family: system-ui, sans-serif; line-height: 1.5; }
main { max-width: 34rem; margin: 0 auto; }
h1 { font-size: 1.5rem; line-height: 1.25; }
h2 { font-size: 1.15rem; margin-bottom: 0; }
section + section { border-top: 0.2rem solid; margin-top: 2rem; }
/* The doubled family keeps browsers from shrinking the fixed-width type. */
code { font-family: monospace, monospace; font-size: 1em; font-weight: bold;
  overflow-wrap: anywhere; }
@media (prefers-color-scheme: dark) {
  body { background: #000000; color: #ffffff; }
}
"""
# The policy allows this exact block and no other inline style.
STYLE_DIGEST = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
STYLE_SOURCE = f"'sha256-{STYLE_DIGEST}'"
# German first, then English; the name the browser used is never repeated.
PAGE = f"""<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relief Anything: Adresse nicht freigeschaltet</title>
<style>{STYLE}</style>
</head>
<body>
<main>
<section>
<h1>Diese Adresse ist noch nicht freigeschaltet</h1>
<p>Die App läuft, lässt sich unter dieser Adresse aber noch nicht öffnen.
Sie haben nichts falsch gemacht.</p>
<p><strong>Bitte sagen Sie der Person Bescheid, die diesen Server betreibt,</strong>
und zeigen Sie ihr diese Seite.</p>
<h2>Für den Betreiber</h2>
<p>Den Namen aus der Adresszeile in die Einstellung
<code>RELIEF_ALLOWED_HOSTS</code> eintragen, zum Beispiel
<code>RELIEF_ALLOWED_HOSTS=<wbr>relief.example.org</code> in der Datei
<code>.env</code>, und die App mit <code>make up</code> neu starten.</p>
</section>
<section lang="en">
<h1>This address is not allowed yet</h1>
<p>The app is running, but it cannot be opened under this address yet.
You have done nothing wrong.</p>
<p><strong>Please tell the person who runs this server</strong>
and show them this page.</p>
<h2>For the operator</h2>
<p>Put the name from the address bar into the setting
<code>RELIEF_ALLOWED_HOSTS</code>, for example
<code>RELIEF_ALLOWED_HOSTS=<wbr>relief.example.org</code> in the file
<code>.env</code>, and restart the app with <code>make up</code>.</p>
</section>
</main>
</body>
</html>
"""


def response() -> HTMLResponse:
    """Answer a page request under an unknown name. Returns: the page."""
    return HTMLResponse(PAGE, status_code=STATUS_BY_CODE["unknown_host"])
