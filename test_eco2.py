"""ECO2_Python 자체 점검(원본 결과 없이): 독립성, 예시 계산 성공, 111항목 구조, 연간=월합, 잘못된 필드명 거부, 미지원 명시."""
from decimal import Decimal
import json, re, subprocess as _sp, sys, tempfile, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from eco2py import build
from eco2py.engine import calculate
from eco2py.demand import Unsupported
TMP = HERE / "results" / "_test"
TMP.mkdir(parents=True, exist_ok=True)


class T(unittest.TestCase):
    def test_independent(self):
        pat = re.compile("|".join(["sub" + "process", "c" + "types", "eco2" + "auto", r"\.e" + r"xe\b", r"\.d" + r"ll\b", "Eco2" + "Ar"]), re.I)
        bad = [p.name for p in (HERE / "eco2py").glob("*.py") if pat.search(p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])

    def _build(self, spec, changes, d):
        cfg, _ = build.apply_changes(spec["base"], changes)
        x = Path(d) / "in.xml"
        build.build_xml(cfg, HERE / spec["template"], x)
        return x

    def test_examples(self):
        for name in ("seoul_office.json", "office_full_example.json"):
            spec = build.load_json(HERE / "designs" / name)
            for v in [{"changes": {}}] + spec["variants"]:
                with tempfile.TemporaryDirectory(dir=TMP) as d:
                    r = calculate(self._build(spec, v["changes"], d))
                t = r["treq"]
                self.assertEqual(len(t), 111)
                for c in ("001", "003", "008", "013", "016"):     # 요구량 행: 연간 = 월합(소요·1차·CO2 의 M00 은 신재생 배분이 있어 월합과 다를 수 있음, 원본 동일)
                    vals = t[c]["values"]
                    q = lambda x: x.quantize(Decimal("0.000001"))
                    self.assertEqual(q(vals["M00"]), q(sum(vals[f"M{i:02}"] for i in range(1, 13))), (name, v.get("name"), c))
                self.assertGreater(t["039"]["values"]["M00"], -1000)

    def test_bad_field(self):
        spec = build.load_json(HERE / "designs" / "seoul_office.json")
        with tempfile.TemporaryDirectory(dir=TMP) as d, self.assertRaises(ValueError):
            self._build(spec, {"hvac.heating.보일러정격출럭": 10}, d)

    def test_unsupported(self):
        spec = build.load_json(HERE / "designs" / "seoul_office.json")
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            x = self._build(spec, {"surfaces.4.방위": "수평", "surfaces.4.블라인드유무": "유", "surfaces.4.블라인드위치": "내부"}, d)
            with self.assertRaises(Unsupported):
                calculate(x)

    def test_metrics_and_light(self):
        from eco2py import metrics
        spec = build.load_json(HERE / "designs" / "office_full_example.json")
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            m = metrics.report_metrics(calculate(self._build(spec, {}, d)))
        self.assertIn(m["pyonga"]["등급"], range(1, 11))
        self.assertIn(("1차소요량", "합계"), m["graph"])
        r = metrics.lighting_calc({"조명부하산출방법": "계산치", "실깊이": "10", "실너비": "8", "천장고": "2.7", "작업면높이": "0.85",
                                   "조명방식": "직접", "인공광원": "형광등", "보수율": "0.7", "요구조도": "400"})
        self.assertEqual(r["조명기기효율"], "65")

    def test_unsupported_notice_matches_metrics(self):
        """미지원 안내가 metrics.py 로 지원되는 등급용 1차·자립률·조명 계산치를 미지원으로 표시하지 않음."""
        from eco2py.usage_wf import UNSUPPORTED_EXTRAS
        for k in ("등급용1차에너지", "에너지자립률", "조명에너지부하율계산치_산출"):
            self.assertNotIn(k, UNSUPPORTED_EXTRAS)
        self.assertIn("인증등급표기", UNSUPPORTED_EXTRAS)

    def test_cli(self):
        r = _sp.run([sys.executable, "-I", str(HERE / "eco2.py"), "run", str(HERE / "designs" / "seoul_office.json"), "--out", tempfile.mkdtemp(dir=TMP)],
                    capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("복합안", r.stdout)


if __name__ == "__main__":
    unittest.main()
