"""CS2 snapshot leaderboard. Cito API / cs2-api.org, CC BY 4.0, aggregated."""
import csv
import gzip
import io
import json
import logging
import os
import re
import time
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
from statistics import quantiles
from urllib.parse import urlencode
from urllib.request import Request, urlopen

WINDOW = os.getenv("CS2_WINDOW", "90")
if WINDOW not in ("30", "90", "all"):
    raise ValueError("CS2_WINDOW must be 30, 90 or all")
WINDOW_DAYS = None if WINDOW == "all" else int(WINDOW)
ARCHIVE = "cs2_archive.json.gz"
MIN_MAPS = 10
MIN_ROUNDS = 200
REQUIRE_ADR = True
EXCLUDE_ACADEMY = True
TIER1_ONLY = True
STALE_WARNING_DAYS = 7

CACHE = "cs2_nationality_cache.json"
REPO = "Cito-GG/cs2-dataset"
UA = "EsportsRadar/2.3 (https://github.com/CarpMaple-CN/esports-radar)"
BATCH = 20
DELAY = 31
UNKNOWN = "UNKNOWN"


def get(url):
    req = Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    with urlopen(req, timeout=25) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return body.decode("utf-8-sig")


def download():
    sha = json.loads(get(f"https://api.github.com/repos/{REPO}/commits/main"))["sha"]
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("invalid snapshot")
    def rows(name, fields):
        url = f"https://raw.githubusercontent.com/{REPO}/{sha}/cs2_{name}_30d.csv"
        table = csv.DictReader(io.StringIO(get(url)))
        if not set(fields.split()).issubset(table.fieldnames or []):
            raise ValueError(f"{name} CSV schema changed")
        return list(table)
    return sha, (
        rows("matches", "match_id starts_at status event_name"),
        rows("maps", "map_id match_id status duration_rounds"),
        rows("player_map_stats", "map_id match_id player_id player_name team_name rating adr kast kills deaths headshots")
    )


ACADEMY = re.compile(
    r"\b(?:academy|juniors?|reload|youth|u[- ]?(?:18|19|20|21)|youngsters|young ninjas|mouz nxt|g2 ares)\b", re.I)
EXCLUDED = re.compile(
    r"\b(?:qualifiers?|qualifying|academy|junior|youth|challenger league|contenders|development league)\b", re.I)
TIER1_EVENT_PATTERNS = (
    r"IEM|Intel Extreme Masters|ESL Pro League|ESL One|Esports World Cup",
    r"BLAST (?:Rivals|Open|Bounty|Premier|Austin Major)",
    r"PGL (?:Major|Masters|Cluj-Napoca|Astana|Bucharest|Belgrade)",
    r"CS2 Major|StarLadder (?:Budapest Major|StarSeries)|Perfect World Shanghai Major",
    r"FISSURE Playground|BetBoom Dacha|Thunderpick World Championship(?: \d{4})? Finals",
    r"Elisa Masters Espoo|YaLLa Compass(?: \d{4})? Finals|CAC \d{4}|CS Asia Championships",
)
PREMIER = re.compile(r"\b(?:" + "|".join(TIER1_EVENT_PATTERNS) + r")\b", re.I)


def is_academy_team(team_name):
    return bool(ACADEMY.search((team_name or "").replace("_", " ")))


def is_tier1_event(event_name):
    name = (event_name or "").strip()
    return bool(PREMIER.search(name) and not EXCLUDED.search(name))


def match_time(row):
    if row.get("status") != "completed" or not row.get("match_id"):
        return None
    try:
        start = datetime.fromisoformat(row["starts_at"].replace("Z", "+00:00"))
        return start.astimezone(timezone.utc) if start.tzinfo else None
    except (ValueError, KeyError, AttributeError, TypeError):
        return None


