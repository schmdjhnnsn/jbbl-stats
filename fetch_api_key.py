#!/usr/bin/env python3
"""
Holt den aktuellen JBBL-API-Key, indem eine echte Browser-Instanz
(Playwright/Chromium) die Website lädt und die ausgehenden Requests an
api.bbl.scb.world abfängt — genau wie ein normaler Seitenbesuch.

Ausgabe: der Key auf stdout (letzte Zeile) für die Workflow-Verwendung,
plus Diagnose auf stderr.
"""

import sys

from playwright.sync_api import sync_playwright

SITE = "https://www.nbbl-basketball.de/jbbl"


def main() -> int:
    api_key = None
    api_calls = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ))

        def on_request(request):
            nonlocal api_key, api_calls
            if "api.bbl.scb.world" in request.url:
                api_calls += 1
                key = request.headers.get("x-api-key")
                if key:
                    api_key = key
                    print(f"[key] Request an {request.url}", file=sys.stderr)
                    print(f"[key] x-api-key gefunden: {key[:8]}…", file=sys.stderr)

        page.on("request", on_request)

        print(f"[key] Lade {SITE} …", file=sys.stderr)
        resp = page.goto(SITE, wait_until="networkidle", timeout=45000)
        print(f"[key] Seiten-Status: {resp.status if resp else '?'}", file=sys.stderr)
        # SPA: kurz warten, bis React/Nuxt seine API-Calls abgesetzt hat
        page.wait_for_timeout(3000)
        browser.close()

    print(f"[key] API-Requests beobachtet: {api_calls}", file=sys.stderr)
    if api_key:
        print(api_key)
        return 0
    print("[key] FEHLER: kein x-api-key in den Requests gefunden", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
