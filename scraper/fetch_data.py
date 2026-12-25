"""Python 3.10+. Percentages are percentage points. Rank both games by Power Score."""
import argparse
import json
import logging
import math
from decimal import Decimal, InvalidOperation
import os
import random
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[1]
VAL_WINDOW_DAYS = 90
VAL_EXTENDED_DAYS = 180
VAL_MAX_WINDOW_DAYS = 365
VAL_MIN_ROUNDS = 250
VAL_MIN_MAPS = 10
VAL_MIN_ELIGIBLE_PLAYERS = 100
VAL_MIN_PUBLISH = 50
VAL_VCT_ONLY = True
VAL_REQUIRE_TEAM = True
INVALID_TEAMS = {"", "-", "--", "—", "n/a", "none", "unknown", "未标注",
                 "free agent", "unsigned", "lft"}
BASE = "https://www.vlr.gg"
VLR = BASE + "/events/?tier=60"


# Field: (zero point, saturation point, weight). Lower DPR is better.
RULES = {
    "valorant": {"Rating": (.6, 1.6, 35), "ACS": (120, 340, 20),
                 "K/D": (.5, 1.9, 15), "KAST": (50, 90, 15),
                 "ADR": (80, 220, 10), "HS%": (5, 50, 5)},
    "cs2": {"Rating": (.8, 1.3, 35), "ADR": (50, 100, 20),
            "KPR": (.4, .9, 15), "KAST": (58, 84, 15),
            "DPR": (.82, .42, 10), "HS%": (25, 80, 5)}
}


def safe_float(val, default=None):
    try:
        text = str(val).strip().removesuffix("%").strip()
        n = float(text)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError, OverflowError):
        return default


def safe_int(val, default=None):
    try:
        n = Decimal(str(val).strip().removesuffix("%").strip())
        if n.is_finite() and n.adjusted() < 19 and n == n.to_integral_value():
            return int(n)
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        pass
    return default


def valid_rating(player, page):
    rating = safe_float(player.get("Rating"))
    if (rating is None or not 0 < rating <= 10 or not player.get("id")
            or not player.get("Name") or player["Name"] in ("-", "--", "N/A", "—")):
        logging.warning("跳过选手 name=%s country=%s page=%s id=%s Rating=%r",
                        player.get("Name") or "未知", player.get("Country") or "未知",
                        page, player.get("id"), player.get("Rating"))
        return False
    player["Rating"] = rating
    if not player.get("Team") or player["Team"] in ("-", "--", "N/A", "—"):
        player["Team"] = "未标注"
    return True


def scored(game, player):
    score = weights = 0
    for key, (low, high, weight) in RULES[game].items():
        v = safe_float(player.get(key))
        limit = 100 if key in ("HS%", "KAST") else 1000 if key in ("ADR", "ACS") else 10
        if v is None or not 0 <= v <= limit or (key == "Rating" and v == 0):
            if key == "Rating":
                raise ValueError("Rating 无效")
            player[key] = None
            continue
        player[key] = v
        weights += weight
        score += weight * max(0, min(1, (v - low) / (high - low)))
    player["raw_score"] = round(100 * score / weights, 2)
    player["Power Score"] = player["raw_score"]
    return player


def power_tier(score):
    for minimum, label in ((92, "S+"), (85, "S"), (75, "A"), (65, "B")):
        if score >= minimum:
            return label
    return "C"


def percentile_score(x):
    """Monotone curve through (0,55), (.5,75), (.9,88), (1,98)."""
    if x <= .5:
        return 55 + 40*x
    if x <= .9:
        t = (x - .5) / .4
        return 75 + 16*t - 9*t*t + 6*t*t*t
    t = (x - .9) / .1
    return 88 + 4*t + 6*t*t


def calibrate(players, mode):
    """One independent pool before any GLOBAL or country cutoff."""
    ordered = sorted(players, key=lambda p: p["raw_score"])
    n = len(ordered)
    i = 0
    while i < n:
        j = i + 1
        while j < n and ordered[j]["raw_score"] == ordered[i]["raw_score"]:
            j += 1
        # Midrank for ties, all equal scores have no relative advantage.
        x = .5 if j-i == n else (i+j-1) / (2*(n-1))
        if j == n and i > 0:
            x = 1.0
        elif i == 0 and j < n:
            x = 0.0
        score = round(percentile_score(x), 2)
        for p in ordered[i:j]:
            p["Power Score"] = score
            p["tier"] = power_tier(score)
        i = j
    if n:
        print(f"[score/{mode}] n={n} min={ordered[0]['Power Score']} "
              f"max={ordered[-1]['Power Score']}")
    return players


