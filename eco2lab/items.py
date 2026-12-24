"""한글 항목 사전, 단위 포함 값 해석, 경로 해석, 활성 조건. 단위 환산은 하지 않는다(정해진 단위만 허용).
예외: 두께 mm→m 는 정확한 SI 접두어 변환이라 허용."""
import difflib, re
from decimal import Decimal, InvalidOperation
from . import tool

NUM = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$")


def norm_unit(u):
    u = (u or "").strip().lower().replace(" ", "")
    for a, b in (("㎡", "m2"), ("m²", "m2"), ("㎥", "m3"), ("m³", "m3"), ("°c", "degc"), ("℃", "degc"),
                 ("·", ""), ("*", ""), ("(", ""), (")", ""), ("회/h", "1/h"), ("회/시", "1/h"), ("h-1", "1/h"), ("h⁻¹", "1/h")):
        u = u.replace(a, b)
    return u


# 종류: (허용 단위→배율(정확한 십진 환산만), 표시 단위, 물리 조건(하한, 하한포함, 상한, 상한포함), 참고 범위)
# 물리 조건 위반은 거부, 참고 범위 밖은 경고만 한다. 참고 범위는 입력 실수 확인용 도구 기준이며 ECO2 공식 한계가 아니다.
_POS = ("0", False, None, False)        # > 0
_NN = ("0", True, None, False)          # >= 0
KINDS = {
    "U": ({"w/m2k": 1, "w/m2degc": 1}, "W/㎡K", _POS, ("0.05", "7")),
    "SHGC": ({"": 1, "-": 1, "%": "0.01"}, "-", ("0", False, "1", True), ("0.05", "0.95")),
    "n50": ({"1/h": 1, "/h": 1, "ach": 1}, "1/h(n50)", _NN, ("0.05", "30")),
    "W/m2": ({"w/m2": 1}, "W/㎡", _NN, ("0", "60")),
    "m2": ({"m2": 1}, "㎡", _POS, None),
    "m": ({"m": 1, "cm": "0.01", "mm": "0.001"}, "m", _POS, ("1", "30")),
    "m3": ({"m3": 1}, "㎥", _POS, None),
    "ratio": ({"": 1, "-": 1}, "-", _POS, ("0.3", "15")),
    "%": ({"%": 1}, "%", _POS, ("20", "130")),
    "kW": ({"kw": 1}, "kW", _POS, None),
    "degC": ({"degc": 1}, "℃", None, ("0", "100")),
    "count": ({"": 1, "개": 1, "대": 1}, "개", _NN, None),
    "len_m": ({"m": 1}, "m", _NN, None),
    "isjugo": ({"": 1}, "코드", ("1", True, None, False), None),
    "k": ({"w/mk": 1, "w/mdegc": 1}, "W/mK", _POS, ("0.001", "500")),
    "R": ({"m2k/w": 1, "m2degc/w": 1}, "㎡K/W", _NN, ("0", "1")),
    "thick": ({"m": 1, "cm": "0.01", "mm": "0.001"}, "m", _POS, ("0.0001", "5")),
    "lx": ({"lx": 1, "럭스": 1}, "lx", _POS, ("1", "5000")),
    "plain": ({"": 1}, "ECO2 입력 단위", _NN, None),
    "frac": ({"": 1, "-": 1, "%": "0.01"}, "-", ("0", False, "1", True), None),
}

