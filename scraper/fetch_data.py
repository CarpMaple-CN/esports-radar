"""Python 3.10+. Percentages are percentage points. Rank by Rating."""
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VLR = "https://www.vlr.gg/stats/?timespan=90d"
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


def page(session, url):
    from bs4 import BeautifulSoup
    response = session.get(url, timeout=25)
    if response.status_code != 200 or "Just a moment..." in response.text[:1000]:
        raise RuntimeError(f"HTTP {response.status_code} 请求失败或被拦截 {url}")
    return BeautifulSoup(response.content, "html.parser", from_encoding="utf-8")


def top(rows):
    unique = {p["id"]: p for p in rows}
    if len(unique) < 50:
        raise ValueError(f"仅解析到 {len(unique)} 名不同选手，要求 50 名，请检查网页结构或访问限制")
    return sorted(unique.values(), key=lambda p: -number(p["Rating"]))[:50]


def valorant(session):
    rows = []
    for tr in page(session, VLR).select("tbody tr"):
        link = tr.select_one('a[href^="/player/"]')
        if not link:
            continue
        cells = {td["data-col"]: td.get_text(strip=True) for td in tr.select("td[data-col]")}
        team = link.select_one(".st-pl-country")
        if not team or team.get_text(strip=True) in ("", "-", "—", "N/A"):
            continue
        rows.append({"id": link["href"].split("/")[2],
                     "Name": link.select_one(".st-pl-name").get_text(strip=True),
                     "Team": team.get_text(strip=True) if team else "",
                     "Rating": cells["rating"], "ACS": cells["acs"], "K/D": cells["kd"],
                     "KAST": cells["kast"], "ADR": cells["adr"], "HS%": cells["hsp"]})
    return top(rows)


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


def cs2(session):
    end = datetime.now(timezone.utc).date()
    query = f"?startDate={end - timedelta(days=89)}&endDate={end}&minMapCount=10"
    rows = []
    for tr in page(session, HLTV + query).select("tbody tr"):
        link = tr.select_one('a[href^="/stats/players/"]')
        if not link:
            continue
        path = link["href"].split("?")[0]
        team = tr.select_one(".teamCol img, a[href*='/teams/'] img")
        rows.append({"id": path.split("/")[3], "path": path,
                     "Name": link.get_text(strip=True),
                     "Team": (team.get("title") or team.get("alt") or "") if team else "",
                     "Rating": tr.select("td")[-1].get_text(strip=True)})
    players = top(rows)
    for p in players:
        time.sleep(2)
        p.update(detail(page(session, "https://www.hltv.org" + p.pop("path") + query)))
    return players


def save(game, rows, demo=False):
    expected = 10 if demo else 50
    if len(rows) != expected or len({p["id"] for p in rows}) != expected:
        raise ValueError("选手数不符或 ID 重复")
    players = sorted([scored(game, p) for p in rows], key=lambda p: -p["Rating"])
    payload = {"last_updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "is_demo": demo, "source": "synthetic" if demo else VLR if game == "valorant" else HLTV,
               "period_days": 90, "players": players}
    folder = ROOT / ("demo/data" if demo else "www/data")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{game}_players.json"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf-8") as f:
        temp = Path(f.name)
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False,
                                   separators=(",", ":")), encoding="utf-8")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    print(f"[{game}] 已保存 {len(players)} 名选手至 {target}")


def main():
    from curl_cffi import requests
    failed = False
    for game, fetch in (("valorant", valorant), ("cs2", cs2)):
        try:
            with requests.Session(impersonate="chrome") as session:
                save(game, fetch(session))
        except Exception as exc:
            failed = True
            print(f"[{game}] 更新失败，未覆盖旧文件。{type(exc).__name__}: {exc}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
