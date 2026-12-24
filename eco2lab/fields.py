"""모델 전체 필드 검사(기준안·각 설계안): 열거값·부호를 엔진에 넘기기 전에 확인한다.

verification/stress/ISSUES.md I-3·I-4: 원본과 엔진은 잘못된 열거값(사용연료 'LNG', 냉난방방식 '냉난', 운전 '정상',
열교 '없음')과 음수(침기율·면적)를 거부하지 않고 다른 분기로 계산한다. lab은 이런 입력을 계산기로 보내지 않는다.
선택 목록은 공식 템플릿 tbl_common 에서 읽는다(목록을 코드에 새로 만들지 않음).
"""
from .items import KINDS, ZONE_FIELD_KIND, parse_value

C = lambda g: ("choice", g)
ZONE = dict(ZONE_FIELD_KIND, 인공광원=C("1024"), 조명방식=C("1025"), 실깊이="m", 실너비="m", 작업면높이="m", 보수율="frac", 요구조도="lx")
SURF = {"면적": "m2", "방위": C("1007"), "부위": C("1067"), "블라인드유무": C("1032"), "블라인드위치": C("1068")}
MAT = {"U": "U", "SHGC": "SHGC", "면형태": C("1088")}
HEAT = {"열생산기기방식": C("1020"), "사용연료": C("1021"), "히트연료": C("1066"), "히트펌프시스템종류": C("1087"), "보일러방식": C("1036"),
        "펌프제어": C("1043"), "신재생연결여부": C("1044"), "히트난방용량": "kW", "보일러정격출력": "kW", "히트난방정격7": "ratio",
        "히트난방정격10": "ratio", "정격보일러효율": "%", "보일러대수": "count", "히트배관길이": "len_m"}
COOL = {"냉동기방식": C("1046"), "냉동기종류": C("1047"), "냉동기압축방식": C("1048"), "냉동기설비시스템": C("1050"), "제어방식": C("1051"),
        "신재생연결여부": C("1044"), "냉동기용량": "kW", "열성능비": "ratio"}
SUPPLY = {"열공급시스템": C("1045"), "전기난방제어": C("1033"), "바닥난방열제어": C("1033"), "팬송풍기수": "count", "추가펌프수": "count"}
KONGJO = {"공조방식": C("1026"), "가습기유형": C("1015"), "열교환기유형": C("1016"), "리턴공기혼합여부": C("1054"), "외기냉방제어유무": C("1032")}
NEW = {"기기종류": C("1028")}
TABLES = {"tbl_nanbangkiki": HEAT, "tbl_nangbangkiki": COOL, "tbl_kongkub": SUPPLY, "tbl_kongjo": KONGJO, "tbl_new": NEW}
HVAC = {"heating": HEAT, "hot_water": HEAT, "cooling": COOL, "heat_supply": SUPPLY}
# 대화 용어 → ECO2 항목값 안내(자동 치환하지 않음: 에이전트가 해석에 기록하고 항목값으로 입력)
TERM = {"LNG": "천연가스", "도시가스": "천연가스", "LPG": "액화가스", "등유": "난방유", "경유": "난방유", "정상": "정상가동",
        "냉난": "냉난방", "없음": "(없음)", "바닥난방": "바닥난방(열)"}


def _one(rules, field, val, path, label, problems, warns):
    kind = rules.get(field)
    if kind is None or val is None or (isinstance(val, str) and val.strip() == "" and kind[0] != "choice"):
        return
    try:
        if isinstance(kind, tuple) or kind in ("region", "profile"):
            parse_value(kind, str(val).strip(), path)
        elif kind in KINDS:
            unit = next(u for u, f in KINDS[kind][0].items() if f == 1)
            parse_value(kind, f"{val} {unit}".strip() if not isinstance(val, bool) else val, path, warns)
    except ValueError as e:
        hint = TERM.get(str(val).strip())
        problems.append(f"{label}: {e}" + (f" → 대화 용어 '{val}'은 ECO2 항목값 '{hint}'로 해석해 입력하고 해석에 기록하세요" if hint else ""))


def validate_model(cfg, label, problems, warns):
    """cfg(eco2py base 형식) 전체를 검사해 problems/warns 에 추가."""
    zs = cfg.get("zones") or ({"0001": cfg["zone"]} if cfg.get("zone") else {})
    pre = "zones" if "zones" in cfg else "zone"
    for code, z in zs.items():
        for f, v in (z or {}).items():
            _one(ZONE, f, v, f"{pre}.{code}.{f}" if pre == "zones" else f"zone.{f}", label, problems, warns)
    for i, s in enumerate(cfg.get("surfaces") or []):
        for f, v in s.items():
            _one(SURF, f, v, f"surfaces.{i}.{f}", label, problems, warns)
    for m, d in (cfg.get("materials") or {}).items():
        for f, v in (d or {}).items():
            _one(MAT, f, v, f"materials.{m}.{f}", label, problems, warns)
    for key, d in (cfg.get("hvac") or {}).items():
        for f, v in (d or {}).items() if isinstance(d, dict) else ():
            _one(HVAC.get(key, {}), f, v, f"hvac.{key}.{f}", label, problems, warns)
    for t, rows in (cfg.get("tables") or {}).items():
        for code, row in (rows or {}).items():
            for f, v in (row or {}).items() if isinstance(row, dict) else ():
                _one(TABLES.get(t, {}), f, v, f"tables.{t}.{code}.{f}", label, problems, warns)
    b = cfg.get("building") or {}
    if b.get("buildarea") not in (None, ""):
        _one({"buildarea": "region"}, "buildarea", b["buildarea"], "building.buildarea", label, problems, warns)
    if b.get("isjugo") not in (None, ""):
        _one({"isjugo": "isjugo"}, "isjugo", b["isjugo"], "building.isjugo", label, problems, warns)