# (표준 이름, 별칭, 대상, 종류). 대상: ("mat",면형태,속성) ("zone",필드) ("hvac",키,필드) ("bld",필드)
ITEMS = [
    ("외벽 U", ["외벽 열관류율", "외벽U", "벽체 U"], ("mat", "외벽(벽체)", "U"), "U"),
    ("지붕 U", ["지붕 열관류율", "지붕U"], ("mat", "외벽(지붕)", "U"), "U"),
    ("바닥 U", ["바닥 열관류율", "바닥U"], ("mat", "외벽(바닥)", "U"), "U"),
    ("창 U", ["창호 U", "외부창 U", "창 열관류율", "창U"], ("mat", "외부창", "U"), "U"),
    ("창 SHGC", ["SHGC", "창 일사에너지투과율", "외부창 SHGC"], ("mat", "외부창", "SHGC"), "SHGC"),
    ("침기율 n50", ["침기율", "n50"], ("zone", "침기율"), "n50"),
    ("조명부하", ["조명에너지부하율", "조명 부하", "조명밀도", "LPD"], ("zone", "조명에너지부하율입력치"), "W/m2"),
    ("존 면적", ["면적", "실면적"], ("zone", "면적"), "m2"),
    ("천장고", [], ("zone", "천장고p"), "m"),
    ("순실체적", ["실체적"], ("zone", "순실체적"), "m3"),
    ("실용도", ["프로필", "용도프로필"], ("zone", "프로필"), "profile"),
    ("열저장능력", [], ("zone", "열저장능력"), ("choice", "1023")),
    ("열교", ["열교가산치"], ("zone", "열교가산치"), ("choice", "1022")),
    ("냉난방방식", [], ("zone", "냉난방방식"), ("choice", "1000")),
    ("공조방식", ["냉난방공조"], ("zone", "냉난방공조"), ("choice", "1001")),
    ("외기부하처리", ["외기부하처리여부"], ("zone", "외기부하처리여부"), ("choice", "1027")),
    ("야간운전", ["야간운전방식"], ("zone", "야간운전방식"), ("choice", "1002")),
    ("주말운전", ["주말운전방식"], ("zone", "주말운전방식"), ("choice", "1002")),
    ("조명부하산출방법", [], ("zone", "조명부하산출방법"), ("choice", "1031")),
    ("냉방 EER", ["냉방 COP", "열성능비"], ("hvac", "cooling", "열성능비"), "ratio"),
    ("냉방 용량", ["냉동기용량"], ("hvac", "cooling", "냉동기용량"), "kW"),
    ("난방 HP 정격7", ["히트난방정격7"], ("hvac", "heating", "히트난방정격7"), "ratio"),
    ("난방 HP 정격10", ["히트난방정격10"], ("hvac", "heating", "히트난방정격10"), "ratio"),
    ("난방 HP 용량", ["히트난방용량"], ("hvac", "heating", "히트난방용량"), "kW"),
    ("난방 보일러 효율", ["보일러 효율", "정격보일러효율"], ("hvac", "heating", "정격보일러효율"), "%"),
    ("급탕 보일러 효율", ["급탕 효율"], ("hvac", "hot_water", "정격보일러효율"), "%"),
    ("지역", ["기상지역", "지역코드"], ("bld", "buildarea"), "region"),
    ("건물명", [], ("bld", "buildname"), "text"),
    ("건물용도코드", ["isjugo"], ("bld", "isjugo"), "isjugo"),
]
SURF = re.compile(r"^(남동|남서|북동|북서|남|북|동|서|수평)\s*측?\s*(외부창|창|외벽)\s*면적$")
_ALIAS = {}
for _n, _al, _t, _k in ITEMS:
    for _a in [_n] + _al:
        _ALIAS[_a.replace(" ", "").lower()] = (_n, _t, _k)
ZONE_FIELD_KIND = {t[1]: k for _, _, t, k in ITEMS if t[0] == "zone"}


def item_names():
    return [n for n, *_ in ITEMS] + ["<방위>측 창 면적", "<방위>측 외벽 면적"]


def raw_of(v):
    """{"값","출처","비고"} 또는 값 → (값, 출처, 비고)"""
    if isinstance(v, dict) and "값" in v:
        return v["값"], v.get("출처"), v.get("비고")
    return v, None, None


def is_blank(v):
    return v is None or (isinstance(v, str) and v.strip() == "") or v == [] or v == {}


def to_num(d):
    d = d.normalize()
    return int(d) if d == d.to_integral_value() else float(str(d))


