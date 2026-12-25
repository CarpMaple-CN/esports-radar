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
from urllib.parse import urlencode, urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[1]
VAL_MIN_ROUNDS = 250
VAL_MIN_MAPS = 10
VAL_TIMESPAN = "90d"
VAL_REQUIRE_TEAM = True
VAL_VCT_ONLY = True
INVALID_TEAMS = {"", "-", "--", "—", "n/a", "none", "unknown", "未标注",
                 "free agent", "unsigned", "lft"}
VLR_PARAMS = {"span": VAL_TIMESPAN, "min_rounds": VAL_MIN_ROUNDS,
              "sort": "rating", "dir": "desc"}
if VAL_VCT_ONLY:
    VLR_PARAMS["tier[]"] = "vct"
VLR = "https://www.vlr.gg/stats?" + urlencode(VLR_PARAMS)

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
    player["Power Score"] = round(100 * score / weights, 2)
    return player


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
        "period_days": 90, "players": [scored(game, p) for p in rows]})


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
        return BeautifulSoup(response.content, "html.parser", from_encoding="utf-8")


def country(value):
    value = value.upper()
    return ALIASES.get(value, value)


def verify_vlr_filters(soup):
    def value(selector):
        node = soup.select_one(selector)
        return node.get("value") if node else None

    span = value('input[name="span"][checked]')
    minimum = safe_int(value('input[name="min_rounds"]'), 0)
    tiers = {el.get("value", "") for el in soup.select('input[name="tier[]"][checked]')}
    print(f"[vlr] span={span} min_rounds={minimum} tiers={sorted(tiers)}")
    return (span == VAL_TIMESPAN and minimum >= VAL_MIN_ROUNDS
            and (not VAL_VCT_ONLY or tiers == {"vct"}))


def vlr_page(soup):
    rows = []
    for tr in soup.select("tbody tr"):
        link = tr.select_one('a[href^="/player/"]')
        if not link:
            continue
        cells = {td["data-col"]: td.get_text(strip=True) for td in tr.select("td[data-col]")}
        flag = link.select_one(".flag")
        code = next((c[4:] for c in flag["class"] if c.startswith("mod-")), "") if flag else ""
        team = link.select_one(".st-pl-country")
        name = link.select_one(".st-pl-name")
        team_name = team.get_text(strip=True) if team else ""
        rounds = safe_int(cells.get("rnd", "").replace(",", ""), 0)
        maps = safe_int(cells.get("maps"), 0)
        if rounds < VAL_MIN_ROUNDS or maps < VAL_MIN_MAPS:
            continue
        if VAL_REQUIRE_TEAM and team_name.casefold() in INVALID_TEAMS:
            continue
        rows.append({"id": link["href"].split("/")[2], "Country": country(code),
                     "Name": name.get_text(strip=True) if name else "",
                     "Team": team_name, "maps": maps, "rounds": rounds,
                     **{k: cells.get(col) for k, col in zip(RULES["valorant"],
                         ("rating", "acs", "kd", "kast", "adr", "hsp"))}})
    return rows


def paginate(client, game, url):
    seen_pages, end = set(), 1
    for n in range(1, 151):
        soup = client.page(url if n == 1 else f"{url}&page={n}")
        if not verify_vlr_filters(soup):
            raise ValueError(f"page={n} VLR 筛选回显不符，要求 {VAL_TIMESPAN} "
                             f"min_rounds={VAL_MIN_ROUNDS} VCT_ONLY={VAL_VCT_ONLY}")
        raw = tuple(a["href"].split("/")[2] for a in
                    soup.select('tbody tr a[href^="/player/"]'))
        if not raw or raw in seen_pages:
            raise ValueError(f"page={n} 原始页面为空或重复")
        seen_pages.add(raw)
        valid = [p for p in vlr_page(soup) if valid_rating(p, n)]
        print(f"[vlr] page={n} raw={len(raw)} eligible={len(valid)}")
        links = [safe_int(parse_qs(urlsplit(a["href"]).query).get("page", [""])[0], 0)
                 for a in soup.select('a[href*="page="]')]
        end = max([end, *links])
        if len(raw) >= 100 and not any(links) and n >= end:
            raise ValueError("未找到分页链接，不能确认榜单完整")
        yield valid
        if n >= end:
            return
    raise ValueError("分页超过上限")