COUNTRIES = {
    "CN": "中国", "RU": "俄罗斯", "US": "美国", "BR": "巴西", "KR": "韩国",
    "JP": "日本", "FR": "法国", "DE": "德国", "DK": "丹麦", "SE": "瑞典",
    "FI": "芬兰", "PL": "波兰", "UA": "乌克兰", "TR": "土耳其", "CA": "加拿大",
    "GB": "英国", "AU": "澳大利亚", "ES": "西班牙", "ID": "印度尼西亚",
    "PH": "菲律宾", "TH": "泰国", "MN": "蒙古国", "KZ": "哈萨克斯坦",
}
DATA = ROOT / "www/data"
LIMITS = {"GLOBAL": 50, **dict.fromkeys(COUNTRIES, 30)}
ALIASES = {"UK": "GB", "EN": "GB", "GB-ENG": "GB", "GB-SCT": "GB", "GB-WLS": "GB"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(target, obj):
    content = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_text(content, encoding="utf8")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def save(game, rows, demo=False):
    """Compatibility entry point for generate_demo.py."""
    if not demo:
        raise ValueError("正式榜单请运行 main()")
    write_json(ROOT / "demo/data" / f"{game}_players.json", {
        "last_updated": now(), "is_demo": True, "source": "synthetic",
        "period_days": 90, "players": calibrate([scored(game, p) for p in rows], game)})


class Client:
    def __init__(self, session):
        self.session = session
        self.started = False
        self.blocked = False

    def page(self, url):
        from bs4 import BeautifulSoup
        if self.blocked:
            raise RuntimeError("来源已限流或拒绝访问，本轮停止请求")
        if self.started:
            time.sleep(random.uniform(1.5, 3.0))
        self.started = True
        response = self.session.get(url, timeout=20)
        self.blocked = response.status_code in (401, 403, 429) or "Just a moment..." in response.text[:1000]
        if self.blocked or response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code} 请求失败或被拦截 {url}")
        if urlsplit(response.url).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
            raise ValueError(f"意外重定向 {url} -> {response.url}")
        return BeautifulSoup(response.content, "html.parser", from_encoding="utf-8")


def country(value):
    value = value.upper()
    return ALIASES.get(value, value)


DENY = re.compile(r"challengers?|game[\s-]*changers?|ascension|qualifi|open|last chance|\blcq\b|academy|showmatch", re.I)
ALLOW = re.compile(
    r"^(?:VCT(?:\s+20\d\d)?[\s:-]+(?:China|Pacific|Americas?|EMEA)"
    r"(?:[\s:-]+(?:Stage\s*[12]|Kickoff|Split\s*[12]|League))?"
    r"|VCT(?:\s+20\d\d)?[\s:-]+Kickoff(?:[\s:-]+(?:China|Pacific|Americas?|EMEA))?"
    r"|(?:Valorant |VCT )?(?:Masters(?: [\w.'-]+){0,4}|Champions))"
    r"(?: 20\d\d)?$", re.I)


def official(name):
    return bool(ALLOW.fullmatch(name) and not DENY.search(name))


def text(node, selector):
    el = node.select_one(selector)
    return el.get_text(" ", strip=True) if el else ""


def end_date(label, name):
    # VLR often omits the year. Only infer it from official titles, never the system year.
    part = re.split(r"[—–-]", label)[-1].strip()
    year = re.search(r"\b20\d\d\b", part) or re.search(r"\b20\d\d\b", name)
    month = re.search(r"[A-Za-z]{3}", part) or re.search(r"[A-Za-z]{3}", label)
    day = re.search(r"\b\d{1,2}\b", part)
    if year and month and day:
        try:
            return datetime.strptime(f"{year[0]} {month[0]} {day[0]}", "%Y %b %d").date()
        except ValueError:
            pass
    return None