def archive(path, tables, now):
    """Cito API / cs2-api.org, CC BY 4.0. Merge completed rows before ranking."""
    old = [[], [], []]
    if path.exists():
        with gzip.open(path, "rt", encoding="utf8") as f:
            data = json.load(f)
        old = data["tables"]
        if data["version"] != 1 or len(old) != 3 or not all(old):
            raise ValueError("Invalid CS2 archive")
    keys = ("match_id", "map_id", "player_id")
    merged = []
    for i, (history, fresh) in enumerate(zip(old, tables, strict=True)):
        def key(r):
            return tuple(r[k] for k in keys[:i+1])
        rows = {key(r): r.copy() for r in history}
        accepted = 0
        for row in fresh:
            uid = key(row)
            if not all(uid) or (i and uid[:-1] not in merged[i-1]):
                continue
            if i == 0 and not ((dt := match_time(row)) and dt <= now):
                continue
            if i == 1 and row["status"] != "completed":
                continue
            if None in row or None in row.values():
                raise ValueError("Malformed Cito CSV")
            current = rows.setdefault(uid, {})
            current.update({k: v for k, v in row.items()
                            if k not in current or v.strip() not in ("", "--", "N/A")})
            accepted += 1
        if not accepted:
            raise ValueError(f"Empty Cito table {i}")
        merged.append(rows)
    result = [list(rows.values()) for rows in merged]
    print("[archive] matches/maps/player_maps", list(map(len, result)),
          "new_matches", len(result[0])-len(old[0]))
    if result != old:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with tmp.open("wb") as out, gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0) as gz:
            for part in json.JSONEncoder(separators=(",", ":")).iterencode(
                    dict(version=1, credit="Cito API / cs2-api.org CC BY 4.0, merged snapshots", tables=result)):
                gz.write(part.encode())
        tmp.replace(path)
    return result


def get_window(matches, now=None):
    now = now or datetime.now(timezone.utc)
    latest = max((dt for row in matches if (dt := match_time(row)) and dt <= now), default=None)
    if latest is None:
        raise ValueError("Cito 无有效比赛日期")
    earliest = (latest - timedelta(days=WINDOW_DAYS) if WINDOW_DAYS else
                min(dt for r in matches if (dt := match_time(r)) and dt <= now))
    print(f"[cs2] window UTC {earliest.isoformat()} .. {latest.isoformat()}")
    if now - latest > timedelta(days=STALE_WARNING_DAYS):
        print(f"::warning::Cito 快照滞后 {(now-latest).total_seconds()/86400:.1f} 天")
    return earliest, latest


def aggregate_both(tables, cutoff, api):
    matches, maps, stats = tables
    earliest, latest_date = get_window(matches, cutoff)
    dates = {}
    elite_ids, events = set(), set()
    for row in matches:
        start = match_time(row)
        if not start or not earliest <= start <= latest_date:
            continue
        event = row.get("event_name")
        mid = row["match_id"]
        dates[mid] = start
        if not TIER1_ONLY or (is_tier1_event(event) and not EXCLUDED.search(row.get("stage_name") or "")):
            elite_ids.add(mid)
            events.add(event or "UNKNOWN")
    print(f"[cs2] events={len(events)} matches={len(elite_ids)}", sorted(events))
    print(f"[cs2_pro] matches={len(dates)}")
    rounds = {(m["match_id"], m["map_id"]): api.safe_int(m["duration_rounds"], 0)
              for m in maps if m["status"] == "completed" and m["match_id"] in dates}
    groups = {mode: defaultdict(dict) for mode in ("cs2", "cs2_pro")}
    for r in stats:
        key = (r["match_id"], r["map_id"])
        n = rounds.get(key, 0)
        pid = (r["player_id"] or "").strip()
        rating = api.safe_float(r["rating"])
        if not pid or n <= 0 or not (r["player_name"] or "").strip():
            continue
        if rating is None or not 0 < rating <= 10:
            logging.warning("跳过无效 Rating %s %s", pid, key)
            continue
        team = (r.get("team_name") or "").strip()
        if not team or (EXCLUDE_ACADEMY and is_academy_team(team)):
            continue
        adr = api.safe_float(r.get("adr"))
        if REQUIRE_ADR and (adr is None or not 0 < adr <= 1000):
            continue
        item = (dates[key[0]], n, r)
        groups["cs2_pro"][pid].setdefault(key, item)
        if key[0] in elite_ids:
            groups["cs2"][pid].setdefault(key, item)

    return {mode: summarize(mode, group, api) for mode, group in groups.items() if group}


