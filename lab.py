"""연구 입력 도구(VS Code 대화용). 해석은 에이전트, 이 명령은 결정론적 검증·일괄실행·정리만 한다.

  python lab.py check <lab입력.json>     # preflight만: 누락·오류 목록만 출력(통과 시 설계안 수)
  python lab.py run <lab입력.json>       # 검증 → 표준화 입력·변경내역 저장 → 순수 Python 엔진 실행 → lab_runs/<시각>_<이름>/
  python lab.py quick --base designs/seoul_office.json --set "지역=서울" \
        --var "외벽 U=0.24,0.18,0.15 W/㎡K" --var "조명부하=10,8 W/㎡" --plan 전조합 --name 이름 --request "사용자 원문"
  python lab.py items | regions <이름> | profiles      # 한글 항목·단위 / 기상지역 코드 / 실용도 프로필
"""
import argparse, datetime, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from eco2lab import LabError, core, items, tool


def load(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise LabError([f"입력 파일 없음: {p}"])
    except json.JSONDecodeError as e:
        raise LabError([f"JSON 형식 오류: {p}: {e}"])


def split_vals(s):
    """'0.24,0.18 W/㎡K' → ['0.24 W/㎡K', '0.18 W/㎡K'] (마지막 값의 단위를 단위 없는 숫자에만 공유)."""
    parts = [x.strip() for x in s.split(",") if x.strip()]
    m = items.NUM.match(parts[-1]) if parts else None
    unit = m.group(2) if m else ""
    return [p + (" " + unit if unit and re.fullmatch(r"[-+]?[\d.eE+-]+", p) else "") for p in parts]


def kv(s, flag):
    if "=" not in s:
        raise LabError([f"{flag} 형식: '항목=값' ({s!r})"])
    k, v = s.split("=", 1)
    return k.strip(), v.strip()


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="lab.py", description="ECO2 순수 Python 연구 입력 도구")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in ("check", "run"):
        s = sub.add_parser(c); s.add_argument("file")
        if c == "run":
            s.add_argument("--out")
    q = sub.add_parser("quick")
    q.add_argument("--base", required=True); q.add_argument("--name", required=True); q.add_argument("--request", required=True)
    q.add_argument("--set", action="append", default=[]); q.add_argument("--var", action="append", default=[])
    q.add_argument("--plan", choices=["전조합", "개별"], default="전조합"); q.add_argument("--max", type=int, default=30)
    q.add_argument("--note", action="append", default=[]); q.add_argument("--out"); q.add_argument("--check", action="store_true")
    sub.add_parser("items"); sub.add_parser("profiles")
    r = sub.add_parser("regions"); r.add_argument("name", nargs="?")
    a = p.parse_args(argv)
    try:
        if a.cmd == "items":
            for n, al, t, k in items.ITEMS:
                unit = items.KINDS[k][1] if isinstance(k, str) and k in items.KINDS else ("선택: " + ", ".join(tool.ref()["choices"][k[1]]) if isinstance(k, tuple) else k)
                print(f"- {n} [{unit}]" + (f" (별칭: {', '.join(al)})" if al else ""))
            print("- <방위>측 창 면적 / <방위>측 외벽 면적 [㎡]\n- DS 경로 직접: zone.<필드>, materials.<자재>.U, hvac.cooling.<필드>, surfaces.<번호>.<필드> (필드명은 eco2py/ds_fields.json 검사)\n- 다존: '항목@존코드'")
            return 0
        if a.cmd == "profiles":
            for c, n in tool.ref()["profiles"].items():
                print(c, n)
            return 0
        if a.cmd == "regions":
            for c, n in tool.ref()["regions"].items():
                if not a.name or a.name.replace(" ", "") in n.replace(" ", ""):
                    print(c, n)
            return 0
        if a.cmd == "quick":
            spec = {"이름": a.name, "모드": "기준안변경", "요청원문": a.request, "기준안": a.base, "해석": a.note or ["quick 명령으로 입력"],
                    "기준안수정": dict(kv(s, "--set") for s in a.set),
                    "실험": {"방식": a.plan, "변수": {k: split_vals(v) for k, v in (kv(s, "--var") for s in a.var)}, "최대설계안수": a.max}}
            if a.check:
                pf = core.preflight(spec); print(f"통과: 기준안 + 설계안 {len(pf['designs'])}개")
                for w in pf["ctx"].warnings:
                    print(f"  경고: {w}")
                return 0
            d = ROOT / "lab_inputs"; d.mkdir(exist_ok=True)
            f = d / f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{core.SLUG.sub('_', a.name)}.json"
            f.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"표준 입력 저장: {f}")
            rd, code = core.run(spec, f, a.out, argv)
        elif a.cmd == "check":
            pf = core.preflight(load(a.file), Path(a.file).parent)
            print(f"통과: 기준안 + 설계안 {len(pf['designs'])}개" + (f", 제외 {len(pf['excluded'])}개" if pf["excluded"] else ""))
            for n, why in pf["excluded"]:
                print(f"  제외 {n}: {why}")
            for w in pf["ctx"].warnings:
                print(f"  경고: {w}")
            return 0
        else:
            rd, code = core.run(load(a.file), a.file, a.out, argv)
        print((rd / "결과요약.md").read_text(encoding="utf-8") if (rd / "결과요약.md").exists() else "")
        print(f"결과 폴더: {rd}")
        return 0 if code == 0 else 1
    except LabError as e:
        print("입력 거부 — 아래 누락·오류를 사용자에게 한 번에 확인하세요(값을 임의로 채우지 않음):")
        for x in e.problems:
            print(f"  - {x}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
