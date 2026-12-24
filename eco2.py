"""ECO2 순수 Python 독립 엔진 CLI (설치·원본 프로그램 불필요).

  python eco2.py run designs/seoul_office.json        # 설계 JSON(기준안+변경안) 계산·비교
  python eco2.py calc <DS입력.xml>                      # 단일 XML 계산 -> JSON 출력
"""
import argparse, datetime, json, re, sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from eco2py import build, report, __version__
from eco2py.engine import calculate
from eco2py.demand import Unsupported
from eco2py import metrics

LIGHT_IN = ["실깊이", "실너비", "천장고", "작업면높이", "조명방식", "인공광원", "보수율", "요구조도"]
# 보고서 지표(원본 Report_그래프/Report_pyonga 이식). 일반 1차에너지소요량(039)과 다른 값이다.
METRIC_COLS = [("등급용 1차소요량 합계 kWh/㎡", "pyonga", "일차에너지소요량합계"), ("등급 산정 숫자(1~10)", "pyonga", "등급"),
               ("에너지자립률 %", "자립률", "에너지자립률"), ("에너지자립률 offsite %", "자립률", "에너지자립률offsite")]


def metric_values(r):
    """보고서 지표 계산. 실패하면 (None, 사유). 값을 지어내지 않는다."""
    try:
        m = metrics.report_metrics(r)
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    ser = {"graph": {f"{g}|{t}": str(v) for (g, t), v in m["graph"].items()},
           "자립률": {k: (repr(v) if isinstance(v, float) else str(v)) for k, v in m["자립률"].items()},
           "pyonga": {k: str(v) for k, v in m["pyonga"].items()}}
    return ser, None

SLUG = re.compile(r"[^\w가-힣-]+")
# 한글 결과표 열: (제목, TReqUse 코드) — 값은 M00(연간)
TABLE_COLS = [("요구량 kWh/㎡", "002"), ("소요량 kWh/㎡", "021"), ("1차에너지 kWh/㎡", "039"), ("CO2 kg/㎡", "080"),
              ("난방1차 kWh/㎡", "046"), ("냉방1차", "054"), ("급탕1차", "061"), ("조명1차", "064"), ("환기1차", "067"),
              ("태양광 kWh", "068"), ("풍력 kWh", "069"), ("태양열 kWh", "071"), ("지열 kWh", "072")]


def korean_table(names, results, base, errors):
    """설계안별 한글 표(마크다운 문자열). 실패안은 값 대신 사유."""
    head = ["설계안"] + [t for t, _ in TABLE_COLS] + ["1차 절감률 %"]
    L = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    b = results.get(base)
    for n in names:
        t = results.get(n)
        if t is None:
            L.append(f"| {n} | 계산 실패: {errors.get(n, '')[:120]} |"); continue
        v = [t[c]["values"]["M00"] if t[c]["values"] else None for _, c in TABLE_COLS]
        red = ""
        if b is not None and n != base and b["039"]["values"]["M00"] > 0:
            red = f"{float((b['039']['values']['M00'] - t['039']['values']['M00']) / b['039']['values']['M00'] * 100):.2f}"
        L.append("| " + " | ".join([n] + ["" if x is None else f"{float(x):,.2f}" for x in v] + [red]) + " |")
    return "\n".join(L)


def new_dir(base, name):
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    d = Path(base) / f"{stamp}_{SLUG.sub('_', name).strip('_') or 'run'}"
    i = 1
    while d.exists():
        d = Path(base) / f"{stamp}_{SLUG.sub('_', name).strip('_')}_{i}"; i += 1
    d.mkdir(parents=True)
    return d


