"""공식 ECO2 설치 자료에서 data/template.xml 을 '딱 한 번' 만들어 주는 준비 도구.

저장소에는 template.xml 원본을 넣지 않습니다. 사용자가 공식 자료실에서 직접 받은
아래 둘 중 하나를 주면, 이 컴퓨터 안에서만 template.xml 을 만듭니다.
  1) 공식 설치 압축파일  Setup_ECO2_2025V1_20170122_1014.zip
  2) 그 안의 템플릿 파일  newx.tplx

안전 규칙(초보자용 요약)
- 인터넷에 접속하지 않습니다. 설치 프로그램(exe/msi)을 실행하지 않습니다.
- 파일마다 SHA256(지문)을 확인해, 공식 파일과 1바이트라도 다르면 거절합니다.
- 이미 data/template.xml 이 있으면 덮어쓰지 않습니다.
- 임시 파일은 시스템 임시 폴더에 만들고 끝나면 지웁니다.

사용법:  python prepare_data.py "받은 파일 경로"
"""
import ctypes, hashlib, os, shutil, struct, subprocess, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "data" / "template.xml"

ZIP_NAME = "Setup_ECO2_2025V1_20170122_1014.zip"
ZIP_SHA = "94BAB127B0C2FAEF05A519663C54E06C41CCA81CA400B92D9774F959C8F856C5"
MSI_ENTRY = "Setup1.msi"          # ZIP 안에서 읽는 유일한 항목(고정)
MSI_SIZE = 12839936
CAB_MEMBER = "_07D51BCFDF214D65A414243F193AD0A9"   # CAB 안의 newx.tplx
TPLX_SHA = "52DC2329F49F99DE41ABD9B54337C7868969F25BA11EE2C97042E8EDE570DDE7"
XML_SHA = "36899DAE931CA68C0C020F90A267D7D16F36A3D1E5E6840244D360CAC708BA4C"
OFFICIAL_PAGE = "https://zeb.energy.or.kr/BC/BC04/BC04_02_001_view.do?no=101&type=1"
MAX_INPUT = 200 * 1024 * 1024     # 이보다 큰 파일은 공식 자료가 아님


class PrepareError(Exception):
    """사용자에게 그대로 보여 줄 한국어 오류."""


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest().upper()


def template_status():
    """('없음'|'정상'|'손상', 설명)."""
    if not TARGET.exists():
        return "없음", "data/template.xml 이 아직 없습니다. 공식 자료로 '자료 준비'를 먼저 하세요."
    if sha256_file(TARGET) == XML_SHA:
        return "정상", "data/template.xml 준비 완료(지문 확인됨)."
    return "손상", ("data/template.xml 이 공식 결과와 다릅니다(손상 또는 다른 파일). "
                   "이 파일을 다른 곳으로 옮긴 뒤 다시 준비하세요(자동으로 지우지 않습니다).")


def suggest_input():
    """다운로드 폴더에 공식 ZIP이 있으면 그 경로를 돌려준다(없으면 None)."""
    for d in (Path.home() / "Downloads", Path.home() / "다운로드"):
        p = d / ZIP_NAME
        if p.is_file():
            return p
    return None


