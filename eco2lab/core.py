"""preflight 검증 → 실험계획 전개 → 순수 Python 엔진(CLI run) 위임 → 결과 정리. 에너지 계산 수식은 없다."""
import contextlib, copy, csv, datetime, hashlib, io, itertools, json, platform, re, tempfile
from decimal import Decimal
from pathlib import Path
from . import LabError, __version__, tool
from .fields import validate_model
from .items import NUM, _zones, inactive_reason, is_blank, parse_value, raw_of, resolve, suggest

DEFAULT_SRC = "사용자 대화(요청원문)"
MAX_HARD = 200
SLUG = re.compile(r"[^\w가-힣.-]+")
# 기준안/신규 공통: 계산에 쓰이는데 템플릿 기본값으로 몰래 채워지면 안 되는 필드
REQ_BLD = {"buildarea": "지역", "isjugo": "건물용도코드"}
REQ_ZONE = ["실용도", "존 면적", "천장고", "순실체적", "열저장능력", "열교", "침기율 n50", "냉난방방식", "공조방식",
            "외기부하처리", "야간운전", "주말운전", "조명부하산출방법"]
LIGHT_CALC = {"실깊이": "m", "실너비": "m", "천장고": "m", "작업면높이": "m", "보수율": "frac", "요구조도": "lx",
              "조명방식": ("choice", "1025"), "인공광원": ("choice", "1024")}
DEV_CHOICE = {"열생산기기방식": "1020", "사용연료": "1021", "히트연료": "1066", "히트펌프시스템종류": "1087", "보일러방식": "1036",
              "펌프제어": "1043", "신재생연결여부": "1044", "냉동기방식": "1046", "냉동기종류": "1047", "냉동기압축방식": "1048",
              "냉동기설비시스템": "1050", "제어방식": "1051", "열공급시스템": "1045", "전기난방제어": "1033"}
DEV_KIND = {"히트난방용량": "kW", "냉동기용량": "kW", "보일러정격출력": "kW", "열성능비": "ratio", "히트난방정격7": "ratio",
            "히트난방정격10": "ratio", "정격보일러효율": "%", "급수온도": "degC", "환수온도": "degC", "히트배관길이": "len_m",
            "보일러대수": "count", "팬송풍기수": "count", "추가펌프수": "count"}
_BOIL = ["보일러정격출력", "보일러대수", "정격보일러효율", "급수온도", "환수온도", "펌프제어", "신재생연결여부"]
REQ_DEV = {  # 신규 모드에서 지원하는 기기 방식과 필수 필드(나머지 방식은 템플릿 기본값 채움 위험 → 거부)
    ("heating", "히트펌프"): ["히트연료", "히트난방용량", "히트난방정격7", "히트난방정격10", "히트펌프시스템종류", "히트배관길이",
                           "급수온도", "환수온도", "보일러대수", "신재생연결여부"],
    ("heating", "전기보일러"): _BOIL, ("heating", "보일러"): _BOIL + ["보일러방식", "사용연료"],
    ("hot_water", "전기보일러"): _BOIL, ("hot_water", "보일러"): _BOIL + ["보일러방식", "사용연료"],
    ("cooling", "압축식"): ["냉동기용량", "열성능비", "냉동기종류", "냉동기압축방식", "냉동기설비시스템", "제어방식", "신재생연결여부"],
    ("heat_supply", "전기난방"): ["전기난방제어", "제어기의정격전력", "팬송풍기정격전력", "펌프정격전력", "팬송풍기수", "추가펌프수"],
}
DEV_KEY = {"난방": "heating", "냉방": "cooling", "급탕": "hot_water", "열공급": "heat_supply"}
WAY = {"heating": "열생산기기방식", "hot_water": "열생산기기방식", "cooling": "냉동기방식", "heat_supply": "열공급시스템"}
PART_FORM = {"외벽": ("외벽(",), "외부창": ("외부창",), "내벽": ("내벽(",), "간벽": ("간벽",), "내부창": ("내부창",)}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16]


def dnum(v):
    try:
        return Decimal(str(v))
    except Exception:
        return None


def same_val(a, b):
    da, db = dnum(a), dnum(b)
    if da is not None and db is not None:
        return da == db
    return str(a).strip() == str(b).strip()


class Ctx:
    """검증 중 수집: 문제 목록·입력표 행·가정."""

    def __init__(self):
        self.problems, self.rows, self.notes, self.warnings = [], [], [], []

    def take(self, kind, raw_entry, label, section, path, base_val=None):
        raw, src, memo = raw_of(raw_entry)
        try:
            if kind == "U" and isinstance(raw, dict):
                v, disp = layered_u(raw, label)
            elif kind is None:
                v, disp = raw_value(raw, label, self.warnings)
            else:
                v, disp = parse_value(kind, raw, label, self.warnings)
        except ValueError as e:
            self.problems.append(str(e)); return None
        self.rows.append({"구분": section, "항목": label, "입력": json.dumps(raw, ensure_ascii=False) if isinstance(raw, (dict, list)) else str(raw),
                          "채택값": disp, "경로": path, "기준안값": "" if base_val is None else str(base_val),
                          "출처": src or DEFAULT_SRC, "비고": memo or ""})
        return v


def raw_value(raw, label, warns):
    """DS 경로·표 필드 직접 값: ECO2 입력 단위의 숫자 또는 선택 문자열만(단위 붙은 문자열은 거부)."""
    if is_blank(raw):
        raise ValueError(f"{label}: 빈 값")
    if isinstance(raw, str):
        m = NUM.match(raw)
        if m and m.group(2).strip():
            raise ValueError(f"{label}: DS 필드 직접 지정은 단위 없이 ECO2 입력 단위 숫자로({raw!r}) — 한글 항목 이름을 쓰면 단위를 검사함")
    d = dnum(raw) if not isinstance(raw, bool) else None
    if d is not None and d.is_finite() and d < 0:
        warns.append(f"{label}: 음수 {raw} — 의도한 값인지 확인 필요")
    return raw, str(raw)


def layered_u(d, label):
    """층별 두께·열전도율 → U. 실내·실외 표면열저항(출처 포함)이 모두 명시된 경우에만 1/(Rsi+Σd/λ+Rse)."""
    layers = d.get("층")
    if not layers:
        raise ValueError(f"{label}: U 값 또는 '층' 목록 필요")
    miss = [k for k in ("실내표면열저항", "실외표면열저항") if is_blank(d.get(k))]
    if miss:
        raise ValueError(f"{label}: 층별 두께·열전도율만으로 U를 정하지 않음 — {', '.join(miss)}(㎡K/W)와 그 기준(출처)을 주세요")
    total, parts = Decimal(0), []
    for i, L in enumerate(layers, 1):
        t, _ = parse_value("thick", L.get("두께"), f"{label} {i}층 두께")
        k, _ = parse_value("k", L.get("열전도율"), f"{label} {i}층 열전도율")
        total += Decimal(str(t)) / Decimal(str(k)); parts.append(f"{L.get('재료', i)} {t}m/{k}")
    rsi, _ = parse_value("R", d["실내표면열저항"], f"{label} 실내표면열저항")
    rse, _ = parse_value("R", d["실외표면열저항"], f"{label} 실외표면열저항")
    u = Decimal(1) / (Decimal(str(rsi)) + total + Decimal(str(rse)))
    v, disp = parse_value("U", f"{u} W/㎡K", label)
    return v, f"{disp} (계산: 1/(Rsi {rsi} + Σd/λ[{'; '.join(parts)}] + Rse {rse}))"