def collect(game, client, stage):
    if game == "cs2":
        if client.blocked:
            logging.error("CS2 client blocked")
            return False
        return run(game, stage)
    url = VLR
    groups = {code: {} for code in LIMITS}
    complete = True
    try:
        for batch in paginate(client, game, url):
            for p in batch:
                if p["id"] in groups["GLOBAL"]:
                    continue
                scored(game, p)
                groups["GLOBAL"][p["id"]] = p
                if p["Country"] in COUNTRIES:
                    groups[p["Country"]].setdefault(p["id"], p)
    except Exception as exc:
        print(f"::warning::[{game}] {exc}，保留历史数据")
        return False
    if not groups["GLOBAL"] or not any(groups[c] for c in COUNTRIES):
        logging.error("[%s] 无有效选手或无法识别国家，保留历史数据", game)
        return False

    print(f"[valorant] eligible={len(groups['GLOBAL'])}")
    for code, limit in LIMITS.items():
        if client.blocked:
            return False
        try:
            players = sorted(groups[code].values(),
                             key=lambda p: (-p["Power Score"], -p["Rating"], p["id"]))[:limit]
            payload = {"game": game, "country": code, "last_updated": now(),
                       "source": url, "period_days": int(VAL_TIMESPAN.rstrip("d")), "vct_only": VAL_VCT_ONLY, "is_demo": False,
                       "limit": limit, "count": len(players), "players": players}
            write_json(stage / game / f"{code}.json", payload)
            print(f"[{game}/{code}] {len(players)}/{limit}")
        except Exception as exc:
            complete = False
            logging.error("[%s/%s] 保留原榜单：%s", game, code, exc)
    return complete


def search_index(game, shards):
    """Only index players reachable via a published shard. Newest record wins."""
    fields = ("id", "Name", "Team", "Country", "Power Score", "Rating")
    unique = {}
    for shard in sorted(shards, key=lambda s: s["last_updated"]):
        for p in shard["players"]:
            unique[str(p["id"])] = {key: p.get(key) for key in fields}
    players = sorted(unique.values(), key=lambda p: (-p["Power Score"], str(p["id"])))
    return {"game": game, "count": len(players), "players": players}


def publish(stage, games):
    cache = stage / "cs2_nationality_cache.json"
    if "cs2" in games and cache.is_file():
        write_json(ROOT / "data" / cache.name, json.loads(cache.read_text(encoding="utf8")))
    meta_path = DATA / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf8")) if meta_path.exists() else {"games": {}}
    meta.update(last_updated=now(), countries=COUNTRIES)
    changed = 0
    for game in games:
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
                if code == "GLOBAL":
                    write_json(DATA / f"{game}_players.json", data)
                changed += 1
            shards.append(data)
            entry.update(status="updated" if fresh else "stale", path=path,
                         last_updated=data["last_updated"], count=len(data["players"]))
            for field in ("first_match", "last_match", "period_days", "tier1_only", "vct_only"):
                if field in data:
                    entry[field] = data[field]
        index = DATA / game / "search_index.json"
        updated = sum(e["status"] == "updated" for e in entries.values())
        if updated or not index.exists():
            write_json(index, search_index(game, shards))
        print(f"[publish/{game}] updated={updated}/{len(entries)} GLOBAL={entries['GLOBAL']['count']}")
    write_json(meta_path, meta)
    return changed


def run(game, stage):
    if game == "cs2":
        try:
            import cs2_cito
            return cs2_cito.run(stage, sys.modules[__name__])
        except Exception:
            logging.exception("CS2 Cito 采集失败，保留旧数据")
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
