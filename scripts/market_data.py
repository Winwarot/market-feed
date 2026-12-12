#!/usr/bin/env python3
"""market_data.py — ดึงตัวเลขตลาดประจำวันสำหรับรายงานเช้า (Market Data agent = โค้ด ไม่ใช่ LLM)

ใช้แค่ไลบรารีมาตรฐานของ Python (รองรับ 3.9 ขึ้นไป) ไม่ต้อง pip install
แหล่งข้อมูล: Yahoo Finance (ราคา) · FRED (ดอกเบี้ย, credit spread, Sahm Rule) — ไม่ต้องใช้ API key

วิธีใช้:
    python3 market_data.py                 # พิมพ์ตาราง markdown อย่างเดียว ไม่บันทึกไฟล์
    python3 market_data.py --out data      # + บันทึก data/latest.json, data/latest.md, data/history/YYYY-MM-DD.json
    python3 market_data.py --json          # พิมพ์ JSON

ตัวไหนดึงไม่ได้จะขึ้นว่า "ไม่มีข้อมูล" — ห้ามเดาตัวเลขแทน
"""

import csv
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BKK = timezone(timedelta(hours=7))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
# FRED ไม่ตอบเมื่อ User-Agent อ้างว่าเป็นเบราว์เซอร์ — ใช้ค่ามาตรฐานของ curl/Python (ทดสอบแล้วบน Mac mini)
FRED_UA = ""
FRED_BUDGET_SEC = 150  # เวลารวมสูงสุดที่ใช้กับ FRED ต่อรอบ กันสคริปต์ค้าง
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.dirname(HERE), "data")

# (สัญลักษณ์ Yahoo, ชื่อที่แสดง, หน่วย) — หน่วย "pt" = จุด, "$" = ดอลลาร์, "%" = อัตราผลตอบแทน, "฿" = บาท
INDICES = [
    ("^GSPC", "S&P 500", "pt"),
    ("^IXIC", "Nasdaq", "pt"),
    ("^DJI", "Dow Jones", "pt"),
    ("^SOX", "Semiconductor (SOX)", "pt"),
    ("^RUT", "Russell 2000", "pt"),
    ("^SET.BK", "SET (ไทย)", "pt"),
    ("^N225", "Nikkei (ญี่ปุ่น)", "pt"),
    ("^KS11", "KOSPI (เกาหลี)", "pt"),
]
ASSETS = [
    ("BTC-USD", "Bitcoin", "$"),
    ("GC=F", "ทองคำ", "$"),
    ("CL=F", "น้ำมัน WTI", "$"),
    ("DX-Y.NYB", "ดัชนีดอลลาร์", "pt"),
    ("THB=X", "USD/THB", "฿"),
    ("^TNX", "Treasury 10 ปี", "%"),
    ("^VIX", "VIX (ดัชนีความกลัว)", "pt"),
]
MEGACAPS = [
    ("NVDA", "Nvidia"), ("AAPL", "Apple"), ("MSFT", "Microsoft"), ("GOOGL", "Alphabet"),
    ("AMZN", "Amazon"), ("META", "Meta"), ("AVGO", "Broadcom"), ("TSLA", "Tesla"), ("TSM", "TSMC"),
]
SECTORS = [
    ("XLK", "เทคโนโลยี"), ("XLC", "สื่อสาร"), ("XLY", "สินค้าฟุ่มเฟือย"), ("XLP", "สินค้าจำเป็น"),
    ("XLF", "การเงิน"), ("XLV", "สุขภาพ"), ("XLE", "พลังงาน"), ("XLI", "อุตสาหกรรม"),
    ("XLB", "วัตถุดิบ"), ("XLU", "สาธารณูปโภค"), ("XLRE", "อสังหาฯ"),
]
FRED_SERIES = {
    "T10Y2Y": "ส่วนต่าง 10Y−2Y",
    "BAMLH0A0HYM2": "High-yield credit spread",
    "SAHMREALTIME": "Sahm Rule",
    "DGS2": "Treasury 2 ปี",
}
# ตัวสำรองจาก FRED เมื่อ Yahoo ดึงไม่ได้ (FRED อัปเดตช้ากว่า ~1 วันทำการ — แสดงวันที่ "ข้อมูล ณ" เสมอ)
FRED_FALLBACK = {
    "^GSPC": "SP500", "^IXIC": "NASDAQCOM", "^DJI": "DJIA", "^N225": "NIKKEI225",
    "^VIX": "VIXCLS", "^TNX": "DGS10", "BTC-USD": "CBBTCUSD", "CL=F": "DCOILWTICO",
    "THB=X": "DEXTHUS",
}