# ---------------- 기준 모델 ----------------
def resolve_base(bp, base_dir):
    """기준안 경로: 절대경로 / 입력 파일 위치 기준 / 도구 폴더 기준 순. 도구 폴더(tool.ROOT) 밖은 쓰지 않음."""
    root = tool.ROOT.resolve()
    cands = [Path(bp)] if Path(bp).is_absolute() else ([Path(base_dir) / bp] if base_dir else []) + [tool.ROOT / bp]
    outside = []
    for c in cands:
        c = c.resolve()
        if not c.is_relative_to(root):
            outside.append(str(c)); continue
        if c.exists():
            return c, None
    return None, (f"기준안 파일 없음: {bp}" + (f" (도구 폴더 밖 경로는 사용 안 함: {', '.join(outside)})" if outside else ""))


def load_base(spec, cx, base_dir=None):
    """반환 (기준 cfg, 기준 이름, 기준 파일 정보)."""
    mode = spec.get("모드")
    if mode == "기준안변경":
        bp = spec.get("기준안")
        if is_blank(bp):
            cx.problems.append("기준안변경 모드: '기준안'(검증된 설계 JSON 경로)이 없음"); return None, None, None
        p, err = resolve_base(bp, base_dir)
        if err:
            cx.problems.append(err); return None, None, None
        d = json.loads(p.read_text(encoding="utf-8"))
        if "base" not in d:
            cx.problems.append(f"기준안 파일에 base 없음: {bp}"); return None, None, None
        cfg = copy.deepcopy(d["base"])
        for item, val in (spec.get("기준안수정") or {}).items():
            set_item(cfg, item, val, "기준안수정", cx)
        cx.notes.append(f"기준안 '{bp}'(sha256 {sha(p)[:12]})에서 바꾸지 않은 값은 모두 그대로 상속")
        return cfg, d.get("base_name", "기준안"), {"path": str(bp), "resolved": p.relative_to(tool.ROOT.resolve()).as_posix(), "sha256": sha(p)}
    if mode == "신규":
        if is_blank(spec.get("신규")):
            cx.problems.append("신규 모드: '신규'(건물 정의)가 없음"); return None, None, None
        return new_building(spec["신규"], cx), "기준안(신규)", None
    cx.problems.append(f"'모드'는 '기준안변경' 또는 '신규' 이어야 함(현재 {mode!r})")
    return None, None, None


def set_item(cfg, item, val, section, cx):
    build = tool.build_mod()
    try:
        r = resolve(item, cfg)
    except ValueError as e:
        cx.problems.append(str(e)); return None
    try:
        before = build.get_path(cfg, r["path"])
    except (KeyError, IndexError, ValueError, TypeError):
        before = None
    if r["kind"] is None and not raw_path_ok(r["path"], cfg, cx, raw_of(val)[0]):
        return None
    v = cx.take(r["kind"], val, r["item"], section, r["path"], before)
    if v is None:
        return None
    try:
        build.set_path(cfg, r["path"], v)
    except (KeyError, IndexError, ValueError, TypeError) as e:
        cx.problems.append(f"{item}: 경로 '{r['path']}' 지정 불가({e})"); return None
    return r, v, before


def raw_path_ok(path, cfg, cx, value=None):
    """DS 경로 직접 지정 시 필드명 오타 검사(ds_fields.json). tables.<표>.<코드> 는 행 전체(dict) 지정 가능."""
    fields = tool.build_mod()._FIELDS
    p = path.split(".")
    if p[0] == "tables" and len(p) == 3:
        if p[1] not in fields or p[1] in ("tbl_zone", "tbl_myoun", "tbl_yk", "tbl_Desc"):
            cx.problems.append(f"경로 오류 '{path}': 표 '{p[1]}' 지정 불가"); return False
        rows = [value] if isinstance(value, dict) else [raw_of(v)[0] for v in (value if isinstance(value, list) else [])]
        if not rows or not all(isinstance(r, dict) for r in rows):
            cx.problems.append(f"경로 '{path}': 표 행은 {{필드: 값}} 사전으로"); return False
        bad = sorted({f for r in rows for f in r if f not in fields[p[1]]})
        for f in bad:
            cx.problems.append(f"경로 '{path}': {p[1]} 에 없는 필드 '{f}'" + suggest(f, fields[p[1]]))
        return not bad
    table = {"zone": "tbl_zone", "zones": "tbl_zone", "building": "tbl_Desc"}.get(p[0])
    if p[0] == "hvac" and len(p) == 3:
        table = {"heating": "tbl_nanbangkiki", "hot_water": "tbl_nanbangkiki", "cooling": "tbl_nangbangkiki", "heat_supply": "tbl_kongkub"}.get(p[1])
    elif p[0] == "tables" and len(p) == 4:
        table = p[1]
    elif p[0] == "materials":
        if len(p) != 3 or p[1] not in cfg.get("materials", {}) or p[2] not in ("U", "SHGC", "면형태"):
            cx.problems.append(f"경로 오류 '{path}': materials.<기존 자재명>.U|SHGC|면형태"); return False
        return True
    elif p[0] == "surfaces":
        if len(p) != 3 or not p[1].isdigit() or int(p[1]) >= len(cfg.get("surfaces", [])):
            cx.problems.append(f"경로 오류 '{path}': surfaces.<0~{len(cfg.get('surfaces', [])) - 1}>.<필드>"); return False
        table = "tbl_myoun" if p[2] not in ("부위", "방위", "면적", "자재", "zone_code") else None
        if table is None:
            return True
    field = p[-1]
    if table is None or table not in fields:
        cx.problems.append(f"경로 오류 '{path}': 알 수 없는 위치"); return False
    if field not in fields[table]:
        cx.problems.append(f"경로 '{path}': {table} 에 없는 필드 '{field}'" + suggest(field, fields[table])); return False
    return True


