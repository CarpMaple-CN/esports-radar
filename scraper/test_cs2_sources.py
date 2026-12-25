"""Read-only CS2 probes. Python 3.10+, no dependencies or credentials."""
import csv
import gzip
import io
import json
import math
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

UA = "EsportsRadar/2.0 (https://github.com/CarpMaple-CN/esports-radar)"
FIELDS = {
    "Name": "name nickname player_name player_nickname player_handle ign id_name",
    "Team": "team team_name team.name",
    "Country": "country country_code nationality country.name country.code",
    "Rating": "rating player_rating avg_player_rating rating_2_0 rating_3_0",
    "Impact": "impact impact_rating avg_impact",
    "KPR": "kpr kills_per_round avg_kills_per_round",
    "DPR": "dpr deaths_per_round avg_deaths_per_round",
    "ADR": "adr avg_adr damage_per_round avg_damage_per_round",
    "KAST": "kast kast_percent avg_kast kast_pct",
}


def read(url, sample=False):
    print("GET", url)
    req = Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    with urlopen(req, timeout=12) as resp:
        print("HTTP", resp.status, resp.headers.get_content_type())
        stream = gzip.GzipFile(fileobj=resp) if resp.headers.get("Content-Encoding") == "gzip" else resp
        if sample:
            lines = [stream.readline(16384) for _ in range(51)]
            return b"".join(lines).decode("utf-8-sig")
        raw = stream.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("响应超过 2 MB")
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, dict) and (data.get("error") or data.get("errors")):
            raise ValueError("API 返回错误 " + str(data.get("error") or data["errors"])[:180])
        return data


def wiki():
    params = dict(action="query", prop="revisions", titles="ZywOo", redirects=1,
                  rvprop="content", rvslots="main", format="json", formatversion=2)
    data = read("https://liquipedia.net/counterstrike/api.php?" + urlencode(params))
    page = data["query"]["pages"][0]
    if "missing" in page:
        raise ValueError("没有找到选手页面")
    source = page["revisions"][0]["slots"]["main"]["content"]
    # 只检查选手信息框。其他模板里的比分不属于选手指标。
    start = re.search(r"\{\{\s*Infobox[ _]+player\b", source, re.I)
    if not start:
        raise ValueError("Wiki 可访问，未识别选手信息框")
    block = re.split(r"(?m)^\s*\}\}", source[start.end():], maxsplit=1)[0]
    return [dict(re.findall(r"(?m)^\s*\|\s*([\w -]+?)\s*=\s*([^\r\n|]*)", block))]


def flatten(record, prefix=""):
    for k, v in record.items():
        if isinstance(v, dict):
            yield from flatten(v, prefix + k + ".")
        elif not isinstance(v, list):
            yield prefix + k, v


def bo3(path):
    data = read("https://api.bo3.gg/api/v1/" + path + "?" + urlencode({"page[limit]": 10}))
    if isinstance(data, dict):
        print("响应顶层键", ", ".join(data))
        data = data.get("results", data.get("data", data.get("players")))
    if not isinstance(data, list):
        raise ValueError("未识别选手列表")
    return [dict(flatten(row)) for row in data[:50] if isinstance(row, dict)]


def github():
    text = read("https://raw.githubusercontent.com/Cito-GG/cs2-dataset/main/cs2_player_map_stats_30d.csv", True)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or not {"player_id", "rating"} <= set(reader.fieldnames):
        raise ValueError("CSV 表头与预期不符")
    rows = list(reader)
    try:
        maps = csv.DictReader(io.StringIO(read(
            "https://raw.githubusercontent.com/Cito-GG/cs2-dataset/main/cs2_maps_30d.csv", True)))
        print("地图表字段", ", ".join(maps.fieldnames or []))
        rounds = {m["map_id"]: int(m["duration_rounds"]) for m in maps
                  if (m.get("duration_rounds") or "").isdigit() and m.get("status") != "forfeit"}
        good = sum(rounds.get(r["map_id"], 0) > 0 and valid(r["kills"], True)
                   and valid(r["deaths"], True) for r in rows)
        print(f"按 map_id 匹配正回合数且有击杀和死亡数据 {good}/{len(rows)}，可推算 KPR、DPR")
    except Exception as exc:
        print("地图表验证失败", exc)
    return rows


def valid(v, numeric):
    if v is None or isinstance(v, bool) or str(v).strip().lower() in ("", "-", "--", "n/a", "null"):
        return False
    if not numeric:
        return True
    try:
        return math.isfinite(float(str(v).strip().removesuffix("%")))
    except ValueError:
        return False


def report(rows):
    if not rows:
        raise ValueError("返回空列表")
    keys = sorted({k for r in rows for k in r if k})
    if not keys:
        raise ValueError("样本无字段")
    print("样本记录数", len(rows), "原始字段", ", ".join(keys))
    for key in ("six_month_avg_rating", "country_id", "team_id", "discipline_id"):
        if key in keys:
            n = sum(valid(r.get(key), key == "six_month_avg_rating") for r in rows)
            print(f"  {key} 有值 {n}/{len(rows)}")
    missing = []
    for target, aliases in FIELDS.items():
        matches = []
        for key in keys:
            name = re.sub(r"^(stats|statistics|player)\.", "", key.lower())
            if name not in aliases.split():
                continue
            n = sum(valid(row.get(key), target not in ("Name", "Team", "Country")) for row in rows)
            if n:
                matches.append(f"{key} ({n}/{len(rows)})")
        if matches:
            print(f"  {target} <-", ", ".join(matches))
        else:
            missing.append(target)
    print("未匹配有效值", ", ".join(missing) or "无")
    print("仅按字段名匹配，统计口径仍需核对。")


def main():
    tests = [
        ("Liquipedia / MediaWiki 选手信息框", wiki),
        ("BO3.gg / 个人统计候选路径", lambda: bo3("players/individual_stats")),
        ("BO3.gg / 选手列表", lambda: bo3("players")),
        ("GitHub / Cito 近 30 天逐图数据", github),
    ]
    blocked = False
    for label, probe in tests:
        print("\n==", label, "==", flush=True)
        if blocked and label.startswith("BO3"):
            print("同站已拒绝或限流，跳过")
            continue
        try:
            report(probe())
        except HTTPError as e:
            print("HTTP", e.code, e.reason)
            if label.startswith("BO3") and e.code in (401, 403, 429):
                blocked = True
        except Exception as e:
            print(type(e).__name__, str(e)[:200])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
