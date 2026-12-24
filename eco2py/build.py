"""설계 조건 JSON -> ECO2 DS XML 생성 (eco2py 독립판: 표준 라이브러리 xml.etree 사용, 원본 호출 도구의 model.py 와 동일 규칙)."""
import copy, json
from pathlib import Path
import xml.etree.ElementTree as E
E.register_namespace("", "http://tempuri.org/DS.xsd")

NS = "{http://tempuri.org/DS.xsd}"
_FIELDS = json.loads((Path(__file__).with_name("ds_fields.json")).read_text(encoding="utf-8"))
SECTIONS = ("building", "zone", "zones", "materials", "surfaces", "hvac", "tables")
ZONE_LINKS = ("열생산난방생산기기", "열생산급탕생산기기", "열생산냉방생산기기", "냉난방열공급시스템")
_LINK_TABLE = {"열생산난방생산기기": "tbl_nanbangkiki", "열생산급탕생산기기": "tbl_nanbangkiki",
               "열생산냉방생산기기": "tbl_nangbangkiki", "냉난방열공급시스템": "tbl_kongkub"}


def _no_dup(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"JSON 키 중복: {k!r} (존 코드·재료명 등은 한 번만)")
        d[k] = v
    return d


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"), object_pairs_hook=_no_dup)


def zone_map(cfg):
    """단일 zone 또는 다존 zones 를 {코드: 필드} 로 검사·정리. 단일 zone 은 {'0001': zone}."""
    if "zone" in cfg and "zones" in cfg:
        raise ValueError("base 에 zone 과 zones 를 함께 쓸 수 없음(하나만)")
    if "zones" not in cfg:
        if "zone" not in cfg:
            raise ValueError("base 에 zone 또는 zones 필요")
        return {"0001": cfg["zone"]}, False
    zs = cfg["zones"]
    if not isinstance(zs, dict) or not zs:
        raise ValueError("zones 는 {'0001': {...}, '0002': {...}} 형태의 비어 있지 않은 사전")
    for c, z in zs.items():
        if not (isinstance(c, str) and len(c) == 4 and c.isdigit() and c != "0000"):
            raise ValueError(f"존 코드는 4자리 숫자 문자열('0001'~'9999'): {c!r}")
        if not isinstance(z, dict):
            raise ValueError(f"zones.{c} 는 필드 사전이어야 함")
        if "code" in z and str(z["code"]) != c:
            raise ValueError(f"zones.{c}.code={z['code']!r} 가 키와 다름(code 는 키로만 지정)")
    return zs, True


def get_path(d, path):
    cur = d
    for k in path.split("."):
        cur = cur[int(k)] if isinstance(cur, list) else cur[k]
    return cur


def set_path(d, path, value):
    keys = path.split(".")
    cur = d
    for k in keys[:-1]:
        if isinstance(cur, list):
            cur = cur[int(k)]
        else:
            if k not in cur and keys[0] == "tables":
                cur[k] = {}             # tables.<표>.<코드>.<필드> 는 변경안에서 새로 만들 수 있음
            cur = cur[k]
    last = keys[-1]
    if isinstance(cur, list):
        before = cur[int(last)]; cur[int(last)] = value
    else:
        if last not in cur and len(keys) == 1:
            raise KeyError(f"존재하지 않는 최상위 항목: {path} (가능: {', '.join(SECTIONS)})")
        before = cur.get(last); cur[last] = value      # 없는 필드는 새로 추가(필드명은 build 시 DS 필드 목록으로 검사)
    return before


def apply_changes(base_cfg, changes):
    cfg = copy.deepcopy(base_cfg)
    hist = []
    for path, val in (changes or {}).items():
        before = set_path(cfg, path, val)
        hist.append({"path": path, "before": before, "after": val})
    return cfg, hist


def _row(root, table, code, fields):
    init = root.find(NS + table)
    if init is None:
        raise ValueError(f"템플릿에 테이블 없음: {table}")
    same = [e for e in root.findall(NS + table) if code is not None and e.findtext(NS + "code") == code]
    if code is None:
        r = init
    elif same:
        r = same[0]                     # 템플릿에 같은 코드 행이 있으면 갱신
    else:
        r = copy.deepcopy(init); root.append(r)
        fields = dict(fields, code=code)
    known = _FIELDS.get(table)
    for k, v in fields.items():
        if v is None:
            continue
        if known is not None and k not in known:
            raise ValueError(f"{table} 에 없는 필드명: {k!r} (오타 확인; eco2py/ds_fields.json 참고)")
        c = r.find(NS + k)
        if c is None:
            c = E.SubElement(r, NS + k)
        c.text = str(v).lower() if isinstance(v, bool) else str(v)
    return r


