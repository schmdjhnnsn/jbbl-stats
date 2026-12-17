# JBBL Stats

Automatisches Archiv für die JBBL-Saison 2026 des Teams
**HAKRO Merlins Crailsheim** (Team-ID 2048) — Spielplan, Team- und
Spielerstatistiken, insbesondere für **Nepomuk Schmid-Johannsen** (ID 2004692).

## Datenquelle

Die offizielle JSON-API hinter nbbl-basketball.de
(`https://api.bbl.scb.world/v2`, öffentlicher JBBL-Key aus dem
Frontend-Bundle). Details: siehe `API_DOKUMENTATION.md` im Google-Drive-Archiv.

## Struktur

```
jbbl_scraper.py        Scraper (CLI)
config.json            Konfiguration: Team-ID, Saison, Watchlist
requirements.txt       Python-Abhängigkeiten (nur requests)
.github/workflows/     GitHub Actions: wöchentlicher Cron-Scrape
data/                  Aktuelle CSV-Dateien (je Lauf überschrieben)
archive/               Zeitgestempelte JSON-Snapshots (wächst mit der Zeit)
```

## Automatisierung

GitHub Actions läuft **jeden Montag 10:00 MEZ** und nach jedem Spieltag-Wochenende
zusätzlich manuell startbar (Tab „Actions" → „JBBL Scraper" → „Run workflow").

Die Ergebnisse liegen danach als CSV in `data/`:
- `spielplan_*.csv` — Spielplan mit Ergebnissen und Vierteln
- `roster_2048.csv` — Saisonkennzahlen des ganzen Kaders
- `spieler_*.csv` / `saison_*.csv` — je Spieler: Spiele + Summen

## Bekannte Eigenheiten der API

- Das `victory`-Flag der Spielerstatistiken ist teilweise falsch; der
  Scraper korrigiert S/N über den echten Spielplan (`/schedule`).
- Manche Spiele werden doppelt geliefert — werden dedupliziert.
- HTTP 401 = Key gesperrt oder IP blockiert (dann Key aus dem aktuellen
  Frontend-Bundle von nbbl-basketball.de aktualisieren).

## Lokal ausführen

```bash
pip install -r requirements.txt
python jbbl_scraper.py run          # alles aus config.json
python jbbl_scraper.py teams        # Team-IDs nachschlagen
python jbbl_scraper.py player --player 2004692
```
