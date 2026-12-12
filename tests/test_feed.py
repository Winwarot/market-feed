"""ทดสอบ market_data.py แบบไม่ใช้เน็ต: แทนที่ตัวดึงข้อมูลด้วยข้อมูลสังเคราะห์
รัน: python3 -m unittest discover -s tests -v
"""
import json
import math
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import market_data as md  # noqa: E402


def series(n=260, start=100.0, vol=0.01, last_jump=None, seed=1):
    rnd = random.Random(seed)
    vals = [start]
    for _ in range(n - 1):
        vals.append(vals[-1] * math.exp(rnd.gauss(0, vol)))
    if last_jump is not None:
        vals[-1] = vals[-2] * math.exp(last_jump)
    return vals


class ZScore(unittest.TestCase):
    def test_normal_day_small(self):
        z = md.zscore(series())
        self.assertIsNotNone(z)
        self.assertLess(abs(z), 4)

    def test_big_jump_flagged(self):
        z = md.zscore(series(vol=0.01, last_jump=0.05))  # ~5 sigma
        self.assertGreater(z, md.Z_ALERT)

    def test_down_jump_negative(self):
        self.assertLess(md.zscore(series(vol=0.01, last_jump=-0.04)), -md.Z_ALERT)

    def test_not_enough_data(self):
        self.assertIsNone(md.zscore([100, 101, 102]))

    def test_flat_series(self):
        self.assertIsNone(md.zscore([100.0] * 40))


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

        def fake_yahoo(symbol, rng="1y"):
            jump = 0.06 if symbol == "NVDA" else None
            vals = series(seed=hash(symbol) % 1000, last_jump=jump)
            if symbol == "^VIX":
                vals = [18.0 + (i % 5) * 0.3 for i in range(259)] + [27.0]
            ts = [1_700_000_000_000 + i * 86_400_000 for i in range(len(vals))]
            return vals, ts, {"regularMarketTime": ts[-1] // 1000}

        def fake_fred(sid, days=400):
            base = {"T10Y2Y": 0.5, "BAMLH0A0HYM2": 3.1, "SAHMREALTIME": 0.1, "DGS2": 3.9}.get(sid, 100.0)
            return [("2026-12-%02d" % (d % 28 + 1), base) for d in range(300)]

        self._y, self._f = md.yahoo_series, md.fred_series
        md.yahoo_series, md.fred_series = fake_yahoo, fake_fred
        md.time.sleep = lambda s: None

    def tearDown(self):
        md.yahoo_series, md.fred_series = self._y, self._f

    def test_outputs_and_flags(self):
        # รอบก่อน: VIX เขียว
        os.makedirs(os.path.join(self.tmp, "history"))
        prev = {"generated_at": "2026-12-01 06:00",
                "risk": {"signals": [{"name": "VIX", "light": "🟢"}]}}
        with open(os.path.join(self.tmp, "history", "2026-12-01.json"), "w", encoding="utf-8") as f:
            json.dump(prev, f, ensure_ascii=False)

        r = md.build(out_dir=self.tmp)

        for name in ("latest.json", "latest.md"):
            self.assertTrue(os.path.exists(os.path.join(self.tmp, name)), name)
        hist = sorted(os.listdir(os.path.join(self.tmp, "history")))
        self.assertEqual(len(hist), 2)

        # NVDA กระโดด ~6 sigma ต้องอยู่ในรายการผิดปกติ
        syms = [u["symbol"] for u in r["unusual_moves"]]
        self.assertIn("NVDA", syms)
        # VIX 27 = เหลือง และต้องรายงานว่าเปลี่ยนจากเขียว
        self.assertIn({"name": "VIX", "from": "🟢", "to": "🟡"}, r["risk"]["changed"])

        text = open(os.path.join(self.tmp, "latest.md"), encoding="utf-8").read()
        self.assertIn("ขยับผิดปกติวันนี้", text)
        self.assertIn("Nvidia (NVDA)", text)
        self.assertIn("VIX 🟢→🟡", text)
        self.assertIn("Treasury 2 ปี", text)
        self.assertNotIn("None", text)

    def test_all_sources_down(self):
        def boom(*a, **k):
            raise RuntimeError("offline")
        md.yahoo_series, md.fred_series = boom, boom
        r = md.build(out_dir=self.tmp)
        self.assertTrue(all(v is None for v in r["prices"].values()))
        self.assertEqual(r["unusual_moves"], [])
        text = open(os.path.join(self.tmp, "latest.md"), encoding="utf-8").read()
        self.assertIn("ไม่มีข้อมูล", text)
        self.assertIn("⚪", text)


if __name__ == "__main__":
    unittest.main()