def events(soup):
    seen = set()
    cards = soup.select("a.event-item[href]")
    if not cards:
        raise ValueError("赛事列表结构异常，找不到 event-item")
    for card in cards:
        status = text(card, ".event-item-desc-item-status").lower()
        name = " ".join(text(card, ".event-item-title").split())
        path = urlsplit(card["href"]).path
        match = re.fullmatch(r"/event/(\d+)/[^/]+/?", path)
        if not match or match[1] in seen or status not in {"ongoing", "completed"} or (VAL_VCT_ONLY and not official(name)):
            continue
        seen.add(match[1])
        label = re.sub(r"\s*Dates$", "", text(card, ".mod-dates"), flags=re.I)
        yield match[1], name, status, label, BASE + path.replace("/event/", "/event/stats/", 1)


def decay(age):
    if age < 0 or age > VAL_MAX_WINDOW_DAYS:
        raise ValueError("日期超出有效范围")
    return 1.0 if age <= 30 else .95 if age <= 60 else .90 if age <= 90 else .75 if age <= 180 else .50


def flag_code(link):
    flag = link.select_one(".flag")
    for cls in flag.get("class", []) if flag else []:
        if cls.startswith("mod-"):
            code = country(cls[4:])
            if re.fullmatch("[A-Z]{2}", code) and code not in {"XX", "UN", "EU", "ZZ"}:
                return code
    return "UNKNOWN"


def event_pages(client, url, selector):
    pending, visited = {1: url}, set()
    while pending:
        n = min(pending)
        if len(visited) >= 20:
            raise ValueError("VLR 分页超过上限")
        link = pending.pop(n)
        visited.add(n)
        soup = client.page(link)
        if not soup.select_one(selector):
            raise ValueError(f"页面缺少 {selector}: {link}")
        yield soup
        for a in soup.select('a[href*="page="]'):
            target = urljoin(link, a["href"])
            parsed = urlsplit(target)
            if (parsed.scheme != "https" or parsed.netloc != "www.vlr.gg" or
                    parsed.path.rstrip("/") != urlsplit(url).path.rstrip("/")):
                continue
            page = safe_int(parse_qs(parsed.query).get("page", [""])[0], 0)
            if page > 0 and page not in visited:
                pending[page] = target


def discover(client, today):
    seen = set()
    candidates = []
    for soup in event_pages(client, VLR, "a.event-item"):
        past = False
        for eid, name, status, label, url in events(soup):
            if eid in seen:
                continue
            seen.add(eid)
            end = end_date(label, name)
            # List dates are only a coarse prefilter. Confirm boundaries from UTC timestamps.
            if status == "completed" and end and (today-end).days > VAL_MAX_WINDOW_DAYS+2:
                past = True
                continue
            candidates.append((eid, name, url, end if status == "completed" else None))
        if past:
            break
    if not candidates:
        raise ValueError("未找到白名单 VCT 赛事")
    return candidates