def build_xml(cfg, template, out_path):
    """cfg로 DS XML 작성. 반환: 생성 메타(자재코드 매핑, 존 코드 등)."""
    out_path = Path(out_path)
    if out_path.exists():
        raise FileExistsError(out_path)
    zones, multi = zone_map(cfg)
    mats = cfg["materials"]
    surf_zone = []
    for i, s in enumerate(cfg["surfaces"]):
        if s.get("자재") not in mats:
            raise ValueError(f"surfaces.{i}.자재 {s.get('자재')!r} 가 materials 에 없음")
        if "존분류" in s:
            raise ValueError(f"surfaces.{i}: 존분류 직접 입력 금지(zone_code 사용)")
        zc = s.get("zone_code", None if multi else "0001")
        if zc is None:
            raise ValueError(f"surfaces.{i}: 다존 입력은 zone_code 필수({', '.join(zones)})")
        if zc not in zones:
            raise ValueError(f"surfaces.{i}.zone_code {zc!r} 존 없음({', '.join(zones)})")
        surf_zone.append(zc)
    if multi:
        empty = [c for c in zones if c not in surf_zone]
        if empty:
            raise ValueError(f"면이 하나도 없는 존: {', '.join(empty)}")
    tree = E.parse(str(template)); root = tree.getroot()
    _row(root, "tbl_Desc", None, cfg["building"])
    zrows = {}
    for n, (zc, z) in enumerate(zones.items(), 1):
        zz = {k: v for k, v in z.items() if k != "code"}
        if multi:
            zz.setdefault("sortkey", n)
        zrows[zc] = zz
    hv = cfg.get("hvac", {})
    for key, table, zfield in [("heating", "tbl_nanbangkiki", "열생산난방생산기기"),
                               ("hot_water", "tbl_nanbangkiki", "열생산급탕생산기기"),
                               ("cooling", "tbl_nangbangkiki", "열생산냉방생산기기")]:
        spec = hv.get(key)
        if spec:
            code = spec["code"]
            if not any(e.findtext(NS + "code") == code for e in root.findall(NS + table)):
                _row(root, table, code, {k: v for k, v in spec.items() if k != "code"})
            for zz in zrows.values():
                if multi:
                    zz.setdefault(zfield, code)      # 다존: 명시 연결 우선, 없으면 공유
                else:
                    zz[zfield] = code                # 단일 존: 기존 동작 유지
    if hv.get("heat_supply"):
        _row(root, "tbl_kongkub", "0001", hv["heat_supply"])
        for zz in zrows.values():
            if multi:
                zz.setdefault("냉난방열공급시스템", "0001")
            else:
                zz["냉난방열공급시스템"] = "0001"
    for zc, zz in zrows.items():
        _row(root, "tbl_zone", zc, zz)
    for table, rows in (cfg.get("tables") or {}).items():     # 공조(tbl_kongjo)·신재생(tbl_new)·분배펌프(tbl_bunbae) 등 임의 표 행
        if table in ("tbl_zone", "tbl_myoun", "tbl_yk", "tbl_Desc"):
            raise ValueError(f"tables 에서 {table} 은 쓰지 않음(zone/zones/surfaces/materials/building 사용)")
        for code, f in rows.items():
            _row(root, table, code, f)
    if multi:      # 명시 연결 대상이 실제 표에 있는지(0 = 없음은 허용)
        for zc, zz in zrows.items():
            for f in ZONE_LINKS:
                v = zz.get(f)
                if v not in (None, "0", 0) and not any(e.findtext(NS + "code") == str(v) for e in root.findall(NS + _LINK_TABLE[f])):
                    raise ValueError(f"zones.{zc}.{f}={v!r}: {_LINK_TABLE[f]} 에 해당 코드 없음")
    mat_code = {}
    for i, (name, m) in enumerate(mats.items(), 1):
        code = f"{i:04}"; mat_code[name] = code
        f = {"설명": name, "면형태": m["면형태"], "열관류율": m["U"]}
        if m.get("SHGC") is not None:
            f.update(창호열관류율=m["U"], 일사에너지투과율=m["SHGC"], 투과율=m["SHGC"], 발코니창호여부="false")
        _row(root, "tbl_yk", code, f)
    skip = ("부위", "방위", "면적", "자재", "수평차양각", "수직차양각", "블라인드유무", "zone_code")
    for i, s in enumerate(cfg["surfaces"], 1):
        code = mat_code[s["자재"]]
        win = mats[s["자재"]].get("SHGC") is not None
        # 열관류율2 = tbl_yk 코드 연결(열관류율2 지정 시 직접값 무시됨을 민감도로 확인)
        # 투과율 = 창 SHGC 직접값(코드 아님; 민감도로 확인)
        _row(root, "tbl_myoun", f"{i:04}", {
            "설명": s["방위"] + s["부위"], "건축부위방식": s["부위"], "방위": s["방위"],
            "건축부위면적": s["면적"], "열관류율": mats[s["자재"]]["U"], "열관류율2": code,
            "투과율": mats[s["자재"]]["SHGC"] if win else "0", "수평차양각": s.get("수평차양각", 0),
            "수직차양각": s.get("수직차양각", 0), "블라인드유무": s.get("블라인드유무", "무"),
            "존분류": surf_zone[i - 1], "sortkey": i,
            **{k: v for k, v in s.items() if k not in skip}})
    tree.write(str(out_path), encoding="utf-8", xml_declaration=True)
    return {"material_codes": mat_code, "zone_codes": list(zrows)}


def read_back(xml_path):
    """검증용: 생성된 XML의 주요 값 읽기."""
    root = E.parse(str(xml_path)).getroot()
    g = lambda e, k: e.findtext(NS + k)
    rows = lambda t: [e for e in root.findall(NS + t) if g(e, "code") not in ("0", None)]
    return {
        "zone": {g(e, "code"): {c.tag[len(NS):]: c.text for c in e} for e in rows("tbl_zone")},
        "yk": {g(e, "code"): {c.tag[len(NS):]: c.text for c in e} for e in rows("tbl_yk")},
        "myoun": {g(e, "code"): {c.tag[len(NS):]: c.text for c in e} for e in rows("tbl_myoun")},
    }
