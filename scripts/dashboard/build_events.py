#!/usr/bin/env python3
"""股票儀表板：觀察清單的重大事件 → dashboard/data/events.json

資料來源（證交所 OpenAPI，免金鑰、官方公開）：
- 除權除息預告表   exchangeReport/TWT48U_ALL（抓不到時改用網站版 TWT48U）
- 上市公司每日重大訊息 opendata/t187ap04_L（只有當天，所以每次執行都累積下來，保留 120 天）

重大訊息主旨提到「法人說明會／法說會」的標成 meeting，提到「股利／配息／除權息」的標成 dividend，
其餘為 news。格式說明見 docs/dashboard/DATA.md。
"""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_data import DATA, WATCHLIST, get_json, load  # noqa: E402

OPENAPI = "https://openapi.twse.com.tw/v1"
KEEP_DAYS = 120
FILE = "events.json"


def pick(row, *keys):
    """OpenAPI 欄位名稱偶爾會變，依序找第一個存在的欄位。"""
    for k in keys:
        if k in row and str(row[k]).strip() not in ("", "-"):
            return str(row[k]).strip()
    return ""


def to_iso(s):
    """民國 1151221、115/12/21、115年12月21日、2026-12-21、20261221 → 2026-12-21；看不懂回傳空字串。"""
    s = str(s).strip()
    parts = [p for p in re.split(r"[^0-9]+", s) if p]
    if len(parts) == 3:
        y, mo, d = map(int, parts)
    elif len(parts) == 1 and len(parts[0]) in (7, 8):
        t = parts[0]
        y, mo, d = int(t[:-4]), int(t[-4:-2]), int(t[-2:])
    else:
        return ""
    if y < 1911:
        y += 1911
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def clean_num(s):
    """'24.500000' → '24.5'；0 或空白回傳空字串。"""
    try:
        v = float(str(s).replace(",", ""))
    except ValueError:
        return ""
    return "" if v == 0 else f"{v:g}"


def classify(title):
    if re.search(r"法人說明會|法說會", title):
        return "meeting"
    if re.search(r"股利|配息|除權|除息|盈餘分配", title):
        return "dividend"
    return "news"


def exdiv(symbols):
    rows = get_json(f"{OPENAPI}/exchangeReport/TWT48U_ALL")
    out = []
    if isinstance(rows, list) and rows:
        print("TWT48U_ALL 欄位：", list(rows[0].keys()))
        for r in rows:
            sym = pick(r, "Code", "股票代號", "SecuritiesCompanyCode")
            if sym not in symbols:
                continue
            kind = pick(r, "Exdividend", "除權息", "權/息")
            cash = clean_num(pick(r, "CashDividend", "現金股利"))
            stock = clean_num(pick(r, "StockDividendRatio", "無償配股率"))
            out.append({"date": to_iso(pick(r, "Date", "除權除息日期", "日期")), "symbol": sym,
                        "name": pick(r, "Name", "名稱", "公司名稱"), "type": "exdiv",
                        "title": f"除{kind or '權息'}" + (f"　現金 {cash} 元" if cash else "") + (f"　配股率 {stock}" if stock else ""),
                        "source": "除權除息預告表"})
        return out
    # 備援：網站版（欄位是陣列）
    d = get_json("https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json")
    if not d or not d.get("data"):
        print("! 除權除息預告表兩個來源都抓不到", file=sys.stderr)
        return None
    f = d.get("fields", [])
    print("TWT48U 欄位：", f)
    idx = lambda name: next((i for i, x in enumerate(f) if name in x), None)
    i_date, i_sym, i_name, i_kind = idx("日期"), idx("代號"), idx("名稱"), idx("權/息")
    i_cash = idx("現金股利")
    for r in d["data"]:
        sym = str(r[i_sym]).strip() if i_sym is not None else ""
        if sym not in symbols:
            continue
        kind = str(r[i_kind]).strip() if i_kind is not None else ""
        cash = str(r[i_cash]).strip() if i_cash is not None else ""
        out.append({"date": to_iso(r[i_date]), "symbol": sym, "name": str(r[i_name]).strip(), "type": "exdiv",
                    "title": f"除{kind or '權息'}" + (f"　現金 {cash} 元" if cash and cash not in ("0", "0.0") else ""),
                    "source": "除權除息預告表"})
    return out


def news(symbols):
    rows = get_json(f"{OPENAPI}/opendata/t187ap04_L")
    if not isinstance(rows, list):
        print("! 重大訊息抓不到", file=sys.stderr)
        return None
    if rows:
        print("t187ap04_L 欄位：", list(rows[0].keys()))
    out = []
    for r in rows:
        sym = pick(r, "公司代號", "Code")
        if sym not in symbols:
            continue
        title = re.sub(r"\s+", " ", pick(r, "主旨 ", "主旨", "Subject"))
        out.append({"date": to_iso(pick(r, "發言日期", "出表日期")), "time": pick(r, "發言時間"),
                    "symbol": sym, "name": pick(r, "公司名稱", "Name"), "type": classify(title),
                    "title": title, "factDate": to_iso(pick(r, "事實發生日")),
                    "detail": re.sub(r"\s+", " ", pick(r, "說明"))[:400], "source": "重大訊息"})
    return out


def main():
    stocks = json.load(open(WATCHLIST, encoding="utf-8"))["stocks"]
    symbols = {s["symbol"] for s in stocks}
    old = load(FILE, {"items": []})
    today = date.today()

    ex = exdiv(symbols)
    nw = news(symbols)

    items = old.get("items", [])
    if ex is not None:            # 預告表每次都是完整的最新版：未來的除權息以新資料為準
        items = [i for i in items if i["type"] != "exdiv" or i["date"] < today.isoformat()] + [e for e in ex if e["date"]]
    if nw is not None:
        key = lambda i: (i["symbol"], i["date"], i.get("time", ""), i["title"])
        seen = {key(i) for i in items}
        items += [n for n in nw if n["date"] and key(n) not in seen]

    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    items = [i for i in items if i["date"] >= cutoff and i["symbol"] in symbols]
    # 同一筆除權息可能重複，去重
    uniq = {}
    for i in items:
        uniq[(i["type"], i["symbol"], i["date"], i["title"], i.get("time", ""))] = i
    items = sorted(uniq.values(), key=lambda i: (i["date"], i.get("time", "")), reverse=True)

    data = {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "items": items,
            "sources": {"exdiv": ex is not None, "news": nw is not None}}
    with open(os.path.join(DATA, FILE), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"事件 {len(items)} 筆（除權息 {sum(i['type'] == 'exdiv' for i in items)}，"
          f"法說會 {sum(i['type'] == 'meeting' for i in items)}，其他重訊 {sum(i['type'] in ('news', 'dividend') for i in items)}）")
    if ex is None and nw is None:
        sys.exit("兩個來源都失敗")


if __name__ == "__main__":
    main()
