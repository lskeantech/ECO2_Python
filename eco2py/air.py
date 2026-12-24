"""공조·환기 (원본 CAirHandling.Calc_AirHandling, CZone 급기온도 분기를 독립 구현).

지원: 냉난방공조='환기'(또는 '난방'+외기부하처리 '예') 존의 처리시스템(tbl_kongjo)
      - 열교환기(현열/전열) 열회수: 요구량 단계 급기온도 θ_V,mech = θe + η(θi-θe)
      - 공조 요구량 열회수 보정, 급·배기 팬 환기에너지 소요량(정풍량 식, 최소외기량 기준)
v2: 냉난방공조='냉방'/'냉난방' AHU 전체(CAirHandling L0413~L1F48: 시간별 외기 엔탈피, 최대냉방실내부하(Calc_Max_Power),
    정풍량/변풍량 풍량, 리턴공기 혼합, 현열/전열 열회수, 가습(가습불가/분무가습 등), 외기냉방 제어, 팬(정/변풍량))와
    공기식 태양열(Pub.SolarAirHeatingSystem, Get_V_dot_A_AHU) 독립 구현.
"""
import math
from .num import D, ZERO, ONE, fl, to_dec
from .demand import Unsupported


def _sys(ds, z):
    """존의 냉난방공조처리시스템 행. 원본 Select(code=X and code<>'0') 결과가 정확히 1행일 때만 유효."""
    code = (z.get("냉난방공조처리시스템") or "0").strip()
    if code in ("", "0"):
        return None
    rows = [r for r in ds.tables.get("tbl_kongjo", []) if r.get("code") == code and code != "0"]
    if len(rows) != 1:
        raise ValueError(f"{z.get('설명')}존의 냉난방공조처리스템({code}) 의값이 일치하지않습니다")
    return rows[0]


def _hr(k):
    """열회수율(난방, 냉방). 열교환기유형 현열/전열만 유효."""
    if (k.get("열교환기유형") or "").strip() in ("현열교환", "전열교환"):
        return D(k.get("열회수율")), D(k.get("열회수율냉"))
    return ZERO, ZERO


def supply_temp(ds, z, te, th_i, wx=None, m=0):
    """CZone: 처리시스템 연결 + 냉난방공조='환기' 일 때 기계환기 급기온도(열회수 + 공기식 태양열 가산). 아니면 θe."""
    if (z.get("냉난방공조처리시스템") or "0") != "0" and (z.get("냉난방공조") or "") == "환기":
        k = _sys(ds, z)
        dT = solar_dT(ds, wx, k, m, te) if (m > 0 and _solar(k)) else ZERO
        if (k.get("열교환기유형") or "").strip() in ("현열교환", "전열교환"):
            return te + D(k.get("열회수율")) * ((th_i - te) + dT)
        return te + dT
    return te


def _solar(k):
    return (k.get("공기식태양열적용") or "").strip() == "예"


def v_dot_ahu(ds, code):
    """Pub.Get_V_dot_A_AHU: 처리시스템을 쓰는 존들의 최소외기량 합 [m3/h]."""
    v = ZERO
    for z in ds.rows("tbl_zone"):
        if z.get("냉난방공조처리시스템") == code:
            p = ds.get("tbl_profile", z.get("프로필"))
            v += D(z.get("면적")) * D(z.get("입력존의수")) * D(p.get("최소도입외기량"))
    return v


SOL_ORIENT = {"남": 1, "남동": 2, "남서": 3, "동": 4, "서": 5, "북동": 6, "북서": 7, "북": 8}