def schedule(client, url, today):
    matches = {}
    schedule_url = url.replace("/event/stats/", "/event/matches/") + "/?series_id=all"
    for soup in event_pages(client, schedule_url, "a.match-item"):
        for a in soup.select("a.match-item[href]"):
            m = re.match(r"^/(\d+)/", a["href"])
            if m and a.select_one(".mod-completed"):
                matches[m[1]] = a["href"]
    if not matches:
        return None, set()
    final = client.page(BASE + matches[next(reversed(matches))])
    stamp = final.select_one(".match-header-date [data-utc-ts]")
    if not stamp:
        raise ValueError(f"比赛缺少 UTC 日期: {url}")
    dt = datetime.fromisoformat(stamp["data-utc-ts"].replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    end = dt.astimezone(timezone.utc).date()
    if end > today:
        raise ValueError(f"已结束比赛的日期异常: {end}")
    return end, set(matches)


def event_rows(client, eid, url):
    rows, raw = {}, set()
    for soup in event_pages(client, url, "tbody tr"):
        before = len(raw)
        for tr in soup.select("tbody tr"):
            link = tr.select_one('a[href^="/player/"]')
            if not link:
                continue
            pid = link["href"].split("/")[2]
            if not pid.isdigit() or pid in raw:
                continue
            raw.add(pid)
            cells = {td["data-col"]: td.get_text(strip=True).replace(",", "")
                     for td in tr.select("td[data-col]")}
            p = {"id": pid, "Name": text(link, ".st-pl-name"),
                 "Team": text(link, ".st-pl-country"), "Country": flag_code(link),
                 "profile": link["href"], "maps": safe_int(cells.get("maps"), 0),
                 "rounds": safe_int(cells.get("rnd"), 0)}
            for key, col in zip(RULES["valorant"], ("rating", "acs", "kd", "kast", "adr", "hsp")):
                v = safe_float(cells.get(col))
                high = 100 if key in {"HS%", "KAST"} else 1000 if key in {"ACS", "ADR"} else 10
                p[key] = v if v is not None and 0 <= v <= high else None
            if p["rounds"] <= 0 or p["maps"] <= 0 or not valid_rating(p, eid):
                continue
            if VAL_REQUIRE_TEAM and p["Team"].casefold() in INVALID_TEAMS:
                continue
            rows[pid] = p
        if len(raw) == before:
            raise ValueError(f"{eid} 统计分页重复或为空")
    if not rows:
        raise ValueError(f"{eid} 无有效统计")
    print(f"[vct/event] id={eid} raw={len(raw)} valid={len(rows)}")
    return rows


def last_team(client, samples):
    # Player match history is newest first. Restrict transfers to included match IDs.
    latest = samples[0][1]
    if len({p["Team"].casefold() for _, p in samples}) == 1:
        return latest["Team"]
    ids = set().union(*(event["matches"] for event, _ in samples))
    url = BASE + latest["profile"].replace("/player/", "/player/matches/", 1)
    for soup in event_pages(client, url, "a.m-item"):
        for a in soup.select("a.m-item[href]"):
            m = re.match(r"^/(\d+)/", a["href"])
            if m and m[1] in ids:
                tag = text(a, ".m-item-team:not(.mod-right) .m-item-team-tag")
                if tag.casefold() not in INVALID_TEAMS:
                    return tag
    raise ValueError(f"无法核实转会后的战队 id={latest['id']}")


def aggregate_vct(included):
    groups = {}
    for event in sorted(included, key=lambda e: e["end"], reverse=True):
        for pid, p in event["rows"].items():
            groups.setdefault(pid, []).append((event, p))
    ranked = []
    for pid, samples in groups.items():
        rounds = sum(p["rounds"] for _, p in samples)
        maps = sum(p["maps"] for _, p in samples)
        if rounds < VAL_MIN_ROUNDS or maps < VAL_MIN_MAPS:
            continue
        newest = samples[0][1]
        player = dict(id=pid, Name=newest["Name"], Team=newest["Team"],
                      Country=newest["Country"], rounds=rounds, maps=maps)
        for key in RULES["valorant"]:
            numerator = denominator = 0
            for event, p in samples:
                if p[key] is None:
                    continue
                w = p["rounds"] * decay(event["age"])
                numerator += p[key] * w
                denominator += w
            player[key] = numerator / denominator if denominator else None
        scored("valorant", player)
        for key in RULES["valorant"]:
            if player[key] is not None:
                player[key] = round(player[key], 4)
        ranked.append(player)
    calibrate(ranked, "valorant")
    ranked.sort(key=lambda p: (-p["Power Score"], -p["Rating"], p["id"]))
    return ranked, groups


def build_vct(client, today):
    candidates = discover(client, today)
    loaded, checked = {}, set()
    for days in (VAL_WINDOW_DAYS, VAL_EXTENDED_DAYS, VAL_MAX_WINDOW_DAYS):
        for eid, name, url, approx in candidates:
            if eid in checked or (approx and (today-approx).days > days+2):
                continue
            checked.add(eid)
            end, matches = schedule(client, url, today)
            if end is None:
                print(f"[vct] 尚无完赛记录 {name}")
                continue
            loaded[eid] = dict(name=name, end=end, age=(today-end).days, matches=matches, url=url)
        included = []
        for eid, event in loaded.items():
            if event["age"] > days:
                continue
            if "rows" not in event:
                print(f"[vct] {event['name']} UTC={event['end']} weight={decay(event['age'])}")
                event["rows"] = event_rows(client, eid, event["url"])
            included.append(event)
        ranked, groups = aggregate_vct(included)
        print(f"[vct/window] days={days} events={len(included)} eligible={len(ranked)}")
        if len(ranked) >= VAL_MIN_ELIGIBLE_PLAYERS:
            break
    if len(ranked) < VAL_MIN_PUBLISH:
        raise ValueError(f"eligible={len(ranked)} < {VAL_MIN_PUBLISH}")
    if not any(p["Country"] in COUNTRIES for p in ranked):
        raise ValueError("未识别到任何支持的国旗")
    for p in ranked:
        p["Team"] = last_team(client, groups[p["id"]])
    for code in ("CN", "BR", "KR", "RU"):
        region = [p for p in ranked if p["Country"] == code]
        for i, p in enumerate(region[:LIMITS[code]], 1):
            if p["Name"].casefold() in {"zmjjkk", "aspas", "t3xture", "something"}:
                print(f"[vct/check] {code} #{i} {p['Name']} {p['Team']} rounds={p['rounds']} maps={p['maps']}")
    names = [e["name"] for e in included]
    print(f"[vct/selected] days={days} eligible={len(ranked)} events={names}")
    return ranked, days, names


def stage_vct(client, stage):
    try:
        today = datetime.now(timezone.utc).date()
        ranked, days, names = build_vct(client, today)
        stage.mkdir(parents=True, exist_ok=True)
        timestamp = now()
        with tempfile.TemporaryDirectory(dir=stage) as tmp:
            for code, limit in LIMITS.items():
                rows = [p for p in ranked if code == "GLOBAL" or p["Country"] == code][:limit]
                data = dict(game="valorant", country=code, last_updated=timestamp,
                            period_days=days, events=names, as_of=today.isoformat(),
                            source=VLR, vct_only=VAL_VCT_ONLY, is_demo=False,
                            limit=limit, count=len(rows), players=rows)
                write_json(Path(tmp) / f"{code}.json", data)
                print(f"[valorant/{code}] {len(rows)}/{limit}")
            os.replace(tmp, stage / "valorant")
        return True
    except Exception as exc:
        print(f"::warning::[valorant] {exc}，保留历史数据")
        return False




def collect(game, client, stage):
    if game == "cs2":
        if client.blocked:
            logging.error("CS2 client blocked")
            return False
        return run(game, stage)
    return stage_vct(client, stage)


def search_index(game, shards):
    """Only index players reachable via a published shard. Newest record wins."""
    fields = ("id", "Name", "Team", "Country", "Power Score", "Rating", "raw_score", "tier")
    unique = {}
    for shard in sorted(shards, key=lambda s: s["last_updated"]):
        for p in shard["players"]:
            unique[str(p["id"])] = {key: p.get(key) for key in fields}
    players = sorted(unique.values(), key=lambda p: (-p["Power Score"], str(p["id"])))
    return {"game": game, "count": len(players), "players": players}


def valid_vct_stage(stage):
    # Publication runs in a separate job. Reject incomplete or mixed artifacts.
    try:
        stamp = None
        for code, limit in LIMITS.items():
            d = json.loads((stage / "valorant" / f"{code}.json").read_text(encoding="utf8"))
            rows = d["players"]
            if (d["game"] != "valorant" or d["country"] != code or d["is_demo"]
                    or not d["events"] or not d["as_of"] or not d["last_updated"]
                    or d["count"] != len(rows) or len(rows) > limit
                    or (code == "GLOBAL" and len(rows) < VAL_MIN_PUBLISH)):
                return False
            signature = (d["last_updated"], d["period_days"], d["events"], d["as_of"])
            if stamp and signature != stamp:
                return False
            stamp = signature
            if len({p["id"] for p in rows}) != len(rows) or any(
                    not p["id"] or not 0 <= p["Power Score"] <= 100 or
                    (code != "GLOBAL" and p["Country"] != code) for p in rows):
                return False
        return True
    except (KeyError, TypeError, ValueError, OSError) as exc:
        print(f"::warning::[valorant] 分片未就绪 {exc}")
        return False


def valid_pro_stage(stage):
    root = stage / "cs2_pro"
    try:
        index = json.loads((root / "search_index.json").read_text(encoding="utf8"))
        players = index["players"]
        if (index["game"] != "cs2_pro" or not players or len(players) != index["count"]
                or len({p["id"] for p in players}) != len(players)
                or any(not p["id"] or not 0 <= p["Power Score"] <= 100 for p in players)):
            return False
        for code, limit in LIMITS.items():
            d = json.loads((root / f"{code}.json").read_text(encoding="utf8"))
            expected = [p for p in players if code == "GLOBAL" or p["Country"] == code][:limit]
            if (d["game"] != "cs2_pro" or d["country"] != code or d.get("is_demo")
                    or not d["last_updated"] or d["last_updated"] != index["last_updated"]
                    or d["eligible_count"] != len(players) or d["count"] != len(expected)
                    or len(d["players"]) != len(expected)
                    or any(any(row.get(k) != v for k,v in entry.items())
                           for row,entry in zip(d["players"],expected))):
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def publish(stage, games):
    cache = stage / "cs2_nationality_cache.json"
    if "cs2" in games and cache.is_file():
        write_json(ROOT / "data" / cache.name, json.loads(cache.read_text(encoding="utf8")))
    meta_path = DATA / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf8")) if meta_path.exists() else {"games": {}}
    meta.update(last_updated=now(), countries=COUNTRIES)
    changed = 0
    publish_games = list(games)
    if "cs2" in games:
        if valid_pro_stage(stage):
            publish_games.append("cs2_pro")
        else:
            print("::warning::[cs2_pro] 缺少完整职业榜，保留历史数据")
    for game in publish_games:
        if game == "cs2":
            import cs2_wanmei
            if not cs2_wanmei.valid(stage, sys.modules[__name__]):
                print("::warning::[cs2] 完美电竞分片未通过校验，保留旧主榜和索引")
                continue
        if game == "valorant" and not valid_vct_stage(stage):
            print("::warning::[publish/valorant] updated=0/24 保留历史数据")
            continue
        shards = []
        entries = meta["games"][game] = {}
        for code in LIMITS:
            path = f"{game}/{code}.json"
            fresh = (stage / path).is_file()
            entry = entries[code] = {"status": "missing", "last_updated": None, "count": 0}
            source = (stage if fresh else DATA) / path
            if not source.is_file():
                continue
            try:
                data = json.loads(source.read_text(encoding="utf8"))
                if (data["game"] != game or data["country"] != code or data.get("is_demo")
                        or not isinstance(data["players"], list) or not data["last_updated"]):
                    raise ValueError("分片内容不符")
                for p in data["players"]:
                    if not p["id"] or safe_float(p.get("Power Score")) is None:
                        raise ValueError("分片选手数据无效")
            except (ValueError, KeyError, TypeError) as exc:
                logging.warning("跳过异常分片 %s: %s", path, exc)
                continue
            if fresh:
                write_json(DATA / path, data)
                if code == "GLOBAL" and game != "cs2_pro":
                    write_json(DATA / f"{game}_players.json", data)
                changed += 1
            shards.append(data)
            entry.update(status="updated" if fresh else "stale", path=path,
                         last_updated=data["last_updated"], count=len(data["players"]))
            for field in ("first_match", "last_match", "period_days", "tier1_only", "vct_only"):
                if field in data:
                    entry[field] = data[field]
            if game in ("cs2", "cs2_pro") and code == "GLOBAL":
                entry["eligible_count"] = data.get("eligible_count")
                if game == "cs2":
                    entry.update(source=data["source"],metric_basis=data["metric_basis"],
                                 rating_type=data["rating_type"])
            if game == "valorant" and code == "GLOBAL":
                entry.update(events=data["events"], as_of=data["as_of"])
        index = DATA / game / "search_index.json"
        updated = sum(e["status"] == "updated" for e in entries.values())
        if game in ("cs2","cs2_pro"):
            full = json.loads((stage / game / "search_index.json").read_text(encoding="utf8"))
            write_json(index, full)
            print(f"[{game}/index] players={full['count']}")
        elif updated or not index.exists():
            payload = search_index(game, shards)
            write_json(index, payload)
            if game == "valorant":
                print(f"[vct/index] players={payload['count']}")
        print(f"[publish/{game}] updated={updated}/{len(entries)} GLOBAL={entries['GLOBAL']['count']}")
    if changed or "cs2" in games:
        write_json(meta_path, meta)
    return changed


def run(game, stage):
    if game == "cs2":
        try:
            import cs2_wanmei
            return cs2_wanmei.run(stage, sys.modules[__name__])
        except Exception:
            logging.exception("CS2 采集失败，保留旧数据")
            return False
    from curl_cffi import requests
    with requests.Session(impersonate="chrome") as session:
        return collect(game, Client(session), stage)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", choices=list(RULES))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage", type=Path, help="仅采集到本轮专用的空目录")
    mode.add_argument("--publish", type=Path, help="合并本轮采集结果并生成索引")
    args = parser.parse_args()
    games = [args.game] if args.game else list(RULES)
    if args.publish:
        if not publish(args.publish, games):
            print("::warning::本轮无新榜单，保留旧数据")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        stage = args.stage or Path(tmp)
        failed = False
        for game in games:
            if (stage / game).exists():
                parser.error(f"请使用空暂存目录：{stage / game}")
            if not run(game, stage):
                failed = True
        if not args.stage:
            publish(stage, games)
        return 3 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