def summarize(mode, grouped, api):

    players, times = [], []
    for pid, items in grouped.items():
        total_rounds = sum(n for _, n, _ in items.values())
        if len(items) < MIN_MAPS or total_rounds < MIN_ROUNDS:
            continue
        latest = max(items.values(), key=lambda x: x[0])[2]
        sums, weights = Counter(), Counter()
        for date, n, r in items.values():
            times.append(date)
            def add(field, numerator, denominator):
                sums[field] += numerator
                weights[field] += denominator
            for field, col, limit in (("Rating","rating",10), ("ADR","adr",1000), ("KAST","kast",100)):
                val = api.safe_float(r[col])
                if val is not None and 0 <= val <= limit:
                    if field == "KAST" and val <= 1 and "%" not in r[col]:
                        val *= 100
                    add(field, val*n, n)
            for field, col in (("KPR","kills"), ("DPR","deaths")):
                count = api.safe_int(r[col])
                if count is not None and count >= 0:
                    add(field, count, n)
            kills, heads = api.safe_int(r["kills"]), api.safe_int(r["headshots"])
            if kills and kills > 0:
                if heads is not None and 0 <= heads <= kills:
                    add("HS%", 100*heads, kills)
                else:
                    hs = api.safe_float(r.get("headshot_percent"))
                    if hs is not None and 0 <= hs <= 100:
                        if hs <= 1 and "%" not in r["headshot_percent"]:
                            hs *= 100
                        add("HS%", hs*kills, kills)
        p = {"id": pid, "Name": latest["player_name"].strip(),
             "Team": (latest["team_name"] or "").strip() or None,
             "Country": UNKNOWN, "maps": len(items), "rounds": total_rounds}
        for field in api.RULES["cs2"]:
            p[field] = round(sums[field]/weights[field], 4) if weights[field] else None
        players.append(api.scored("cs2", p))
    if not players:
        return None
    for field in api.RULES["cs2"]:
        vals = [p[field] for p in players if p[field] is not None]
        if len(vals) >= 2:
            q = quantiles(vals, n=100, method="inclusive")
            print(f"{field} n={len(vals)} P05/P50/P95:", *(round(q[i], 3) for i in (4,49,94)))
    print(f"[{mode}] eligible={len(players)} coverage UTC {min(times).isoformat()} .. {max(times).isoformat()}")
    api.calibrate(players, mode)
    return sorted(players, key=lambda p: (-p["Power Score"], -p["Rating"], p["id"])), min(times), max(times)

# Common competitive regions and Liquipedia aliases. Only configured regions
# receive separate shards; everyone remains eligible for GLOBAL.
NAMES = """CN China
RU Russia
US United States|United States of America|USA
BR Brazil
KR South Korea|Korea
JP Japan
FR France
DE Germany
DK Denmark
SE Sweden
FI Finland
PL Poland
UA Ukraine
TR Turkey|Türkiye
CA Canada
GB United Kingdom|England|Scotland|Wales|Northern Ireland|UK
AU Australia
ES Spain
ID Indonesia
PH Philippines
TH Thailand
MN Mongolia
KZ Kazakhstan
BA Bosnia and Herzegovina
NL Netherlands
BE Belgium
CZ Czech Republic|Czechia
SK Slovakia
PT Portugal
RO Romania
BG Bulgaria
BY Belarus
EE Estonia
LV Latvia
LT Lithuania
IL Israel
RS Serbia
ME Montenegro
MK North Macedonia
XK Kosovo
HR Croatia
HU Hungary
AT Austria
CH Switzerland
NO Norway
IS Iceland
IE Ireland
IT Italy
GR Greece
SI Slovenia
AL Albania
MD Moldova
GE Georgia
AM Armenia
AZ Azerbaijan
UZ Uzbekistan
KG Kyrgyzstan
IR Iran
IN India
ZA South Africa
NZ New Zealand
AR Argentina
CL Chile
PE Peru
UY Uruguay
MX Mexico
CO Colombia
HK Hong Kong
TW Taiwan
VN Vietnam
MY Malaysia
SG Singapore
PK Pakistan
AE United Arab Emirates
SA Saudi Arabia
EG Egypt
MA Morocco
TN Tunisia"""
CODES = {name.casefold(): line[:2] for line in NAMES.splitlines()
         for name in [line[:2], *line[3:].split("|")]}


def lookup(names):
    params = dict(action="query", prop="revisions", titles="|".join(names), redirects=1,
                  rvprop="content", rvslots="main", format="json", formatversion=2)
    result = json.loads(get("https://liquipedia.net/counterstrike/api.php?" + urlencode(params)))
    pages = result["query"]["pages"]
    if not pages or "continue" in result or result.get("warnings"):
        raise ValueError("Liquipedia incomplete response")
    found = {}
    for page in pages:
        if page.get("missing") or page.get("invalid"):
            continue
        source = page["revisions"][0]["slots"]["main"]["content"]
        match = re.search(r"\{\{\s*Infobox[ _]+player\b", source, re.I)
        if not match:
            continue
        block = re.split(r"(?m)^\s*\}\}", source[match.end():], maxsplit=1)[0]
        fields = dict(re.findall(r"(?im)^\|[ \t]*(id|country|status)[ \t]*=[ \t]*([^\r\n|]*)", block))
        if fields.get("status", "").strip().casefold() in {"retired", "deceased"}:
            continue
        nick = fields.get("id", "").strip().casefold()
        nation = fields.get("country", "").split("<!--")[0].strip().casefold()
        if nick and nation in CODES:
            found[nick] = CODES[nation]
    return found


