#!/usr/bin/env python3
"""
JBBL Statistik-Scraper
======================

Holt Punkte und Spielstatistiken für JBBL-Teams/Spieler von der
offiziellen NBBL/JBBL-API (api.bbl.scb.world — dieselbe Datenquelle,
die auch nbbl-basketball.de im Browser nutzt).

Neu in dieser Version:
  * liest optional config.json (Team-ID, Saison, Watchlist)
  * korrigiert das fehlerhafte API-victory-Flag über den echten Spielplan
  * dedupliziert doppelt gelieferte Spiele
  * schreibt stabile CSV-Dateien nach data/ (für Git-Archivierung)

Verwendung:
  python3 jbbl_scraper.py team --team <teamId> [--season 2026]
  python3 jbbl_scraper.py player --player <playerId> [--season 2026]
  python3 jbbl_scraper.py run          # alles aus config.json
  python3 jbbl_scraper.py teams         # alle JBBL-Teams auflisten
"""

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

API_BASE = "https://api.bbl.scb.world/v2"
API_KEY_JBBL = "81e03c389456a1d3441cd89ce9703d88"  # Fallback: alter Key
ARCHIVE_DIR = Path("archive")
EXPORT_DIR = Path("data")
TIMEOUT = 20
CONFIG_PATH = Path("config.json")

# dynamisch aktualisierter Key (Key-Rotation der Liga abfangen)
_current_key: str | None = None

SITE_URL = "https://www.nbbl-basketball.de/jbbl"


def _extract_jbbl_key(text: str) -> str | None:
    """Sucht einen JBBL-API-Key in HTML/JS-Text (mehrere mögliche Formate)."""
    # kanonisches Format: apiKeys:{NBBL:"…",JBBL:"…"}
    m = re.search(r'apiKeys\s*:\s*\{[^}]*?JBBL\s*:\s*["\']([0-9a-f]{32})["\']', text)
    if m:
        return m.group(1)
    # Fallback: irgendein 32-Hex-Key in Verbindung mit apiKeys/apiKey in der Nähe
    for m in re.finditer(r'["\']([0-9a-f]{32})["\']', text):
        ctx = text[max(0, m.start() - 200):m.end() + 200]
        if re.search(r'api[-_]?key|JBBL', ctx, re.IGNORECASE):
            return m.group(1)
    return None


def get_api_key() -> str:
    """Liefert den aktuellen JBBL-API-Key.

    Die Liga rotiert die öffentlichen API-Keys gelegentlich. Der aktuelle
    Key steht im Frontend der Website — im HTML (Nuxt-Konfiguration)
    und/oder im Entry-JS-Bundle. Wir holen ihn von dort und nutzen den
    eingebauten Key nur als Fallback. Diagnose wird immer ausgegeben,
    damit Workflow-Logs das Problem sofort zeigen.
    """
    global _current_key
    if _current_key:
        return _current_key

    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}

    # 1) Versuch: HTML der Website
    try:
        r = requests.get(SITE_URL, headers=ua, timeout=TIMEOUT)
        print(f"[key] Website-Status: {r.status_code}, Länge {len(r.text)}")
        key = _extract_jbbl_key(r.text)
        if key:
            _current_key = key
            print(f"[key] JBBL-Key aus HTML übernommen: {key[:8]}…")
            return _current_key
        # 2) Versuch: Entry-JS-Bundle (Nuxt-Konfiguration kann dort liegen)
        for js in re.findall(r'/_nuxt/[\w.-]+\.js', r.text)[:6]:
            try:
                jr = requests.get(f"https://www.nbbl-basketball.de{js}", headers=ua, timeout=TIMEOUT)
                key = _extract_jbbl_key(jr.text)
                if key:
                    _current_key = key
                    print(f"[key] JBBL-Key aus {js} übernommen: {key[:8]}…")
                    return _current_key
            except requests.RequestException:
                continue
        print("[key] Kein Key im HTML/JS gefunden — nutze Fallback-Key.")
    except requests.RequestException as e:
        print(f"[key] Website nicht erreichbar ({type(e).__name__}) — nutze Fallback-Key.")
    _current_key = API_KEY_JBBL
    return _current_key


def api_headers() -> dict:
    return {"x-api-key": get_api_key(), "User-Agent": "Mozilla/5.0"}


def load_config() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return {}


# ------------------------------------------------------------------ API

def api_get(path: str, params: dict | None = None):
    r = requests.get(f"{API_BASE}{path}", headers=api_headers(), params=params, timeout=TIMEOUT)
    if r.status_code == 401:
        print(f"API-Zugang verweigert (401) bei {path} — Key oder IP blockiert.", file=sys.stderr)
        sys.exit(2)
    if r.status_code == 204:
        return None
    r.raise_for_status()
    return r.json()


def get_season() -> int:
    return api_get("/seasons")["active"]


def get_teams() -> list:
    return api_get("/teams")


def get_schedule() -> list:
    return api_get("/schedule")


