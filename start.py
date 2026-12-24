"""ECO2_Python 원클릭 실행기(초보자용). start.cmd 를 더블클릭하면 이 창이 열립니다.

창(버튼) 순서
  1) [파일 선택…] → [자료 준비]   : 공식 ZIP(또는 newx.tplx)으로 data/template.xml 을 한 번만 만듭니다.
     [공식 자료실 열기]             : 공식 ZIP을 받는 웹페이지를 브라우저로 엽니다(자동 다운로드 없음).
  2) [부산 예제 실행]               : python lab.py run lab_examples/05_부산_외벽U3x조명2.json
     [결과 폴더 열기]               : 방금 만든 결과 폴더를 탐색기로 엽니다.
     [사용 설명서]                  : guide.html 을 엽니다.

창 없이 쓰기(같은 기능)
  python start.py --prepare "받은 파일 경로"   # 자료 준비
  python start.py --demo                       # 부산 예제 실행 + 주요 숫자 출력
  python start.py --check                      # 준비 상태 점검
"""
import argparse, os, re, subprocess, sys, threading, webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import prepare_data as P  # noqa: E402

EXAMPLE = "lab_examples/05_부산_외벽U3x조명2.json"
GUIDE = ROOT / "guide.html"
FONT = "맑은 고딕"


# ---------------------------------------------------------------- 공통 기능(CLI·창 공용)
def check():
    """(준비됐는지, 한국어 줄 목록)."""
    lines, ok = [], True
    v = sys.version_info
    if v >= (3, 10):
        lines.append(f"[정상] Python {v.major}.{v.minor}.{v.micro}")
    else:
        lines.append(f"[문제] Python {v.major}.{v.minor} — 3.10 이상이 필요합니다."); ok = False
    st, msg = P.template_status()
    lines.append(("[정상] " if st == "정상" else "[문제] ") + msg); ok &= st == "정상"
    for rel in ("lab.py", "eco2.py", EXAMPLE, "designs/busan_office.json"):
        if (ROOT / rel).is_file():
            lines.append(f"[정상] {rel}")
        else:
            lines.append(f"[문제] {rel} 파일이 없습니다(압축을 다시 풀어 보세요)."); ok = False
    lines.append("[정상] 사용 설명서 guide.html" if GUIDE.is_file() else "[참고] guide.html 이 아직 없습니다.")
    return ok, lines


def parse_summary(md):
    """결과요약.md 첫 표에서 (설계안, 상태, 일반 1차(039), 절감률) 목록."""
    rows, head = [], None
    for ln in md.splitlines():
        if not ln.startswith("|"):
            if head:
                break
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if head is None:
            head = cells; continue
        if set("".join(cells)) <= set("-: "):
            continue
        d = dict(zip(head, cells))
        rows.append((d.get("설계안", ""), d.get("상태", ""), d.get("일반 1차(039)", ""), d.get("1차 절감률 %", "")))
    return rows


def explain(rows):
    """주요 숫자를 일반인이 읽기 쉬운 한국어로."""
    ok = [r for r in rows if r[1] == "성공"]
    out = [f"설계안 {len(rows)}개 계산, 성공 {len(ok)}개 (단위: kWh/㎡·년, 낮을수록 에너지를 덜 씀)"]
    num = lambda s: float(s.replace(",", ""))
    base = next((r for r in ok if r[0] == "기준안"), None)
    if base:
        out.append(f"■ 기준안 1차에너지(039): {base[2]}")
    if ok:
        best = min(ok, key=lambda r: num(r[2]))
        out.append(f"■ 가장 낮은 안: {best[0]} → {best[2]}" + (f" (기준 대비 {best[3]}% 절감)" if best[3] not in ("", "-") else ""))
        out.append("낮은 순서:")
        for i, r in enumerate(sorted(ok, key=lambda r: num(r[2])), 1):
            out.append(f"  {i}. {r[0]:<24} {r[2]}" + (f"  (절감 {r[3]}%)" if r[3] not in ("", "-") else ""))
    for r in rows:
        if r[1] != "성공":
            out.append(f"[실패] {r[0]}: {r[1]} — 결과 폴더의 오류.md 를 보세요.")
    return out


