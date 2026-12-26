"""V2.5.1 Wanmei roster and incremental detail cache."""
import json
import random
import unicodedata
from datetime import datetime, timezone
import os
import re
import time
import tempfile
from collections import Counter
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

import cs2_roster as roster_api
from cs2_roster import norm

DAILY_PLAYER_BUDGET = 100
MAX_RUNTIME_MINUTES = 20
TIER1_REFRESH_DAYS = 3
PRO_REFRESH_DAYS = 10
FAILED_RETRY_HOURS = 24
MAX_STALE_DAYS = 30
MAX_FAILURES = 5
ROSTER = "cs2_roster.json"
DETAILS = "cs2_wanmei_cache.json"

BASE = "https://data.wanmei.com/csgo/players"
SOURCE = "完美世界电竞"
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
    return elite, pro

EXTRA = dict(zip(
    "蒙古 美国 英格兰 苏格兰 波黑 波斯尼亚和黑塞哥维那 捷克 斯洛伐克 荷兰 比利时 葡萄牙 罗马尼亚 保加利亚 白俄罗斯 爱沙尼亚 拉脱维亚 立陶宛 以色列 塞尔维亚 黑山 北马其顿 科索沃 克罗地亚 匈牙利 奥地利 瑞士 挪威 冰岛 爱尔兰 意大利 希腊 斯洛文尼亚 阿尔巴尼亚 摩尔多瓦 格鲁吉亚 阿根廷 智利 秘鲁 乌兹别克斯坦 中国香港 中国台湾 新西兰 南非 马来西亚 新加坡 越南 印度 约旦".split(),
    "MN US GB GB BA BA CZ SK NL BE PT RO BG BY EE LV LT IL RS ME MK XK HR HU AT CH NO IS IE IT GR SI AL MD GE AR CL PE UZ HK TW NZ ZA MY SG VN IN JO".split(), strict=True))


def overview(page, check):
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
            check()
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


def overview_players(rows,api):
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
    return players


def score(players,api):
    # Compare only the shared aggregate Rating. Never mix eADR/eKAST with raw detail stats.
    for p in players:
        p["raw_score"] = p["Rating"]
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


def parse(text):
    text = text.partition("返回")[2].partition("基础信息")[0]
    lines = [unicodedata.normalize("NFKC",s).strip() for s in text.splitlines() if s.strip()]
    def after(label):
        return lines[lines.index(label)+1] if label in lines[:-1] else ""
    team = after("战队")
    nick = lines[lines.index("战队")-1] if "战队" in lines else ""
    nation = after("国籍")
    vals = {"国籍":nation if re.search(r"[一-龥]",nation) and nation not in
            ("姓名","未知","暂无","未标注","战队","奖金") else None}
    for k,limit in (("ADR",300),("KPR",4),("DPR",2),("KAST",100)):
        val = next((lines[i-1] for i,s in enumerate(lines) if i and s.endswith("("+k+")")), "")
        vals[k] = None
        if re.fullmatch(r"\d+(?:\.\d+)?%?",val) and (k!="KAST" or val.endswith("%")):
            v = float(val.rstrip("%"))
            if 0 <= v <= limit:
                vals[k] = v
    m = re.search(r"(?m)^(\d+)\s*张地图$", "\n".join(lines))
    vals["maps"] = int(m[1]) if m and int(m[1]) else None
    # Exact layout: T value, T label, grade, overall, CT value, CT label.
    vals["Rating"] = None
    if "T阵营RATING" in lines and "CT阵营RATING" in lines:
        i,j = lines.index("T阵营RATING"),lines.index("CT阵营RATING")
        middle = lines[i+1:j-1]
        if middle and re.fullmatch(r"\d+\.\d+",middle[-1]) and 0<float(middle[-1])<4:
            vals["Rating"] = float(middle[-1])
    return nick,team,vals


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def stage_board(stage,api,players,game,stamp):
    bases = sorted({p["metric_basis"] for p in players})
    common = dict(game=game,last_updated=stamp,source=SOURCE,source_url=BASE,
                  tier1_only=game=="cs2",tier_basis="club_whitelist",
                  metric_basis=bases[0] if len(bases)==1 else "mixed_by_player",
                  scoring_basis="overall_rating_percentile",rating_type="see_player",
                  eligible_count=len(players))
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


class StopBatch(Exception):
    pass


def club(name):
    key = " ".join(norm(name).split())
    return re.sub(r"[\s.'’_-]", "", norm(TEAM_ALIASES.get(key,key)))


def age(stamp, now):
    return (now-datetime.fromisoformat(stamp)).total_seconds()/3600 if stamp else float("inf")


