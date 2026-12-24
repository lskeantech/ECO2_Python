"""원클릭 실행기·자료 준비 점검(창을 띄우지 않음).  python test_start.py

공식 ZIP으로 실제 준비까지 시험하려면 환경변수 ECO2_SETUP_ZIP 에 ZIP 경로를 넣고 실행하세요
(없으면 그 시험은 건너뜁니다. 경로는 코드에 적지 않습니다).
"""
import hashlib, os, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare_data as P  # noqa: E402
import start as S  # noqa: E402


class Lzo(unittest.TestCase):
    def test_literal_and_overlap_match(self):
        # 리터럴 'abcd' → M2 일치(거리 4, 길이 8, 겹침 복사) → 끝 표시
        src = bytes([17 + 4]) + b"abcd" + bytes([0xEC, 0x00]) + bytes([0x11, 0, 0])
        self.assertEqual(P.lzo1x_decompress(src, 12), b"abcdabcdabcd")

    def test_corrupt_rejected(self):
        for src, n in ((bytes([21]) + b"abcd", 4),                      # 끝 표시 없음
                       (bytes([21]) + b"abcd" + bytes([0xFC, 0xFF]) + bytes([0x11, 0, 0]), 12),  # 범위 밖 거리
                       (bytes([21]) + b"abcd" + bytes([0x11, 0, 0]), 99)):                    # 길이 불일치
            with self.assertRaises(P.PrepareError):
                P.lzo1x_decompress(src, n)


class Prepare(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); self.d = Path(self.td.name)
        self.p = mock.patch.object(P, "TARGET", self.d / "data" / "template.xml"); self.p.start()

    def tearDown(self):
        self.p.stop(); self.td.cleanup()

    def test_unknown_file_rejected(self):
        f = self.d / "x.tplx"; f.write_bytes(b"\0" * 100)
        with self.assertRaises(P.PrepareError):
            P.prepare(f, log=lambda s: None)
        self.assertFalse(P.TARGET.exists())

    def test_fake_zip_rejected_by_hash(self):
        f = self.d / P.ZIP_NAME
        with zipfile.ZipFile(f, "w") as z:
            z.writestr(P.MSI_ENTRY, b"fake")
        with self.assertRaises(P.PrepareError):
            P.prepare(f, log=lambda s: None)
        self.assertFalse(P.TARGET.exists())

    def test_tampered_tplx_rejected(self):
        with self.assertRaises(P.PrepareError):
            P.xml_from_tplx_bytes(b"\x10\0\0\0" + b"\x11\0\0")

    def test_existing_damaged_not_overwritten(self):
        P.TARGET.parent.mkdir(); P.TARGET.write_bytes(b"old")
        self.assertEqual(P.template_status()[0], "손상")
        with self.assertRaises(P.PrepareError):
            P.prepare(self.d / "none.zip", log=lambda s: None)
        self.assertEqual(P.TARGET.read_bytes(), b"old")

    def test_missing_file(self):
        with self.assertRaises(P.PrepareError):
            P.prepare(self.d / "none.zip", log=lambda s: None)

    @unittest.skipUnless(os.environ.get("ECO2_SETUP_ZIP"), "ECO2_SETUP_ZIP 미설정(공식 ZIP 실제 시험 건너뜀)")
    def test_real_zip(self):
        msg = P.prepare(os.environ["ECO2_SETUP_ZIP"], log=lambda s: None)
        self.assertIn("준비 완료", msg)
        self.assertEqual(hashlib.sha256(P.TARGET.read_bytes()).hexdigest().upper(), P.XML_SHA)
        self.assertIn("이미", P.prepare(os.environ["ECO2_SETUP_ZIP"], log=lambda s: None))


class Summary(unittest.TestCase):
    MD = """# 결과 요약
| 설계안 | 구분 | 상태 | 일반 1차(039) | 1차 절감률 % | 등급용 1차 합계 |
|---|---|---|---|---|---|
| 기준안 | 기준 | 성공 | 99.945794 | - | 99.95 |
| 외벽U=0.1_조명부하=6 | 대안 | 성공 | 86.301184 | 13.65 | 86.30 |
| 나쁜안 | 대안 | 실패 | - | - | - |

| 순위 | 설계안 |
|---|---|
| 1 | x |
"""

    def test_parse_and_explain(self):
        rows = S.parse_summary(self.MD)
        self.assertEqual(len(rows), 3)
        txt = "\n".join(S.explain(rows))
        self.assertIn("기준안 1차에너지(039): 99.945794", txt)
        self.assertIn("가장 낮은 안: 외벽U=0.1_조명부하=6 → 86.301184", txt)
        self.assertIn("[실패] 나쁜안", txt)


class Cli(unittest.TestCase):
    def run_start(self, *a):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(HERE / "start.py"), *a], capture_output=True,
                              encoding="utf-8", errors="replace", env=env, timeout=600)

    def test_help_lists_three_options(self):
        out = self.run_start("--help").stdout
        for o in ("--prepare", "--demo", "--check"):
            self.assertIn(o, out)

    def test_check_matches_template_state(self):
        r = self.run_start("--check")
        self.assertEqual(r.returncode, 0 if P.template_status()[0] == "정상" else 1)

    @unittest.skipUnless(P.template_status()[0] == "정상", "data/template.xml 미준비")
    def test_demo_numbers(self):
        r = self.run_start("--demo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("기준안 1차에너지(039): 99.945794", r.stdout)
        self.assertIn("86.301184", r.stdout)
        self.assertIn("성공 6개", r.stdout)

    def test_cmd_is_ascii_crlf(self):
        b = (HERE / "start.cmd").read_bytes()
        self.assertTrue(all(c < 128 for c in b))
        self.assertIn(b"\r\n", b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