def get_team(team_id: int, season: int) -> dict:
    return api_get(f"/team/{team_id}/{season}")


def get_player(player_id: int, season: int) -> dict:
    return api_get(f"/player/{player_id}/{season}")


def get_player_stats(player_id: int, season: int) -> dict | None:
    return api_get(f"/playerStats/{player_id}/{season}")


# ------------------------------------------------------ Ergebnis-Korrektur

def build_result_lookup(schedule: list, team_id: int) -> dict:
    """gameId -> (eigenePunkte, gegnerPunkte, sieg) aus dem echten Spielplan."""
    out = {}
    for g in schedule:
        if team_id not in (g["homeTeam"]["id"], g["guestTeam"]["id"]):
            continue
        res = g.get("results") or {}
        fs = res.get("finalScore")
        if not fs:
            continue
        home = g["homeTeam"]["id"] == team_id
        own, opp = (fs[0], fs[1]) if home else (fs[1], fs[0])
        out[g["id"]] = (own, opp, own > opp)
    return out


def dedupe_games(games: list) -> list:
    seen, out = set(), []
    for g in sorted(games, key=lambda x: x["scheduledTime"]):
        key = (g["gameId"], g["scheduledTime"], g["PTS"], g["SP"])
        if key in seen:
            continue
        seen.add(key)
        out.append(g)
    return out


# ------------------------------------------------------------------ Archiv

def archive(data, name: str, subdir: str = "") -> Path:
    d = ARCHIVE_DIR / subdir
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    p = d / f"{name}_{ts}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


# ------------------------------------------------------------------ Export

GAME_COLS = ["datum", "runde", "H/A", "gegner", "S/N", "ergebnis", "min", "pkt",
             "2p", "2pv", "2p%", "3p", "3pv", "3p%", "fg", "fgv", "fg%",
             "fw", "fwv", "fw%", "rebO", "rebD", "reb", "ast", "stl", "blk",
             "to", "foul", "eff", "+/-"]

SEASON_COLS = ["PTS", "REB", "AST", "STL", "TOV", "BL", "FOUL", "EFF", "PM",
               "2PM", "2PA", "3PM", "3PA", "FTM", "FTA"]


def write_csv(path: Path, header: list, rows: list):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def export_player_csv(player: dict, stats: dict, lookup: dict, out_dir: Path) -> Path:
    pid = player["id"]
    name = f'{player.get("firstName","")}_{player.get("lastName","")}'.replace(" ", "_")
    rows = []
    for g in dedupe_games(stats.get("games", [])):
        own, opp, win = lookup.get(g["gameId"], (None, None, None))
        sn = ("S" if win else "N") if win is not None else ("S" if g.get("victory") else "N")
        erg = f"{own}:{opp}" if own is not None else ""
        sec = g["SP"]
        mins = f"{sec//60}:{sec%60:02d}"
        rows.append([
            g["scheduledTime"][:10], g["round"], "H" if g["isHome"] else "A",
            g["opponentTeam"]["name"], sn, erg, mins,
            g["PTS"], g["2PM"], g["2PA"], g.get("2P%", ""), g["3PM"], g["3PA"], g.get("3P%", ""),
            g["FGM"], g["FGA"], g.get("FG%", ""), g["FTM"], g["FTA"], g.get("FT%", ""),
            g["OREB"], g["DREB"], g["REB"], g["AST"], g["STL"], g["BL"], g["TOV"], g["FOUL"],
            g["EFF"], g["PM"],
        ])
    p = out_dir / f"spieler_{name}_{pid}.csv"
    write_csv(p, GAME_COLS, rows)

    s = next((x for x in stats.get("sums", []) if x.get("relation") == "SEASON"), {})
    sp = out_dir / f"saison_{name}_{pid}.csv"
    sum_rows = [[k, s.get(k, "")] for k in SEASON_COLS]
    sum_rows += [["games", s.get("games", "")], ["gamesStarted", s.get("gamesStarted", "")],
                 ["PTS-G", s.get("PTS-G", "")], ["REB-G", s.get("REB-G", "")],
                 ["AST-G", s.get("AST-G", "")], ["EFF-G", s.get("EFF-G", "")],
                 ["secPerGame", s.get("secPerGame", "")]]
    write_csv(sp, ["kennzahl", "wert"], sum_rows)
    return p


def export_team_schedule_csv(schedule: list, team_id: int, out_dir: Path, team_name: str) -> Path:
    rows = []
    for g in sorted(schedule, key=lambda x: x["scheduledTime"]):
        if team_id not in (g["homeTeam"]["id"], g["guestTeam"]["id"]):
            continue
        res = g.get("results") or {}
        fs = res.get("finalScore", ["", ""])
        quarter = " | ".join(f"{a}:{b}" for a, b in res.get("scores", []))
        rows.append([
            g["id"], g["scheduledTime"][:10], g["roundName"], g.get("stadium", {}).get("name", ""),
            g["homeTeam"]["name"], g["guestTeam"]["name"],
            fs[0] if fs else "", fs[1] if fs else "", quarter, g.get("completed", 0),
        ])
    p = out_dir / f"spielplan_{team_name.replace(' ', '_')}_{team_id}.csv"
    write_csv(p, ["gameId", "datum", "runde", "halle", "heim", "gast",
                  "punkteHeim", "punkteGast", "viertel", "beendet"], rows)
    return p