def new_building(nb, cx):
    """신규 건물 정의 → eco2py base cfg. 누락은 모두 모아서 보고(예제 값·템플릿 값으로 채우지 않음)."""
    cfg = {"building": {}, "zone": {}, "materials": {}, "surfaces": [], "hvac": {}}
    b = nb.get("건물") or {}
    v = cx.take("text", b.get("건물명"), "건물명", "건물", "building.buildname") if not is_blank(raw_of(b.get("건물명"))[0]) else None
    if v is None:
        cx.problems.append("누락: 건물명")
    cfg["building"]["buildname"] = v
    for f, name in REQ_BLD.items():
        if is_blank(raw_of(b.get(name))[0]):
            cx.problems.append(f"누락: {name}" + (" (기상지역 이름 또는 6자리 코드, 예: 'python lab.py regions 서울')" if f == "buildarea" else
                                                   " (원본 isjugo: 10 미만 주거, 10 이상 비주거 등급식)"))
            continue
        cfg["building"][f] = cx.take({"buildarea": "region", "isjugo": "isjugo"}[f], b[name], name, "건물", f"building.{f}")
    for k in b:
        if k not in ("건물명",) + tuple(REQ_BLD.values()):
            cx.problems.append(f"건물: 알 수 없는 항목 '{k}'")
    z = nb.get("존") or {}
    known = {name: None for name in REQ_ZONE + ["조명부하", "존 이름", "조명계산치", "공조기", "공조난방기기", "공조냉방기기"]}
    for k in z:
        if k not in known:
            cx.problems.append(f"존: 알 수 없는 항목 '{k}'" + suggest(k, list(known)))
    zone = cfg["zone"]
    zone["설명"] = str(raw_of(z.get("존 이름"))[0] or "존1")
    for name in REQ_ZONE + ["조명부하"]:
        if name == "조명부하" and zone.get("조명부하산출방법") != "입력치":
            continue
        if is_blank(raw_of(z.get(name))[0]):
            cx.problems.append(f"누락: 존 {name}"); continue
        r = resolve(name, {"zone": {}})
        val = cx.take(r["kind"], z[name], name, "존", r["path"])
        if val is not None:
            zone[r["path"].split(".", 1)[1]] = val
    if zone.get("조명부하산출방법") == "계산치":
        lc = z.get("조명계산치") or {}
        for f, kind in LIGHT_CALC.items():
            if is_blank(raw_of(lc.get(f))[0]):
                cx.problems.append(f"누락: 존 조명계산치.{f}"); continue
            val = cx.take(kind, lc[f], f"조명계산치 {f}", "존", f"zone.{f}")
            if val is not None:
                zone[f] = val
    tabs = new_tables(nb.get("표"), cx)
    if tabs:
        cfg["tables"] = tabs
    ahu = zone.get("냉난방공조")
    ahu_heat, ahu_cool = ahu in ("난방", "냉난방"), ahu in ("냉방", "냉난방")
    kj = (tabs.get("tbl_kongjo") or {})
    if ahu not in (None, "기능없음"):
        code = str(raw_of(z.get("공조기"))[0] or "")
        if code not in kj:
            cx.problems.append(f"연결 누락: 공조방식 '{ahu}' 인데 존 '공조기'(표.공조기 코드)가 없거나 표에 없음(가능: {', '.join(kj) or '없음'})")
        else:
            zone["냉난방공조처리시스템"] = code; cx.rows.append(_row("존", "공조기", code, code, "zone.냉난방공조처리시스템", z["공조기"]))
        for flag, key, dev_kr, field in ((ahu_heat, "공조난방기기", "난방", "공조난방생산기기"), (ahu_cool, "공조냉방기기", "냉방", "공조냉방생산기기")):
            v = raw_of(z.get(key))[0]
            if flag and v != dev_kr:
                cx.problems.append(f"연결 누락: 공조방식 '{ahu}' → 존 '{key}': '{dev_kr}' (설비 {dev_kr}와 연결) 명시 필요")
            elif not flag and not is_blank(v):
                cx.problems.append(f"무시될 입력: 공조방식 '{ahu}' 에서는 존 '{key}' 가 쓰이지 않음")
    else:
        for key in ("공조기", "공조난방기기", "공조냉방기기"):
            if not is_blank(raw_of(z.get(key))[0]):
                cx.problems.append(f"무시될 입력: 공조방식 '{ahu}' 인데 존 '{key}' 지정됨")
        if kj:
            cx.problems.append("무시될 입력: 표.공조기가 있지만 공조방식이 '기능없음'(어느 존에도 연결 안 됨)")
    zone.update({"냉난방열공급시스템수": 1, "그룹설명": "[일반] " + str(zone["설명"]), "sortkey": 1,
                 "공조난방생산기기": "0001" if ahu_heat else "0", "공조냉방생산기기": "0001" if ahu_cool else "0"})
    if zone.get("조명부하산출방법") == "입력치":
        zone.update({"조명방식": "(없음)", "인공광원": "(없음)"})
    cx.notes.append("구조 고정값(값 아님): 냉난방열공급시스템수=1, 공조생산기기 코드(공조 연결 시 난방·냉방 0001, 없으면 '0'), 존 그룹설명·정렬키")
    # 자재
    mats = nb.get("자재") or {}
    if not mats:
        cx.problems.append("누락: 자재(외벽·창 등 면형태와 U, 창은 SHGC)")
    for mn, m in mats.items():
        form = cx.take(("choice", "1088"), (m or {}).get("면형태"), f"자재 {mn} 면형태", "자재", f"materials.{mn}.면형태") if not is_blank((m or {}).get("면형태")) else None
        if form is None:
            cx.problems.append(f"누락: 자재 {mn} 면형태"); continue
        md = {"면형태": form}
        if is_blank(raw_of(m.get("U"))[0]) and not m.get("층"):
            cx.problems.append(f"누락: 자재 {mn} U(W/㎡K)")
        else:
            md["U"] = cx.take("U", m.get("U") if not m.get("층") else m, f"자재 {mn} U", "자재", f"materials.{mn}.U")
        if "창" in form:
            if is_blank(raw_of(m.get("SHGC"))[0]):
                cx.problems.append(f"누락: 자재 {mn} SHGC")
            else:
                md["SHGC"] = cx.take("SHGC", m["SHGC"], f"자재 {mn} SHGC", "자재", f"materials.{mn}.SHGC")
        cfg["materials"][mn] = md
    # 면
    surfs = nb.get("면") or []
    if not surfs:
        cx.problems.append("누락: 면(부위·방위·면적·자재)")
    shade = nb.get("차양")
    if is_blank(shade):
        cx.problems.append("누락: 차양 — 차양·블라인드가 없으면 '차양': '없음' 으로 명시, 있으면 면마다 수평차양각/수직차양각")
    for i, s in enumerate(surfs):
        lab = f"면{i + 1}"
        row = {}
        for f, kind in (("부위", ("choice", "1067")), ("방위", ("choice", "1007")), ("면적", "m2")):
            if is_blank(raw_of(s.get(f))[0]):
                cx.problems.append(f"누락: {lab} {f}"); continue
            row[f] = cx.take(kind, s[f], f"{lab} {f}", "면", f"surfaces.{i}.{f}")
        mat = s.get("자재")
        if mat not in cfg["materials"]:
            cx.problems.append(f"연결 오류: {lab} 자재 '{mat}' 가 자재 목록에 없음(가능: {', '.join(cfg['materials'])})")
        else:
            row["자재"] = mat
            form = cfg["materials"][mat].get("면형태", "")
            if row.get("부위") and not form.startswith(PART_FORM.get(row["부위"], ("?",))):
                cx.problems.append(f"연결 오류: {lab} 부위 '{row['부위']}' 에 면형태 '{form}' 자재 연결")
        for f in ("수평차양각", "수직차양각"):
            if f in s:
                row[f] = cx.take(("choice", "1011"), str(raw_of(s[f])[0]), f"{lab} {f}", "면", f"surfaces.{i}.{f}")
        cfg["surfaces"].append(row)
    if shade == "없음":
        cx.notes.append("차양: 사용자가 '없음'으로 명시 → 수평·수직차양각 0, 블라인드 무")
    # 설비
    dev = nb.get("설비") or {}
    mode = zone.get("냉난방방식")
    if mode is None and not dev:
        cx.problems.append("누락: 설비 난방·냉방·열공급(냉난방방식 확정 후 필요한 기기)")
    need = {"heating": mode in ("난방", "냉난방") or ahu_heat, "heat_supply": mode in ("난방", "냉난방"),
            "cooling": mode in ("냉방", "냉난방") or ahu_cool, "hot_water": None}
    for k in dev:
        if k not in DEV_KEY:
            cx.problems.append(f"설비: 알 수 없는 항목 '{k}'(가능: {', '.join(DEV_KEY)})")
    codes = {"heating": "0001", "hot_water": "0002", "cooling": "0001"}
    linked = set()
    for kr, key in DEV_KEY.items():
        d = dev.get(kr)
        if is_blank(d):
            if need[key] is None:
                cx.problems.append("누락: 설비 급탕 — 급탕 기기를 주거나 없으면 '급탕': '없음' 명시")
            elif need[key]:
                cx.problems.append(f"누락: 설비 {kr} (냉난방방식 '{mode}')")
            continue
        if d == "없음":
            if need[key]:
                cx.problems.append(f"설비 {kr}: 냉난방방식 '{mode}'·공조 '{ahu}' 인데 '없음'")
            continue
        if need[key] is False:
            cx.problems.append(f"무시될 입력: 설비 {kr} 이(가) 주어졌지만 냉난방방식 '{mode}'·공조 '{ahu}' 에서는 계산에 쓰이지 않음(빼거나 방식 확인)")
            continue
        way = d.get(WAY[key])
        if (key, way) not in REQ_DEV:
            cx.problems.append(f"설비 {kr}: {WAY[key]} '{way}' 는 신규 모드에서 미지원(지원: " +
                               ", ".join(w for k2, w in REQ_DEV if k2 == key) + ") — 다른 방식은 검증된 기준안을 기준안변경 모드로")
            continue
        spec_d = {WAY[key]: way}
        for f in REQ_DEV[(key, way)]:
            if is_blank(raw_of(d.get(f))[0]):
                cx.problems.append(f"누락: 설비 {kr} {f}")
        for f, val in d.items():
            if f in (WAY[key], "설명"):
                continue
            if f == "연결된시스템":
                spec_d[f] = cx.take(None, val, f"설비 {kr} {f}", "설비", f"hvac.{key}.{f}"); continue
            if f not in REQ_DEV[(key, way)] and f not in DEV_CHOICE and f not in DEV_KIND:
                cx.problems.append(f"설비 {kr}: 알 수 없는/미지원 필드 '{f}'" + suggest(f, REQ_DEV[(key, way)])); continue
            kind = ("choice", DEV_CHOICE[f]) if f in DEV_CHOICE else DEV_KIND.get(f, "plain")
            spec_d[f] = cx.take(kind, val, f"설비 {kr} {f}", "설비", f"hvac.{key}.{f}")
        if spec_d.get("신재생연결여부") == "시스템연결":
            ln = str(spec_d.get("연결된시스템") or "")
            if ln not in (tabs.get("tbl_new") or {}):
                cx.problems.append(f"연결 누락: 설비 {kr} 신재생 '시스템연결' 인데 연결된시스템 '{ln}' 이 표.신재생에 없음")
            linked.add(ln)
        elif not is_blank(d.get("연결된시스템")):
            cx.problems.append(f"무시될 입력: 설비 {kr} 연결된시스템이 있지만 신재생연결여부가 '{spec_d.get('신재생연결여부')}'")
        spec_d["설명"] = str(d.get("설명") or kr)
        if key in codes:
            spec_d["code"] = codes[key]
        if key == "heat_supply":
            spec_d["sortkey"] = 1
        cfg["hvac"][key] = spec_d
    for code, row in (tabs.get("tbl_new") or {}).items():
        if row.get("기기종류") in ("태양열", "지열") and code not in linked:
            cx.problems.append(f"연결 누락: 표.신재생 {code}({row.get('기기종류')})를 연결한 설비가 없음 → 조용히 무시되므로 해당 설비에 "
                               f"신재생연결여부 '시스템연결', 연결된시스템 '{code}' 를 지정하세요")
    return cfg


