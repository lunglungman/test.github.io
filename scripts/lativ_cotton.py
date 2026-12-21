#!/usr/bin/env python3
"""抓取 LATIV 男裝中主布棉比例 ≥50% 的商品（分純棉／棉≥80%／棉≥50% 三區），輸出到 lativ/data.json。

由 GitHub Actions 定時執行。商品材質會快取在 lativ/materials.json，
已知材質的商品不會重複抓詳細頁，以減少對 LATIV 的請求。
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BIG = os.environ.get("LATIV_BIG", "MEN")
SIZE = os.environ.get("LATIV_SIZE", "M")  # 只保留這個尺寸有庫存的商品
BASE = "https://www.lativ.com.tw/"
IMG = "https://cdx.lativ.com.tw/upload-v1/"
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lativ")
DATA_FILE = os.path.join(OUT_DIR, "data.json")
CACHE_FILE = os.path.join(OUT_DIR, "materials.json")
PRICE_FILE = os.path.join(OUT_DIR, "prices.json")   # 價格與上架紀錄（從 2026-12 開始累積）
GONE_HOURS = 6        # 從清單消失超過這麼久再出現，才算「補貨」
NEW_DAYS = 3          # 新品／補貨標記保留幾天
DROP_DAYS = 7         # 降價標記保留幾天
DELAY = 0.4  # 每次請求間隔（秒），避免造成對方負擔
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Accept-Language": "zh-TW,zh;q=0.9",
    "Grpc-Metadata-lativ-store-app-platform": "1",
}


def api(path, retries=3):
    url = BASE + path
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                print(f"  ! {e.code} {path}: {e.read()[:200]!r}", file=sys.stderr)
                return None
            err = e
        except Exception as e:  # 網路錯誤：稍後重試
            err = e
        time.sleep(2 * (attempt + 1))
    print(f"  ! 放棄 {path}: {err}", file=sys.stderr)
    return None


def collect_items(node, trail, found):
    """遞迴走訪分類內容，收集所有商品與其所在的小分類名稱。"""
    if isinstance(node, dict):
        meta = node.get("meta")
        if isinstance(meta, dict) and meta.get("productId"):
            pid = str(meta["productId"])
            if pid not in found:
                found[pid] = {"item": node, "trail": list(trail)}
            return
        name = node.get("name")
        new_trail = trail + [name] if isinstance(name, str) and name else trail
        for v in node.values():
            collect_items(v, new_trail, found)
    elif isinstance(node, list):
        for v in node:
            collect_items(v, trail, found)


FIBER_RE = re.compile(r"([^\d\s:：,，、;；/%()（）\n]+?)\s*(\d+(?:\.\d+)?)\s*%")
FIBER_RE_REV = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*([^\d\s:：,，、;；/%()（）\n]+)")


# 主要布料的部位名稱；羅紋、袋布、裡布、填充物、配布等小部位不列入判斷
MAIN_LABELS = {"主布", "表布", "表面", "正面", "背面", "主布表層", "主布裡層", "帶身"}

# 棉比例專區（主布棉比例，取各顏色／部位中最低者）
TIERS = [("pure", 100), ("high", 80), ("blend", 50)]   # 純棉、棉≥80%、棉≥50%


def fibers(text):
    """'棉 97%、彈性纖維 3%' → [('棉', 97.0), ('彈性纖維', 3.0)]"""
    text = text.replace("％", "%")
    pairs = [(f.strip(), float(p)) for f, p in FIBER_RE.findall(text)]
    if not pairs:
        pairs = [(f.strip(), float(p)) for p, f in FIBER_RE_REV.findall(text)]
    return pairs


def cotton_info(material):
    """回傳主布的棉比例資訊；沒有可判讀的成分時回傳 None。

    {"cotton": 最低棉比例, "max": 最高棉比例, "fabric": 最低那組的成分文字, "others": 非棉纖維}
    """
    if not material:
        return None
    labelled, unlabelled = [], []
    for line in material.replace("：", ":").splitlines():
        line = line.strip()
        if not line or line.startswith("【") or "%" not in line.replace("％", "%"):
            continue                       # 顏色標題（【白色】）、套裝標題（上衣／褲子）等
        if ":" in line:
            label, body = line.split(":", 1)
            if label.strip() in MAIN_LABELS:
                labelled.append(body.strip())
        else:
            unlabelled.append(line)
    mains = labelled or unlabelled
    results = []
    for body in mains:
        pairs = fibers(body)
        if not pairs:
            continue
        cotton = sum(p for f, p in pairs if "棉" in f)
        others = "、".join(f"{f} {p:g}%" for f, p in pairs if "棉" not in f)
        results.append((cotton, body, others))
    if not results:
        return None
    low = min(results, key=lambda r: r[0])
    return {"cotton": round(low[0], 1), "max": round(max(r[0] for r in results), 1),
            "fabric": low[1], "others": low[2]}


def tier_of(cotton):
    for name, threshold in TIERS:
        if cotton >= threshold:
            return name
    return None


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def track(products, now):
    """更新 prices.json，並在每件商品加上 isNew / restocked / dropFrom / atLow / low / high。"""
    book = load_json(PRICE_FILE, {})
    started = book.get("_started") or now.isoformat(timespec="seconds")
    items = book.get("items", {})
    ts = now.isoformat(timespec="seconds")
    age = lambda iso: (now - datetime.fromisoformat(iso)).total_seconds() / 86400
    for p in products:
        price = p["price"]
        h = items.get(p["id"])
        if h is None:
            h = items[p["id"]] = {"first": ts, "since": ts, "seen": ts, "low": price, "high": price,
                                  "price": price, "prev": None, "changed": None, "log": [[ts[:10], price]]}
        else:
            if age(h["seen"]) * 24 > GONE_HOURS:
                h["since"] = ts                          # 消失一段時間後又出現：補貨
            h["seen"] = ts
            if price is not None and price != h["price"]:
                h["prev"], h["price"], h["changed"] = h["price"], price, ts
                h["log"] = (h["log"] + [[ts[:10], price]])[-30:]
            if price is not None:
                h["low"] = min(x for x in (h["low"], price) if x is not None)
                h["high"] = max(x for x in (h["high"], price) if x is not None)
        bootstrapped = age(started) > NEW_DAYS               # 剛開始記錄時不把全部標成新品
        p["isNew"] = bootstrapped and age(h["first"]) <= NEW_DAYS
        p["restocked"] = h["since"] != h["first"] and age(h["since"]) <= NEW_DAYS
        p["dropFrom"] = h["prev"] if h["changed"] and h["prev"] and price is not None and price < h["prev"] and age(h["changed"]) <= DROP_DAYS else None
        p["low"], p["high"] = h["low"], h["high"]
        p["atLow"] = price is not None and h["low"] is not None and price <= h["low"] and h["high"] > h["low"]
        p["firstSeen"] = h["first"][:10]
    # 太久沒出現（90 天）的商品就不再保留紀錄
    items = {k: v for k, v in items.items() if age(v["seen"]) <= 90}
    with open(PRICE_FILE, "w", encoding="utf-8") as f:
        json.dump({"_started": started, "updated": ts, "items": items}, f, ensure_ascii=False, indent=0, sort_keys=True)
    return started


def main():
    cats = api("v1/categories?preview=false")
    if not cats:
        sys.exit("無法取得分類列表")
    big = next((b for b in cats.get("bigCategories", []) if b.get("nameEn") == BIG), None)
    if not big:
        sys.exit(f"找不到大分類 {BIG}")

    found = {}
    for med in big.get("mediumCategories", []):
        time.sleep(DELAY)
        content = api(f"v1/categories/{BIG}/{med['nameEn']}/content")
        before = len(found)
        if content:
            collect_items(content.get("contents", content), [med["name"]], found)
        print(f"{med['name']} ({med['nameEn']}): +{len(found) - before}")
    print(f"共 {len(found)} 件商品")
    if not found:
        sys.exit("沒有抓到任何商品，保留舊資料")

    cache = load_json(CACHE_FILE, {})
    fetched = 0
    for pid in found:
        if pid in cache:
            continue
        time.sleep(DELAY)
        detail = api(f"v1/products/{pid}")
        if detail is None:
            continue
        cache[pid] = {"material": (detail.get("material") or "").strip(), "origin": detail.get("origin") or ""}
        fetched += 1
    print(f"新抓詳細頁 {fetched} 件，快取共 {len(cache)} 件")

    products = []
    for pid, entry in found.items():
        info = cache.get(pid)
        ci = cotton_info(info["material"]) if info else None
        tier = tier_of(ci["cotton"]) if ci else None
        if not tier:
            continue
        item, trail = entry["item"], entry["trail"]
        meta = item["meta"]
        # 只保留 M 號有庫存的顏色；沒有任何顏色有 M 號就略過這件商品
        colors = [c for c in (item.get("colors") or [])
                  if any(s.get("name") == SIZE and (s.get("num") or 0) > 0 for s in c.get("sizes") or [])]
        if not colors:
            continue
        price = meta.get("promotionPrice") or meta.get("originPrice")
        image = (meta.get("image") or {}).get("hash") or item.get("listHash")
        products.append({
            "id": pid,
            "name": meta.get("name", ""),
            "price": int(price) if str(price).isdigit() else None,
            "originPrice": int(meta["originPrice"]) if str(meta.get("originPrice", "")).isdigit() else None,
            "material": info["material"],
            "cotton": ci["cotton"],                 # 主布棉比例（取最低）
            "cottonMax": ci["max"],                 # 與 cotton 不同時代表依顏色／部位而異
            "fabric": ci["fabric"],
            "others": ci["others"],
            "tier": tier,                           # pure / high / blend
            "origin": info["origin"],
            "category": trail[0] if trail else "",
            "subcategory": trail[1] if len(trail) > 1 else "",
            "image": IMG + image if image else "",
            "colors": [{"name": c["color"]["name"], "thumb": IMG + c["color"]["thumbnail"]}
                       for c in colors if c.get("color", {}).get("thumbnail")],
            "size": SIZE,
            "url": f"{BASE}product/{pid}",
        })

    products.sort(key=lambda p: (-p["cotton"], p["category"], p["subcategory"], p["name"]))
    now = datetime.now(timezone.utc)
    os.makedirs(OUT_DIR, exist_ok=True)
    started = track(products, now)
    data = {
        "updated": now.isoformat(timespec="seconds"),
        "trackingSince": started[:10],
        "category": big.get("name", BIG),
        "size": SIZE,
        "scanned": len(found),
        "count": len(products),
        "tierCounts": {name: sum(1 for p in products if p["tier"] == name) for name, _ in TIERS},
        "tiers": [{"id": name, "min": t} for name, t in TIERS],
        "products": products,
    }
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=0, sort_keys=True)
    print(f"棉≥50% 且 {SIZE} 號有貨：{len(products)} / {len(found)}", {n: sum(1 for p in products if p["tier"] == n) for n, _ in TIERS})


if __name__ == "__main__":
    main()
