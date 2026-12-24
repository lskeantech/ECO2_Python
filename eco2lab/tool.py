"""엔진 위치 탐지와 공식 템플릿(기상지역·프로필·선택목록) 조회. 계산 로직은 여기 없다.

- 개발 폴더: eco2py_cli.py (+ lab/template.xml)
- 독립 실행본: eco2.py (+ data/template.xml)
루트의 eco2.py 는 원본 호출 도구이므로 eco2py_cli.py 가 있으면 절대 쓰지 않는다.
"""
import importlib.util, sys
import xml.etree.ElementTree as E
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NS = "{http://tempuri.org/DS.xsd}"


def tool_info():
    dev = ROOT / "eco2py_cli.py"
    if dev.exists():
        return {"cli": dev, "template": "lab/template.xml", "cmd": "python eco2py_cli.py run", "kind": "개발 폴더"}
    sa = ROOT / "eco2.py"
    if sa.exists() and (ROOT / "data" / "template.xml").exists():
        txt = sa.read_text(encoding="utf-8")
        if "from eco2py import build" not in txt:
            raise RuntimeError("eco2.py 가 순수 Python 엔진 CLI가 아닙니다(원본 호출 도구 실행 금지).")
        return {"cli": sa, "template": "data/template.xml", "cmd": "python eco2.py run", "kind": "독립 실행본"}
    raise RuntimeError("순수 Python 엔진 CLI(eco2py_cli.py 또는 독립본 eco2.py)를 찾지 못했습니다.")


@lru_cache(None)
def cli_module():
    info = tool_info()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("_eco2lab_cli", info["cli"])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_mod():
    cli_module()
    from eco2py import build
    return build


@lru_cache(None)
def ref():
    """템플릿의 참조표: 기상지역(leaf), 프로필, 선택목록(gubun→이름들)."""
    root = E.parse(str(ROOT / tool_info()["template"])).getroot()
    rows = lambda t: [{c.tag[len(NS):]: (c.text or "") for c in e} for e in root.findall(NS + t)]
    wg = rows("weather_group")
    names = {w["code"]: w["name"] for w in wg}
    regions = {w["code"]: f"{names.get(w['code'][:2] + '0000', '')} {w['name']}".strip()
               for w in wg if len(w["code"]) == 6 and not w["code"].endswith("0000")}
    profiles = {p["code"]: p.get("설명", "") for p in rows("tbl_profile") if p.get("code") not in ("0", "")}
    choices = {}
    for c in rows("tbl_common"):
        if c.get("gubun") != "0000":
            choices.setdefault(c["gubun"], []).append(c["name"])
    return {"regions": regions, "region_names": {c: names[c] for c in regions}, "profiles": profiles, "choices": choices}
