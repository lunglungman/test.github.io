#!/usr/bin/env python3
"""長期歷史（月資料）回補：dashboard/data/history.json

證交所「個股日成交資訊」一次只能查一檔一個月，完整歷史要上千次請求，
所以由 .github/workflows/dashboard-backfill.yml 每小時執行一次，每次最多 BUDGET 個請求，
從最舊的月份繼續往前補，直到上市第一個月（連續查不到資料就視為補完）。
最近幾個月直接用 prices.json（每日管線已抓）彙整，不另外發請求。

history.json 格式（見 docs/dashboard/DATA.md）：
{ "updated": "...", "symbols": { "2330": { "name": "台積電", "complete": true,
    "months": [["1994-09", 收盤價, 當月漲跌幅%], ...] } } }
當月漲跌幅 = 當月每日漲跌幅連乘（以參考價計算，除權息日視為 0），長期連乘即為含權息的報酬。
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
DATA = os.path.join(ROOT, "dashboard", "data")
WATCHLIST = os.path.join(ROOT, "dashboard", "watchlist.json")
BUDGET = int(os.environ.get("BUDGET", "150"))   # 每次執行最多幾個請求
DELAY = 3.5                                     # 證交所約每 5 秒 3 個請求，超過會被暫時封鎖
EMPTY_STOP = 2                                  # 連續幾個月查無資料就視為已補到上市前
URL = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date={ym}01&stockNo={sym}&response=json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
}

used = 0
_last = 0.0


def get_month(sym, ym):
    """回傳 ('ok', rows) / ('empty', None) / ('error', None)。rows 為 [(date, close, pct或None)]。"""
    global used, _last
    for attempt in range(3):
        wait = DELAY - (time.time() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.time()
        used += 1
        try:
            with urllib.request.urlopen(urllib.request.Request(URL.format(ym=ym, sym=sym), headers=HEADERS), timeout=30) as r:
                d = json.loads(r.read())
            break
        except Exception as e:
            print(f"  ! {sym} {ym} 第 {attempt + 1} 次失敗：{e}", file=sys.stderr)
            time.sleep(15 * (attempt + 1))
    else:
        return "error", None
    if d.get("stat") != "OK" or not d.get("data"):
        return "empty", None
    idx = {f: i for i, f in enumerate(d["fields"])}
    rows = []
    for row in d["data"]:
        close = num(row[idx["收盤價"]])
        raw = str(row[idx["漲跌價差"]]).replace(",", "").strip()
        change = num(raw.lstrip("X+"))
        if raw.startswith("-"):
            change = num(raw)
        pct = None
        if close is not None and change is not None and not raw.startswith("X"):
            ref = close - change
            pct = change / ref * 100 if ref else None
        y, m, dd = row[idx["日期"]].strip().split("/")
        rows.append((f"{int(y) + 1911}-{m}-{dd}", close, pct))
    return "ok", rows


def num(s):
    s = str(s).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def summarize(rows):
    """一個月的日資料 → [收盤價, 當月漲跌幅%]"""
    closes = [c for _, c, _ in rows if c is not None]
    if not closes:
        return None
    growth = 1.0
    for _, _, pct in rows:
        if pct is not None:
            growth *= 1 + pct / 100
    return [closes[-1], round((growth - 1) * 100, 3)]


def prev_month(ym):
    y, m = int(ym[:4]), int(ym[4:])
    m -= 1
    if m == 0:
        y, m = y - 1, 12
    return f"{y}{m:02d}"


def load(name, default):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def main():
    with open(WATCHLIST, encoding="utf-8") as f:
        stocks = json.load(f)["stocks"][:10]
    hist = load("history.json", {"symbols": {}})
    prices = load("prices.json", {"symbols": {}})

    for s in stocks:
        sym = s["symbol"]
        entry = hist["symbols"].get(sym, {"name": s["name"], "complete": False, "months": []})
        entry["name"] = s["name"]
        months = {m[0]: m for m in entry["months"]}

        # 1) 最近幾個月：用每日管線的 prices.json 彙整（不發請求）。最早那個月可能不完整，跳過。
        daily = prices["symbols"].get(sym, {}).get("rows", [])
        by_month = {}
        for r in daily:
            by_month.setdefault(r["date"][:7], []).append((r["date"], r["close"], r.get("pct")))
        for m in sorted(by_month)[1:]:
            rec = summarize(by_month[m])
            if rec:
                months[m] = [m, *rec]

        # 2) 往前回補，直到連續 EMPTY_STOP 個月沒有資料
        if not entry["complete"] and months:
            cursor = prev_month(min(months).replace("-", ""))
            empty = 0
            while used < BUDGET:
                status, rows = get_month(sym, cursor)
                if status == "error":
                    break                      # 網路問題：下次再試
                if status == "empty":
                    empty += 1
                    if empty >= EMPTY_STOP:
                        entry["complete"] = True
                        break
                else:
                    empty = 0
                    rec = summarize(rows)
                    if rec:
                        m = f"{cursor[:4]}-{cursor[4:]}"
                        months[m] = [m, *rec]
                cursor = prev_month(cursor)

        entry["months"] = sorted(months.values(), key=lambda m: m[0])
        hist["symbols"][sym] = entry
        first = entry["months"][0][0] if entry["months"] else "—"
        print(f"{sym} {s['name']}: {len(entry['months'])} 個月，最早 {first}，{'已補完' if entry['complete'] else '回補中'}")

    hist["symbols"] = {s["symbol"]: hist["symbols"][s["symbol"]] for s in stocks if s["symbol"] in hist["symbols"]}
    hist["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "history.json"), "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, separators=(",", ":"))
    print(f"本次請求 {used} 次；全部補完：{all(e['complete'] for e in hist['symbols'].values())}")


if __name__ == "__main__":
    main()