# ---------------------------------------------------------------- MiniLZO1X
def lzo1x_decompress(src, out_len):
    """표준 LZO1X 형식 해제(공개된 형식 설명을 바탕으로 독립 구현). 범위를 벗어나면 PrepareError."""
    def bad(msg="압축 자료가 손상되었습니다"):
        raise PrepareError(f"tplx 해제 실패: {msg}")

    n = len(src); out = bytearray(); ip = 0; state = 0

    def lit(cnt):
        nonlocal ip
        if ip + cnt > n or len(out) + cnt > out_len:
            bad()
        out.extend(src[ip:ip + cnt]); ip += cnt

    def copy(dist, length):
        start = len(out) - dist
        if start < 0 or length <= 0 or len(out) + length > out_len:
            bad()
        if dist >= length:
            out.extend(out[start:start + length])
        else:                      # 겹치는 복사: 패턴 반복
            pat = out[start:]
            out.extend((pat * (length // dist + 1))[:length])

    def run(t, base):
        nonlocal ip
        if t == 0:
            while True:
                if ip >= n:
                    bad()
                b = src[ip]; ip += 1
                if b:
                    return base + t + b
                t += 255
        return t

    if n == 0:
        bad()
    if src[0] > 17:
        t = src[0] - 17; ip = 1
        lit(t); state = t if t < 4 else 4
    while True:
        if ip >= n:
            bad("끝 표시가 없습니다")
        t = src[ip]; ip += 1
        if t < 16:
            if state == 0:
                t = run(t, 15) + 3 if t == 0 else t + 3
                lit(t); state = 4
                continue
            if ip >= n:
                bad()
            if state < 4:
                copy(1 + (t >> 2) + (src[ip] << 2), 2)
            else:
                copy(1 + 0x800 + (t >> 2) + (src[ip] << 2), 3)
            ip += 1; state = t & 3; lit(state)
            continue
        if t >= 64:
            if ip >= n:
                bad()
            dist = 1 + ((t >> 2) & 7) + (src[ip] << 3); ip += 1
            length = (t >> 5) + 1; nxt = t & 3
        elif t >= 32:
            length = (run(0, 31) if t & 31 == 0 else t & 31) + 2
            if ip + 2 > n:
                bad()
            v = src[ip] | (src[ip + 1] << 8); ip += 2
            dist = 1 + (v >> 2); nxt = v & 3
        else:
            length = (run(0, 7) if t & 7 == 0 else t & 7) + 2
            if ip + 2 > n:
                bad()
            v = src[ip] | (src[ip + 1] << 8); ip += 2
            dist = ((t & 8) << 11) + (v >> 2); nxt = v & 3
            if dist == 0:          # 스트림 끝
                if length != 3 or ip != n or len(out) != out_len:
                    bad("길이가 맞지 않습니다")
                return bytes(out)
            dist += 0x4000
        copy(dist, length); state = nxt; lit(nxt)


def xml_from_tplx_bytes(raw):
    """tplx = little-endian uint32 원래 길이 + LZO1X 압축. 평문에서 '<DS ' ~ '</DS>' 를 원문 바이트 그대로."""
    if hashlib.sha256(raw).hexdigest().upper() != TPLX_SHA:
        raise PrepareError("newx.tplx 지문(SHA256)이 공식 파일과 다릅니다. 손상되었거나 다른 파일입니다.")
    if len(raw) < 8:
        raise PrepareError("newx.tplx 가 너무 짧습니다.")
    (size,) = struct.unpack("<I", raw[:4])
    if not 0 < size <= 512 * 1024 * 1024:
        raise PrepareError("newx.tplx 머리 정보(길이)가 비정상입니다.")
    plain = lzo1x_decompress(raw[4:], size)
    a = plain.find(b"<DS "); b = plain.find(b"</DS>", a + 1)
    if a < 0 or b < 0:
        raise PrepareError("해제한 자료에서 <DS ...> 영역을 찾지 못했습니다.")
    xml = plain[a:b + len(b"</DS>")]
    xml.decode("utf-8")            # UTF-8 이 아니면 UnicodeDecodeError
    if hashlib.sha256(xml).hexdigest().upper() != XML_SHA:
        raise PrepareError("만든 template.xml 지문이 기대값과 다릅니다. 저장하지 않았습니다.")
    return xml


# ---------------------------------------------------------------- MSI(읽기 전용) / CAB
def _msi_api():
    if os.name != "nt":
        raise PrepareError("ZIP 준비는 Windows 에서만 됩니다(Windows 기본 msi.dll 사용). newx.tplx 를 직접 주면 다른 OS 도 됩니다.")
    from ctypes import wintypes as W
    m = ctypes.WinDLL("msi.dll")
    H = W.ULONG
    for name, args in (("MsiOpenDatabaseW", [W.LPCWSTR, W.LPCWSTR, ctypes.POINTER(H)]),
                       ("MsiDatabaseOpenViewW", [H, W.LPCWSTR, ctypes.POINTER(H)]),
                       ("MsiViewExecute", [H, H]), ("MsiViewFetch", [H, ctypes.POINTER(H)]),
                       ("MsiRecordGetStringW", [H, W.UINT, W.LPWSTR, ctypes.POINTER(W.DWORD)]),
                       ("MsiRecordDataSize", [H, W.UINT]),
                       ("MsiRecordReadStream", [H, W.UINT, ctypes.c_char_p, ctypes.POINTER(W.DWORD)]),
                       ("MsiCloseHandle", [H])):
        f = getattr(m, name); f.argtypes = args; f.restype = W.UINT
    return m, H, W


def cab_from_msi(msi_path, cab_out):
    """MSI 를 읽기 전용으로 열어 _Streams 중 유일한 대형(1MB 이상) MSCF cabinet 을 파일로 저장."""
    m, H, W = _msi_api()
    db, view = H(), H()
    # 두 번째 인자 0 = MSIDBOPEN_READONLY
    if m.MsiOpenDatabaseW(str(msi_path), ctypes.cast(0, W.LPCWSTR), ctypes.byref(db)):
        raise PrepareError("Setup1.msi 를 읽기 전용으로 열지 못했습니다.")
    found = []
    try:
        if m.MsiDatabaseOpenViewW(db, "SELECT `Name`, `Data` FROM `_Streams`", ctypes.byref(view)) or m.MsiViewExecute(view, 0):
            raise PrepareError("Setup1.msi 의 _Streams 표를 읽지 못했습니다.")
        while True:
            rec = H()
            if m.MsiViewFetch(view, ctypes.byref(rec)):
                break
            try:
                size = m.MsiRecordDataSize(rec, 2)
                if size < 1024 * 1024:
                    continue
                found.append(size)
                if len(found) > 1:
                    raise PrepareError("Setup1.msi 안에 대형 자료가 여러 개입니다(공식 파일 구조와 다름).")
                buf = ctypes.create_string_buffer(1 << 20); total = 0
                with open(cab_out, "xb") as f:
                    while True:
                        cnt = W.DWORD(len(buf))
                        if m.MsiRecordReadStream(rec, 2, buf, ctypes.byref(cnt)):
                            raise PrepareError("Setup1.msi 자료 읽기 실패.")
                        if not cnt.value:
                            break
                        f.write(buf.raw[:cnt.value]); total += cnt.value
                if total != size:
                    raise PrepareError("Setup1.msi 자료 길이가 맞지 않습니다.")
            finally:
                m.MsiCloseHandle(rec)
    finally:
        if view:
            m.MsiCloseHandle(view)
        m.MsiCloseHandle(db)
    if len(found) != 1:
        raise PrepareError("Setup1.msi 에서 cabinet 자료를 찾지 못했습니다.")
    with open(cab_out, "rb") as f:
        if f.read(4) != b"MSCF":
            raise PrepareError("Setup1.msi 의 대형 자료가 cabinet(MSCF) 형식이 아닙니다.")


def tplx_from_cab(cab, outdir):
    """Windows 기본 expand.exe 로 CAB 에서 대상 1개만 꺼낸다."""
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "expand.exe"
    if not exe.is_file():
        raise PrepareError("Windows 기본 expand.exe 를 찾지 못했습니다.")
    r = subprocess.run([str(exe), str(cab), f"-F:{CAB_MEMBER}", str(outdir)], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=300)
    got = [p for p in Path(outdir).iterdir() if p.name.lower() == CAB_MEMBER.lower()]
    if r.returncode != 0 or len(got) != 1:
        raise PrepareError("cabinet 에서 newx.tplx 를 꺼내지 못했습니다.")
    return got[0].read_bytes()


def tplx_from_zip(zip_path, log):
    log("1/4 ZIP 지문(SHA256) 확인 중… (수 초 걸립니다)")
    if sha256_file(zip_path) != ZIP_SHA:
        raise PrepareError("ZIP 지문(SHA256)이 공식 파일과 다릅니다. 손상되었거나 다른 파일입니다. 공식 자료실에서 다시 받으세요.")
    with tempfile.TemporaryDirectory(prefix="eco2_prepare_") as td:
        td = Path(td)
        log("2/4 ZIP 안의 Setup1.msi 만 임시 폴더로 꺼내는 중…")
        with zipfile.ZipFile(zip_path) as z:
            info = z.getinfo(MSI_ENTRY)
            if info.file_size != MSI_SIZE:
                raise PrepareError("ZIP 안 Setup1.msi 크기가 공식 파일과 다릅니다.")
            msi = td / "Setup1.msi"
            with z.open(info) as s, open(msi, "xb") as d:
                shutil.copyfileobj(s, d)   # zipfile 이 CRC 도 확인
        log("3/4 Setup1.msi 를 읽기 전용으로 열어 cabinet 꺼내는 중…")
        cab = td / "data.cab"; cab_from_msi(msi, cab)
        out = td / "out"; out.mkdir()
        return tplx_from_cab(cab, out)


def prepare(src, log=print):
    """입력(공식 ZIP 또는 newx.tplx)에서 data/template.xml 생성. 성공 메시지를 돌려준다."""
    st, msg = template_status()
    if st == "정상":
        return "이미 " + msg
    if st == "손상":
        raise PrepareError(msg)
    src = Path(str(src).strip().strip('"'))
    if not src.is_file():
        raise PrepareError(f"파일을 찾지 못했습니다: {src.name or src}")
    size = src.stat().st_size
    if size > MAX_INPUT:
        raise PrepareError("파일이 너무 큽니다. 공식 ZIP 또는 newx.tplx 를 고르세요.")
    with open(src, "rb") as f:
        head = f.read(4)
    if head == b"PK\x03\x04":
        raw = tplx_from_zip(src, log)
    else:
        log("1/4 tplx 파일로 보고 지문 확인 중…")
        raw = src.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != TPLX_SHA:
            raise PrepareError("공식 ZIP 도 공식 newx.tplx 도 아닙니다(지문 불일치). 공식 자료실에서 받은 파일을 고르세요.")
    log("4/4 newx.tplx 지문 확인 → 압축 해제 → template.xml 지문 확인 중…")
    xml = xml_from_tplx_bytes(raw)
    TARGET.parent.mkdir(exist_ok=True)
    tmp = TARGET.with_name(f".template.xml.{os.getpid()}.tmp")
    try:
        with open(tmp, "xb") as f:
            f.write(xml)
        if sha256_file(tmp) != XML_SHA:
            raise PrepareError("저장한 파일 확인 실패(디스크 문제일 수 있음).")
        try:
            os.link(tmp, TARGET)       # 대상이 이미 있으면 실패 → 덮어쓰지 않음
        except FileExistsError:
            raise PrepareError("그 사이 data/template.xml 이 생겼습니다. 덮어쓰지 않았습니다.")
        except OSError:
            if TARGET.exists():
                raise PrepareError("data/template.xml 이 이미 있어 덮어쓰지 않았습니다.")
            os.rename(tmp, TARGET)     # Windows 는 대상이 있으면 실패 → 덮어쓰지 않음
    finally:
        if tmp.exists():
            tmp.unlink()
    return "data/template.xml 준비 완료(공식 지문 확인됨). 이제 예제를 실행할 수 있습니다."


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__); return 2
    try:
        print(prepare(argv[0])); return 0
    except (PrepareError, KeyError, zipfile.BadZipFile, OSError, subprocess.TimeoutExpired) as e:
        print(f"준비 실패: {e}" if isinstance(e, PrepareError) else f"준비 실패: 파일을 읽는 중 문제가 생겼습니다({type(e).__name__}).")
        return 1


if __name__ == "__main__":
    sys.exit(main())