def enrich(players, cache):
    waiting = []
    counts = Counter(p["Name"].casefold() for p in players)
    for p in players:
        key = p["Name"].casefold()
        code = cache.get(p["id"])
        if not code and counts[key] == 1:
            code = cache.get(key)
        if code:
            p["Country"] = code
        elif counts[key] == 1 and not re.search(r"[|#<>\[\]{}:\r\n]", key):
            waiting.append(p)
        else:
            cache[p["id"]] = UNKNOWN
    deadline = time.monotonic() + 70*60
    for i in range(0, len(waiting), BATCH):
        if time.monotonic() > deadline:
            return False
        if i:
            time.sleep(DELAY)
        batch = waiting[i:i+BATCH]
        try:
            result = lookup([p["Name"] for p in batch])
        except Exception as exc:
            logging.warning("国籍接口异常，未完成批次不写负缓存，下轮再试：%s", exc)
            return False
        for p in batch:
            code = result.get(p["Name"].casefold(), UNKNOWN)
            cache[p["id"]] = p["Country"] = code
        print("Liquipedia", i+len(batch), "/", len(waiting))
    return True


def run(stage, api):
    sha, tables = download()
    cutoff = datetime.now(timezone.utc)
    tables = archive(api.ROOT / "data" / ARCHIVE, tables, cutoff)
    results = aggregate_both(tables, cutoff, api)
    results = {mode: result for mode, result in results.items() if result}
    if not results:
        raise ValueError("CS2 两种模式均无有效数据")
    # 优先查精英榜，再查剩余职业选手。两榜只查询一次国籍。
    unique = {}
    for ranked, _, _ in results.values():
        for p in ranked:
            unique.setdefault(p["id"], p)
    players = list(unique.values())
    path = api.ROOT / "data" / CACHE
    cache = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    if not isinstance(cache, dict) or not all(isinstance(v, str) and re.fullmatch("UNKNOWN|[A-Z]{2}", v)
                                             for v in cache.values()):
        raise ValueError("国籍缓存格式无效")
    complete = enrich(players, cache)
    api.write_json(stage / CACHE, cache)
    timestamp = api.now()
    for mode, (ranked, first, last) in results.items():
        for p in ranked:
            p["Country"] = unique[p["id"]]["Country"]
        known = sum(p["Country"] != UNKNOWN for p in ranked)
        print(f"[{mode}] 国籍已匹配 {known}/{len(ranked)}")
        resolved = all(p["id"] in cache or p["Name"].casefold() in cache for p in ranked)
        if mode == "cs2_pro" and (not resolved or not known):
            print("::warning::职业榜国籍查询未完成，保留旧职业榜及本轮国籍缓存")
            continue
        for code, limit in api.LIMITS.items():
            if code != "GLOBAL" and (not resolved or not known):
                continue
            rows = [p for p in ranked if code == "GLOBAL" or p["Country"] == code][:limit]
            payload = dict(game=mode, country=code, count=len(rows), limit=limit, players=rows,
                           period_days=WINDOW_DAYS or (last.date()-first.date()).days+1,
                           archive_window=WINDOW, tier1_only=mode=="cs2" and TIER1_ONLY,
                           eligible_count=len(ranked), last_updated=timestamp, is_demo=False,
                           source=f"https://github.com/{REPO}/tree/{sha}",
                           credit="Cito API / cs2-api.org (CC BY 4.0), aggregated; Liquipedia contributors",
                           first_match=first.isoformat(), last_match=last.isoformat())
            print(f"[{mode}/{code}] {len(rows)}/{limit}")
            api.write_json(stage / mode / f"{code}.json", payload)
        if mode == "cs2_pro":
            # Top 30 以外的选手没有对应卡片，索引随附六项指标供离线 PK。
            fields = ("id", "Name", "Team", "Country", "Power Score", "raw_score", "tier", *api.RULES["cs2"])
            api.write_json(stage / mode / "search_index.json", {
                "game": mode, "last_updated": timestamp, "count": len(ranked),
                "players": [{k: p[k] for k in fields} for p in ranked]})
    return complete and len(results) == 2 and any(p["Country"] != UNKNOWN for p in players)

