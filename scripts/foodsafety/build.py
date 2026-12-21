#!/usr/bin/env python3
"""食品安全情報雷達：整理三個官方公開來源 → foodsafety/data.json

- tw-border  食藥署「輸入食品邊境查驗不合格」  data.fda.gov.tw/data/opendata/export/52/json
- tw-intl    食藥署「國外消費紅綠燈－國際食品」 data.fda.gov.tw/data/opendata/export/62/json
- us-fda     美國 FDA 食品召回（openFDA food/enforcement，免金鑰）

每筆統一成 {id, source, date, title, product, country, company, hazard, reason, detail, action, url}，
並依關鍵字分類危害（農藥、動物用藥、微生物、黴菌毒素、重金屬、過敏原、添加物、異物、標示、其他）。
各來源失敗時沿用上一次的資料。保留最近 KEEP_DAYS 天。
"""
import gzip
import html
import io
import json
import zipfile
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
OUT = os.path.join(ROOT, "foodsafety", "data.json")
KEEP_DAYS = 180
UA = {"User-Agent": "Mozilla/5.0 (compatible; lunglungman-foodsafety/1.0; +https://lunglungman.github.io/test.github.io/foodsafety/)",
      "Accept": "application/json"}

HAZARDS = [  # (代號, 中文, 關鍵字正規表示式)
    ("pesticide", "農藥殘留", r"農藥|殘留農藥|pesticide|chlorpyrifos|芬普尼|fipronil"),
    ("vetdrug", "動物用藥", r"動物用藥|抗生素|孔雀綠|硝基呋喃|氯黴素|veterinary|antibiotic|乙型受體"),
    ("micro", "微生物", r"沙門|李斯特|細菌|菌量|酵母菌|黴菌含量|大腸桿菌|腸炎弧菌|金黃色葡萄球菌|諾羅|仙人掌桿菌|肉毒|生菌數|大腸桿菌群|salmonella|listeria|e\.? ?coli|stec|botulin|cronobacter|norovirus|hepatitis|cyclospora|microbial|bacteria"),
    ("mycotoxin", "黴菌毒素", r"黃麴|黴菌毒素|T-2|HT-2|嘔吐毒素|赭麴|棒麴|伏馬|aflatoxin|mycotoxin|ochratoxin|patulin|黴"),
    ("metal", "重金屬", r"鉛|鎘|汞|砷|錫|重金屬|lead|cadmium|mercury|arsenic"),
    ("allergen", "過敏原", r"過敏|未標示.*(乳|蛋|花生|堅果|大豆|麩質|小麥|蝦|蟹|芝麻)|undeclared|allergen|milk|peanut|tree nut|soy|wheat|egg|sesame|gluten|shellfish"),
    ("contaminant", "污染物", r"縮水甘油|四氫大麻酚|大麻|氫氰酸|礦物油|MOAH|MOSH|放射性|銫|鉈|組織胺|揮發性鹽基態氮|單氯丙二醇|3-?MCPD|戴奧辛|多氯聯苯|多環芳香烴|苯駢芘|丙烯醯胺|三聚氰胺|glycidyl|dioxin|benzo|acrylamide|melamine"),
    ("drug", "違法藥物", r"西地那非|他達拉非|sildenafil|tadalafil|sibutramine|西布曲明|undeclared drug|藥品成分"),
    ("container", "容器具", r"溶出試驗|蒸發殘渣|高錳酸鉀消耗量|容器|器具|包材"),
    ("additive", "添加物", r"防腐劑|己二烯酸|苯甲酸|二氧化硫|色素|甜味劑|甜精|環己基|過氧化氫|硼砂|順丁烯|添加物|蘇丹|第三丁基氫醌|二丁基羥基甲苯|丁基羥基甲氧苯|抗氧化劑|BHT|TBHQ|preservative|sulfite|color additive|food colou?r|dye"),
    ("foreign", "異物／物理危害", r"異物|金屬污染物|金屬異物|金屬片|玻璃|塑膠|foreign (object|material)|metal (fragment|shaving)|glass|plastic|choking"),
    ("storage", "保存／包裝", r"冷鏈|冷凍|冷藏|溫度|密封|包裝|洩漏|變質|腐敗|膨脹|感官異常|temperature|seal|packag"),
    ("label", "標示", r"標示|label|misbrand"),
]
HAZARD_NAMES = {k: n for k, n, _ in HAZARDS} | {"other": "其他"}


def classify(*texts):
    t = " ".join(x for x in texts if x).lower()
    for key, _, pat in HAZARDS:
        if re.search(pat, t, re.I):
            return key
    return "other"


def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                raw = r.read()
            if raw[:2] == b"PK":            # 資料量大的資料集會打包成 ZIP
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    name = next(n for n in z.namelist() if n.lower().endswith(".json"))
                    raw = z.read(name)
            elif raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            for enc in ("utf-8-sig", "big5", "cp950"):
                try:
                    return json.loads(raw.decode(enc))
                except (UnicodeDecodeError, ValueError):
                    continue
            print(f"  ! 無法解析 {url}，開頭位元組 {raw[:16]!r}", file=sys.stderr)
            return None
        except Exception as e:  # noqa: BLE001
            print(f"  ! 第 {i + 1} 次失敗 {url}: {e}", file=sys.stderr)
            time.sleep(10 * (i + 1))
    return None


def to_iso(s):
    s = str(s or "").strip()
    parts = [p for p in re.split(r"[^0-9]+", s) if p]
    try:
        if len(parts) >= 3:
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        elif len(parts) == 1 and len(parts[0]) in (7, 8):
            t = parts[0]
            y, m, d = int(t[:-4]), int(t[-4:-2]), int(t[-2:])
        else:
            return ""
        if y < 1911:
            y += 1911
        return date(y, m, d).isoformat()
    except ValueError:
        return ""


