"""Wanmei overview only. No cross-provider scores or invented reporting period."""
import json
import os
import re
import logging
import time
import tempfile
from collections import Counter
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

BASE = "https://data.wanmei.com/csgo/players"
SOURCE = "完美世界电竞 (Rating 3.0)"
CACHE = "cs2_nationality_cache.json"
MIN_POOL = 100
TIER1_TEAMS = {
    "Vitality", "Spirit", "NAVI", "Falcons", "G2", "MOUZ", "FaZe",
    "Liquid", "Astralis", "The MongolZ", "Eternal Fire", "Virtus.pro",
    "HEROIC", "FURIA", "TYLOO", "Lynn Vision", "Rare Atom",
}
TEAM_ALIASES = {
    "natus vincere": "NAVI", "na'vi": "NAVI", "team vitality": "Vitality",
    "team spirit": "Spirit", "team liquid": "Liquid", "team falcons": "Falcons",
    "g2 esports": "G2", "faze clan": "FaZe", "virtus pro": "Virtus.pro",
    "themongolz": "The MongolZ", "mongolz": "The MongolZ",
    "lynn vision gaming": "Lynn Vision", "lvg": "Lynn Vision", "ra": "Rare Atom",
}


def tier_group(team):
    key = " ".join((team or "").casefold().split())
    canonical = TEAM_ALIASES.get(key, key).casefold()
    return "T1" if canonical in {t.casefold() for t in TIER1_TEAMS} else "T2+"


def split_boards(players):
    pro = [dict(p, tier_group=tier_group(p["Team"])) for p in players]
    elite = [p for p in pro if p["tier_group"] == "T1"]
    if not elite or len(pro) < MIN_POOL:
        raise ValueError("empty elite or incomplete Wanmei overview")
    print(f"[wanmei] elite={len(elite)} pro={len(pro)}")
    for region, limit in (("GLOBAL", 10), ("CN", 5)):
        for label, pool in (("before", pro), ("after", elite)):
            rows = [p for p in pool if region == "GLOBAL" or p["Country"] == region][:limit]
            print(f"[{region}/{label}] " + " | ".join(
                f"{i}. {p['Name']} ({p['Team']}) {p['Power Score']:.2f}"
                for i, p in enumerate(rows, 1)))
    return elite, pro

EXTRA = dict(zip(
    "蒙古 美国 英格兰 苏格兰 波黑 波斯尼亚和黑塞哥维那 捷克 斯洛伐克 荷兰 比利时 葡萄牙 罗马尼亚 保加利亚 白俄罗斯 爱沙尼亚 拉脱维亚 立陶宛 以色列 塞尔维亚 黑山 北马其顿 科索沃 克罗地亚 匈牙利 奥地利 瑞士 挪威 冰岛 爱尔兰 意大利 希腊 斯洛文尼亚 阿尔巴尼亚 摩尔多瓦 格鲁吉亚 阿根廷 智利 秘鲁 乌兹别克斯坦 中国香港 中国台湾 新西兰 南非 马来西亚 新加坡 越南 印度 约旦".split(),
    "MN US GB GB BA BA CZ SK NL BE PT RO BG BY EE LV LT IL RS ME MK XK HR HU AT CH NO IS IE IT GR SI AL MD GE AR CL PE UZ HK TW NZ ZA MY SG VN IN JO".split(), strict=True))