KONGJO_REQ = ["공조방식", "설정치난방", "설정치냉방", "리턴공기혼합여부", "가습기유형", "외기냉방제어유무", "열교환기유형", "열회수율",
              "열회수율냉", "총압력손실급기팬", "총압력손실배기팬", "총효율급기팬", "총효율배기팬", "팬효율산출방식", "공기식태양열적용"]
_SOLAR = ["태양열종류", "집열기유형", "집열판면적", "집열판방위", "솔라펌프의정격출력", "축열탱크체적급탕", "축열탱크설치장소"]
NEW_REQ = {  # 검증된 예시(designs/office_full_example.json)가 쓰는 필드 = 신규 모드 필수 필드(나머지 템플릿 채움 방지)
    "태양광": ["태양광모듈면적", "태양광모듈기울기", "태양광모듈종류", "태양광모듈적용타입", "대지외설치여부"],
    "풍력": ["풍력로우터회전면적", "풍력허브높이", "대지외설치여부_풍력"],
    "태양열|급탕": _SOLAR, "태양열|난방+급탕": _SOLAR + ["축열탱크체적난방"],
    "지열": ["가동연료", "지열히트펌프용량", "열성능비난방", "열성능비냉방", "펌프용량1차", "펌프용량2차", "열교환기설치여부", "팽창탱크설치여부", "팽창탱크체적"],
}


def _row(sec, item, raw, disp, path, src_entry):
    return {"구분": sec, "항목": item, "입력": str(raw), "채택값": str(disp), "경로": path, "기준안값": "",
            "출처": raw_of(src_entry)[1] or DEFAULT_SRC, "비고": ""}


def new_tables(tb, cx):
    """신규 모드 '표': {"공조기": {코드: {DS 필드}}, "신재생": {코드: {...}}} — 필수 필드 전부 명시 요구."""
    out = {}
    if is_blank(tb):
        return out
    fields = tool.build_mod()._FIELDS
    for kr, val in tb.items():
        table = {"공조기": "tbl_kongjo", "신재생": "tbl_new"}.get(kr)
        if table is None:
            cx.problems.append(f"표: 알 수 없는 항목 '{kr}'(가능: 공조기, 신재생)"); continue
        for code, row in (val or {}).items():
            if not re.fullmatch(r"\d{4}", str(code)) or code == "0000":
                cx.problems.append(f"표 {kr}: 코드 '{code}' 는 0001 형식 4자리"); continue
            if table == "tbl_kongjo":
                req = KONGJO_REQ
            else:
                key = row.get("기기종류", "") + (f"|{row.get('태양열종류', '')}" if row.get("기기종류") == "태양열" else "")
                if key not in NEW_REQ:
                    cx.problems.append(f"표 신재생 {code}: 기기종류 '{key}' 는 신규 모드 미지원(지원: {', '.join(NEW_REQ)})"); continue
                req = NEW_REQ[key] + ["기기종류"]
            d = {"설명": str(row.get("설명") or f"{kr}{code}")}
            for f in req:
                if is_blank(raw_of(row.get(f))[0]):
                    cx.problems.append(f"누락: 표 {kr} {code} {f}")
            for f, v in row.items():
                if f == "설명":
                    continue
                if f not in fields[table]:
                    cx.problems.append(f"표 {kr} {code}: {table} 에 없는 필드 '{f}'" + suggest(f, fields[table])); continue
                if f not in req:
                    cx.warnings.append(f"표 {kr} {code}: 필수 목록 밖 필드 '{f}' 는 그대로 전달(검증된 예시 범위 밖)")
                x = cx.take(None, v, f"표 {kr} {code} {f}", "표", f"tables.{table}.{code}.{f}")
                if x is not None:
                    d[f] = x
            out.setdefault(table, {})[code] = d
    return out