def pick(row, *keys):
    for k in keys:
        for kk in (k, k + " "):
            v = row.get(kk)
            if v not in (None, "", "-"):
                return re.sub(r"\s+", " ", str(v)).strip()
    # 欄位名稱有時帶括號說明，例如「發布日期(西元年月日)」
    for k in keys:
        for kk, v in row.items():
            if kk.startswith(k) and v not in (None, "", "-"):
                return re.sub(r"\s+", " ", str(v)).strip()
    return ""


def rows_of(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                return v
    return []


def tw_border(cutoff):
    rows = rows_of(get("https://data.fda.gov.tw/data/opendata/export/52/json"))
    if not rows:
        return None
    print("邊境不合格 欄位：", list(rows[0].keys()))
    out = []
    for r in rows:
        d = to_iso(pick(r, "發布日期", "Release date"))
        if not d or d < cutoff:
            continue
        product = pick(r, "主旨", "貨品名稱", "產品名稱")
        reason = pick(r, "不合格原因暨檢出量詳細說明", "不合格原因", "原因")
        out.append({
            "source": "tw-border", "date": d,
            "title": product, "product": product,
            "country": pick(r, "產地", "生產國別", "國別"),
            "company": pick(r, "進口商名稱"),
            "maker": pick(r, "製造廠或出口商名稱"),
            "reason": reason, "limit": pick(r, "法規限量標準"),
            "action": pick(r, "處置情形"), "amount": pick(r, "數量及重量", "重量"),
            "hazard": classify(reason, pick(r, "原因")),
        })
    return out


def tw_intl(cutoff):
    rows = rows_of(get("https://data.fda.gov.tw/data/opendata/export/62/json"))
    if not rows:
        return None
    print("國際紅綠燈 欄位：", list(rows[0].keys()))
    out = []
    for r in rows:
        d = to_iso(pick(r, "發布日期", "更新日期", "Update date", "日期"))
        if not d or d < cutoff:
            continue
        title = pick(r, "標題", "Title name", "主旨")
        raw = re.sub(r"<!--.*?-->|<(style|script|xml)[^>]*>.*?</\1>", " ", pick(r, "內容", "Content"), flags=re.S | re.I)
        content = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        content = re.sub(r"(Normal \d.*?X-NONE|/\* Style Definitions \*/.*?\})", " ", content, flags=re.S)
        content = re.sub(r"\s+", " ", content).strip()
        m = re.search(r"(美國|加拿大|英國|歐盟|日本|韓國|澳洲|紐西蘭|香港|新加坡|德國|法國|義大利|荷蘭|比利時|愛爾蘭|中國|馬來西亞|泰國|越南|菲律賓)", title + content)
        out.append({
            "source": "tw-intl", "date": d, "title": title,
            "country": m.group(1) if m else "", "light": pick(r, "消費紅綠燈", "Traffic Light", "燈號"),
            "detail": content[:500], "hazard": classify(title),   # 標題就寫了原因，內文常夾雜無關字
            "url": pick(r, "附件", "附檔", "Attached file", "連結"),
        })
    return out


def us_fda(cutoff):
    lo = cutoff.replace("-", "")
    hi = date.today().strftime("%Y%m%d")
    q = urllib.parse.quote(f"report_date:[{lo} TO {hi}]")
    out, skip = [], 0
    while skip < 1000:
        d = get(f"https://api.fda.gov/food/enforcement.json?search={q}&sort=report_date:desc&limit=100&skip={skip}")
        if d is None:
            return None if not out else out
        res = d.get("results", [])
        for r in res:
            reason = r.get("reason_for_recall", "")
            product = re.sub(r"\s+", " ", r.get("product_description", ""))[:300]
            out.append({
                "source": "us-fda", "date": to_iso(r.get("report_date", "")),
                "title": product[:140], "product": product,
                "country": "美國" if (r.get("country") or "").lower() in ("united states", "") else r.get("country"),
                "company": r.get("recalling_firm", ""), "reason": reason[:400],
                "level": r.get("classification", ""), "action": r.get("status", ""),
                "id": r.get("recall_number", ""), "hazard": classify(reason),
            })
        if len(res) < 100:
            break
        skip += 100
        time.sleep(1)
    return out


def main():
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    try:
        old = json.load(open(OUT, encoding="utf-8"))
    except (OSError, ValueError):
        old = {"items": [], "sources": {}}
    old_by = {}
    for i in old.get("items", []):
        old_by.setdefault(i["source"], []).append(i)

    items, status = [], {}
    for name, fn in (("tw-border", tw_border), ("tw-intl", tw_intl), ("us-fda", us_fda)):
        got = fn(cutoff)
        status[name] = got is not None
        rows = got if got is not None else [i for i in old_by.get(name, []) if i["date"] >= cutoff]
        print(f"{name}: {'新抓' if got is not None else '沿用舊資料'} {len(rows)} 筆")
        items += rows

    seen, uniq = set(), []
    for i in sorted(items, key=lambda x: x["date"], reverse=True):
        k = (i["source"], i["date"], i.get("id") or i.get("title"), i.get("company", ""), i.get("reason", "")[:60])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(i)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "sources": status, "hazards": HAZARD_NAMES, "items": uniq}, f, ensure_ascii=False, indent=0)
    print(f"共 {len(uniq)} 筆")
    if not any(status.values()):
        sys.exit("三個來源都失敗")


if __name__ == "__main__":
    main()