# ตัวสำรองชั้นที่ 2 จาก Stooq (CSV รายวัน ไม่ต้องใช้ key) สำหรับตัวที่ FRED ไม่มี
STOOQ_FALLBACK = {
    "^SOX": "^sox", "^KS11": "^kospi", "GC=F": "gc.f", "DX-Y.NYB": "dx.f",
    "NVDA": "nvda.us", "AAPL": "aapl.us", "MSFT": "msft.us", "GOOGL": "googl.us", "AMZN": "amzn.us",
    "META": "meta.us", "AVGO": "avgo.us", "TSLA": "tsla.us", "TSM": "tsm.us",
    "XLK": "xlk.us", "XLC": "xlc.us", "XLY": "xly.us", "XLP": "xlp.us", "XLF": "xlf.us", "XLV": "xlv.us",
    "XLE": "xle.us", "XLI": "xli.us", "XLB": "xlb.us", "XLU": "xlu.us", "XLRE": "xlre.us",
    "^RUT": "^rut", "BTC-USD": "btcusd", "CL=F": "cl.f", "THB=X": "usdthb",
    "^GSPC": "^spx", "^IXIC": "^ndq", "^DJI": "^dji", "^N225": "^nkx",
}


class YahooBlocked(RuntimeError):
    """Yahoo ตอบ 429 (ขอถี่เกิน) — หยุดเรียก Yahoo ทั้งรอบ ไม่ยิงซ้ำ"""


# ---------------------------------------------------------------- fetch