# ---------------- 실험 계획 ----------------
def expand(spec, base, cx):
    """반환 (설계안 목록[{name, description, changes, rows}], 제외 목록)."""
    ex = spec.get("실험") or {}
    how = ex.get("방식", "지정" if ex.get("설계안") else ("전조합" if ex.get("변수") else "없음"))
    cands = []
    if how in ("전조합", "개별"):
        vars_ = ex.get("변수") or {}
        if not vars_:
            cx.problems.append(f"실험 방식 '{how}' 인데 '변수' 없음")
        parsed = {}
        for item, vals in vars_.items():
            if not isinstance(vals, list):
                vals = [vals]
            if not vals:
                cx.problems.append(f"실험 변수 '{item}': 값 목록이 비어 있음")
            try:
                r = resolve(item, base)
            except ValueError as e:
                cx.problems.append(str(e)); continue
            if r["kind"] is None and not raw_path_ok(r["path"], base, cx, vals):
                continue
            bv = safe_get(base, r["path"])
            out = []
            for v in vals:
                x = cx.take(r["kind"], v, r["item"], "실험 변수", r["path"], bv)
                if x is not None:
                    if any(same_val(x, y) for _, y in out):
                        cx.problems.append(f"실험 변수 '{item}': 값 {x} 중복"); continue
                    out.append((r, x))
            parsed[item] = out
        if how == "전조합":
            combos = list(itertools.product(*parsed.values())) if parsed and all(parsed.values()) else []
        else:
            combos = [(rx,) for vals in parsed.values() for rx in vals]
        for combo in combos:
            cands.append({"changes": {r["path"]: x for r, x in combo}, "res": [r for r, _ in combo], "label": combo})
    elif how == "지정":
        for i, d in enumerate(ex.get("설계안") or []):
            ch, res = {}, []
            if is_blank(d.get("변경")):
                cx.problems.append(f"설계안 {i + 1}: '변경' 이 비어 있음"); continue
            for item, val in d["변경"].items():
                try:
                    r = resolve(item, base)
                except ValueError as e:
                    cx.problems.append(f"설계안 '{d.get('이름', i + 1)}': {e}"); continue
                if r["kind"] is None and not raw_path_ok(r["path"], base, cx, raw_of(val)[0]):
                    continue
                x = cx.take(r["kind"], val, r["item"], f"설계안 {d.get('이름', i + 1)}", r["path"], safe_get(base, r["path"]))
                if x is not None:
                    ch[r["path"]] = x; res.append(r)
            cands.append({"changes": ch, "res": res, "label": None, "name": d.get("이름"), "desc": d.get("설명")})
    elif how != "없음":
        cx.problems.append(f"실험 방식 '{how}' 불가(전조합/개별/지정)")
    for k in ex:
        if k not in ("방식", "변수", "설계안", "최대설계안수"):
            cx.problems.append(f"실험: 알 수 없는 키 '{k}'")
    designs, excluded, seen = [], [], {}
    for c in cands:
        eff = {p: v for p, v in c["changes"].items() if not same_val(safe_get(base, p), v)}
        name = c.get("name") or "_".join(f"{r['item'].replace(' ', '')}={x}" for r, x in c["label"] or [] if not same_val(safe_get(base, r["path"]), x)) or "기준값"
        if not eff:
            excluded.append((name, "기준안과 같은 값 → 기준안으로 대체(중복 제외)")); continue
        key = json.dumps(sorted(eff.items()), ensure_ascii=False, default=str)
        if key in seen:
            excluded.append((name, f"'{seen[key]}' 과 같은 변경 → 중복 제외")); continue
        seen[key] = name
        same = [p for p in c["changes"] if p not in eff]
        desc = c.get("desc") or "; ".join(f"{p}: {safe_get(base, p)}→{v}" for p, v in eff.items())
        designs.append({"name": name, "description": desc + (f" (기준값 유지: {', '.join(same)})" if same else ""),
                        "changes": eff, "res": [r for r in c["res"] if r["path"] in eff]})
    lim = ex.get("최대설계안수", 30)
    if not isinstance(lim, int) or not (1 <= lim <= MAX_HARD):
        cx.problems.append(f"최대설계안수는 1~{MAX_HARD} 정수"); lim = 30
    if len(designs) > lim:
        cx.problems.append(f"설계안 {len(designs)}개 > 최대설계안수 {lim} — 변수를 줄이거나 최대설계안수를 명시적으로 올리세요(자동 절삭 안 함)")
    names = [d["name"] for d in designs]
    for n in set(names):
        if names.count(n) > 1 or n == base.get("_base_name"):
            cx.problems.append(f"설계안 이름 중복: {n}")
    return designs, excluded


def safe_get(cfg, path):
    try:
        return tool.build_mod().get_path(cfg, path)
    except (KeyError, IndexError, ValueError, TypeError):
        return None


def post_checks(cfg, label, cx):
    """변경 후 합계·부호 점검(경고): 존별 순실체적/면적×천장고, 연면적 대비 존 면적 합, 존별 면 면적 합."""
    warn = lambda m: cx.warnings.append(m) if m not in cx.warnings else None
    tot = Decimal(0)
    for pre, z, code in _zones(cfg):
        a, h, v = dnum(z.get("면적")), dnum(z.get("천장고p")), dnum(z.get("순실체적"))
        if a is not None:
            tot += a
        if a and h and v and a > 0 and h > 0:
            r = v / (a * h)
            if not (Decimal("0.5") <= r <= Decimal("1.2")):
                warn(f"{label} 존 {code}: 순실체적 {v}㎥ = 면적×천장고({a}×{h})의 {float(r):.2f}배 — 확인 필요(도구 참고 범위)")
        sa = sum((dnum(s.get("면적")) or 0) for s in cfg.get("surfaces", []) if s.get("zone_code", "0001" if "zones" not in cfg else None) == code)
        if sa <= 0:
            warn(f"{label} 존 {code}: 연결된 면의 면적 합이 0")
    gfa = dnum((cfg.get("building") or {}).get("buildm23"))
    if gfa and tot and gfa != tot:
        warn(f"{label}: 건물 buildm23 {gfa}㎡ 와 존 면적 합 {tot}㎡ 가 다름 — 확인 필요")
    for i, s in enumerate(cfg.get("surfaces", [])):
        a = dnum(s.get("면적"))
        if a is not None and a <= 0:
            cx.problems.append(f"{label}: surfaces.{i} 면적 {a} ≤ 0(물리적으로 불가능)")