def solar_dT(ds, wx, k, m, T_amb):
    """Pub.SolarAirHeatingSystem: 공기식 태양열 집열기 급기 승온 ΔT [K]."""
    rho, cp, dT0, h24, sig, Tmax = D("1.225"), D("0.279166666666667"), D(3), D(24), D("5.6703E-8"), D(20)
    wrow = [r for r in ds.tables.get("weather_wind", []) if r.get("pcode") == wx.row.get("code")]
    v_w = D(wrow[0].get(f"m{m:02}"))      # IL: "M" + i_count_month.ToString("00") (의사코드의 "00" 리터럴은 오역)
    o = SOL_ORIENT.get((k.get("집열기방위") or "").strip())
    I = wx.I_s[o][m] * D(24) if o else ZERO
    A_c, eps = D(k.get("집열기면적")), D(k.get("집열기방사율"))
    V = v_dot_ahu(ds, k["code"])
    v14 = V / A_c
    v7 = ONE - D(5) * v14
    v11 = (D(6) + D(4) * v_w) - D(76) * v14
    v18 = to_dec(fl(eps * I) / (fl(rho * cp * v14 * v7) + fl(D(4) * eps * sig) * math.pow(fl(T_amb), 3) + fl(v11)))
    v12 = to_dec(fl(D(4) * eps * sig) * math.pow(fl(T_amb), 2) * (fl(T_amb) + 1.6 * fl(v18)))
    v8 = eps / (ONE + (v12 + v11) / (rho * cp * v14 * v7))
    v3 = v8 * I / (v14 * rho * cp * h24)
    v19 = min(Tmax, T_amb + dT0 + v3)
    return max(v19 - (T_amb + dT0), ZERO)


def zone_fan_case(z):
    a = z.get("냉난방공조") or ""
    return a == "환기" or (a == "난방" and z.get("외기부하처리여부") == "예")


def _hour_means(ds, wx, m, prof, t_op):
    """운전시간대 시간별 외기온도 평균 합(v49)과 절대습도 합(v69) — 원본 루프 그대로(합계, 나누기 전)."""
    code = f"{m:04}"
    tr = [r for r in ds.tables.get("weather_temp", []) if r.get("pcode") == wx.row.get("code") and r.get("code") == code][0]
    hr = [r for r in ds.tables.get("weather_supdo", []) if r.get("pcode") == wx.row.get("code") and r.get("code") == code][0]
    s_t = s_x = ZERO
    h0 = int(prof.get("운전시작시간").split(":")[0])
    h1 = int(prof.get("운전종료시간").split(":")[0])
    if h0 - h1 < 0:
        hours = [h0 + i + 1 for i in range(int(D(t_op - ONE).to_integral_value()) + 1)]
    else:
        hours = [h0 + i + 1 for i in range(23 - h0 + 1)] + [i + 1 for i in range(h1 - 1 + 1)]
    for h in hours:
        t = D(tr.get(f"t{h:02}"))
        phi = D(hr.get(f"t{h:02}")) / D(100)
        p_w = to_dec(fl(phi) * math.exp(23.621 - 4065 / (fl(t) + 236.2506)))
        x = to_dec(0.5911 / (fl(D(100000) / p_w) - 0.95))
        s_t += t
        s_x += x
    return s_t, s_x


def max_room_cool(ds, z, dem):
    """Calc_Max_Power(냉방): 최대냉방실내부하 = 최대냉방기기부하 - 0.34·(31.5-26)·V_min·A/1000 [kW]."""
    p = ds.get("tbl_profile", z.get("프로필"))
    v29 = D(p.get("최소도입외기량")) * (D(z.get("면적")) * D(z.get("입력존의수")))
    return dem[z["code"]]["peak"]["최대냉방기기부하"] - D("0.34") * (D("31.5") - D(26)) * v29 / D(1000)


