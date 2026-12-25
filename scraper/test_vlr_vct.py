"""Read-only VLR VCT coverage probe. No ranking files or caches are written."""
import re
import time
import math
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit, parse_qs, urljoin

from bs4 import BeautifulSoup
from curl_cffi import requests

BASE = "https://www.vlr.gg"
LIMIT = 8  # include older events as controls, never mix them into the recent count
DAYS = 90
TARGETS = ("ZmjjKK", "aspas", "t3xture", "something")
FIELDS = {"Rating": "rating", "ACS": "acs", "K/D": "kd", "KAST": "kast",
          "ADR": "adr", "HS%": "hsp", "Rounds": "rnd", "Maps": "maps"}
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
        if not match or match[1] in seen or status not in {"ongoing", "completed"} or not official(name):
            continue
        seen.add(match[1])
        label = re.sub(r"\s*Dates$", "", text(card, ".mod-dates"), flags=re.I)
        yield match[1], name, status, label, BASE + path.replace("/event/", "/event/stats/", 1)


def number(key, raw):
    try:
        value = float(raw.replace(",", "").strip().removesuffix("%"))
    except (ValueError, TypeError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    if key in ("Maps", "Rounds"):
        return int(value) if value.is_integer() and value > 0 else None
    if key in ("KAST", "HS%") and value > 100:
        return None
    return value


def rows(soup):
    players = {}
    for tr in soup.select("tbody tr"):
        a = tr.select_one('a[href^="/player/"]')
        if not a:
            continue
        pid = a["href"].split("/")[2]
        cells = {td["data-col"]: td.get_text(strip=True) for td in tr.select("td[data-col]")}
        if not pid.isdigit() or not cells:
            continue
        p = {k: number(k, cells.get(col, "")) for k, col in FIELDS.items()}
        p.update(Name=text(a, ".st-pl-name"), Team=text(a, ".st-pl-country"), id=pid)
        players[pid] = p
    return players


class Client:
    def __init__(self, session):
        self.session = session
        self.started = False

    def page(self, url):
        if self.started:
            time.sleep(2.5)
        self.started = True
        r = self.session.get(url, timeout=20)
        print("GET", url, "HTTP", r.status_code, "final", r.url)
        if r.status_code in (401, 403, 429):
            raise PermissionError("站点限流或拒绝访问，停止本轮")
        r.raise_for_status()
        if urlsplit(r.url).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
            raise ValueError("意外重定向，拒绝把其他页面当成赛事统计")
        return BeautifulSoup(r.content, "html.parser", from_encoding="utf-8")


def stats(client, url):
    result = {}
    pending = {1: url}
    visited = set()
    while pending:
        page = min(pending)
        if len(visited) >= 12:
            raise ValueError("分页超过安全上限")
        link = pending.pop(page)
        visited.add(page)
        soup = client.page(link)
        batch = rows(soup)
        if not batch or not batch.keys() - result.keys():
            raise ValueError("统计为空、分页重复或 HTML 结构变化")
        result.update(batch)
        for a in soup.select('a[href*="page="]'):
            target = urljoin(link, a["href"])
            parsed = urlsplit(target)
            if parsed.netloc != "www.vlr.gg" or parsed.scheme != "https" or parsed.path.rstrip("/") != urlsplit(url).path.rstrip("/"):
                continue
            n = parse_qs(parsed.query).get("page", [""])[0]
            if n.isdigit() and int(n) > 0 and int(n) not in visited:
                pending[int(n)] = target
    return list(result.values())


def report(label, records):
    total = len(records)
    print(f"[{label}] 去重选手={len({p['id'] for p in records})} 选手赛事记录={total}")
    if total:
        for key in (*FIELDS, "Team"):
            count = sum(p[key] not in (None, "", "-", "--", "未标注") for p in records)
            print(f"  {key}: {count}/{total} ({count/total:.1%})")
    for name in TARGETS:
        hits = [p for p in records if p["Name"].casefold() == name.casefold()]
        if not hits:
            print(f"  {name}: 未出现")
        for p in hits:
            values = " ".join(f"{k}={p[k] if p[k] is not None else '--'}" for k in FIELDS)
            print(f"  {p['Name']} ID={p['id']} Team={p['Team'] or '--'} {values}")


def probe(client):
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=DAYS-1)
    all_rows, recent_rows = [], []
    candidates = list(events(client.page(BASE + "/events/?tier=60")))
    print(f"[列表] VCT 分类首页 白名单命中={len(candidates)} 近期结束日期={start} 至 {today} UTC")
    selected = []
    for eid, name, status, label, url in candidates:
        end = end_date(label, name)
        recent = status == "ongoing" or bool(end and start <= end <= today)
        print(f"[匹配] ID={eid} {name} | {status} | {label} | 结束日估计={end} | 近期={recent}")
        selected.append((recent, eid, name, url))
    selected.sort(key=lambda item: not item[0])
    failed = 0
    for recent, eid, name, url in selected[:LIMIT]:
        print(f"\n[统计] {eid} {name} {'近期' if recent else '历史对照'}")
        try:
            batch = stats(client, url)
        except PermissionError:
            raise
        except Exception as exc:
            failed += 1
            print(f"::warning::赛事 {eid} 获取失败 {exc}")
            continue
        report(eid, batch)
        all_rows.extend(batch)
        if recent:
            recent_rows.extend(batch)
    print(f"\n[汇总] 统计页尝试={min(LIMIT,len(selected))} 失败={failed}")
    report("全部测试样本", all_rows)
    report("近期赛事样本", recent_rows)
    eligible = set()
    for pid in {p["id"] for p in recent_rows}:
        valid = [p for p in recent_rows if p["id"] == pid and p["Rating"] is not None
                 and p["Team"].casefold() not in {"", "-", "--", "未标注", "n/a", "unknown", "lft"}
                 and p["Rounds"] and p["Maps"]]
        if sum(p["Rounds"] for p in valid) >= 250 and sum(p["Maps"] for p in valid) >= 10:
            eligible.add(pid)
    print(f"[近期] 按赛事累计达到 250 回合、10 图、有战队及 Rating 的选手={len(eligible)}")
    print("按赛事结束日期粗筛，统计包含整届赛事，不等于逐场严格90天。")
    if len(eligible) < 50:
        print("::warning::近期达标样本不足50人，请核查休赛期、页面缺失或备用方案")
    if not all_rows:
        raise SystemExit("没有取得任何赛事统计，不能验证方案二")
    if failed:
        raise SystemExit("部分赛事失败，请检查上方日志")


if __name__ == "__main__":
    with requests.Session(impersonate="chrome") as session:
        probe(Client(session))

