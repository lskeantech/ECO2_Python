"""순수 Python 계산 진입점: DS XML -> 요구량 -> 월별(급탕 -> 공조 -> 난방 -> 냉방) -> 신재생 -> TReqUse.
외부 프로세스·.NET·원본 결과 사용 없음. 미지원 조건은 Unsupported 로 명시 실패(값 생성 안 함).
"""
from .dsio import DS
from .weather import Weather
from .demand import calc_demand, Unsupported
from .heating import calc_heating_month
from .cooling import calc_cooling_month
from .water import calc_water_month
from .summary import build_treq
from .air import calc_air_month
from . import renewables
from .usage_wf import usage_areas_wf, UNSUPPORTED_EXTRAS


def check_supported(ds):
    """원본에는 있으나 미이식인 입력을 사전 검사. 반환: 사유 리스트. (공조·AHU → air.py, 신재생 → renewables.py)"""
    why = []
    for z in ds.rows("tbl_zone"):
        if (z.get("조명부하산출방법") or "") == "계산치":
            why.append(f"존 {z['code']}: 조명부하 계산치(엔진은 입력된 계산치 값 사용=원본 동일. 실치수→계산치 산출은 metrics.lighting_calc/apply_lighting_calc)")
    why += renewables.check(ds)      # 태양광·풍력·외부전기도입·열원 연계는 renewables 에서 계산, 미지원만 사유 반환
    return why


def _blank0(v):
    """원본 Calculator.Set_Null(.., "0"): Trim()=="" 이면 "0"."""
    return "0" if (v or "").strip() == "" else v


def validate(ds):
    """원본 Calculator.validation() 의 계산 전 차단 검사(대화상자 후 계산 중단) 이식. 위반 시 원본 메시지로 ValueError.
    (비교는 원본처럼 Trim 없는 문자열 일치. 빈 냉난방공조는 원본 Set_Null 로 "(없음)" 이 되어 어느 분기에도 해당하지 않음)"""
    for r in ds.rows("tbl_new"):
        if r.get("기기종류") == "수열" and ((r.get("가동연료") or "").strip() == "" or "없음" in (r.get("가동연료") or "")):
            raise ValueError("수열시스템의 가동연료가 정의되어 있지 않습니다.")
    for z in ds.rows("tbl_zone"):
        a, oa = z.get("냉난방공조"), z.get("외기부하처리여부") == "예"
        h0, c0 = _blank0(z.get("공조난방생산기기")) == "0", _blank0(z.get("공조냉방생산기기")) == "0"
        if a == "냉난방" and (h0 or c0):
            raise ValueError("입력존에서 공조방식에 대응하는 공조냉난방생산기기가 지정되지 않은 것이 있습니다.")
        if (a == "난방" or (a == "냉방" and oa)) and h0:
            raise ValueError("입력존에서 공조방식에 대응하는 공조난방생산기기가 지정되지 않은 것이 있습니다.")
        if (a == "냉방" or (a == "난방" and oa)) and c0:
            raise ValueError("입력존에서 공조방식에 대응하는 공조냉방생산기기가 지정되지 않은 것이 있습니다.")
        if a == "환기" and oa and (h0 or c0):
            raise ValueError("입력존에서 외기부하처리에 따른 공조냉난방생산기기가 지정되지 않은 것이 있습니다.")


def calculate(xml_path, strict=True):
    ds = DS(xml_path)
    validate(ds)       # 원본 Calculator.Start: FixData → validation 실패 시 계산 안 함
    why = check_supported(ds)
    if strict and any("계산치" not in w for w in why):
        raise Unsupported("; ".join(why))
    wx = Weather(ds)
    dem = calc_demand(ds, wx)
    water, air, heat, cool = {}, {}, {}, {}
    for m in range(1, 13):
        # 원본 CZone 월 순서: 급탕 -> 공조(공조 요구량 보정) -> 난방 -> 냉방.
        # CHeating 필드가 급탕·난방 사이에 이어지고(port_heat), 난방·냉방은 공조 결과 키를 읽음(port_air).
        water[m] = calc_water_month(ds, dem, wx, m)
        air[m] = calc_air_month(ds, dem, wx, m)
        heat[m] = calc_heating_month(ds, dem, wx, m)
        cool[m] = calc_cooling_month(ds, dem, wx, m)
    prod = renewables.calc_production(ds, wx)
    renewables.merge_heat(prod, water, heat, cool)          # 설비 연결 신재생(태양열·지열·수열·열병합) 생산량
    treq = build_treq(ds, dem, heat, cool, water, air=air, prod=prod)
    # 사용면적 가중치(WF): 원본 C사용면적.Calc 이식, TReqUse 밖(원본 출력 <사용면적> *_WF 와 대조)
    return {"treq": treq, "demand": dem, "warnings": why, "air": air,
            "usage_wf": usage_areas_wf(ds), "unsupported_extras": dict(UNSUPPORTED_EXTRAS),
            "prod": prod, "ds": ds}   # port_metrics: metrics.report_metrics 입력