def overview(page):
    pending = []
    def observe(r):
        host = urlsplit(r.url).hostname or ""
        if (r.request.resource_type in ("fetch", "xhr") and
                any(host == x or host.endswith("."+x) for x in ("wanmei.com","wmpvp.com","pwesports.cn"))
                and "json" in r.headers.get("content-type","")):
            pending.append(r)
    page.on("response", observe)
    main = page.goto(BASE, wait_until="domcontentloaded", timeout=35000)
    if not main or not main.ok:
        raise ValueError(f"overview HTTP {main and main.status}")
    rows = {}
    try:
        for _ in range(16):
            page.wait_for_timeout(1500)
            page.mouse.wheel(0,16000)
            while pending:
                r = pending.pop(0)
                if not r.ok:
                    continue
                try:
                    data = r.json()
                except Exception:
                    continue
                batch = data.get("result") if isinstance(data,dict) else None
                if not isinstance(batch,list) or not batch or not isinstance(batch[0],dict) or "ekpr" not in batch[0]:
                    continue
                for item in batch:
                    pid = str(item["playerId"])
                    if not pid.isdigit() or (pid in rows and rows[pid] != item):
                        raise ValueError("invalid or conflicting player ID")
                    rows[pid] = item
            if len(rows) >= MIN_POOL and page.get_by_text("没有更多了",exact=True).count():
                if page.locator("table tbody tr").count() == len(rows):
                    return list(rows.values())
        raise ValueError(f"incomplete overview: {len(rows)}")
    finally:
        page.remove_listener("response",observe)


def rank(rows,api):
    players = []
    for r in rows:
        p = dict(id="wanmei-"+str(r["playerId"]),Name=r["playerName"].strip(),
                 Team=r.get("teamName") or "未标注",Country="UNKNOWN",
                 maps=api.safe_int(r["mapsPlayed"]),rounds=None,DPR=None,
                 source="wanmei",rating_type="3.0",metric_basis="overview_e")
        p["HS%"] = None
        if not p["Name"] or not p["maps"] or p["maps"] < 1:
            raise ValueError("invalid player")
        for field,key,limit in (("Rating","rating3",4),("ADR","eadr",300),
                                ("KPR","ekpr",3),("KAST","ekast",100)):
            v = api.safe_float(r.get(key))
            if v is None or not 0 < v <= limit or (field=="KAST" and v<=1):
                raise ValueError(f"invalid {key} for {p['id']}")
            p[field] = v
        players.append(p)
    # Rating 3.0 anchors the ordering. Other fields break differences in performance.
    for p in players:
        p["raw_score"] = round(70*p["Rating"] + 12*p["ADR"]/80 +
                               10*p["KPR"]/.75 + 8*p["KAST"]/72, 5)
    # Empirical midrank, anchors P0/P50/P90/P100 = 55/75/91/98.
    from bisect import bisect_left, bisect_right
    scores = sorted(p["raw_score"] for p in players)
    if len(scores)<MIN_POOL or scores[0]==scores[-1]:
        raise ValueError("insufficient ranking distribution")
    for p in players:
        a,b = bisect_left(scores,p["raw_score"]),bisect_right(scores,p["raw_score"])
        q = (a+b-1)/(2*(len(scores)-1))
        if b==len(scores):
            q = 1
        score = 55+40*q if q<=.9 else 91+70*(q-.9)
        p["Power Score"] = round(score,2)
        p["tier"] = api.power_tier(p["Power Score"])
    players.sort(key=lambda p:(-p["Power Score"],-p["Rating"],p["id"]))
    print("[wanmei] median",median(p["Power Score"] for p in players),
          [(p["Name"],i,p["Power Score"]) for i,p in enumerate(players,1)
           if i==1 or p["Name"].casefold() in ("zywoo","donk","jamyoung")])
    return players


def country(page,p,codes):
    url = BASE+"/"+p["id"].split("-")[1]
    # Enter via the public table. Direct deep links may render an empty shell.
    target = page.locator("table tbody").get_by_text(p["Name"],exact=True)
    target.first.wait_for(timeout=12000)
    if target.count()!=1:
        raise ValueError("ambiguous player name")
    target.click(timeout=6000)
    try:
        page.get_by_text("国籍",exact=True).first.wait_for(timeout=18000)
        body = page.locator("body").inner_text()
        names = body.partition("返回")[2].partition("战队")[0].splitlines()
        if page.url.split("?")[0].rstrip("/") != url or p["Name"] not in names:
            raise ValueError("detail identity mismatch")
        label = body.partition("国籍")[2].strip().splitlines()[0].strip()
        return codes.get(label,"UNKNOWN")
    finally:
        if page.url!=BASE:
            page.go_back(wait_until="domcontentloaded",timeout=15000)


