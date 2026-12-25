"""CS2 snapshot leaderboard. Cito API / cs2-api.org, CC BY 4.0, aggregated."""
import csv
import gzip
import io
import json
import logging
import re
import time
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
from statistics import quantiles
from urllib.parse import urlencode
from urllib.request import Request, urlopen

WINDOW_DAYS = 90
MIN_MAPS = 10
MIN_ROUNDS = 200
REQUIRE_ADR = True
EXCLUDE_ACADEMY = True
TIER1_ONLY = True
STALE_WARNING_DAYS = 7

CACHE = "cs2_nationality_cache.json"
REPO = "Cito-GG/cs2-dataset"
UA = "EsportsRadar/2.2 (https://github.com/CarpMaple-CN/esports-radar)"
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
    r"\b(?:academy|juniors?|reload|youth|u[- ]?(?:18|19|20|21)|youngsters|young ninjas)\b", re.I)
EXCLUDED = re.compile(
    r"\b(?:qualifiers?|qualifying|academy|junior|youth|challenger league|contenders|development league)\b", re.I)
PREMIER = re.compile(
    r"\b(?:IEM|Intel Extreme Masters|BLAST (?:Rivals|Open|Bounty)|ESL Pro League|"
    r"PGL (?:Major|Masters)|ESL One|Esports World Cup|CS2 Major)\b", re.I)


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


def get_window(matches, now=None):
    now = now or datetime.now(timezone.utc)
    latest = max((dt for row in matches if (dt := match_time(row)) and dt <= now), default=None)
    if latest is None:
        raise ValueError("Cito 无有效比赛日期")
    earliest = latest - timedelta(days=WINDOW_DAYS)
    print(f"[cs2] window UTC {earliest.isoformat()} .. {latest.isoformat()}")
    if now - latest > timedelta(days=STALE_WARNING_DAYS):
        print(f"::warning::Cito 快照滞后 {(now-latest).total_seconds()/86400:.1f} 天")
    return earliest, latest


def aggregate(tables, cutoff, api):
    matches, maps, stats = tables
    earliest, latest_date = get_window(matches, cutoff)
    dates = {}
    events = set()
    for row in matches:
        start = match_time(row)
        if not start or not earliest <= start <= latest_date:
            continue
        event = row.get("event_name")
        if TIER1_ONLY and not is_tier1_event(event):
            continue
        if TIER1_ONLY and EXCLUDED.search(row.get("stage_name") or ""):
            continue
        dates[row["match_id"]] = start
        events.add(event or "UNKNOWN")
    print(f"[cs2] events={len(events)} matches={len(dates)}", sorted(events))
    rounds = {(m["match_id"], m["map_id"]): api.safe_int(m["duration_rounds"], 0)
              for m in maps if m["status"] == "completed" and m["match_id"] in dates}
    grouped = defaultdict(dict)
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
        grouped[pid].setdefault(key, (dates[key[0]], n, r))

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
        raise ValueError("CS2 窗口内无合格选手，保留旧榜")
    for field in api.RULES["cs2"]:
        vals = [p[field] for p in players if p[field] is not None]
        if len(vals) >= 2:
            q = quantiles(vals, n=100, method="inclusive")
            print(f"{field} n={len(vals)} P05/P50/P95:", *(round(q[i], 3) for i in (4,49,94)))
    print(f"[cs2] eligible={len(players)} coverage UTC {min(times).isoformat()} .. {max(times).isoformat()}")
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
        fields = dict(re.findall(r"(?im)^\|[ \t]*(id|country)[ \t]*=[ \t]*([^\r\n|]*)", block))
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
    players, first, last = aggregate(tables, datetime.now(timezone.utc), api)
    path = api.ROOT / "data" / CACHE
    cache = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    if not isinstance(cache, dict) or not all(isinstance(v, str) and re.fullmatch("UNKNOWN|[A-Z]{2}", v)
                                             for v in cache.values()):
        raise ValueError("国籍缓存格式无效")
    complete = enrich(players, cache)
    api.write_json(stage / CACHE, cache)
    known = sum(p["Country"] != UNKNOWN for p in players)
    print(f"国籍已匹配 {known}/{len(players)}")
    timestamp = api.now()
    for code, limit in api.LIMITS.items():
        rows = [p for p in players if code == "GLOBAL" or p["Country"] == code][:limit]
        if code != "GLOBAL" and (not complete or not known):
            continue  # 限流时只更新全球榜，避免清空国家旧榜。
        payload = dict(game="cs2", country=code, count=len(rows), limit=limit, players=rows,
                       period_days=WINDOW_DAYS, tier1_only=TIER1_ONLY, last_updated=timestamp, is_demo=False,
                       source=f"https://github.com/{REPO}/tree/{sha}",
                       credit="Cito API / cs2-api.org (CC BY 4.0), aggregated; Liquipedia contributors",
                       first_match=first.isoformat(), last_match=last.isoformat())
        print(f"[cs2/{code}] {len(rows)}/{limit}")
        api.write_json(stage / "cs2" / f"{code}.json", payload)
    return complete and bool(known)

