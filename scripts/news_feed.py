#!/usr/bin/env python3
"""news_feed.py — รวมหัวข่าวตลาด 24 ชั่วโมงล่าสุดจาก Google News RSS (ใช้ stdlib อย่างเดียว ไม่ต้อง API key)

เป็นแค่ "วัตถุดิบ" ให้ฝ่ายข่าวคัดเลือก ไม่ใช่ข้อสรุป: หัวข่าวอาจซ้ำ ตกหล่น หรือมาจากแหล่งที่ไม่น่าเชื่อถือ
ฝ่ายข่าวต้องเลือกเฉพาะแหล่งหลักและตรวจเนื้อข่าวก่อนใช้

วิธีใช้:
    python3 news_feed.py              # หัวข่าวย้อนหลัง 24 ชม.
    python3 news_feed.py --hours 72   # ย้อนหลัง 72 ชม. (เช่น รายงานเช้าวันอังคารหลังวันหยุด)
"""

import subprocess
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

BKK = timezone(timedelta(hours=7))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

# (หัวข้อ, คำค้น, ภาษา) — ภาษา "en" = ข่าวสหรัฐฯ, "th" = ข่าวไทย
TOPICS = [
    ("ภาพรวมตลาดสหรัฐฯ", "stock market today Wall Street", "en"),
    ("Fed และเศรษฐกิจ", "Federal Reserve OR inflation OR CPI OR jobs report OR Treasury yields", "en"),
    ("งบบริษัทใหญ่", "earnings results guidance shares", "en"),
    ("AI และ semiconductor", "AI stocks OR Nvidia OR semiconductor OR data center capex", "en"),
    ("crypto", "bitcoin price OR crypto market", "en"),
    ("ตลาดหุ้นไทย", "ตลาดหุ้นไทย SET", "th"),
]
# แหล่งที่ให้น้ำหนักก่อน (ไม่ได้ตัดแหล่งอื่นทิ้ง แค่ขึ้นก่อน)
PREFERRED = ("Reuters", "Bloomberg", "CNBC", "The Wall Street Journal", "Financial Times", "Associated Press",
             "AP News", "MarketWatch", "Barron's", "Yahoo Finance", "The Motley Fool", "Investopedia",
             "กรุงเทพธุรกิจ", "ฐานเศรษฐกิจ", "ประชาชาติธุรกิจ", "Bangkok Post", "The Standard", "ข่าวหุ้น")


def fetch(url, timeout=20):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as first:
        out = subprocess.run(["curl", "-sSL", "--fail", "-m", str(timeout), "-A", UA, url],
                             capture_output=True, timeout=timeout + 5)
        if out.returncode == 0 and out.stdout:
            return out.stdout
        raise RuntimeError("%s / %s" % (first, out.stderr.decode("utf-8", "replace").strip()))


def rss_url(query, lang):
    q = urllib.parse.quote(query)
    if lang == "th":
        return "https://news.google.com/rss/search?q=%s&hl=th&gl=TH&ceid=TH:th" % q
    return "https://news.google.com/rss/search?q=%s&hl=en-US&gl=US&ceid=US:en" % q


def parse_rss(raw):
    root = ET.fromstring(raw)
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None and src_el.text else ""
        pub = it.findtext("pubDate")
        try:
            dt = parsedate_to_datetime(pub).astimezone(BKK) if pub else None
        except Exception:
            dt = None
        # Google News ต่อท้ายชื่อแหล่งในหัวข่าว " - Reuters" ตัดออก
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        items.append({"title": title, "link": link, "source": source, "time": dt})
    return items


def norm(t):
    return "".join(ch for ch in t.lower() if ch.isalnum())[:60]


def main():
    hours = 24
    if "--hours" in sys.argv:
        try:
            hours = int(sys.argv[sys.argv.index("--hours") + 1])
        except (IndexError, ValueError):
            pass
    cutoff = datetime.now(BKK) - timedelta(hours=hours)
    seen = set()
    out = ["# หัวข่าวย้อนหลัง %d ชม. ณ %s (เวลาไทย)" % (hours, datetime.now(BKK).strftime("%Y-%m-%d %H:%M")),
           "ที่มา: Google News RSS · วัตถุดิบเท่านั้น ต้องคัดและตรวจก่อนใช้", ""]
    errors = []
    total = 0
    for topic, query, lang in TOPICS:
        try:
            items = parse_rss(fetch(rss_url(query, lang)))
        except Exception as e:
            errors.append("%s: %s" % (topic, str(e)[:120]))
            continue
        fresh = [i for i in items if i["time"] is None or i["time"] >= cutoff]
        fresh.sort(key=lambda i: (0 if i["source"] in PREFERRED else 1,
                                  -(i["time"].timestamp() if i["time"] else 0)))
        picked = []
        for i in fresh:
            k = norm(i["title"])
            if not k or k in seen:
                continue
            seen.add(k)
            picked.append(i)
            if len(picked) >= 8:
                break
        out.append("## %s (%d)" % (topic, len(picked)))
        for i in picked:
            t = i["time"].strftime("%d/%m %H:%M") if i["time"] else "ไม่ทราบเวลา"
            out.append("- [%s] %s — %s · %s" % (t, i["title"], i["source"] or "ไม่ทราบแหล่ง", i["link"]))
        out.append("")
        total += len(picked)
    if errors:
        out.append("## ดึงไม่ได้")
        out.extend("- " + e for e in errors)
    print("\n".join(out))
    if total == 0:
        print("\nERROR: ไม่ได้หัวข่าวเลย", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