def inherit_rows(cfg, cx, src):
    """기준안변경 모드: 계산에 쓰이는 주요 값의 상속 내역을 입력표에 남김(임의 상속 방지 기록)."""
    rg = tool.ref()["regions"]
    b = cfg.get("building", {})
    rows = [("건물", "지역", b.get("buildarea"), f"{b.get('buildarea')} {rg.get(str(b.get('buildarea')), '(목록에 없음)')}", "building.buildarea")]
    for pre, z, code in _zones(cfg):
        for f, n in (("프로필", "실용도"), ("면적", "존 면적"), ("침기율", "침기율 n50"), ("조명부하산출방법", "조명부하산출방법"), ("조명에너지부하율입력치", "조명부하")):
            if f in z:
                rows.append((f"존 {code}", n, z[f], z[f], f"{pre}.{f}"))
    for m, d in cfg.get("materials", {}).items():
        for f in ("U", "SHGC"):
            if f in d:
                rows.append(("자재", f"{m} {f}", d[f], d[f], f"materials.{m}.{f}"))
    for sec, item, raw, disp, path in rows:
        cx.rows.append({"구분": sec, "항목": item, "입력": "(입력 없음)", "채택값": str(disp), "경로": path, "기준안값": str(raw),
                        "출처": f"기준안 상속({src})", "비고": "사용자가 바꾸지 않은 값"})


def region_check(cfg, request, cx):
    """요청원문에 기준안과 다른 지역명이 보이면 경고(기준안 지역은 조용히 바꾸지 않음)."""
    code = str((cfg.get("building") or {}).get("buildarea") or "")
    names = tool.ref()["region_names"]
    base = names.get(code, "")
    if not code or not request:
        return
    seen = {n for n in set(names.values()) if len(n) >= 2 and n in request}
    if seen and base not in seen:
        cx.warnings.append(f"요청원문의 지역명({', '.join(sorted(seen))})이 기준안 지역 {code}({base})과 다름 — 기준안이 맞는지 확인 필요")


def check_base(cfg, cx):
    """기준 모델 자체 점검: 숨은 템플릿 지역·존 값, 연결."""
    b = cfg.get("building", {})
    for f, name in REQ_BLD.items():
        if is_blank(b.get(f)):
            cx.problems.append(f"기준 모델에 {name}(building.{f}) 없음 → 템플릿 기본값이 몰래 쓰임. '기준안수정' 에 '{name}' 을 명시하세요")
    zs = _zones(cfg)
    if not zs or not zs[0][1]:
        cx.problems.append("기준 모델에 존이 없음")
    for pre, z, code in zs:
        for name in REQ_ZONE:
            f = resolve(name, {"zone": {}})["path"].split(".")[1]
            if is_blank(z.get(f)):
                cx.problems.append(f"기준 모델 존 {code}: {name}({f}) 없음 → 템플릿 기본값 사용 위험")
        if z.get("조명부하산출방법") == "입력치" and is_blank(z.get("조명에너지부하율입력치")):
            cx.problems.append(f"기준 모델 존 {code}: 조명부하 없음")
    mats = cfg.get("materials", {})
    multi = "zones" in cfg
    for i, s in enumerate(cfg.get("surfaces", [])):
        if s.get("자재") not in mats:
            cx.problems.append(f"연결 오류: surfaces.{i} 자재 '{s.get('자재')}' 없음")
        elif s.get("부위") == "외부창" and mats[s["자재"]].get("SHGC") is None:
            cx.problems.append(f"연결 오류: surfaces.{i} 창인데 자재 SHGC 없음")
        if multi and s.get("zone_code") not in cfg["zones"]:
            cx.problems.append(f"연결 오류: surfaces.{i} zone_code '{s.get('zone_code')}' 가 zones 에 없음")
    for key, d in (cfg.get("hvac") or {}).items():
        if (d or {}).get("신재생연결여부") == "시스템연결" and d.get("연결된시스템") not in ((cfg.get("tables") or {}).get("tbl_new") or {}):
            cx.problems.append(f"연결 오류: hvac.{key} 연결된시스템 '{d.get('연결된시스템')}' 가 tables.tbl_new 에 없음")
    for pre, z, code in zs:
        if z.get("냉난방공조") not in (None, "기능없음", "0") and z.get("냉난방공조처리시스템") not in ((cfg.get("tables") or {}).get("tbl_kongjo") or {}):
            cx.problems.append(f"연결 오류: 존 {code} 냉난방공조처리시스템 '{z.get('냉난방공조처리시스템')}' 가 tables.tbl_kongjo 에 없음")


def xml_probe(base, designs, cx):
    """설계안마다 엔진 입력 XML을 임시로 만들어 연결 오류와 '실제 전달값 무변화'를 잡는다(계산은 안 함)."""
    build = tool.build_mod()
    tpl = tool.ROOT / tool.tool_info()["template"]
    with tempfile.TemporaryDirectory() as td:
        def mk(name, cfg):
            p = Path(td) / f"{len(list(Path(td).iterdir()))}.xml"
            try:
                build.build_xml(cfg, tpl, p)
            except Exception as e:
                cx.problems.append(f"입력 생성 오류({name}): {type(e).__name__}: {e}"); return None
            return p.read_bytes()
        b = mk("기준안", base)
        if b is None:
            return
        for d in designs:
            cfg, _ = build.apply_changes(base, d["changes"])
            for r in d["res"]:
                why = inactive_reason(r, cfg)
                if why:
                    cx.problems.append(f"비활성 항목: 설계안 '{d['name']}' 의 {r['item']} — {why}(계산에 반영되지 않음)")
            x = mk(d["name"], cfg)
            if x is not None and x == b:
                cx.problems.append(f"실제 전달값 무변화: 설계안 '{d['name']}' 의 엔진 입력이 기준안과 동일")


def preflight(spec, base_dir=None):
    """검증만. 반환 dict(base, designs, excluded, ctx). 문제가 있으면 LabError."""
    cx = Ctx()
    if not isinstance(spec, dict):
        raise LabError(["입력이 JSON 객체가 아님"])
    for k in spec:
        if k not in ("이름", "모드", "요청원문", "해석", "기준안", "기준안수정", "실험", "신규", "예제"):
            cx.problems.append(f"알 수 없는 최상위 키 '{k}'" + suggest(k, ["이름", "모드", "요청원문", "해석", "기준안", "기준안수정", "실험", "신규"]))
    if is_blank(spec.get("이름")):
        cx.problems.append("누락: 이름(결과 폴더 이름)")
    if is_blank(spec.get("요청원문")):
        cx.problems.append("누락: 요청원문(사용자의 말 원문)")
    if spec.get("모드") == "신규" and spec.get("기준안"):
        cx.problems.append("신규 모드에 '기준안' 지정 불가(기준 모델이 있으면 기준안변경 모드)")
    base, base_name, base_info = load_base(spec, cx, base_dir)
    if base is None:
        raise LabError(cx.problems)
    if not cx.problems:
        validate_model(base, "기준안", cx.problems, cx.warnings)       # 열거값·부호(ISSUES I-3·I-4)
    if not cx.problems:
        check_base(base, cx)
    if not cx.problems:
        region_check(base, str(spec.get("요청원문") or ""), cx)
        post_checks(base, "기준안", cx)
        if base_info:
            inherit_rows(base, cx, base_info["path"])
    designs, excluded = expand(spec, base, cx)
    if not cx.problems:
        build = tool.build_mod()
        for d in designs:
            dc = build.apply_changes(base, d["changes"])[0]
            validate_model(dc, f"설계안 '{d['name']}'", cx.problems, cx.warnings)
            post_checks(dc, f"설계안 '{d['name']}'", cx)
    if not cx.problems:
        xml_probe(base, designs, cx)
    cx.warnings[:] = list(dict.fromkeys(cx.warnings))
    if cx.problems:
        raise LabError(list(dict.fromkeys(cx.problems)))
    return {"base": base, "base_name": base_name, "base_info": base_info, "designs": designs, "excluded": excluded, "ctx": cx}