def calc_air_month(ds, dem, wx, m):
    """월 m(1~12): 원본 Calc_AirHandling. dem[z]["monthly"][m] 에 공조풍량/공조요구량난방·냉방·가습 기록,
    (환기형) 공조 요구량 열회수 보정을 제자리 수정. 반환: 존별 환기에너지요구량(kWh)."""
    te = wx.theta_e[m]
    c1, rho, c2, fan_k = D("1.006"), D("1.204"), D("0.34"), D("0.4")
    t_h_set, h_h, t_c_set, h_c, x_c, r_h = 20, D("42.6"), 26, D("46.7"), D("0.008"), D(2500)
    x_sup = D("0.00699")
    T_SUP = 24
    T_H, T_C = 20, 26                     # p_난방온도, p_냉방온도
    out = {}
    # 원본 지역변수: 존·시스템 루프 사이에서 초기화되지 않는 값은 이어짐
    S = dict(v64=ZERO, v60=ZERO, v59=ZERO, v38=ZERO, v39=ZERO, v32=ZERO, v65=ZERO, v28=ZERO, v27=ZERO, v36=ZERO, v35=ZERO, v61=ZERO)
    for z in ds.rows("tbl_zone"):
        a = z.get("냉난방공조") or ""
        mo = dem[z["code"]]["monthly"][m]
        if a in ("냉방", "냉난방"):
            out[z["code"]] = ZERO
            for key in ("공조풍량", "공조요구량난방", "공조요구량냉방", "공조요구량가습"):
                mo.setdefault(key, ZERO)
            prof = ds.get("tbl_profile", z.get("프로필"))
            t_op = D(prof.get("운전시간난방"))
            V = D(prof.get("최소도입외기량"))
            d = D(int(D(prof.get(f"day{m:02}"))))
            code = z.get("냉난방공조처리시스템") or "0"
            ks = sorted([r for r in ds.tables.get("tbl_kongjo", []) if r.get("code") == code and code != "0"], key=lambda r: r["code"])
            for k in ks:
                v6 = solar_dT(ds, wx, k, m, te) if _solar(k) else ZERO
                v40 = v37 = v41 = ZERO
                v10, v9 = D(k.get("총효율급기팬")), D(k.get("총효율배기팬"))
                v5, v4 = D(k.get("총압력손실급기팬")), D(k.get("총압력손실배기팬"))
                v58 = v51 = D(k.get("설정치냉방"))
                v54 = D(k.get("설정치난방"))
                A0 = D(z.get("면적")) * D(z.get("입력존의수"))
                s_t, s_x = _hour_means(ds, wx, m, prof, t_op)
                v49 = s_t / t_op + v6
                v69 = s_x / t_op
                v15 = c1 * v49 + v69 * (r_h + c1 * v49)
                if D(T_C) - v51 != 0:
                    S["v65"] = max_room_cool(ds, z, dem) * D(1000) / (c2 * (D(T_C) - v51))
                else:
                    S["v65"] = ZERO
                if S["v65"] < V * A0:
                    S["v65"] = V * A0
                mode = (k.get("공조방식") or "").strip()
                if mode == "정풍량":
                    S["v64"] = S["v65"]
                elif mode == "변풍량":
                    S["v32"] = mo["냉방요구량공조"] - t_op * d * c2 * (v49 - v51) * V * A0 / D(1000)
                    if S["v32"] < 0:
                        S["v32"] = ZERO
                    if t_op * d * c2 * (D(T_SUP) - v51) == 0:
                        S["v64"] = ZERO
                    else:
                        S["v64"] = t_op * d * c2 * (v49 - v51) * V * A0 / D(1000) + S["v32"] / (t_op * d * c2 * (D(T_SUP) - v51) / D(1000))
                    if S["v64"] < V * A0:
                        S["v64"] = V * A0
                v64 = S["v64"]
                if k.get("리턴공기혼합여부") == "예":
                    S["v61"] = ONE if v64 == 0 else (v64 - V * A0) / v64
                else:
                    S["v61"] = ZERO
                v61 = S["v61"]
                hx = (k.get("열교환기유형") or "").strip()
                if (k.get("열교환기유형") or "") in ("현열교환", "전열교환"):
                    v30, v29 = D(k.get("열회수율")), D(k.get("열회수율냉"))
                else:
                    v30 = v29 = ZERO
                hum = k.get("가습기유형") or ""
                if mo["난방요구량공조"] > 0:
                    v33 = mo["난방요구량공조"] - (D(T_H) - v49) * c1 * rho * d * t_op * V * A0 / D(3600)
                    if mode == "정풍량":
                        S["v60"] = D(1000) * v33 / (v64 * c2 * t_op * d) + D(T_H)
                    elif mode == "변풍량":
                        if v64 > V * A0:
                            S["v60"] = v54
                        elif v64 == 0:
                            S["v60"] = D(T_H)
                        else:
                            S["v60"] = D(1000) * v33 / (v64 * c2 * t_op * d) + D(T_H)
                    v60 = S["v60"]
                    v22 = v64 * rho
                    if hum != "가습불가":
                        v18 = c1 * v60 + x_sup * (r_h + c1 * v60)
                        if hx == "열회수불가":
                            S["v38"] = d * (v22 * t_op * ((v18 - v61 * h_h) - (ONE - v61) * v15) / D(3600))
                        elif hx == "현열교환":
                            S["v38"] = d * (v22 * t_op * ((v18 - v61 * h_h) - (ONE - v61) * (v15 + c1 * v30 * (D(t_h_set) - v49))) / D(3600))
                        elif hx == "전열교환":
                            S["v38"] = d * (v22 * t_op * ((v18 - v61 * h_h) - (ONE - v61) * (v15 + v30 * (h_h - v15))) / D(3600))
                        v40 = S["v38"]
                    if hum != "분무가습":
                        if hx == "열회수불가":
                            S["v39"] = d * (v22 * t_op * c1 * ((v60 - v61 * D(t_h_set)) - (ONE - v61) * v49) / D(3600))
                        elif hx == "현열교환":
                            S["v39"] = d * (v22 * t_op * c1 * ((v60 - v61 * D(t_h_set)) - (ONE - v61) * (v49 + v30 * (D(t_h_set) - v49))) / D(3600))
                        elif hx == "전열교환":
                            S["v39"] = d * (v22 * t_op * c1 * ((v60 - v61 * D(t_h_set)) - (ONE - v61) * (v49 + v30 * (h_h - v15) / c1)) / D(3600))
                        if hum == "가습불가":
                            v40 = S["v39"]
                        else:
                            v40 = S["v39"]
                            v41 = S["v38"] - S["v39"]
                else:
                    v40 = v41 = ZERO
                if mo["냉방요구량공조"] > 0:
                    S["v32"] = mo["냉방요구량공조"]
                    v49 = v49 - v6
                    oc = k.get("외기냉방제어유무") == "유"
                    if mode == "정풍량":
                        if oc:
                            dT = (v49 - D(T_C)) if v49 - D(T_C) > 0 else (D(T_C) - v49)
                            S["v32"] = S["v32"] - dT * c1 * rho * d * t_op * V * A0 / D(3600)
                        if S["v32"] < 0:
                            S["v32"] = ZERO
                        S["v59"] = D(T_SUP) - D(1000) * S["v32"] / (v64 * c2 * t_op * d)
                    elif mode == "변풍량":
                        if v64 > V * A0 or v64 == 0:
                            S["v59"] = v51
                        else:
                            S["v59"] = D(T_SUP) - D(1000) * S["v32"] / (v64 * c2 * t_op * d)
                    v59 = S["v59"]
                    v26 = to_dec(math.exp(23.621 - 4065 / (fl(v59) + 236.2506)))
                    v24 = to_dec(0.95 * fl(v26))
                    x_s = 0.5911 / (fl(D(100000) / v24) - 0.95)
                    v66 = to_dec(x_s)
                    v22 = v64 * rho
                    v12 = c1 * v59 + v66 * (r_h + c1 * v59)
                    if v59 > v49 and oc:
                        v37 = ZERO
                        S["v64"] = t_op * d * c2 * (v51 - v49) * V * A0 / D(1000) + S["v32"] / (t_op * d * c2 * (D(T_SUP) - v49) / D(1000))
                        if S["v64"] < V * A0:
                            S["v64"] = V * A0
                    elif x_s > fl((ONE - v61) * v69 + v61 * x_c):
                        if hx == "열회수불가":
                            v37 = -v22 * d * t_op * c1 * ((v59 - v61 * D(t_c_set)) - (ONE - v61) * v49) / D(3600)
                        elif hx == "현열교환":
                            v37 = -v22 * d * t_op * c1 * ((v59 - v61 * D(t_c_set)) - (ONE - v61) * (v49 + v29 * (D(t_c_set) - v49))) / D(3600)
                        elif hx == "전열교환":
                            v37 = -v22 * d * t_op * c1 * ((v59 - v61 * D(t_c_set)) - (ONE - v61) * (v49 + v29 * (h_c - v15) / c1)) / D(3600)
                    else:
                        if hx == "열회수불가":
                            v37 = -v22 * d * t_op * ((v12 - v61 * h_c) - (ONE - v61) * v15) / D(3600)
                        elif hx == "현열교환":
                            v37 = -v22 * d * t_op * ((v12 - v61 * h_c) - (ONE - v61) * (v15 + c1 * v29 * (D(t_c_set) - v49))) / D(3600)
                        elif hx == "전열교환":
                            v37 = -v22 * d * t_op * ((v12 - v61 * h_c) - (ONE - v61) * (v15 + v29 * (h_c - v15))) / D(3600)
                else:
                    v37 = ZERO
                v64 = S["v64"]
                if mode == "정풍량":
                    S["v28"] = (v64 * v5 / v10 / D(3600000)) if v10 != 0 else ZERO
                    S["v27"] = (v64 * v4 / v9 / D(3600000)) if v9 != 0 else ZERO
                    S["v36"] = S["v28"] * t_op * d
                    S["v35"] = S["v27"] * t_op * d
                elif mode == "변풍량":
                    if v64 == 0:
                        S["v28"] = S["v27"] = S["v36"] = S["v35"] = ZERO
                    else:
                        v65 = S["v65"]
                        for key, dp, eta in (("v28", v5, v10), ("v27", v4, v9)):
                            if eta != 0:
                                val = to_dec(fl(v64 * dp * fan_k / eta / D(3600)) +
                                             math.pow(fl(v64), 3) * fl(dp) * fl(ONE - fan_k) / (fl(eta) * math.pow(fl(v65), 2)) / 3600)
                                lo = V * A0 * dp / eta / D(3600)
                                S[key] = lo if val < lo else val
                            else:
                                S[key] = ZERO
                        S["v36"] = S["v28"] * t_op * d / D(1000)
                        S["v35"] = S["v27"] * t_op * d / D(1000)
                mo["공조풍량"] = v64
                mo["공조요구량난방"] = max(v40, ZERO)
                mo["공조요구량냉방"] = max(v37, ZERO)
                mo["공조요구량가습"] = max(v41, ZERO)
                out[z["code"]] = S["v36"] + S["v35"]
            continue
        for key in ("공조풍량", "공조요구량난방", "공조요구량냉방", "공조요구량가습"):
            mo[key] = ZERO
        out[z["code"]] = ZERO
        if not zone_fan_case(z):
            continue
        prof = ds.get("tbl_profile", z.get("프로필"))
        t_op = D(prof.get("운전시간난방"))
        V = D(prof.get("최소도입외기량"))
        A0 = D(z.get("면적")) * D(z.get("입력존의수"))
        d = D(int(D(prof.get(f"day{m:02}"))))
        if (z.get("냉난방공조처리시스템") or "0") in ("0", ""):
            continue
        k = _sys(ds, z)
        v6 = solar_dT(ds, wx, k, m, te) if _solar(k) else ZERO
        eta_h, eta_c = _hr(k)
        if mo["난방요구량공조"] > 0 and te != D(20):
            q = mo["난방요구량공조"] * ((D(20) - te) + v6) / (D(20) - te)
            mo["난방요구량공조"] = ZERO if q < 0 else (ONE - eta_h) * q
        if mo["냉방요구량공조"] > 0:
            mo["냉방요구량공조"] = (ONE - eta_c) * mo["냉방요구량공조"]
        es, ee = D(k.get("총효율급기팬")), D(k.get("총효율배기팬"))
        ps, pe = D(k.get("총압력손실급기팬")), D(k.get("총압력손실배기팬"))
        Ps = (V * A0 * ps / es / D(3600000)) if es != 0 else ZERO
        Pe = (V * A0 * pe / ee / D(3600000)) if ee != 0 else ZERO
        out[z["code"]] = Ps * t_op * d + Pe * t_op * d
    return out
