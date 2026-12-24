"""출력·대조 도구 (표준 라이브러리만). 원본 결과는 '대조'에만 쓰며 계산에 쓰지 않는다."""
import csv, json
import xml.etree.ElementTree as ET
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path

NR = "{http://tempuri.org/DSR.xsd}"
MONTHS = [f"M{i:02}" for i in range(13)]
KEY = {"002": "단위면적당 에너지요구량", "021": "단위면적당 에너지소요량", "039": "단위면적당 1차에너지소요량", "080": "단위면적당 CO2배출량"}
SAME, NEAR, DIFF, UNSUP, NOORIG = "동일", "근사", "불일치", "미지원", "원본없음"
Q6 = Decimal("0.000001")


def fmt(v):
    return "" if v is None else format(v, "f")


def parse_original(path):
    """원본 DSR XML의 TReqUse -> {code: {desc, unit, values{M: Decimal|None}}} (대조 전용)."""
    out = {}
    for x in ET.parse(str(path)).getroot().findall(NR + "TReqUse"):
        vals = {}
        for m in MONTHS:
            t = x.findtext(NR + m)
            vals[m] = Decimal(t.strip()) if t is not None and t.strip() else None
        out[x.findtext(NR + "Code")] = {"desc": (x.findtext(NR + "Desc") or "").strip(), "unit": x.findtext(NR + "UNIT") or "", "values": vals}
    return out


def classify(py, orig):
    """Decimal 반올림(소수 6자리) 후 같으면 동일, 상대오차 1e-6 이하 근사, 그 외 불일치."""
    if orig is None:
        return NOORIG
    if py is None:
        return UNSUP
    if py.quantize(Q6, ROUND_HALF_EVEN) == orig.quantize(Q6, ROUND_HALF_EVEN):
        return SAME
    den = max(abs(orig), Decimal("1e-9"))
    return NEAR if abs(py - orig) / den <= Decimal("1e-6") else DIFF


def compare_rows(py_treq, orig_treq):
    rows = []
    for code, o in orig_treq.items():
        p = py_treq.get(code) if py_treq else None
        for m in MONTHS:
            ov = o["values"][m]
            pv = None if (p is None or p["values"] is None) else p["values"][m]
            st = classify(pv, ov)
            if p is not None and p["desc"] != o["desc"]:
                st = DIFF
            diff = None if (pv is None or ov is None) else pv - ov
            rows.append({"code": code, "desc": o["desc"], "unit": o["unit"], "month": m, "original": ov, "python": pv,
                         "diff": diff, "status": st})
    return rows


def write_csv(path, header, rows):
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)


def treq_to_json(treq):
    return {c: {"desc": r["desc"], "unit": r["unit"], "grp": r["grp"],
                "values": None if r["values"] is None else {m: fmt(v) for m, v in r["values"].items()}} for c, r in treq.items()}
