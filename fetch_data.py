"""Python 3.10+. Percentages are percentage points. Rank by Rating."""
import json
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


def number(value):
    return float(str(value).strip().rstrip("%"))


def scored(game, player):
    score = 0
    for field in ("Name", "Team"):
        if player[field].strip() in ("", "-", "—", "N/A"):
            raise ValueError(f"缺少 {field}，{player}")
    for key, (low, high, weight) in RULES[game].items():
        v = player[key] = number(player[key])
        limit = 100 if key in ("HS%", "KAST") else 1000 if key in ("ADR", "ACS") else 10
        if not 0 <= v <= limit or (v == 0 and key != "HS%"):
            raise ValueError(f"{player['Name']} 的 {key} 异常 {v}")
        score += weight * max(0, min(1, (v - low) / (high - low)))
    player["Power Score"] = round(score, 2)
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
    missing = set(RULES["cs2"]) - {"Rating"} - result.keys()
    if missing:
        raise ValueError(f"HLTV 详情缺少 {sorted(missing)}，请检查统计版本或页面结构")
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
        rows.append({"id": link["href"].split("/")[2], "Country": country(code),
                     "Name": link.select_one(".st-pl-name").get_text(strip=True),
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
    seen, last, end = set(), float("inf"), n
    for _ in range(150):
        soup = client.page(url + f"&{key}={n}")
        batch = parser(soup)
        if not batch or not any(p["Country"] for p in batch):
            raise ValueError(f"第 {n} 页缺少选手或旗帜")
        if not {p["id"] for p in batch} - seen:
            raise ValueError(f"分页重复 {n}")
        if game == "valorant":
            for p in batch:
                rating = number(p["Rating"])
                if not 0 < rating <= last:
                    raise ValueError(f"第 {n} 页 Rating 排序异常")
                last = rating
        seen.update(p["id"] for p in batch)
        links = [parse_qs(urlsplit(a["href"]).query).get(key, [""])[0]
                 for a in soup.select(f'a[href*="{key}="]')]
        end = max([end] + [int(x) for x in links if x.isdigit()])
        if key == "page" and n == 1 and len(batch) >= 100 and end == n:
            raise ValueError("未找到分页链接，不能确认榜单完整")
        yield batch
        if n >= end:
            return
        n += 1 if key == "page" else len(batch)
    raise ValueError("分页超过上限")


def update(game, client, result):
    end = datetime.now(timezone.utc).date()
    query = f"?startDate={end - timedelta(days=89)}&endDate={end}&minMapCount=10"
    url = VLR if game == "valorant" else HLTV + query
    groups = {code: {} for code in LIMITS}
    incomplete = None
    try:
        for batch in paginate(client, game, url):
            for p in batch:
                groups["GLOBAL"][p["id"]] = p
                if p["Country"] in COUNTRIES:
                    groups[p["Country"]][p["id"]] = p
            if game == "valorant" and all(len(groups[c]) >= k for c, k in LIMITS.items()):
                break
    except Exception as exc:
        incomplete = str(exc)
        print(f"[{game}] {incomplete}", file=sys.stderr)
    cache = {}
    failed = incomplete is not None
    for code, limit in LIMITS.items():
        file = DATA / game / f"{code}.json"
        try:
            rows = list(groups[code].values())
            if incomplete and (len(rows) < limit or game == "cs2"):
                raise ValueError("分页未完成")
            if not rows or (code == "GLOBAL" and len(rows) < limit):
                raise ValueError("没有可用选手或全球榜不足 50 人")
            ranked = sorted(rows, key=lambda p: (-number(p["Rating"]), p["id"]))[:limit]
            if len(ranked) < limit and file.exists():
                old = json.loads(file.read_text(encoding="utf8"))
                if len(old["players"]) > len(ranked):
                    raise ValueError("样本不足且少于旧榜，保留旧榜")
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
            write_json(file, payload)
            result[code] = "updated"
            print(f"[{game}/{code}] {len(players)}/{limit}")
            if code == "GLOBAL":
                write_json(DATA / f"{game}_players.json", payload)
        except Exception as exc:
            failed = True
            result.setdefault(code, "stale" if file.exists() else "missing")
            print(f"[{game}/{code}] {exc}，跳过未完成的写入", file=sys.stderr)
    return failed


def metadata(status):
    meta = {"last_updated": now(), "countries": COUNTRIES, "games": {}}
    for game in RULES:
        items = meta["games"][game] = {}
        for code in LIMITS:
            path = f"{game}/{code}.json"
            entry = items[code] = {"status": "missing", "last_updated": None, "count": 0}
            try:
                old = json.loads((DATA / path).read_text(encoding="utf8"))
                entry.update(status=status[game].get(code, "stale"), path=path,
                             last_updated=old["last_updated"], count=len(old["players"]))
            except (OSError, ValueError, KeyError, TypeError):
                pass
    write_json(DATA / "meta.json", meta)


def main():
    from curl_cffi import requests
    status = {g: {} for g in RULES}
    if not (DATA / "meta.json").exists():
        metadata(status)
    failed = False
    for game in RULES:
        try:
            with requests.Session(impersonate="chrome") as session:
                failed |= update(game, Client(session), status[game])
        except Exception as exc:
            failed = True
            print(f"[{game}] {exc}", file=sys.stderr)
    metadata(status)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