def schedule(roster, cache, now):
    queue = []
    for pid,r in roster.items():
        item = cache.get(pid,{})
        if age(item.get("last_failure"),now)<FAILED_RETRY_HOURS:
            continue
        p = item.get("player",{})
        hours = age(item.get("last_success"),now)
        missing = not p or norm(p["Name"])!=norm(r["Name"]) or hours>24*MAX_STALE_DAYS
        t1 = tier_group(p.get("Team",r["Team"]))=="T1" or tier_group(r["Team"])=="T1"
        due = hours>=24*(TIER1_REFRESH_DAYS if t1 else PRO_REFRESH_DAYS)
        changed = p and club(p.get("roster_team"))!=club(r["Team"])
        if missing and t1:
            level = 0
        elif (missing or due) and r["Country"] in ("CN","UNKNOWN"):
            level = 1
        elif changed:
            level = 2
        elif missing or due:
            level = 3 if t1 else 4
        else:
            continue
        # Never let a repeatedly failing ID monopolize the first slots.
        queue.append((level, bool(item.get("last_failure")), not missing,
                      r["Country"]!="CN", r["in_overview"], item.get("last_attempt",""), pid))
    queue.sort()
    counts = Counter(x[0] for x in queue)
    print("[queue]", " ".join(f"P{i}={counts[i]}" for i in range(5)),
          f"budget={DAILY_PLAYER_BUDGET}")
    return [roster[x[-1]] for x in queue[:DAILY_PLAYER_BUDGET]]


class Reader:
    def __init__(self,page,deadline):
        self.page, self.deadline = page,deadline
        self.blocked = None
        page.on("response",self.observe)

    def observe(self,r):
        host = urlsplit(r.url).hostname or ""
        if r.status in (401,403,429) and any(host==d or host.endswith("."+d)
                for d in ("wanmei.com","wmpvp.com","pwesports.cn")):
            if r.status==429 or r.request.resource_type in ("xhr","fetch","document"):
                if self.blocked != 429:
                    self.blocked = r.status

    def check(self):
        if self.blocked:
            raise StopBatch(f"HTTP {self.blocked}")
        if time.monotonic()>=self.deadline:
            raise StopBatch("time budget")

    def timeout(self,limit):
        self.check()
        return max(1,min(limit,int(1000*(self.deadline-time.monotonic()))))

    def detail(self,r):
        self.check()
        time.sleep(min(random.uniform(1.5,3),max(0,self.deadline-time.monotonic())))
        url = BASE+"/"+r["id"].removeprefix("wanmei-")
        page = self.page
        response = page.goto(url,wait_until="domcontentloaded",timeout=self.timeout(18000))
        self.check()
        if not response or not response.ok:
            raise ValueError(f"HTTP {response and response.status}")
        page.wait_for_function(
            r"""() => /返回[\s\S]*?战队[\s\S]*?张地图[\s\S]*?基础信息/.test(document.body.innerText)""",
            timeout=self.timeout(12500))
        text = page.locator("body").inner_text(timeout=self.timeout(3000))
        self.check()
        if page.url.split("?")[0].rstrip("/")!=url:
            raise ValueError("unexpected redirect")
        name,team,fields = parse(text)
        flags = roster_api.identify(r,"wanmei-"+urlsplit(page.url).path.strip("/").split("/")[-1],
                                    name,team,club)
        if not fields["maps"] or any(fields[k] is None for k in ("Rating","KPR","ADR","DPR","KAST")):
            raise ValueError("incomplete stats")
        nation = fields.pop("国籍")
        return dict(id=r["id"],Name=name,Team=team,source="wanmei",metric_basis="detail",
                    rating_type=None,country_zh=nation,rounds=None,**{"HS%":None},**flags,**fields)


def refresh(reader, queue, cache, countries, codes, save):
    success = failures = streak = 0
    start = time.monotonic()
    for r in queue:
        pid = r["id"]
        try:
            reader.check()
            try:
                p = reader.detail(r)
            finally:
                reader.check()
        except StopBatch as exc:
            print(f"::warning::[breaker] {exc}")
            break
        except Exception as exc:
            failures += 1
            streak += 1
            stamp = datetime.now(timezone.utc).isoformat()
            item = cache.setdefault(pid,{})
            item.update(last_failure=stamp,last_attempt=stamp,fail_count=item.get("fail_count",0)+1)
            print(f"[retry] {pid} {r['Name']} {str(exc)[:90]!r}")
            if streak>=MAX_FAILURES:
                print(f"::warning::[breaker] consecutive_failures={streak}")
                break
        else:
            stamp = datetime.now(timezone.utc).isoformat()
            code = codes.get(p["country_zh"])
            if code:
                countries[pid] = r["Country"] = code
                cid = r.get("cito_id")
                if cid and countries.get(cid,"UNKNOWN")=="UNKNOWN":
                    countries[cid] = code
            p["Country"] = r["Country"]
            p["last_success"] = stamp
            cache[pid] = dict(player=p,last_success=stamp,last_attempt=stamp,fail_count=0)
            if p["transfer_pending"] or p["ex_team"]:
                print(f"[identity] {pid} {r['Team']} -> {p['Team']} transfer_pending={p['transfer_pending']} ex_team={p['ex_team']}")
            streak = 0
            success += 1
        if (success+failures)%10==0:
            save()
            print(f"[progress] attempted={success+failures} success={success} failed={failures}")
    save()
    print(f"[daily] success={success} failed={failures} elapsed={time.monotonic()-start:.1f}s")
    return success