def export_roster_csv(team: dict, roster_stats: list, out_dir: Path, team_id: int) -> Path:
    pinfo = {p["id"]: p for p in team.get("roster", [])}
    rows = []
    for p, s in sorted(roster_stats, key=lambda x: -(x[1].get("PTS") or 0)):
        rows.append([
            p.get("NUM", ""), p.get("firstName", ""), p.get("lastName", ""), p.get("position", ""),
            s.get("games", ""), s.get("PTS", ""), s.get("PTS-G", ""),
            s.get("REB", ""), s.get("REB-G", ""), s.get("AST", ""), s.get("AST-G", ""),
            s.get("STL", ""), s.get("TOV", ""), s.get("FOUL", ""), s.get("EFF", ""), s.get("EFF-G", ""),
        ])
    p = out_dir / f"roster_{team_id}.csv"
    write_csv(p, ["nr", "vorname", "nachname", "pos", "spiele", "pkt", "pkt/sp",
                  "reb", "reb/sp", "ast", "ast/sp", "stl", "to", "foul", "eff", "eff/sp"], rows)
    return p


# ------------------------------------------------------------------ Kommandos

def cmd_teams(_args):
    for t in get_teams():
        print(f'{t["id"]:>6}  {t["name"]} (Gruppe {t["group"]})')


def cmd_team(args):
    season = args.season or get_season()
    schedule = get_schedule()
    team = get_team(args.team, season)
    name = team.get("name", f"team{args.team}")
    lookup = build_result_lookup(schedule, args.team)
    print(f'Team: {name} (Saison {season})')
    archive(schedule, "schedule", f"season{season}")
    export_team_schedule_csv(schedule, args.team, EXPORT_DIR, name)

    roster_stats = []
    for p in team.get("roster") or []:
        try:
            ps = get_player_stats(p["id"], season)
        except requests.HTTPError:
            ps = None
        if not ps:
            continue
        archive(ps, f"playerstats_{p['id']}", f"season{season}/team{args.team}")
        s = next((x for x in ps.get("sums", []) if x.get("relation") == "SEASON"), {})
        if s:
            roster_stats.append((p, s))
        export_player_csv(p, ps, lookup, EXPORT_DIR)
        time.sleep(0.2)
    p = export_roster_csv(team, roster_stats, EXPORT_DIR, args.team)
    print(f"Export: {EXPORT_DIR}/  ({len(roster_stats)} Spieler mit Statistiken)")


def cmd_player(args):
    season = args.season or get_season()
    player = get_player(args.player, season)
    stats = get_player_stats(args.player, season)
    name = f'{player.get("firstName","")}_{player.get("lastName","")}'
    print(f'Spieler: {name} (Saison {season})')
    archive(player, f"player_{args.player}", f"season{season}")
    if stats:
        archive(stats, f"playerstats_{args.player}", f"season{season}")
        schedule = get_schedule()
        lookup = build_result_lookup(schedule, player.get("team", {}).get("id", 0))
        p = export_player_csv(player, stats, lookup, EXPORT_DIR)
        print(f"  CSV: {p}")
        s = next((x for x in stats.get("sums", []) if x.get("relation") == "SEASON"), {})
        print(f"  Saison: {s.get('games','?')} Spiele, {s.get('PTS','?')} Punkte (Ø {s.get('PTS-G','?')})")


def cmd_run(_args):
    """Alles laut config.json ausführen (für GitHub Actions)."""
    cfg = load_config()
    if not cfg:
        print("Keine config.json gefunden.", file=sys.stderr)
        sys.exit(1)
    season = cfg.get("season")
    season = int(season) if season and season != "active" else get_season()
    team_id = cfg.get("teamId")
    if not team_id:
        print("config.json enthält keine teamId.", file=sys.stderr)
        sys.exit(1)

    args = argparse.Namespace(team=team_id, season=season)
    cmd_team(args)
    for pid in cfg.get("watchPlayerIds", []):
        cmd_player(argparse.Namespace(player=pid, season=season))
    print("Fertig — Daten in data/ und archive/.")


def main():
    ap = argparse.ArgumentParser(description="JBBL Statistik-Scraper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("teams").set_defaults(func=cmd_teams)
    sub.add_parser("run", help="Alles aus config.json (für Automation)").set_defaults(func=cmd_run)

    p_team = sub.add_parser("team")
    p_team.add_argument("--team", type=int, required=True)
    p_team.add_argument("--season", type=int)
    p_team.set_defaults(func=cmd_team)

    p_player = sub.add_parser("player")
    p_player.add_argument("--player", type=int, required=True)
    p_player.add_argument("--season", type=int)
    p_player.set_defaults(func=cmd_player)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