def fill_liquipedia(players, cache, identities, counts):
    import cs2_cito as lp
    pending = [p for p in players if p["Country"] == "UNKNOWN"
               and counts[p["Name"].casefold()] == 1
               and not re.search(r"[|#<>\[\]{}:\r\n]", p["Name"])]
    added = 0
    for i in range(0, len(pending), lp.BATCH):
        batch = pending[i:i+lp.BATCH]
        time.sleep(lp.DELAY)  # Cito may have just called the same API.
        try:
            found = lp.lookup([p["Name"] for p in batch])
        except Exception as exc:
            logging.warning("[wanmei] Liquipedia batch %s: %s", i//lp.BATCH+1, exc)
            if getattr(exc, "code", None) in (401, 403, 429):
                break
            continue
        for p in batch:
            name = p["Name"].casefold()
            code = found.get(name)
            if not code or not re.fullmatch("[A-Z]{2}", code):
                continue
            p["Country"] = cache[p["id"]] = code
            cid = "cs2-player-player-" + p["id"].removeprefix("wanmei-")
            if identities.get(cid, "").casefold() == name and cache.get(cid, "UNKNOWN") == "UNKNOWN":
                cache[cid] = code
            added += 1
    print(f"[wanmei] Liquipedia candidates={len(pending)} added={added}")


def collect(api,cache,identities,budget=1200):
    from playwright.sync_api import sync_playwright
    codes = {**EXTRA,**{v:k for k,v in api.COUNTRIES.items()}}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PROBE_BROWSER") or None)
        page = browser.new_page(locale="zh-CN")
        rows = overview(page)
        players = rank(rows,api)
        counts = Counter(p["Name"].casefold() for p in players)
        hits = details = 0
        flags = {"wanmei-"+str(r["playerId"]) for r in rows if r.get("countryLogo")}
        blocked = []
        def watch(r):
            if r.status in (403,429) and r.request.resource_type in ("xhr","fetch","document"):
                blocked.append(r.status)
        page.on("response",watch)
        deadline = time.monotonic()+budget
        failures = 0
        for p in sorted(players,key=lambda p:p["id"] not in flags):
            pid = p["id"]
            cid = "cs2-player-player-"+pid.split("-")[1]
            linked = identities.get(cid,"").casefold()==p["Name"].casefold()
            code = cache.get(pid,"UNKNOWN")
            if code=="UNKNOWN" and linked:
                code = cache.get(cid,"UNKNOWN")
            name = p["Name"].casefold()
            if code=="UNKNOWN" and counts[name]==1:
                code = cache.get(name,"UNKNOWN")
            hits += code!="UNKNOWN"
            if code=="UNKNOWN" and not blocked and failures<3 and time.monotonic()<deadline:
                time.sleep(1.6)
                try:
                    code = country(page,p,codes)
                    details += code!="UNKNOWN"
                    failures = 0
                except Exception as exc:
                    logging.warning("%s %s",pid,str(exc).splitlines()[0])
                    failures += 1
                    if "HTTP 429" in str(exc) or "HTTP 403" in str(exc):
                        failures = 3
            if code!="UNKNOWN":
                p["Country"] = cache[pid] = code
                if linked and cache.get(cid,"UNKNOWN")=="UNKNOWN":
                    cache[cid] = code
        if blocked:
            print("::warning::[wanmei] detail HTTP",blocked[0])
        browser.close()
    print(f"[wanmei] cache={hits} detail={details}")
    fill_liquipedia(players,cache,identities,counts)
    print("[wanmei] known",sum(p["Country"]!="UNKNOWN" for p in players),"/",len(players))
    return players


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def stage_board(stage,api,players,game,stamp):
    common = dict(game=game,last_updated=stamp,source=SOURCE,source_url=BASE,
                  tier1_only=game=="cs2",tier_basis="club_whitelist",
                  metric_basis="overview_e",rating_type="3.0",eligible_count=len(players),
                  metric_fields={"KPR":"ekpr","ADR":"eadr","KAST":"ekast","Rating":"rating3"})
    for code,limit in api.LIMITS.items():
        rows = [p for p in players if code=="GLOBAL" or p["Country"]==code][:limit]
        api.write_json(stage/game/f"{code}.json",dict(common,country=code,limit=limit,
                       count=len(rows),players=rows,is_demo=False))
    api.write_json(stage/game/"search_index.json",dict(common,count=len(players),players=players))


def valid(stage,api):
    try:
        index = load(stage/"cs2/search_index.json")
        rows = index["players"]
        full = load(stage/"cs2_pro/search_index.json")
        pool = full["players"]
        if (not api.valid_pro_stage(stage) or len(pool)<MIN_POOL or full["source"]!=SOURCE
                or full["last_updated"]!=index["last_updated"]
                or any(p["source"]!="wanmei" or p["tier_group"]!=tier_group(p["Team"]) for p in pool)
                or rows!=[p for p in pool if p["tier_group"]=="T1"]
                or index["game"]!="cs2" or index["source"]!=SOURCE or not index["last_updated"]
                or index["count"]!=len(rows) or not rows
                or len({p["id"] for p in rows})!=len(rows)
                or any(not p["id"] or p["source"]!="wanmei" or not p["Name"]
                       or not 0<=p["Power Score"]<=100 or not 0<p["Rating"]<=4
                       for p in rows)):
            return False
        for code,limit in api.LIMITS.items():
            d = load(stage/"cs2"/f"{code}.json")
            expected = [p for p in rows if code=="GLOBAL" or p["Country"]==code][:limit]
            if (d["players"]!=expected or d["country"]!=code or d["game"]!="cs2"
                    or d["count"]!=len(expected) or d["source"]!=SOURCE or d.get("is_demo")
                    or d["last_updated"]!=index["last_updated"]):
                return False
        return True
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return False


def run(stage,api):
    import cs2_cito
    stage.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        scratch = Path(tmp)
        ids = {}
        try:
            _, tables = cs2_cito.download()
            tables = cs2_cito.archive(api.ROOT/"data"/cs2_cito.ARCHIVE, tables,
                                      cs2_cito.datetime.now(cs2_cito.timezone.utc))
            ids = {r["player_id"]:r["player_name"] for r in tables[2]}
        except Exception:
            logging.exception("Cito archive unavailable; continuing Wanmei")
        cache_path = api.ROOT/"data"/CACHE
        cache = load(cache_path) if cache_path.exists() else {}
        if not isinstance(cache,dict) or not all(isinstance(v,str) and
                re.fullmatch(r"UNKNOWN|[A-Z]{2}",v) for v in cache.values()):
            raise ValueError("Invalid country cache")
        try:
            players = collect(api,cache,ids)
            known = sum(p["Country"]!="UNKNOWN" for p in players)
            old_known = 0
            for game in ("cs2_pro","cs2"):
                previous = api.DATA/game/"search_index.json"
                if previous.exists() and (old := load(previous)).get("source")==SOURCE:
                    old_known = sum(p.get("Country")!="UNKNOWN" for p in old["players"])
                    break
            if known < max(.4*len(players),.8*old_known):
                raise ValueError(f"insufficient country coverage {known}/{len(players)}")
            elite, pro = split_boards(players)
            stamp = api.now()
            stage_board(scratch,api,elite,"cs2",stamp)
            stage_board(scratch,api,pro,"cs2_pro",stamp)
            if not valid(scratch,api):
                raise ValueError("invalid paired boards")
            for game in ("cs2","cs2_pro"):
                (scratch/game).rename(stage/game)
            return True
        except Exception as exc:
            print(f"::warning::[wanmei] {str(exc).splitlines()[:1]} 保留旧主榜")
            return False
        finally:
            api.write_json(stage/CACHE,cache)


if __name__=="__main__":
    import fetch_data as api
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        if not run(stage,api):
            print("::warning::partial collection")
        api.publish(stage,["cs2"])
