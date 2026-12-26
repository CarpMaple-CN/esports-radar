"""CS2 candidate roster. Numeric Cito IDs are hints until a Wanmei identity matches."""
import gzip
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime


def norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).strip().casefold()


def build(tables, overview, old, countries):
    matches, maps, stats = tables
    dates = {r["match_id"]: datetime.fromisoformat(r["starts_at"]) for r in matches
             if r["status"] == "completed"}
    valid = {(r["match_id"], r["map_id"]) for r in maps
             if r["status"] == "completed" and r["match_id"] in dates}
    played, latest, names = defaultdict(set), {}, defaultdict(set)
    for r in stats:
        mid, key = r["match_id"], (r["match_id"], r["map_id"])
        pid = r["player_id"]
        if key not in valid or not re.fullmatch(r"cs2-player-player-\d+", pid):
            continue
        wid = "wanmei-" + pid.rsplit("-", 1)[1]
        if not norm(r["player_name"]):
            continue
        names[norm(r["player_name"])].add(wid)
        played[wid].add(key)
        if wid not in latest or dates[mid] > dates[latest[wid]["match_id"]]:
            latest[wid] = r

    roster = {k:dict(v, in_overview=False) for k,v in old.items()}
    for wid,r in latest.items():
        if len(played[wid]) < 10 or not norm(r["team_name"]):
            continue
        roster[wid] = dict(id=wid, Name=r["player_name"].strip(), Team=r["team_name"].strip(),
                           cito_id=r["player_id"], archive_maps=len(played[wid]),
                           last_match=dates[r["match_id"]].isoformat(), in_overview=False)
    for p in overview:
        wid = p["id"]
        entry = roster.get(wid, {})
        if norm(entry.get("Name")) != norm(p["Name"]):
            entry = {}
        entry.update(id=wid, Name=p["Name"], Team=p["Team"], in_overview=True)
        roster[wid] = entry

    for wid,r in roster.items():
        names[norm(r["Name"])].add(wid)
    for wid,r in roster.items():
        name = norm(r["Name"])
        r["ambiguous"] = len(names[name]) > 1
        cito = latest.get(wid)
        if cito and norm(cito["player_name"]) == name:
            r["cito_id"] = cito["player_id"]
        keys = [wid]
        if r.get("cito_id"):
            keys.append(r["cito_id"])
        if not r["ambiguous"]:
            keys.append(name)
        r["Country"] = next((countries[k] for k in keys if countries.get(k,"UNKNOWN")!="UNKNOWN"),"UNKNOWN")
    print(f"[roster] overview={len(overview)} candidates={len(roster)} "
          f"outside={len(roster)-len(overview)} ambiguous={sum(r['ambiguous'] for r in roster.values())}")
    return roster


def identify(entry, wid, nick, team, club):
    if entry["id"] != wid or norm(nick) != norm(entry["Name"]):
        raise ValueError("ID or nickname mismatch")
    if norm(team) in {"", "-", "--", "国籍", "姓名", "未知", "未标注"}:
        raise ValueError("missing detail team")
    expected = club(entry["Team"])
    actual = club(team)
    ex = bool(re.match(r"^ex[-–—]", norm(team))) and club(norm(team)[3:]) == expected
    transfer = actual != expected and not ex
    if transfer and entry["ambiguous"]:
        raise ValueError("ambiguous nickname and different teams")
    return dict(transfer_pending=transfer, ex_team=ex, roster_team=entry["Team"])


def archive_tables(api, cito):
    path = api.ROOT/"data"/cito.ARCHIVE
    try:
        _, tables = cito.download()
        return cito.archive(path,tables,cito.datetime.now(cito.timezone.utc))
    except Exception as exc:
        print(f"::warning::[roster] Cito unavailable ({type(exc).__name__}), using saved archive")
        if not path.exists():
            raise
        with gzip.open(path,"rt",encoding="utf8") as f:
            saved = json.load(f)
        if saved["version"] != 1:
            raise ValueError("unsupported archive")
        return saved["tables"]
