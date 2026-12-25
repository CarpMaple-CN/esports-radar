"""Anonymous, read-only public CS2 source check. No secrets, login or sign generation."""
import os
import re
from collections import Counter
from urllib.parse import urlsplit, parse_qs, urljoin

from playwright.sync_api import sync_playwright

PAGES = [
    ("完美电竞赛事", "https://data.wanmei.com/csgo/events"),
    ("完美电竞选手", "https://data.wanmei.com/csgo/players"),
    ("BO3.gg 选手", "https://bo3.gg/players/jamyoung"),
    ("BO3.gg 赛事", "https://bo3.gg/tournaments"),
    ("BO3.gg 公开列表", "https://api.bo3.gg/api/v1/players?page%5Blimit%5D=10"),
]
FIELDS = re.compile(
    r"rating|impact|adr|kast|kpr|dpr|kills?|deaths?|assists?|headshots?|hs%|"
    r"damage|rounds?|maps?|nick_?name|player_?(id|name)|country|nationality|"
    r"team_?(id|name)|event_?(id|name)|击杀|死亡|助攻|爆头|回合|赛事名称|选手名|场均伤害", re.I)
AUTH = re.compile(r"请先登录|登录后(?:查看|可见)|未登录|登录已失效|login required|unauthorized|sign in to view", re.I)
SIGN = re.compile(r"签名(?:错误|失效|无效|校验失败)|缺少签名|(?:missing|invalid|expired) signature|signature required", re.I)
BLOCK = re.compile(r"正在进行安全验证|验证您不是自动程序|just a moment|verify you are human", re.I)


def inspect_json(obj, keys, notes, depth=0):
    if depth > 12:
        return
    if isinstance(obj, list):
        for item in obj[:60]:
            inspect_json(item, keys, notes, depth+1)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if key.lower() in {"error", "message", "msg", "errormsg", "detail"}:
                if AUTH.search(str(value)):
                    notes.add("响应提示登录")
                if SIGN.search(str(value)):
                    notes.add("响应提示签名错误或缺失")
            if isinstance(value, (list, dict)):
                inspect_json(value, keys, notes, depth+1)
            elif FIELDS.search(key) and value not in (None, "", "--", "N/A") and re.fullmatch(r"[\w.%-]{1,60}", key):
                keys[key] += 1


def probe(browser, label, url):
    print(f"\n[{label}] {url}", flush=True)
    context = browser.new_context(locale="zh-CN", timezone_id="UTC")
    page = context.new_page()
    responses, notes, keys = [], set(), Counter()
    try:
        def on_response(r):
            host = urlsplit(r.url).hostname or ""
            if not any(host == x or host.endswith("."+x) for x in
                       ("wanmei.com", "pwesports.cn", "wmpvp.com", "bo3.gg")):
                return
            if r.request.resource_type in ("xhr", "fetch", "document"):
                responses.append(r)
        page.on("response", on_response)
        main = page.goto(url, wait_until="domcontentloaded", timeout=35000)
        print("HTTP", main.status, "host", urlsplit(main.url).hostname)
        if "json" not in main.headers.get("content-type", "") and main.ok:
            page.wait_for_timeout(12000)
        body = page.locator("body").inner_text(timeout=5000)[:150000]
        if BLOCK.search(body):
            notes.add("安全验证页，停止该站后续页面请求")
        if AUTH.search(body) or main.status == 401 or re.search(r"/(?:login|signin)\b",urlsplit(main.url).path):
            notes.add("登录或授权提示")
        if SIGN.search(body):
            notes.add("页面提示签名错误或缺失")
        print("响应状态分布", dict(Counter(r.status for r in responses)))
        for r in responses[:80]:
            if r.status == 401:
                notes.add("存在 HTTP 401")
            if r.status in (403,429):
                notes.add("存在 HTTP 403/429，不能据此断定需要签名")
            names = set(parse_qs(urlsplit(r.url).query)) | set(r.request.headers)
            if any(re.fullmatch(r"(x[-_])?(sign|signature)", k, re.I) for k in names):
                notes.add("正常网页请求带签名字段，是否强制未知")
            if "json" not in r.headers.get("content-type","").lower():
                continue
            try:
                inspect_json(r.json(), keys, notes)
            except Exception:
                notes.add("部分 JSON 响应不可读")
        print("JSON 字段及样本非空次数", dict(keys.most_common(70)) or "无")
        print("页面文字候选字段", sorted({m[0].lower() for m in FIELDS.finditer(body)})[:35])
        print("页面表格行数", page.locator("table tbody tr").count())
        print("鉴权判断", "；".join(sorted(notes)) or "未发现明确登录/签名要求，不能证明匿名 API 可直接调用")
        print("选手名出现", [n for n in ("JamYoung","Moseyuh","Mercury","donk","ZywOo") if n.casefold() in body.casefold()])
        if label=="完美电竞选手" and main.ok and not BLOCK.search(body):
            for link in page.locator("a[href]").evaluate_all("els => els.map(el=>el.href)"):
                parsed = urlsplit(urljoin(url,link))
                if parsed.hostname=="data.wanmei.com" and re.fullmatch(r"/csgo/players?/\d+/?",parsed.path):
                    return "https://data.wanmei.com"+parsed.path
        if main.status in (401,403,429) or BLOCK.search(body):
            return "blocked"
    finally:
        context.close()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PROBE_BROWSER") or None, headless=True)
        queue = PAGES.copy()
        blocked = set()
        while queue:
            label,url = queue.pop(0)
            host = urlsplit(url).hostname
            if host in blocked:
                print(f"[{label}] 同主机已拒绝访问，跳过")
                continue
            try:
                result = probe(browser,label,url)
                if result == "blocked":
                    blocked.add(host)
                elif result:
                    queue.insert(0,("完美电竞选手详情",result))
            except Exception as exc:
                print(f"[{label}] 失败 {type(exc).__name__} {str(exc).splitlines()[0][:140]}")
        browser.close()
    print("测试结束。请按各项状态和非空字段判定，任务成功仅表示探测完成。")


if __name__ == "__main__":
    main()