def parse_value(kind, raw, label, warns=None):
    """반환 (값, 표시문자열). 거부는 ValueError(한글 사유). 참고 범위 밖이면 warns 에 경고 추가."""
    if is_blank(raw):
        raise ValueError(f"{label}: 빈 값")
    if isinstance(kind, tuple) and kind[0] == "choice":
        s = str(raw).strip()
        opts = tool.ref()["choices"].get(kind[1], [])
        if s not in opts:
            raise ValueError(f"{label}: '{s}' 는 선택값이 아님(가능: {', '.join(opts)})")
        return s, s
    if kind == "text":
        return str(raw).strip(), str(raw).strip()
    if kind == "profile":
        return resolve_profile(raw, label)
    if kind == "region":
        return resolve_region(raw, label)
    if isinstance(raw, bool):
        raise ValueError(f"{label}: 숫자가 아님({raw!r})")
    units, disp, hard, soft = KINDS[kind]
    if isinstance(raw, (int, float)):
        num, unit = Decimal(str(raw)), ""
        if "" not in units:
            raise ValueError(f"{label}: 단위 누락 — '{raw} {disp}' 처럼 단위를 붙여 주세요")
    else:
        m = NUM.match(str(raw))
        if not m:
            raise ValueError(f"{label}: 숫자를 읽을 수 없음({raw!r})")
        try:
            num = Decimal(m.group(1))
        except InvalidOperation:
            raise ValueError(f"{label}: 숫자 오류({raw!r})")
        unit = norm_unit(m.group(2))
        if unit not in units:
            raise ValueError(f"{label}: 단위 '{m.group(2)}' 불가(허용: {', '.join(u or '무단위' for u in units)}). 그 밖의 단위는 환산하지 않음")
    conv = ""
    if units[unit] != 1:
        conv = f" ← {raw}"
        num = num * Decimal(str(units[unit]))
    if not num.is_finite():
        raise ValueError(f"{label}: 숫자 오류({raw!r})")
    if hard:
        lo, loi, hi, hii = hard
        if (lo is not None and (num < Decimal(lo) or (num == Decimal(lo) and not loi))) or \
           (hi is not None and (num > Decimal(hi) or (num == Decimal(hi) and not hii))):
            rng = f"{'≥' if loi else '>'}{lo}" + (f", {'≤' if hii else '<'}{hi}" if hi is not None else "")
            raise ValueError(f"{label}: 물리적으로 불가능한 값 {raw} (조건 {rng} {disp})")
    if kind in ("count", "isjugo") and num != num.to_integral_value():
        raise ValueError(f"{label}: 정수여야 함({raw})")
    if soft and not (Decimal(soft[0]) <= num <= Decimal(soft[1])) and warns is not None:
        warns.append(f"{label}: {raw} 는 참고 범위 {soft[0]}~{soft[1]} {disp} 밖 — 값 확인 필요(도구 참고 범위, ECO2 공식 한계 아님)")
    v = to_num(num)
    return (str(v) if kind == "isjugo" else v), f"{v} {disp}{conv}".strip()


def resolve_profile(raw, label):
    pf = tool.ref()["profiles"]
    s = str(raw).strip()
    if s in pf:
        return s, f"{s} {pf[s]}"
    if s.isdigit() and s.zfill(4) in pf:
        return s.zfill(4), f"{s.zfill(4)} {pf[s.zfill(4)]}"
    hit = [c for c, n in pf.items() if s and s.replace(" ", "") in n.replace(" ", "")]
    if len(hit) == 1:
        return hit[0], f"{hit[0]} {pf[hit[0]]}"
    raise ValueError(f"{label}: 실용도 '{s}' " + ("모호함: " + ", ".join(f"{c} {pf[c]}" for c in hit) if hit else
                                                 "없음(가능: " + ", ".join(f"{c} {n}" for c, n in pf.items()) + ")"))


def resolve_region(raw, label):
    rg = tool.ref()["regions"]
    s = str(raw).strip()
    if s in rg:
        return s, f"{s} {rg[s]}"
    key = s.replace(" ", "")
    hit = [c for c, n in rg.items() if key in (n.replace(" ", ""), tool.ref()["region_names"][c])]
    if len(hit) == 1:
        return hit[0], f"{hit[0]} {rg[hit[0]]}"
    if hit:
        raise ValueError(f"{label}: '{s}' 모호함 → 코드로 지정: " + ", ".join(f"{c}({rg[c]})" for c in hit))
    raise ValueError(f"{label}: 기상지역 '{s}' 없음" + suggest(s, [n.split(" ")[-1] for n in rg.values()]))


def suggest(s, pool):
    near = difflib.get_close_matches(s, pool, n=3, cutoff=0.5)
    return f" (혹시: {', '.join(near)}?)" if near else ""


def _zones(cfg):
    """[(존경로접두어, 존dict, 존코드)] — 단일 존 'zone' 또는 다존 'zones'."""
    if "zones" in cfg:
        return [(f"zones.{c}", z, c) for c, z in cfg["zones"].items()]
    return [("zone", cfg.get("zone", {}), "0001")]