def safe_calc(xml):
    try:
        r = calculate(xml)
        return r, None
    except Unsupported as e:
        return None, f"미지원: {e}"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def cmd_run(spec_path, out_base):
    spec = build.load_json(spec_path)
    template = (ROOT / spec.get("template", "data/template.xml")).resolve()
    run_dir = new_dir(out_base or ROOT / "results", spec.get("name", Path(spec_path).stem))
    designs = [{"name": spec.get("base_name", "기준안"), "changes": {}, "is_base": True}] + [dict(v, is_base=False) for v in spec.get("variants", [])]
    summary = {"engine": f"eco2py {__version__} (순수 Python)", "spec": str(spec_path), "designs": []}
    results = {}
    for i, d in enumerate(designs):
        dd = run_dir / f"{i:02}_{SLUG.sub('_', d['name'])}"
        dd.mkdir()
        rec = {"name": d["name"], "is_base": d["is_base"], "ok": False, "errors": []}
        try:
            cfg, hist = build.apply_changes(spec["base"], d.get("changes"))
            rec["changes"] = hist
            z = cfg.get("zone", {})
            if (z.get("조명부하산출방법") or "") == "계산치" and all(k in z for k in LIGHT_IN):
                lc = metrics.lighting_calc({k: str(v) for k, v in z.items()})     # 원본 존 입력폼 산출식(실치수 → 계산치)
                cfg["zone"].update(lc); rec["lighting_calc"] = lc
            build.build_xml(cfg, template, dd / "input.xml")
            r, err = safe_calc(dd / "input.xml")
            if err:
                rec["errors"].append(err)
            else:
                rec["ok"] = True; results[d["name"]] = r["treq"]; rec["warnings"] = r["warnings"]
                (dd / "result.json").write_text(json.dumps(report.treq_to_json(r["treq"]), ensure_ascii=False, indent=1), encoding="utf-8")
                rec["annual"] = {c: report.fmt(r["treq"][c]["values"]["M00"]) for c in report.KEY}
                rec["usage_wf"] = {k: str(v) for k, v in r.get("usage_wf", {}).items()}
                rec["unsupported_extras"] = r.get("unsupported_extras", {})
                rec["report_metrics"], rec["report_metrics_error"] = metric_values(r)
        except Exception as e:
            rec["errors"].append(f"{type(e).__name__}: {e}")
        summary["designs"].append(rec)
        print(f"[{'OK' if rec['ok'] else 'FAIL'}] {d['name']}" + ("" if rec["ok"] else f" -> {rec['errors']}"))
    base = designs[0]["name"]
    long_rows, cmp_rows, ann = [], [], []
    for name, t in results.items():
        for c, r in t.items():
            for m in report.MONTHS:
                v = None if r["values"] is None else r["values"][m]
                long_rows.append([name, c, r["grp"], r["desc"], r["unit"], m, report.fmt(v), "미지원" if r["values"] is None else ("0" if v == 0 else "값")])
    b = results.get(base)
    for rec in summary["designs"]:
        t = results.get(rec["name"])
        vals = [report.fmt(t[c]["values"]["M00"]) if t else "" for c in report.KEY]
        red = ""
        if t and b and not rec["is_base"]:
            for c, r in t.items():
                for m in report.MONTHS:
                    bv, av = b[c]["values"][m], r["values"][m]
                    diff = av - bv
                    pct = diff / bv * 100 if bv > 0 else None
                    cmp_rows.append([rec["name"], c, r["desc"], r["unit"], m, report.fmt(bv), report.fmt(av), report.fmt(diff), report.fmt(pct)])
            b39 = b["039"]["values"]["M00"]
            if b39 > 0:
                red = report.fmt((b39 - t["039"]["values"]["M00"]) / b39 * 100)
                rec["primary_saving_pct"] = red
        rm = rec.get("report_metrics") or {}
        mvals = [rm.get(sec, {}).get(k, "") for _, sec, k in METRIC_COLS] if rec["ok"] else ["" for _ in METRIC_COLS]
        ann.append([rec["name"], "기준안" if rec["is_base"] else "변경안", "성공" if rec["ok"] else "실패(비교 제외)"] + vals + [red] + mvals + [rec.get("report_metrics_error") or "",
                   "; ".join(f"{h['path']}: {h['before']}→{h['after']}" for h in rec.get("changes", [])), " / ".join(rec["errors"])])
    report.write_csv(run_dir / "results_long.csv", ["design", "code", "grp", "desc", "unit", "month", "value", "status"], long_rows)
    report.write_csv(run_dir / "comparison.csv", ["design", "code", "desc", "unit", "month", "base", "alt", "diff", "diff_pct"], cmp_rows)
    report.write_csv(run_dir / "연간비교.csv", ["설계안", "구분", "계산상태"] + [f"{n}(일반 {c})" for c, n in report.KEY.items()] +
                     ["1차에너지소요량(039) 기준 대비 감소율 [%] (절감 양수)"] + [f"[보고서] {t}" for t, _, _ in METRIC_COLS] +
                     ["보고서 지표 오류", "변경내용", "오류"], ann)
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    names = [r["name"] for r in summary["designs"]]
    errs = {r["name"]: " / ".join(r["errors"]) for r in summary["designs"]}
    tbl = korean_table(names, results, base, errs)
    mt = ["| 설계안 | " + " | ".join(t for t, _, _ in METRIC_COLS) + " | 비고 |", "|" + "---|" * (len(METRIC_COLS) + 2)]
    for rec in summary["designs"]:
        rm = rec.get("report_metrics")
        if not rec["ok"] or rm is None:
            mt.append(f"| {rec['name']} | " + " | ".join("" for _ in METRIC_COLS) + f" | 산출 안 함: {(rec.get('report_metrics_error') or ' / '.join(rec['errors']))[:100]} |"); continue
        cells = []
        for _, sec, k in METRIC_COLS:
            v = rm[sec][k]
            cells.append(f"{float(v):,.2f}" if sec == "자립률" or k == "일차에너지소요량합계" else v)
        mt.append(f"| {rec['name']} | " + " | ".join(cells) + " | |")
    tbl += ("\n\n## 보고서 지표 (원본 보고서 계산식 이식, 일반 1차에너지와 별개)\n\n" + "\n".join(mt) +
            "\n\n- 등급용 1차소요량 합계: 보고서 '일차에너지소요량합계'(등급용 WF·계수 적용). 위 표의 1차에너지(039)와 다른 값\n"
            "- 등급 산정 숫자: 원본 Pub.평가결과등급의 1~10 숫자 그대로. 인증 등급 표기(1+++ 등)로의 대응은 확인하지 못해 표시하지 않음")
    (run_dir / "결과표.md").write_text(f"# {spec.get('name', '')} 결과표 (eco2py {__version__}, 연간 M00)\n\n" + tbl +
                                    "\n\n- 1차 절감률 = (기준안 039 - 설계안 039) / 기준안 039 × 100, 양수가 절감\n", encoding="utf-8")
    print(f"{'설계안':<22}{'요구량':>9}{'소요량':>9}{'1차에너지':>10}{'CO2':>8}{'1차절감%':>9}")
    for row in ann:
        if row[2] != "성공":
            print(f"{row[0]:<22} 실패: {row[-1][:80]}"); continue
        print(f"{row[0]:<22}" + "".join(f"{float(x):>9.2f}" for x in row[3:7]) + (f"{float(row[7]):>9.2f}" if row[7] else ""))
    print(f"(단위 kWh/㎡·년, CO2 kg/㎡·년) 상세 한글표: {run_dir / '결과표.md'}")
    print(f"출력: {run_dir}")
    return 0 if results else 1


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="eco2py_cli", description="ECO2 순수 Python 독립 계산")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("spec"); r.add_argument("--out")
    c = sub.add_parser("calc"); c.add_argument("xml")
    lt = sub.add_parser("light", help="조명 계산치 산출: 실깊이=.. 실너비=.. 천장고=.. 작업면높이=.. 조명방식=직접|간접 인공광원=형광등.. 보수율=.. 요구조도=..")
    lt.add_argument("kv", nargs="+")
    a = p.parse_args(argv)
    if a.cmd == "run":
        return cmd_run(a.spec, a.out)
    if a.cmd == "light":
        z = dict(x.split("=", 1) for x in a.kv)
        miss = [k for k in LIGHT_IN if k not in z]
        if miss:
            print("누락 입력:", ", ".join(miss)); return 1
        try:
            print(json.dumps(metrics.lighting_calc(dict(z, 조명부하산출방법="계산치")), ensure_ascii=False, indent=1)); return 0
        except metrics.ReportError as e:
            print("산출 불가:", e); return 1
    if a.cmd == "calc":
        res, err = safe_calc(a.xml)
        if err:
            print(err); return 1
        out = report.treq_to_json(res["treq"])
        mv, merr = metric_values(res)
        print(json.dumps({"treq": out, "report_metrics": mv, "report_metrics_error": merr, "warnings": res["warnings"]}, ensure_ascii=False, indent=1)); return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
