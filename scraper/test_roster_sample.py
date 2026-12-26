"""Read-only CS2 roster probe. No production imports, writes or credentials."""
import gzip
import json
import os
import random
import re
import statistics
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

DATA = Path(__file__).resolve().parents[1] / "data"
BASE = "https://data.wanmei.com/csgo/players"
N = 30
FIELDS = ("Rating", "ADR", "KPR", "DPR", "KAST", "maps", "国籍")
# Sampling strata only. Club region is never written as a player's nationality.
REGIONS = {
    "CN": ("CN", "TYLOO|Lynn Vision|Rare Atom|Steel Helmet|JiJieHao"),
    "EU": ("FR DE GB PL UA DK SE FI NO ES PT IT NL BE RO BA HU RS LT LV EE CZ SK BG CH IL TR", "Vitality|NAVI|MOUZ|G2|FaZe|Astralis|HEROIC|Falcons|BIG|B8"),
    "RU": ("RU", "Spirit|Virtus.pro|BETBOOM|1win|HOTU"),
    "BR": ("BR", "FURIA|paiN|MIBR|Imperial|Fluxo"),
    "NA": ("US CA MX", "Liquid|NRG|M80|Wildcard|Complexity|Nouns|Without a Roof"),
    "Asia": ("MN KZ UZ KR JP ID VN PH TH MY SG IN HK TW", "The MongolZ|MongolZ|Chinggis Warriors|Alter Ego|The Huns|SemperFi"),
}
ALIASES = {"natusvincere":"navi", "teamspirit":"spirit", "teamliquid":"liquid",
           "teamvitality":"vitality", "teamfalcons":"falcons", "g2esports":"g2",
           "fazeclan":"faze", "themongolz":"mongolz", "lvg":"lynnvision",
           "lynnvisiongaming":"lynnvision", "ra":"rareatom"}


def norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).strip().casefold()


def club(s):
    key = re.sub(r"[\s.'’_-]", "", norm(s))
    return ALIASES.get(key, key)


def sample(archive, cache, overview):
    with gzip.open(archive, "rt", encoding="utf8") as f:
        obj = json.load(f)
    if obj["version"] != 1:
        raise ValueError("unsupported Cito archive")
    matches, maps, stats = obj["tables"]
    dates = {r["match_id"]: datetime.fromisoformat(r["starts_at"]) for r in matches
             if r["status"] == "completed"}
    valid = {(r["match_id"], r["map_id"]) for r in maps
             if r["status"] == "completed" and r["match_id"] in dates}
    seen, latest = defaultdict(set), {}
    for r in stats:
        pid, key = r["player_id"], (r["match_id"], r["map_id"])
        if key not in valid or not re.fullmatch(r"cs2-player-player-\d+", pid):
            continue
        seen[pid].add(key)
        if pid not in latest or dates[key[0]] > dates[latest[pid]["match_id"]]:
            latest[pid] = r
    excluded = {str(r["playerId"]) for r in overview}
    names = {norm(r["playerName"]) for r in overview}
    counts = Counter(norm(r["player_name"]) for r in latest.values())
    region = {cc:k for k,(countries,_) in REGIONS.items() for cc in countries.split()}
    teams = {club(t):k for k,(_,ts) in REGIONS.items() for t in ts.split("|")}
    pool = []
    for pid,r in latest.items():
        num = pid.rsplit("-",1)[1]
        name, team = r["player_name"].strip(), r["team_name"].strip()
        nick, tag = norm(name), club(team)
        if (len(seen[pid]) < 10 or num in excluded or nick in names or not nick
                or not tag or counts[nick] != 1):
            continue
        cc = cache.get(pid, "UNKNOWN")
        if cc == "UNKNOWN":
            cc = cache.get("wanmei-"+num, cache.get(nick,"UNKNOWN"))
        group = region.get(cc, teams.get(tag,"Other") if cc=="UNKNOWN" else "Other")
        pool.append(dict(num=num,name=name,team=team,maps=len(seen[pid]),cc=cc,
                         group=group,priority=tag in teams))
    pool.sort(key=lambda p:(not p["priority"],p["cc"]=="UNKNOWN",-p["maps"],p["num"]))
    chosen, used = [], Counter()
    def take(group, cap):
        for p in pool:
            tag = club(p["team"])
            if (group is None or p["group"]==group) and used[tag]<cap and p not in chosen:
                chosen.append(p)
                used[tag]+=1
                return True
        return False
    for cap in (1,2,3,5):
        for group in REGIONS:
            while sum(p["group"]==group for p in chosen)<5 and take(group,cap):
                pass
    while len(chosen)<N and take(None,N):
        pass
    if len(chosen)!=N:
        raise ValueError(f"Only {len(chosen)} eligible players")
    print("Candidates",len(pool),"strata",dict(Counter(p["group"] for p in chosen)))
    for p in chosen:
        print("sample",p["group"],p["cc"],p["name"],p["team"],p["num"],p["maps"])
    return chosen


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


class StopProbe(Exception):
    pass