# ---------------- 실행·정리 ----------------
def md_table(head, rows):
    esc = lambda x: str(x).replace("|", "\\|").replace("\n", " ")
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows])


def run(spec, spec_file=None, out_base=None, argv=None):
    pf = preflight(spec, Path(spec_file).parent if spec_file else None)
    info = tool.tool_info()
    cli = tool.cli_module()
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_base = Path(out_base) if out_base else tool.ROOT / "lab_runs"
    name = SLUG.sub("_", str(spec["이름"])).strip("_") or "lab"
    rd = out_base / f"{stamp}_{name}"
    i = 1
    while rd.exists():
        rd = out_base / f"{stamp}_{name}_{i}"; i += 1
    rd.mkdir(parents=True)
    eng_spec = {"name": spec["이름"], "template": info["template"], "base_name": pf["base_name"], "base": pf["base"],
                "variants": [{"name": d["name"], "description": d["description"], "changes": d["changes"]} for d in pf["designs"]]}
    (rd / "입력_lab.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    (rd / "설계.json").write_text(json.dumps(eng_spec, ensure_ascii=False, indent=1), encoding="utf-8")
    cx = pf["ctx"]
    std = {"lab": __version__, "모드": spec["모드"], "기준안": pf["base_info"], "입력표": cx.rows, "가정·상속": cx.notes, "경고": cx.warnings,
           "설계안": [{k: d[k] for k in ("name", "description", "changes")} for d in pf["designs"]], "제외": pf["excluded"]}
    (rd / "입력_표준화.json").write_text(json.dumps(std, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    # 요청.md
    ex = "\n> ※ 이 입력은 '예제'입니다(실제 사용자 연구 자료 아님).\n" if spec.get("예제") else ""
    (rd / "요청.md").write_text(
        f"# 요청 ({spec['이름']})\n{ex}\n## 사용자의 말 원문\n\n> " + str(spec["요청원문"]).replace("\n", "\n> ") +
        f"\n\n## 모드\n- {spec['모드']}" + (f" — 기준안 `{pf['base_info']['path']}` → 도구 폴더 기준 `{pf['base_info']['resolved']}` (sha256 {pf['base_info']['sha256']})" if pf["base_info"] else "") +
        "\n\n## 에이전트 해석·가정\n" + "\n".join(f"- {x}" for x in (spec.get("해석") or ["(기록 없음)"])) +
        "\n\n## 도구 기록(상속·구조 고정값)\n" + "\n".join(f"- {x}" for x in cx.notes or ["(없음)"]) +
        "\n\n## 입력 경고(거부 아님, 확인 필요. 참고 범위는 도구 기준이며 ECO2 공식 한계 아님)\n" + "\n".join(f"- {x}" for x in cx.warnings or ["(없음)"]) + "\n", encoding="utf-8")
    (rd / "입력표.md").write_text("# 입력 출처와 채택값\n\n" + md_table(["구분", "항목", "입력 원문", "채택값", "엔진 경로", "기준안 값", "출처", "비고"],
                                  [[r["구분"], r["항목"], r["입력"], r["채택값"], r["경로"], r["기준안값"], r["출처"], r["비고"]] for r in cx.rows]) +
                                 ("\n\n- 표에 없는 모든 값은 기준안 파일 값을 그대로 상속합니다.\n" if pf["base_info"] else "\n"), encoding="utf-8")
    (rd / "설계안.md").write_text("# 생성된 기준안·대안\n\n" + md_table(["번호", "설계안", "변경(엔진 경로: 기준→변경)"],
                                  [["00", pf["base_name"], "기준"]] + [[f"{i:02}", d["name"], d["description"]] for i, d in enumerate(pf["designs"], 1)]) +
                                  ("\n\n## 제외(실행 안 함)\n" + "\n".join(f"- {n}: {why}" for n, why in pf["excluded"]) if pf["excluded"] else "") + "\n", encoding="utf-8")
    # 엔진 실행(기존 CLI run 경로 그대로)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli.cmd_run(str(rd / "설계.json"), str(rd / "계산"))
    (rd / "실행로그.txt").write_text(buf.getvalue(), encoding="utf-8")
    calc = next((p for p in (rd / "계산").iterdir() if p.is_dir()), None)
    eng_files = sorted((tool.ROOT / "eco2py").glob("*.py"))
    eng_hash = hashlib.sha256(b"".join(p.read_bytes() for p in eng_files)).hexdigest()[:16]
    (rd / "실행정보.md").write_text("\n".join([
        "# 실행 명령과 추적정보", "",
        f"- 실행: `python lab.py {' '.join(argv or ['run', str(spec_file or '')])}`",
        f"- 동등한 엔진 명령: `{info['cmd']} {(rd.relative_to(tool.ROOT) if rd.is_relative_to(tool.ROOT) else rd).as_posix()}/설계.json --out .../계산` ({info['kind']}, 순수 Python)",
        f"- 시각: {datetime.datetime.now().isoformat(timespec='seconds')} / Python {platform.python_version()} / {__version__}",
        f"- sha256: 입력_lab.json {sha(rd / '입력_lab.json')}, 설계.json {sha(rd / '설계.json')}, 템플릿 {sha(tool.ROOT / info['template'])}, eco2py/*.py 합본 {eng_hash}",
        f"- 기준안 파일: {pf['base_info']}" if pf["base_info"] else "- 기준안 파일: 없음(신규 입력)",
        f"- 엔진 결과 폴더: `계산/{calc.name}`" if calc else "- 엔진 결과 폴더: 없음", f"- 엔진 종료코드: {code}", ""]), encoding="utf-8")
    summarize(rd, calc, pf)
    if calc is not None:
        reflect_check(rd, calc, pf)
    return rd, code


def _xml_targets(path, cfg):
    """변경 경로 → 생성 XML에서 확인할 (표, 행 조건, 필드) 목록."""
    p = path.split(".")
    if p[0] == "zone":
        return [("tbl_zone", ("code", "0001"), p[1])]
    if p[0] == "zones":
        return [("tbl_zone", ("code", p[1]), p[2])]
    if p[0] == "building":
        return [("tbl_Desc", None, p[1])]
    if p[0] == "materials":
        f = {"U": "열관류율", "SHGC": "일사에너지투과율", "면형태": "면형태"}[p[2]]
        return [("tbl_yk", ("설명", p[1]), f)]
    if p[0] == "surfaces":
        f = {"부위": "건축부위방식", "면적": "건축부위면적"}.get(p[2], p[2])
        return [("tbl_myoun", ("code", f"{int(p[1]) + 1:04}"), f)]
    if p[0] == "hvac":
        tb = {"heating": "tbl_nanbangkiki", "hot_water": "tbl_nanbangkiki", "cooling": "tbl_nangbangkiki", "heat_supply": "tbl_kongkub"}[p[1]]
        code = "0001" if p[1] == "heat_supply" else str(cfg["hvac"][p[1]].get("code"))
        return [(tb, ("code", code), p[2])] if len(p) == 3 else []
    if p[0] == "tables":
        return [(p[1], ("code", p[2]), p[3])] if len(p) == 4 else []
    return []


def reflect_check(rd, calc, pf):
    """설계안별로 엔진이 실제 읽은 input.xml 에 변경값이 들어갔는지 대조."""
    import xml.etree.ElementTree as E
    NS = tool.NS
    build = tool.build_mod()
    rows, bad = [], 0
    for i, d in enumerate(pf["designs"], 1):
        xp = next(iter(calc.glob(f"{i:02}_*/input.xml")), None)
        cfg = build.apply_changes(pf["base"], d["changes"])[0]
        root = E.parse(str(xp)).getroot() if xp else None
        for path, want in d["changes"].items():
            tg = _xml_targets(path, cfg)
            if isinstance(want, dict) or not tg:
                fields = want.items() if isinstance(want, dict) else []
                tg = [(path.split(".")[1], ("code", path.split(".")[2]), f) for f, _ in fields] if isinstance(want, dict) else []
                wants = dict(want) if isinstance(want, dict) else {}
            else:
                wants = None
            if root is None or not tg:
                rows.append([d["name"], path, str(want), "", "확인 불가(대상 없음)"]); bad += 1; continue
            for tb, cond, f in tg:
                exp = wants[f] if wants is not None else want
                els = [e for e in root.findall(NS + tb) if cond is None or e.findtext(NS + cond[0]) == cond[1]]
                got = els[0].findtext(NS + f) if els else None
                ok = got is not None and same_val(got, str(exp).lower() if isinstance(exp, bool) else exp)
                bad += 0 if ok else 1
                rows.append([d["name"], f"{path}" + (f".{f}" if wants is not None else ""), str(exp), "" if got is None else got, "반영" if ok else "불일치"])
    (rd / "입력반영검사.md").write_text(
        "# 설계안별 입력 반영 검사\n\n엔진이 읽은 `계산/<폴더>/NN_안/input.xml` 에서 변경 경로의 값을 다시 읽어 대조했습니다.\n\n" +
        md_table(["설계안", "변경 경로", "기대값", "input.xml 값", "판정"], rows) + f"\n\n- 불일치·확인 불가: {bad}건\n", encoding="utf-8")
    return bad


def summarize(rd, calc, pf):
    if calc is None:
        (rd / "오류.md").write_text("# 오류\n\n- 엔진 결과 폴더가 만들어지지 않음(실행로그.txt 참고)\n", encoding="utf-8"); return
    sm = json.loads((calc / "summary.json").read_text(encoding="utf-8"))
    month = {}
    with open(calc / "results_long.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["code"] in ("038", "021") and r["month"] != "M00":
                month.setdefault(r["code"], {}).setdefault(r["design"], {})[r["month"]] = r["value"]
    f2 = lambda x: "" if x in (None, "") else f"{float(x):,.2f}"
    rows, errs = [], []
    for rec in sm["designs"]:
        a = rec.get("annual") or {}
        m = rec.get("report_metrics") or {}
        ok = rec["ok"]
        rows.append([rec["name"], "기준" if rec["is_base"] else "대안", "성공" if ok else "실패",
                     ("" if a.get("039") in (None, "") else f"{float(a['039']):.6f}"), f2(rec.get("primary_saving_pct")) if not rec["is_base"] else "-",
                     f2((m.get("pyonga") or {}).get("일차에너지소요량합계")), (m.get("pyonga") or {}).get("등급", ""),
                     f2((m.get("자립률") or {}).get("에너지자립률")), f2(a.get("002")), f2(a.get("021")), f2(a.get("080"))])
        if not ok:
            errs.append(f"- {rec['name']}: 계산 실패 — {' / '.join(rec['errors'])}")
        elif rec.get("report_metrics_error"):
            errs.append(f"- {rec['name']}: 보고서 지표만 산출 안 함 — {rec['report_metrics_error']}")
        for w in rec.get("warnings") or []:
            errs.append(f"- {rec['name']}: 엔진 경고 — {w}")
    ms = [f"M{i:02}" for i in range(1, 13)]
    order = [r["name"] for r in sm["designs"]]
    mt = lambda c: md_table(["설계안"] + ms, [[n] + [f2(month[c][n].get(k)) for k in ms] for n in order if n in month.get(c, {})]) if month.get(c) else "(성공한 설계안 없음)"
    rel = calc.relative_to(rd).as_posix()
    txt = [f"# 결과 요약 — {rd.name}", "", "단위: kWh/㎡·년(CO2 kg/㎡·년). 절감률 = (기준 039 − 대안 039)/기준 039 × 100, 양수가 절감.",
           "일반 1차(039)와 등급용 1차(보고서 '일차에너지소요량합계')는 서로 다른 값입니다. 등급 숫자는 원본 1~10 숫자이며 인증 표기로 바꾸지 않습니다.", "",
           md_table(["설계안", "구분", "상태", "일반 1차(039)", "1차 절감률 %", "등급용 1차 합계", "등급 숫자", "에너지자립률 %", "요구량(002)", "소요량(021)", "CO2(080)"], rows),
           "", "## 일반 1차에너지(039)가 낮은 순", "",
           md_table(["순위", "설계안", "일반 1차(039)", "1차 절감률 %"], [[i, r[0], r[3], r[4]] for i, r in
                    enumerate(sorted([r for r in rows if r[2] == "성공"], key=lambda r: float(r[3].replace(",", ""))), 1)]),
           "", "## 월별 1차에너지 소요량(038, kWh)", "", "원본 엔진은 단위면적당 1차(039)를 연간(M00)만 산출하고 월별은 0이므로 월별은 038(건물 전체 kWh)로 표시합니다.", "", mt("038"),
           "", "## 월별 단위면적당 에너지 소요량(021, kWh/㎡)", "", mt("021"), "",
           "## 오류·경고", "", "\n".join(errs) if errs else "없음", "",
           f"상세: `{rel}/결과표.md`, `{rel}/연간비교.csv`, `{rel}/results_long.csv`(111항목×월), `{rel}/comparison.csv`, `{rel}/summary.json`"]
    (rd / "결과요약.md").write_text("\n".join(txt) + "\n", encoding="utf-8")
    (rd / "오류.md").write_text("# 오류·경고(계산 결과와 분리)\n\n" + ("\n".join(errs) if errs else "없음") + "\n", encoding="utf-8")