def resolve(name, cfg):
    """한글 항목 또는 DS 경로 → {path, kind, item}. name 끝에 @존코드 로 존 지정(다존)."""
    zq = None
    if "@" in name:
        name, zq = [x.strip() for x in name.split("@", 1)]
    if "." in name:                                     # DS 경로 직접 지정
        return {"path": name, "kind": None, "item": name, "target": ("raw",)}
    key = name.replace(" ", "").lower()
    m = SURF.match(name.strip())
    if m:
        ori, part = m.group(1), "외부창" if m.group(2) in ("창", "외부창") else "외벽"
        idx = [i for i, s in enumerate(cfg.get("surfaces", [])) if s.get("방위") == ori and s.get("부위") == part
               and (zq is None or s.get("zone_code") == zq)]
        if len(idx) != 1:
            raise ValueError(f"{name}: 해당 면이 {len(idx)}개 → 'surfaces.<번호>.면적' 로 직접 지정 필요")
        return {"path": f"surfaces.{idx[0]}.면적", "kind": "m2", "item": name, "target": ("surf",)}
    if key not in _ALIAS:
        raise ValueError(f"알 수 없는 항목 '{name}'" + suggest(name, [a for n, al, *_ in ITEMS for a in [n] + al]))
    std, t, kind = _ALIAS[key]
    if t[0] == "mat":
        mats = [n for n, m in cfg.get("materials", {}).items() if m.get("면형태") == t[1]]
        if len(mats) != 1:
            raise ValueError(f"{std}: 면형태 '{t[1]}' 자재가 {len(mats)}개({', '.join(mats)}) → 'materials.<자재명>.{t[2]}' 로 지정")
        return {"path": f"materials.{mats[0]}.{t[2]}", "kind": kind, "item": std, "target": t}
    if t[0] == "zone":
        zs = _zones(cfg)
        if zq:
            zs = [z for z in zs if z[2] == zq]
        if len(zs) != 1:
            raise ValueError(f"{std}: 존이 {len(zs)}개 → '{std}@<존코드>' 로 지정")
        return {"path": f"{zs[0][0]}.{t[1]}", "kind": kind, "item": std + (f"@{zs[0][2]}" if "zones" in cfg else ""), "target": t}
    if t[0] == "hvac":
        return {"path": f"hvac.{t[1]}.{t[2]}", "kind": kind, "item": std, "target": t}
    return {"path": f"building.{t[1]}", "kind": kind, "item": std, "target": t}


def inactive_reason(r, cfg):
    """변경 후 설계안(cfg)에서 이 항목이 계산에 쓰이지 않으면 사유 문자열."""
    t, p = r["target"], r["path"].split(".")
    if p[0] == "materials":
        if not any(s.get("자재") == p[1] for s in cfg.get("surfaces", [])):
            return f"자재 '{p[1]}' 를 쓰는 면이 없음"
        if p[2] == "SHGC" and cfg["materials"][p[1]].get("면형태") != "외부창":
            return "창이 아닌 자재의 SHGC"
    if t[0] == "zone" and t[1] == "조명에너지부하율입력치":
        z = dict(_zones(cfg)[0][1]) if p[0] == "zone" else cfg["zones"][p[1]]
        if z.get("조명부하산출방법") != "입력치":
            return f"조명부하산출방법이 '{z.get('조명부하산출방법')}'(입력치 아님)"
    if t[0] == "hvac":
        dev = (cfg.get("hvac") or {}).get(t[1])
        if not dev:
            return f"설비 hvac.{t[1]} 가 없음"
        way = dev.get("열생산기기방식") or dev.get("냉동기방식")
        need = {"히트난방정격7": ("히트펌프",), "히트난방정격10": ("히트펌프",), "히트난방용량": ("히트펌프",),
                "정격보일러효율": ("보일러", "전기보일러"), "열성능비": ("압축식", "압축식(LNG)"), "냉동기용량": ("압축식", "압축식(LNG)", "흡수식")}
        if t[2] in need and way not in need[t[2]]:
            return f"hvac.{t[1]} 방식이 '{way}' 이라 {t[2]} 미사용"
        link = {"heating": "열생산난방생산기기", "hot_water": "열생산급탕생산기기", "cooling": "열생산냉방생산기기"}.get(t[1])
        if link and "zones" in cfg:          # 다존: 명시 연결이 없으면 공유, 다른 코드면 그 존은 이 기기를 쓰지 않음
            users = [c for c, z in cfg["zones"].items() if z.get(link) in (None, "", dev.get("code"))]
            if not users:
                return f"모든 존이 다른 기기에 연결되어 hvac.{t[1]}({dev.get('code')}) 미사용"
        if t[1] == "cooling":
            zs = [z for _, z, _ in _zones(cfg)]
            if all(z.get("냉난방방식") not in ("냉방", "냉난방") for z in zs):
                return "냉방하는 존이 없음"
    return None