class Probe:
    def __init__(self,page):
        self.page = page
        self.status = Counter()
        self.timeouts = 0
        self.responses = []
        self.listing = True
        page.on("response",self.response)

    def response(self,r):
        host = urlsplit(r.url).hostname or ""
        if not any(host==d or host.endswith("."+d) for d in ("wanmei.com","pwesports.cn","wmpvp.com")):
            return
        if r.request.resource_type in ("xhr","fetch","document"):
            self.status[r.status]+=1
            if self.listing and "json" in r.headers.get("content-type",""):
                self.responses.append(r)

    def check(self):
        for code in (429,403,401):
            if self.status[code]:
                raise StopProbe(f"HTTP {code}, stopping anonymous requests")

    def visit(self,url):
        r = self.page.goto(url,wait_until="domcontentloaded",timeout=18000)
        self.check()
        if not r or not r.ok:
            raise ValueError(f"HTTP {r and r.status}")

    def overview(self):
        self.visit(BASE)
        rows = {}
        for _ in range(18):
            self.page.wait_for_timeout(1400)
            self.check()
            self.page.mouse.wheel(0,16000)
            while self.responses:
                r = self.responses.pop(0)
                try:
                    d = r.json()
                except Exception:
                    continue
                batch = d.get("result") if isinstance(d,dict) else None
                if isinstance(batch,list) and batch and isinstance(batch[0],dict) and "ekpr" in batch[0]:
                    for item in batch:
                        rows[str(item["playerId"])] = item
            if (len(rows)>=100 and self.page.get_by_text("没有更多了",exact=True).count()
                    and self.page.locator("table tbody tr").count()==len(rows)):
                self.listing = False
                print("Live overview excluded:",len(rows))
                return list(rows.values())
        raise ValueError("Incomplete overview; refusing to draw a biased sample")

    def detail(self,p,search):
        page = self.page
        self.check()
        if search:
            self.visit(BASE)
            box = page.get_by_placeholder("搜索选手、战队、赛事")
            box.fill(p["name"],timeout=9000)
            hit = page.locator(".i-titbox").get_by_text(
                re.compile("^"+re.escape(p["name"])+"$",re.I)).filter(visible=True)
            page.wait_for_timeout(2500)
            self.check()
            if not hit.count():
                page.wait_for_timeout(2500)
            if hit.count()!=1:
                raise ValueError(f"search exact hits={hit.count()}")
            self.check()
            hit.click(timeout=5000)
        else:
            self.visit(BASE+"/"+p["num"])
        page.get_by_text("战队",exact=True).last.wait_for(timeout=6000)
        page.wait_for_function(
            r"""() => /返回[\s\S]*?战队[\s\S]*?(?:张地图|姓名|国籍)[\s\S]*?基础信息/.test(document.body.innerText)""",
            timeout=12500)
        self.check()
        u = urlsplit(page.url)
        if u.hostname!="data.wanmei.com" or not re.fullmatch(r"/csgo/players/\d+/?",u.path):
            raise ValueError("not a player page")
        num = u.path.rstrip("/").split("/")[-1]
        nick,team,vals = parse(page.locator("body").inner_text(timeout=3000))
        if not search and num!=p["num"]:
            raise ValueError(f"redirect to ID {num}")
        if norm(nick)!=norm(p["name"]) or club(team)!=club(p["team"]):
            raise ValueError(f"identity mismatch: {nick[:40]!r} / {team[:45]!r}")
        print("verified",p["name"],team,num,vals)
        return vals

    def attempt(self,p,search):
        self.check()
        time.sleep(random.uniform(1.5,3))
        try:
            return self.detail(p,search)
        except StopProbe:
            raise
        except Exception as e:
            self.timeouts += isinstance(e,BrowserTimeout)
            print(p["name"],"search" if search else "direct",type(e).__name__,str(e).splitlines()[0][:150])
        finally:
            self.check()


def rate(n,d):
    return f"{n}/{d} ({100*n/d:.1f}%)" if d else "N/A (0 attempts)"


def main():
    start = time.monotonic()
    cache_path = DATA/"cs2_nationality_cache.json"
    cache = json.loads(cache_path.read_text(encoding="utf8")) if cache_path.exists() else {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PROBE_BROWSER") or None)
        probe = Probe(browser.new_page(locale="zh-CN",timezone_id="UTC"))
        people = sample(DATA/"cs2_archive.json.gz",cache,probe.overview())
        print("Rating 3.0 proxy = detail overall Rating; version is not independently labeled.")
        times,found = [],[]
        direct = searches = recovered = 0
        overhead = time.monotonic()-start
        stopped = None
        try:
            for i,p in enumerate(people,1):
                t = time.monotonic()
                print(f"[{i}/{N}]",p["name"])
                vals = probe.attempt(p,False)
                if vals:
                    direct+=1
                else:
                    searches+=1
                    vals = probe.attempt(p,True)
                    recovered+=bool(vals)
                if vals:
                    found.append(vals)
                times.append(time.monotonic()-t)
                print(f"elapsed={times[-1]:.1f}s")
        except StopProbe as e:
            stopped = str(e)
            print("::warning::",stopped)
        finally:
            browser.close()
        n = len(times)
        print("=== ROSTER SAMPLE ===")
        print("completed",n,"/",N,"ID direct",rate(direct,n),
              "search recovery",rate(recovered,searches),"total",rate(len(found),n))
        print("verified out of planned sample",rate(len(found),N))
        for k in FIELDS:
            count = sum(row[k] is not None for row in found)
            print(k,"among hits",rate(count,len(found)),"among tested",rate(count,n))
        print("all seven",rate(sum(all(r[k] is not None for k in FIELDS) for r in found),n))
        print("HTTP 429",probe.status[429],"timeouts",probe.timeouts,"status",dict(probe.status))
        print(f"total={time.monotonic()-start:.1f}s")
        if times:
            avg = statistics.mean(times)
            print(f"mean={avg:.1f}s/player incl. pacing and search")
            if n==N and found:
                estimate = (overhead+80*avg)/60
                print(f"80 players estimate={estimate:.1f}min; with 25% margin={estimate*1.25:.1f}min")
                print("20min timing budget:", "within" if estimate*1.25<=20 else "exceeded")
        if stopped or not found:
            raise SystemExit(stopped or "no verified matches")


if __name__=="__main__":
    main()
