"""Python 3.10+. Percentages are percentage points. Rank by Rating."""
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VLR = "https://www.vlr.gg/stats/?span=90d&sort=rating&dir=desc"
HLTV = "https://www.hltv.org/stats/players"
# Field: (zero point, saturation point, weight). Lower DPR is better.
RULES = {
    "valorant": {"Rating": (.6, 1.6, 35), "ACS": (120, 340, 20),
                 "K/D": (.5, 1.9, 15), "KAST": (50, 90, 15),
                 "ADR": (80, 220, 10), "HS%": (5, 50, 5)},
    "cs2": {"Rating": (.6, 1.55, 35), "Impact": (.5, 1.8, 20),
            "KPR": (.35, 1, 15), "DPR": (.9, .4, 10),
            "ADR": (45, 110, 10), "KAST": (50, 90, 10)}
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


def detail(soup):
    labels = {"impact": "Impact", "kills per round": "KPR", "deaths per round": "DPR",
              "damage per round": "ADR", "adr": "ADR", "kast": "KAST",
              "kpr": "KPR", "dpr": "DPR"}
    result = {}
    for node in soup.select(".stats-row, .summaryStatBreakdown, .summaryStat"):
        parts = list(node.stripped_strings)
        for label in parts:
            key = labels.get(label.lower())
            if key:
                values = [x for x in parts if re.fullmatch(r"\d+(?:\.\d+)?%?", x)]
                if len(values) == 1:
                    result[key] = values[0]
    return result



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
        rows.append({"id": link["href"].split("/")[2], "Country": country(code),
                     "Name": name.get_text(strip=True) if name else "",
                     "Team": (team.get_text(strip=True) if team else "") or "未标注",
                     **{k: cells.get(col) for k, col in zip(RULES["valorant"],
                         ("rating", "acs", "kd", "kast", "adr", "hsp"))}})
    return rows


def hltv_page(soup):
    rows = []
    for tr in soup.select("tbody tr"):
        link = tr.select_one('a[href^="/stats/players/"]')
        if not link:
            continue
        path = link["href"].split("?")[0]
        flag = link.parent.select_one("img.flag, img[src*='/flags/']")
        match = re.search(r"/([a-z]{2})\.(?:svg|gif|png)", flag.get("src", ""), re.I) if flag else None
        team = tr.select_one(".teamCol img, a[href*='/teams/'] img")
        rows.append({"id": path.split("/")[3], "path": path,
                     "Country": country(match[1]) if match else "",
                     "Name": link.get_text(strip=True),
                     "Team": (team.get("title") or team.get("alt")) if team else "未标注",
                     "Rating": tr.select("td")[-1].get_text(strip=True)})
    return rows


def paginate(client, game, url):
    from urllib.parse import parse_qs, urlsplit
    key = "page" if game == "valorant" else "offset"
    parser = vlr_page if game == "valorant" else hltv_page
    n = 1 if key == "page" else 0
    seen_pages, end = set(), n
    for page_no in range(1, 151):
        soup = client.page(url + f"&{key}={n}")
        batch = parser(soup)
        if not batch:
            raise ValueError(f"第 {page_no} 页缺少选手")
        fingerprint = tuple(p["id"] for p in batch)
        valid = [p for p in batch if valid_rating(p, page_no)]
        if valid and fingerprint in seen_pages:
            raise ValueError(f"分页重复 {page_no}")
        if valid:
            seen_pages.add(fingerprint)
        links = [parse_qs(urlsplit(a["href"]).query).get(key, [""])[0]
                 for a in soup.select(f'a[href*="{key}="]')]
        end = max([end] + [safe_int(x, 0) for x in links])
        if key == "page" and n == 1 and len(batch) >= 100 and end == n:
            raise ValueError("未找到分页链接，不能确认榜单完整")
        yield valid
        if n >= end:
            return
        n += 1 if key == "page" else len(batch)
    raise ValueError("分页超过上限")


def collect(game, client, stage):
    end = datetime.now(timezone.utc).date()
    query = f"?startDate={end - timedelta(days=89)}&endDate={end}&minMapCount=10"
    url = VLR if game == "valorant" else HLTV + query
    groups = {code: {} for code in LIMITS}
    complete = True
    try:
        for batch in paginate(client, game, url):
            for p in batch:
                groups["GLOBAL"].setdefault(p["id"], p)
                if p["Country"] in COUNTRIES:
                    groups[p["Country"]].setdefault(p["id"], p)
    except Exception as exc:
        logging.error("[%s] 分页失败，保留历史数据：%s", game, exc)
        return False
    if not groups["GLOBAL"] or not any(groups[c] for c in COUNTRIES):
        logging.error("[%s] 无有效选手或无法识别国家，保留历史数据", game)
        return False

    cache = {}
    for code, limit in LIMITS.items():
        if client.blocked:
            return False
        try:
            ranked = sorted(groups[code].values(),
                            key=lambda p: (-p["Rating"], p["id"]))[:limit]
            players = []
            for row in ranked:
                pid = row["id"]
                if pid not in cache:
                    p = row.copy()
                    if game == "cs2":
                        p.update(detail(client.page("https://www.hltv.org" + p.pop("path") + query)))
                    cache[pid] = scored(game, p)
                players.append(cache[pid])
            payload = {"game": game, "country": code, "last_updated": now(),
                       "source": url, "period_days": 90, "is_demo": False,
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
        index = DATA / game / "search_index.json"
        if shards or not index.exists():
            write_json(index, search_index(game, shards))
    write_json(meta_path, meta)
    return changed


def run(game, stage):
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