def demo(log=print):
    """부산 예제 실행 → (성공여부, 결과 폴더 Path 또는 None)."""
    ok, lines = check()
    if not ok:
        for x in lines:
            if x.startswith("[문제]"):
                log(x)
        return False, None
    log(f"부산 예제 계산 중… (보통 10초 안팎)\n  python lab.py run {EXAMPLE}")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    r = subprocess.run([sys.executable, "lab.py", "run", EXAMPLE], cwd=ROOT, env=env, capture_output=True,
                       encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    m = re.search(r"^결과 폴더: (.+)$", r.stdout, re.M)
    rd = Path(m.group(1).strip()) if m else None
    if not rd or not (rd / "결과요약.md").is_file():
        log("계산 실패. 아래 메시지를 확인하세요."); log((r.stdout + r.stderr)[-2000:])
        return False, None
    for x in explain(parse_summary((rd / "결과요약.md").read_text(encoding="utf-8"))):
        log(x)
    log(f"결과 폴더: {rd}\n  (결과요약.md 에 표 전체·월별 값이 있습니다)")
    return r.returncode == 0, rd


def open_path(p):
    if os.name == "nt":
        os.startfile(str(p))  # noqa
    else:
        webbrowser.open(Path(p).as_uri())


# ---------------------------------------------------------------- 창(tkinter)
def gui():
    import queue, tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext
    w = tk.Tk(); w.title("ECO2_Python 실행기"); w.geometry("900x720")
    big, mid = (FONT, 16, "bold"), (FONT, 13)
    q, state = queue.Queue(), {"rd": None, "busy": False}

    def log(s):
        q.put(str(s))

    def pump():
        while not q.empty():
            box.insert("end", q.get() + "\n"); box.see("end")
        w.after(150, pump)

    def refresh():
        st, msg = P.template_status()
        status.config(text=("✔ " if st == "정상" else "● ") + msg, fg="#1a7f37" if st == "정상" else "#b35900")

    def work(fn):
        if state["busy"]:
            messagebox.showinfo("잠시만요", "이전 작업이 끝날 때까지 기다려 주세요."); return
        state["busy"] = True

        def run():
            try:
                fn()
            except Exception as e:  # 창이 죽지 않게
                log(f"오류: {e}")
            finally:
                state["busy"] = False; w.after(0, refresh)
        threading.Thread(target=run, daemon=True).start()

    def pick():
        f = filedialog.askopenfilename(title="공식 ZIP 또는 newx.tplx 선택",
                                       filetypes=[("공식 자료", "*.zip *.tplx"), ("모든 파일", "*.*")])
        if f:
            path.set(f)

    def do_prepare():
        src = path.get().strip()
        if not src:
            messagebox.showinfo("파일 필요", "[파일 선택…] 으로 공식 ZIP 을 먼저 고르세요."); return

        def f():
            log("─ 자료 준비 시작 ─")
            try:
                log(P.prepare(src, log))
            except Exception as e:
                log(f"준비 실패: {e}" if isinstance(e, P.PrepareError) else f"준비 실패: 파일을 읽는 중 문제가 생겼습니다({type(e).__name__}).")
        work(f)

    def do_demo():
        def f():
            log("─ 부산 예제 실행 ─"); state["rd"] = demo(log)[1]
        work(f)

    def do_open():
        if state["rd"] and state["rd"].exists():
            open_path(state["rd"])
        elif (ROOT / "lab_runs").is_dir():
            open_path(ROOT / "lab_runs")
        else:
            messagebox.showinfo("결과 없음", "먼저 [부산 예제 실행] 을 누르세요.")

    def do_guide():
        if GUIDE.is_file():
            webbrowser.open(GUIDE.as_uri())
        else:
            messagebox.showinfo("설명서 없음", "guide.html 이 이 폴더에 없습니다.")

    def btn(parent, text, cmd):
        return tk.Button(parent, text=text, command=cmd, font=mid, padx=12, pady=6)

    tk.Label(w, text="ECO2_Python 건물 에너지 계산 실행기", font=(FONT, 20, "bold")).pack(pady=(14, 4))
    status = tk.Label(w, font=mid, wraplength=860, justify="left"); status.pack(pady=4)

    f1 = tk.LabelFrame(w, text=" 1단계: 자료 준비 (처음 한 번만) ", font=big, padx=10, pady=8); f1.pack(fill="x", padx=14, pady=6)
    tk.Label(f1, text="공식 자료실에서 받은 Setup_ECO2_2025V1_20170122_1014.zip 을 고르세요.", font=mid).pack(anchor="w")
    path = tk.StringVar(value=str(P.suggest_input() or ""))
    tk.Entry(f1, textvariable=path, font=mid).pack(fill="x", pady=4)
    r1 = tk.Frame(f1); r1.pack(anchor="w")
    btn(r1, "파일 선택…", pick).pack(side="left", padx=4)
    btn(r1, "자료 준비", do_prepare).pack(side="left", padx=4)
    btn(r1, "공식 자료실 열기", lambda: webbrowser.open(P.OFFICIAL_PAGE)).pack(side="left", padx=4)

    f2 = tk.LabelFrame(w, text=" 2단계: 계산해 보기 ", font=big, padx=10, pady=8); f2.pack(fill="x", padx=14, pady=6)
    r2 = tk.Frame(f2); r2.pack(anchor="w")
    btn(r2, "부산 예제 실행", do_demo).pack(side="left", padx=4)
    btn(r2, "결과 폴더 열기", do_open).pack(side="left", padx=4)
    btn(r2, "사용 설명서", do_guide).pack(side="left", padx=4)

    box = scrolledtext.ScrolledText(w, font=(FONT, 12), height=14); box.pack(fill="both", expand=True, padx=14, pady=(6, 14))
    refresh()
    if path.get() and P.template_status()[0] == "없음":
        log("다운로드 폴더에서 공식 ZIP 을 찾았습니다. [자료 준비] 를 누르세요.")
    pump(); w.mainloop()
    return 0


# ---------------------------------------------------------------- 진입점
def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    p = argparse.ArgumentParser(prog="start.py", description="ECO2_Python 원클릭 실행기(옵션 없으면 창을 엽니다)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--prepare", metavar="파일", help="공식 ZIP 또는 newx.tplx 로 data/template.xml 준비")
    g.add_argument("--demo", action="store_true", help="부산 예제 실행 후 주요 숫자 출력")
    g.add_argument("--check", action="store_true", help="준비 상태 점검")
    a = p.parse_args(argv)
    if sys.version_info < (3, 10):
        print("Python 3.10 이상이 필요합니다."); return 1
    if a.prepare:
        return P.main([a.prepare])
    if a.demo:
        return 0 if demo()[0] else 1
    if a.check:
        ok, lines = check(); print("\n".join(lines)); print("준비 완료" if ok else "준비 필요"); return 0 if ok else 1
    return gui()


if __name__ == "__main__":
    sys.exit(main())
