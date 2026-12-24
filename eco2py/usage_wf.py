"""사용면적 가중치(WF): 원본 C사용면적.Calc 의 H_WF/C_WF/L_WF/W_WF/V_WF 독립 이식.
근거: tmp/analysis/C사용면적.ps·.il (Calc). 결과는 원본 출력 XML <사용면적> 행의 *_WF 열과 대조한다.
등급용 1차에너지·에너지자립률·조명 계산치 산출은 metrics.py(원본 보고서·존 입력폼 식 이식)가 맡는다. 아래 UNSUPPORTED_EXTRAS 는 아직 미지원인 보고서 항목만 안내한다.
"""
from decimal import Decimal, ROUND_HALF_EVEN
from .num import D, ZERO, to_dec, fl

Q3 = Decimal("0.001")


def _r3(x):                      # Math.Round(Decimal, 3): MidpointRounding.ToEven
    return x.quantize(Q3, rounding=ROUND_HALF_EVEN)


def _vb_int(s):                  # Conversions.ToInteger(String): Double 변환 후 은행원 반올림
    s = (s or "").strip()
    if s == "":
        raise ValueError("tbl_Desc.isjugo 가 비어 있습니다(원본: 형변환 예외)")
    return int(round(float(s)))


def _rng(area):                  # Pub.면적별범위값 -> 문자 코드(65='A'..71='G')
    return 71 if area > 165 else 70 if area > 130 else 69 if area > 100 else 68 if area > 60 else 67 if area > 40 else 66 if area > 20 else 65


_WATER_PROF = {65: D("2333.2"), 66: D("3051.2"), 67: D("4307.5"), 68: D("5025.4"), 69: D("5743.4"), 70: D("6281.8")}
_W27_DIV = {65: 0.804, 66: 1.025, 67: 1.21, 68: 1.66, 69: 2.088, 70: 2.448}


def _light_offset(z, prof):
    """프로필 0016(매장) 조명 오프셋. 원본: Double 연산 후 Math.Round(Double) -> Int32."""
    if prof.get("code") != "0016":
        return 1
    m = z.get("조명부하산출방법")
    key = "조명에너지부하율입력치" if m == "입력치" else "조명에너지부하율계산치" if m == "계산치" else None
    if key is None:
        return 1
    x = float((z.get(key) or "0").strip() or "0")
    if x > 10:
        return int(round(((x - 10) * 0.4 + 10) / x))   # Python round = 은행원 반올림(.NET Math.Round 동일)
    return 1


def usage_areas_wf(ds):
    """반환 {"H","C","L","W","V","H_WF","C_WF","L_WF","W_WF","V_WF"} (Decimal)."""
    isjugo = _vb_int(ds.first("tbl_Desc").get("isjugo"))
    A = dict.fromkeys("HCLWV", ZERO)
    WF = dict.fromkeys("HCLWV", ZERO)
    for z in ds.rows("tbl_zone"):
        prof = ds.get("tbl_profile", z.get("프로필"))
        if prof is None:
            raise ValueError(f"존={z.get('code')} 프로필={z.get('프로필')} 없음")
        a = D(z.get("면적")) * D(z.get("입력존의수"))
        code = prof.get("code")
        days = sum((D(prof.get(f"day{i:02}")) for i in range(1, 13)), ZERO)
        off = _light_offset(z, prof)
        hz, az = z.get("냉난방방식") or "", z.get("냉난방공조") or ""
        # IL 그대로: (code<>"0010") OrElse ... 의 결과는 code 와 무관하게 참 -> 아래 분기 b_main
        b_main = (code != "0010") or (code == "0025") or (code != "0026")

        def hc(key, acc, div_alt):
            if isjugo < 10:
                return A[key]
            if b_main:
                if code != "0027":
                    return acc + a * _r3(D(prof.get("일일운전시간")) * (days / Decimal(2750)))
                return to_dec(fl(acc) + fl(a) / 1.66)
            # 도달 불가(위 조건이 항상 참)지만 원본 식 보존: Double
            return to_dec(fl(acc) + fl(a) * round(fl(D(prof.get("일일운전시간")) * (days / Decimal(2750))) / div_alt, 3))

        if "난" in hz or "난" in az:
            A["H"] += a
            WF["H"] = hc("H", WF["H"], 1.6019108280254777)
        if "냉" in hz or "냉" in az:
            A["C"] += a
            WF["C"] = hc("C", WF["C"], 0.62420382165605093)
        q = D(prof.get("일일급탕요구량"))
        if (prof.get("설명") or "").startswith(("00", "27")):
            q = _WATER_PROF.get(_rng(D(z.get("면적"))), D("8794.5")) / D(z.get("면적"))
        if q > 0:
            A["W"] += a
            if isjugo < 10:
                WF["W"] = A["W"]
            elif code != "0027":
                WF["W"] += a * _r3(q * (days / Decimal(7500)))
            else:
                WF["W"] = to_dec(fl(WF["W"]) + fl(a) / _W27_DIV.get(_rng(D(z.get("면적"))), 2.727))
        if (z.get("조명에너지부하율계산치") or "") != "0" or (z.get("조명에너지부하율입력치") or "") != "0":
            A["L"] += a
            if isjugo < 10:
                WF["L"] = A["L"]
            elif code != "0027":
                WF["L"] += a * _r3(D(prof.get("일일사용시간")) * (days / Decimal(2250))) * Decimal(off)
            else:
                WF["L"] = to_dec(fl(WF["L"]) + fl(a) / 1.66)
        if az != "기능없음":
            A["V"] += a
            if isjugo < 10:
                WF["V"] = A["V"]
            elif code != "0027":
                WF["V"] += a * _r3(D(prof.get("일일운전시간")) * (days / Decimal(2750)))
            else:
                WF["V"] = to_dec(fl(WF["V"]) + fl(a) / 1.66)
    out = {k: A[k] for k in "HCLWV"}
    out.update({f"{k}_WF": WF[k] for k in "HCLWV"})
    return out


# 보고서 항목 중 아직 이식하지 않은 것(계산 클래스 결과·metrics.py 보고서 지표와 별개)
UNSUPPORTED_EXTRAS = {   # 안내 문구만(계산 없음). 등급용 1차·등급 숫자·자립률·조명 계산치는 metrics.py 에서 지원
    "항목별평가결과": "보고서의 항목별 평가결과(외피 등)는 이식하지 않음",
    "월별요구량그래프": "보고서 월별 요구량 그래프는 이식하지 않음",
    "인증등급표기": "등급 산정 숫자(1~10, metrics.report_metrics)와 인증 표기(1+++ 등)의 대응은 확인하지 못해 표기하지 않음",
}