def fetch(url, timeout=20):
    """ดึง URL ด้วย urllib ถ้าพัง (เช่น SSL cert บน Mac) ลองด้วย curl (HTTP/1.1) อีกรอบ"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise YahooBlocked("HTTP 429 Too Many Requests")
        first = e
    except Exception as e:
        first = e
    try:
        out = subprocess.run(
            ["curl", "-sSL", "--http1.1", "--fail", "-m", str(timeout), "-A", UA, url],
            capture_output=True, timeout=timeout + 5,
        )
    except Exception as second:
        raise RuntimeError("%s / %s" % (first, second))
    if out.returncode == 0 and out.stdout:
        return out.stdout.decode("utf-8", "replace")
    err = out.stderr.decode("utf-8", "replace").strip() or "curl failed"
    if " 429" in err:
        raise YahooBlocked("HTTP 429 Too Many Requests")
    raise RuntimeError("%s / %s" % (first, err))


def yahoo_series(symbol, rng="1y"):
    """คืน (ราคาปิดรายวัน [list], เวลาเป็น ms [list], meta dict) จาก Yahoo chart API"""
    q = urllib.parse.quote(symbol, safe="")
    last_err = None
    for host in ("query1", "query2"):
        url = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d" % (host, q, rng)
        try:
            data = json.loads(fetch(url, timeout=12))
            return parse_yahoo(data)
        except YahooBlocked:
            raise
        except Exception as e:  # ลองอีก host
            last_err = e
            time.sleep(0.5)
    raise RuntimeError(str(last_err))


def parse_yahoo(data):
    res = (data.get("chart") or {}).get("result") or []
    if not res:
        err = (data.get("chart") or {}).get("error")
        raise RuntimeError("no result: %s" % err)
    r = res[0]
    ts = r.get("timestamp") or []
    closes = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    pairs = [(t, c) for t, c in zip(ts, closes) if c is not None]
    if len(pairs) < 2:
        raise RuntimeError("not enough data")
    return [c for _, c in pairs], [t * 1000 for t, _ in pairs], r.get("meta") or {}


def curl_get(url, timeout, ua=None):
    """curl แบบบังคับ HTTP/1.1 (FRED ตัดการเชื่อมต่อ HTTP/2 บางเครื่อง)"""
    cmd = ["curl", "-sSL", "--http1.1", "--fail", "-m", str(timeout)]
    if ua:  # ua="" = ใช้ User-Agent มาตรฐานของ curl (FRED ตอบปกติ)
        cmd += ["-A", ua]
    out = subprocess.run(cmd + [url], capture_output=True, timeout=timeout + 5)
    if out.returncode == 0 and out.stdout:
        return out.stdout.decode("utf-8", "replace")
    raise RuntimeError(out.stderr.decode("utf-8", "replace").strip() or "curl failed")


_FRED_CACHE = {}
_START = time.monotonic()


def fred_series(series_id, days=400):
    if series_id in _FRED_CACHE:
        return _FRED_CACHE[series_id]
    start = (datetime.now(BKK) - timedelta(days=days)).strftime("%Y-%m-%d")
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=%s&cosd=%s" % (series_id, start)
    errs = []
    if time.monotonic() - _START > FRED_BUDGET_SEC:
        raise RuntimeError("ข้ามเพราะเกินเวลารวมที่ตั้งไว้ (%ds)" % FRED_BUDGET_SEC)
    # curl (HTTP/1.1) ก่อน เพราะเร็วและเสถียรกว่ากับ FRED · ลอง 2 ครั้ง แล้วค่อย urllib
    for getter in (lambda: curl_get(url, 20, FRED_UA), lambda: curl_get(url, 20, FRED_UA),
                   lambda: urllib.request.urlopen(url, timeout=20).read().decode("utf-8", "replace")):
        try:
            data = parse_fred(getter())
            _FRED_CACHE[series_id] = data
            return data
        except Exception as e:
            errs.append(str(e)[:80])
            time.sleep(1)
    raise RuntimeError(" / ".join(errs))


def stooq_series(code, days=400):
    """ราคาปิดรายวันจาก Stooq: คืน list ของ (วันที่ str, ราคาปิด float) แบบเดียวกับ fred_series"""
    d1 = (datetime.now(BKK) - timedelta(days=days)).strftime("%Y%m%d")
    url = "https://stooq.com/q/d/l/?s=%s&i=d&d1=%s" % (urllib.parse.quote(code, safe=""), d1)
    text = fetch(url, timeout=20)
    return parse_stooq(text)


def parse_stooq(text):
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or [c.strip().lower() for c in rows[0][:5]] != ["date", "open", "high", "low", "close"]:
        raise RuntimeError("Stooq ไม่ได้ส่ง CSV: %s" % (text[:60].replace("\n", " ")))
    out = []
    for row in rows[1:]:
        if len(row) < 5:
            continue
        try:
            out.append((row[0].strip(), float(row[4])))
        except ValueError:
            continue
    if len(out) < 2:
        raise RuntimeError("Stooq ข้อมูลไม่พอ")
    return out


def parse_fred(text):
    """คืน list ของ (วันที่ str, ค่า float) ข้ามค่าที่หายไป ('.' หรือว่าง)"""
    rows = list(csv.reader(io.StringIO(text)))
    out = []
    for row in rows[1:]:
        if len(row) < 2:
            continue
        v = row[1].strip()
        if v in ("", "."):
            continue
        try:
            out.append((row[0].strip(), float(v)))
        except ValueError:
            continue
    if not out:
        raise RuntimeError("empty FRED series")
    return out


# ---------------------------------------------------------------- compute

Z_WINDOW = 20      # วันทำการที่ใช้วัดความผันผวนปกติ
Z_ALERT = 2.0      # |z| ตั้งแต่นี้ขึ้นไป = ขยับผิดปกติ


def zscore(vals, window=Z_WINDOW):
    """z = r_t / sigma_window : r_t = log return วันล่าสุด, sigma = stdev ของ log return
    `window` วันก่อนหน้า (ไม่รวมวันนี้ เพื่อไม่ให้วันนี้กดค่าตัวเองลง) — ข้อมูลไม่พอคืน None"""
    import math
    clean = [v for v in vals if v is not None and v > 0]
    if len(clean) < window + 2:
        return None
    rets = [math.log(clean[i] / clean[i - 1]) for i in range(1, len(clean))]
    today, hist = rets[-1], rets[-(window + 1):-1]
    mean = sum(hist) / len(hist)
    var = sum((r - mean) ** 2 for r in hist) / (len(hist) - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return None
    return today / sd


def summarize(closes, ts_ms, meta):
    """เทียบกับวันซื้อขายก่อนหน้า และระยะห่างจากจุดสูงสุด 52 สัปดาห์"""
    # แท่งสุดท้าย = ราคาปิดล่าสุด (รายงานรัน 07:00 หลังตลาดสหรัฐฯ ปิด) · Bitcoin = ราคาสดของวันนี้
    last = closes[-1]
    prev = closes[-2]
    window = closes[-252:]
    high = max(window)
    week_ago = closes[-6] if len(closes) >= 6 else closes[0]
    asof = datetime.fromtimestamp((meta.get("regularMarketTime") or ts_ms[-1] / 1000), BKK)
    return {
        "last": last,
        "chg_pct": (last / prev - 1) * 100 if prev else None,
        "wk_pct": (last / week_ago - 1) * 100 if week_ago else None,
        "from_high_pct": (last / high - 1) * 100 if high else None,
        "high_52w": high,
        "z20": zscore(closes),
        "asof": asof.strftime("%Y-%m-%d %H:%M"),
        "src": "Yahoo",
    }


def summarize_fred(series, src="FRED"):
    """เหมือน summarize แต่ใช้ข้อมูลรายวันจาก FRED (list ของ (วันที่, ค่า))"""
    if len(series) < 2:
        raise RuntimeError("not enough data")
    vals = [v for _, v in series]
    last, prev = vals[-1], vals[-2]
    high = max(vals[-252:])
    week_ago = vals[-6] if len(vals) >= 6 else vals[0]
    return {
        "last": last,
        "chg_pct": (last / prev - 1) * 100 if prev else None,
        "wk_pct": (last / week_ago - 1) * 100 if week_ago else None,
        "from_high_pct": (last / high - 1) * 100 if high else None,
        "high_52w": high,
        "z20": zscore(vals),
        "asof": series[-1][0] + " (ปิด)",
        "src": src,
    }


def level(value, yellow, red, higher_is_worse=True):
    if value is None:
        return "⚪"
    if higher_is_worse:
        return "🔴" if value >= red else "🟡" if value >= yellow else "🟢"
    return "🔴" if value <= red else "🟡" if value <= yellow else "🟢"


def risk_signals(prices, fred):
    """แดชบอร์ดสัญญาณเตือน — เกณฑ์ตายตัว ไม่ให้ LLM ตีความเอง"""
    sig = []
    vix = (prices.get("^VIX") or {}).get("last")
    sig.append({"name": "VIX", "value": vix, "fmt": "%.1f",
                "light": level(vix, 25, 35), "rule": "🟡 >25 · 🔴 >35"})

    ndx = (prices.get("^IXIC") or {}).get("from_high_pct")
    sig.append({"name": "Nasdaq ห่างจากจุดสูงสุด 52 สัปดาห์", "value": ndx, "fmt": "%.1f%%",
                "light": level(ndx, -10, -20, higher_is_worse=False), "rule": "🟡 ≤−10% · 🔴 ≤−20%"})

    curve = fred.get("T10Y2Y")
    if curve:
        now = curve[-1][1]
        was_neg = any(v < 0 for _, v in curve[-260:])
        light = "🟡" if (now > 0 and was_neg) else ("🟡" if now < 0 else "🟢")
        note = "กลับมาบวกหลังติดลบในรอบปี (สัญญาณเตือนถดถอยในอดีต)" if (now > 0 and was_neg) else (
            "ติดลบ (inverted)" if now < 0 else "ปกติ")
        sig.append({"name": "ส่วนต่าง 10Y−2Y", "value": now, "fmt": "%+.2f pp", "light": light,
                    "rule": note, "asof": curve[-1][0]})
    else:
        sig.append({"name": "ส่วนต่าง 10Y−2Y", "value": None, "fmt": "", "light": "⚪", "rule": "ไม่มีข้อมูล"})

    hy = fred.get("BAMLH0A0HYM2")
    hv = hy[-1][1] if hy else None
    sig.append({"name": "High-yield credit spread", "value": hv, "fmt": "%.2f%%",
                "light": level(hv, 4.0, 5.0), "rule": "🟡 ≥4% · 🔴 ≥5%",
                "asof": hy[-1][0] if hy else None})

    sahm = fred.get("SAHMREALTIME")
    sv = sahm[-1][1] if sahm else None
    sig.append({"name": "Sahm Rule (รายเดือน)", "value": sv, "fmt": "%.2f",
                "light": level(sv, 0.3, 0.5), "rule": "🟡 ≥0.3 · 🔴 ≥0.5 (= เริ่มถดถอย)",
                "asof": sahm[-1][0] if sahm else None})

    reds = sum(1 for s in sig if s["light"] == "🔴")
    yellows = sum(1 for s in sig if s["light"] == "🟡")
    overall = "🔴 อันตราย" if reds >= 2 else "🟡 ระวัง" if (reds == 1 or yellows >= 2) else "🟢 ปกติ"
    return sig, overall


# ---------------------------------------------------------------- output

def fmt_num(v, unit):
    if v is None:
        return "ไม่มีข้อมูล"
    if unit == "%":
        return "%.2f%%" % v
    if unit == "$":
        return "$" + ("{:,.0f}".format(v) if v >= 1000 else "{:,.2f}".format(v))
    if unit == "฿":
        return "%.2f ฿" % v
    return "{:,.2f}".format(v) if v < 1000 else "{:,.0f}".format(v)


def fmt_pct(v):
    return "–" if v is None else "%+.1f%%" % v


def build(out_dir=None, only_json=False):
    now = datetime.now(BKK)
    result = {"generated_at": now.strftime("%Y-%m-%d %H:%M"), "tz": "Asia/Bangkok",
              "prices": {}, "fred": {}, "errors": []}

    state = {"yahoo_blocked": False}

    def get(symbol, rng="1y"):
        err = None
        if not state["yahoo_blocked"]:
            try:
                closes, ts, meta = yahoo_series(symbol, rng)
                result["prices"][symbol] = summarize(closes, ts, meta)
                time.sleep(0.5)
                return
            except YahooBlocked as e:
                state["yahoo_blocked"] = True
                err = e
                result["errors"].append("Yahoo ตอบ 429 (ขอถี่เกิน) — หยุดเรียก Yahoo รอบนี้ ใช้ FRED แทนเท่าที่มี")
            except Exception as e:
                err = e
        fid = FRED_FALLBACK.get(symbol)
        if fid:
            try:
                result["prices"][symbol] = summarize_fred(fred_series(fid))
                return
            except Exception as e2:
                err = "%s / FRED %s: %s" % (err or "Yahoo ข้าม", fid, e2)
        sid = STOOQ_FALLBACK.get(symbol)
        if sid and not state.get("stooq_down"):
            try:
                result["prices"][symbol] = summarize_fred(stooq_series(sid), src="Stooq")
                return
            except Exception as e3:
                if "ไม่ได้ส่ง CSV" in str(e3) or "403" in str(e3) or "429" in str(e3):
                    state["stooq_down"] = True  # โดนบล็อกทั้งเว็บ ไม่ต้องลองตัวอื่นต่อ
                err = "%s / Stooq %s: %s" % (err or "Yahoo ข้าม", sid, str(e3)[:80])
                result["prices"][symbol] = None
                result["errors"].append("%s: %s" % (symbol, str(err)[:200]))
                return
        result["prices"][symbol] = None
        if state["yahoo_blocked"] and (err is None or isinstance(err, YahooBlocked)):
            state.setdefault("missing", []).append(symbol)
        else:
            result["errors"].append("%s: %s" % (symbol, str(err)[:160]))

    for sym, _, _ in INDICES + ASSETS:
        get(sym)
    for sym, _ in MEGACAPS + SECTORS:
        get(sym, "1y")

    fred = {}
    for sid in FRED_SERIES:
        try:
            fred[sid] = fred_series(sid)
            result["fred"][sid] = {"date": fred[sid][-1][0], "value": fred[sid][-1][1]}
        except Exception as e:
            result["fred"][sid] = None
            result["errors"].append("FRED %s: %s" % (sid, str(e)[:120]))

    result["yahoo_blocked"] = state["yahoo_blocked"]
    if state.get("missing"):
        result["errors"].append("ไม่มีตัวสำรองใน FRED (%d ตัว): %s" % (len(state["missing"]), ", ".join(state["missing"])))
    sig, overall = risk_signals(result["prices"], fred)
    result["risk"] = {"overall": overall, "signals": sig}

    sec = [(name, (result["prices"].get(s) or {}).get("chg_pct")) for s, name in SECTORS]
    sec = [x for x in sec if x[1] is not None]
    sec.sort(key=lambda x: x[1], reverse=True)
    result["sectors_ranked"] = sec

    # เทียบไฟกับรอบก่อน (ไฟล์ history ล่าสุดที่ไม่ใช่วันนี้)
    today = now.strftime("%Y-%m-%d")
    prev = load_previous(out_dir, today)
    result["risk"]["changed"] = light_changes(prev, sig)
    result["risk"]["prev_date"] = prev.get("generated_at") if prev else None

    # การขยับผิดปกติ |z| >= Z_ALERT
    names = {s: n for s, n, _ in INDICES + ASSETS}
    names.update({s: "%s (%s)" % (n, s) for s, n in MEGACAPS})
    names.update({s: "%s (%s)" % (n, s) for s, n in SECTORS})
    unusual = []
    for sym, p in result["prices"].items():
        if p and p.get("z20") is not None and abs(p["z20"]) >= Z_ALERT:
            unusual.append({"symbol": sym, "name": names.get(sym, sym), "z20": p["z20"], "chg_pct": p["chg_pct"]})
    unusual.sort(key=lambda u: -abs(u["z20"]))
    result["unusual_moves"] = unusual

    md = render_md(result, state["yahoo_blocked"])

    if out_dir:
        hist = os.path.join(out_dir, "history")
        os.makedirs(hist, exist_ok=True)
        for path in (os.path.join(out_dir, "latest.json"), os.path.join(hist, today + ".json")):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
        with open(os.path.join(out_dir, "latest.md"), "w", encoding="utf-8") as f:
            f.write(md + "\n")

    if only_json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(md)
    return result


def load_previous(out_dir, today):
    """ไฟล์ history ล่าสุดที่เก่ากว่าวันนี้ (ไม่มีคืน None)"""
    if not out_dir:
        return None
    hist = os.path.join(out_dir, "history")
    try:
        names = sorted(n for n in os.listdir(hist) if n.endswith(".json") and n[:10] < today)
    except OSError:
        return None
    for n in reversed(names):
        try:
            with open(os.path.join(hist, n), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return None


def light_changes(prev, sig):
    """รายการสัญญาณที่ไฟเปลี่ยนสีจากรอบก่อน"""
    if not prev:
        return []
    old = {s.get("name"): s.get("light") for s in ((prev.get("risk") or {}).get("signals") or [])}
    out = []
    for s in sig:
        before = old.get(s["name"])
        if before and before != s["light"]:
            out.append({"name": s["name"], "from": before, "to": s["light"]})
    return out


def fmt_z(z):
    if z is None:
        return "–"
    mark = " ⚡" if abs(z) >= Z_ALERT else ""
    return "%+.1f%s" % (z, mark)


def render_md(result, yahoo_blocked):
    P = result["prices"]
    sig = result["risk"]["signals"]
    overall = result["risk"]["overall"]
    sec = result["sectors_ranked"]
    L = []
    L.append("# ข้อมูลตลาด ณ %s (เวลาไทย)" % result["generated_at"])
    L.append("ที่มา: Yahoo Finance (ราคา) · FRED (ดอกเบี้ย/spread/Sahm และราคาสำรอง) · Stooq (ราคาสำรองชั้น 2) · คำนวณด้วย market_data.py บน GitHub Actions")
    L.append("z (20 วัน) = ผลตอบแทนวันล่าสุด ÷ ความผันผวนรายวันย้อนหลัง 20 วัน · ⚡ = |z| ≥ %.0f (ขยับผิดปกติ)" % Z_ALERT)
    if yahoo_blocked:
        L.append("⚠️ รอบนี้ Yahoo จำกัดการดึง (429) — ตัวเลขที่มีมาจาก FRED/Stooq ซึ่งอาจช้ากว่า ~1 วันทำการ ดูคอลัมน์ \"ข้อมูล ณ\"")
    L.append("")

    L.append("## ขยับผิดปกติวันนี้ (|z| ≥ %.0f)" % Z_ALERT)
    if result["unusual_moves"]:
        for u in result["unusual_moves"]:
            L.append("- %s: %s · z %+.1f" % (u["name"], fmt_pct(u["chg_pct"]), u["z20"]))
    else:
        L.append("- ไม่มี")
    L.append("")

    def table(title, rows, first_col):
        L.append("## " + title)
        L.append("| %s | ล่าสุด | วันนี้ | z (20 วัน) | 1 สัปดาห์ | ห่างจากจุดสูงสุด 52 สัปดาห์ | ข้อมูล ณ |" % first_col)
        L.append("|---|---|---|---|---|---|---|")
        for sym, name, unit in rows:
            p = P.get(sym)
            if not p:
                L.append("| %s | ไม่มีข้อมูล | – | – | – | – | – |" % name)
                continue
            L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                name, fmt_num(p["last"], unit), fmt_pct(p["chg_pct"]), fmt_z(p.get("z20")),
                fmt_pct(p["wk_pct"]), fmt_pct(p["from_high_pct"]), "%s · %s" % (p["asof"], p.get("src", ""))))
        L.append("")

    table("ดัชนีหลัก", INDICES, "ดัชนี")
    table("สินทรัพย์อื่น", ASSETS, "สินทรัพย์")
    dgs2 = result["fred"].get("DGS2")
    if dgs2:
        L.insert(len(L) - 1, "| Treasury 2 ปี | %.2f%% | – | – | – | – | %s · FRED |" % (dgs2["value"], dgs2["date"]))

    L.append("## หุ้นใหญ่ที่ขับตลาด")
    L.append("| หุ้น | ล่าสุด | วันนี้ | z (20 วัน) | ห่างจากจุดสูงสุด 52 สัปดาห์ |")
    L.append("|---|---|---|---|---|")
    for sym, name in MEGACAPS:
        p = P.get(sym)
        if not p:
            L.append("| %s | ไม่มีข้อมูล | – | – | – |" % name)
            continue
        L.append("| %s (%s) | %s | %s | %s | %s |" % (name, sym, fmt_num(p["last"], "$"), fmt_pct(p["chg_pct"]),
                                                  fmt_z(p.get("z20")), fmt_pct(p["from_high_pct"])))
    L.append("")
    L.append("## กลุ่มอุตสาหกรรมสหรัฐฯ (SPDR ETF) เรียงจากดีสุด")
    L.append(" · ".join("%s %s" % (n, fmt_pct(v)) for n, v in sec) if sec else "ไม่มีข้อมูล")
    L.append("")

    L.append("## สัญญาณเตือนตลาด — ภาพรวม: %s" % overall)
    L.append("| สัญญาณ | ค่า | ไฟ | เกณฑ์ / หมายเหตุ |")
    L.append("|---|---|---|---|")
    for s in sig:
        val = "ไม่มีข้อมูล" if s["value"] is None else (s["fmt"] % s["value"])
        if s.get("asof"):
            val += " (ณ %s)" % s["asof"]
        L.append("| %s | %s | %s | %s |" % (s["name"], val, s["light"], s["rule"]))
    ch = result["risk"].get("changed") or []
    prev_date = result["risk"].get("prev_date")
    if prev_date:
        L.append("")
        L.append("ไฟที่เปลี่ยนสีจากรอบ %s: %s" % (prev_date, "; ".join(
            "%s %s→%s" % (c["name"], c["from"], c["to"]) for c in ch) if ch else "ไม่มี"))

    if result["errors"]:
        L.append("")
        L.append("## ดึงไม่ได้ (%d รายการ)" % len(result["errors"]))
        for e in result["errors"]:
            L.append("- " + e)
    return "\n".join(L)


if __name__ == "__main__":
    out = None
    if "--out" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1]
    r = build(out_dir=out, only_json="--json" in sys.argv)
    got = sum(1 for v in r["prices"].values() if v)
    if got == 0:
        print("\nERROR: ดึงราคาไม่ได้เลยสักตัว (เน็ตหรือ Yahoo/FRED มีปัญหา)", file=sys.stderr)
        sys.exit(2)