def merge(rows, roster, cache, now, api):
    pool = {p["id"]:dict(p,Country=roster[p["id"]]["Country"]) for p in rows}
    detail = expired = 0
    for pid,item in cache.items():
        r,p = roster.get(pid),item.get("player")
        if not r or not p or norm(p["Name"])!=norm(r["Name"]):
            continue
        if age(item["last_success"],now)>MAX_STALE_DAYS*24:
            expired += 1
            continue
        if p["maps"]<10 or p["id"]!=pid or p["metric_basis"]!="detail":
            continue
        if r["ambiguous"] and club(p["Team"])!=club(r["Team"]) and not p["ex_team"]:
            continue
        code = r["Country"] if r["Country"]!="UNKNOWN" else p["Country"]
        pool[pid] = dict(p,Country=code)
        detail += 1
    print(f"[database] detail={detail} overview_only={len(pool)-detail} expired={expired} total={len(pool)}")
    return score(list(pool.values()),api)


def read_dict(path):
    obj = load(path) if path.exists() else {}
    if not isinstance(obj,dict):
        raise ValueError(f"invalid {path.name}")
    return obj


def run(stage,api):
    import cs2_cito
    from playwright.sync_api import sync_playwright
    deadline = time.monotonic()+MAX_RUNTIME_MINUTES*60
    stage.mkdir(parents=True,exist_ok=True)
    data = api.ROOT/"data"
    countries = read_dict(data/CACHE)
    if not all(isinstance(v,str) and re.fullmatch("UNKNOWN|[A-Z]{2}",v) for v in countries.values()):
        raise ValueError("invalid nationality cache")
    cache = read_dict(data/DETAILS)
    old = read_dict(data/ROSTER)
    tables = roster_api.archive_tables(api,cs2_cito)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PROBE_BROWSER") or None)
        try:
            reader = Reader(browser.new_page(locale="zh-CN",timezone_id="UTC"),deadline)
            rows = overview_players(overview(reader.page,reader.check),api)
            reader.check()
            roster = roster_api.build(tables,rows,old,countries)
            codes = {**EXTRA,**{v:k for k,v in api.COUNTRIES.items()}}
            def save():
                api.write_json(stage/ROSTER,roster)
                api.write_json(stage/DETAILS,cache)
                api.write_json(stage/CACHE,countries)
            save()
            queue = schedule(roster,cache,datetime.now(timezone.utc))
            added = refresh(reader,queue,cache,countries,codes,save)
            if queue and added == 0:
                raise ValueError("no successful detail refresh; retaining both boards")
        finally:
            browser.close()
    players = merge(rows,roster,cache,datetime.now(timezone.utc),api)
    known = sum(p["Country"]!="UNKNOWN" for p in players)
    previous = read_dict(api.DATA/"cs2_pro/search_index.json").get("players",[])
    prior_known = sum(p.get("Country")!="UNKNOWN" for p in previous)
    print(f"[wanmei] known={known}/{len(players)}")
    if known<max(.4*len(players),.8*prior_known) or len(players)<.8*len(previous):
        raise ValueError("unexpected coverage drop; keep previous boards")
    elite,pro = split_boards(players)
    stamp = api.now()
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        scratch = Path(tmp)
        stage_board(scratch,api,elite,"cs2",stamp)
        stage_board(scratch,api,pro,"cs2_pro",stamp)
        if not valid(scratch,api):
            raise ValueError("invalid paired boards")
        for game in ("cs2","cs2_pro"):
            (scratch/game).rename(stage/game)
    return True


if __name__=="__main__":
    import fetch_data as api
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        run(stage,api)
        api.publish(stage,["cs2"])
        for file in (ROSTER,DETAILS):
            api.write_json(api.ROOT/"data"/file,load(stage/file))
