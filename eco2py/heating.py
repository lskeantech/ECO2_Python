"""난방 설비 소요량 (원본 CHeating.Calc_HeatingSystem / Calc_난방_개별기기미적용시 수식 독립 구현).

지원: 열생산기기 히트펌프(전기/천연가스/액화가스), 전기보일러 / 열공급(방열) 효율 전 종류 /
      배관분배(상세입력·표준치) / 축열 손실 / 분배 펌프 / 열공급시스템 보조동력.
지원(추가): 보일러(5종) 생산손실·보조동력, 지역난방(중온수/고온수) 열교환기 손실, 표준치조건 분배손실.
통합: 헤더/개별기기(port_heat), 공조(AHU) 난방 연결(port_air, 일반 경로), 신재생 지열·수열·열병합 연결(port_re, renewables.heat_link).
"""
import math
from .num import D, to_dec, fl, ZERO, ONE
from .demand import Unsupported

THETA_E_MIN = D("-11.3")
D_NUTZ_A = 365
THETA_SOLL = D(20)
N_EXP = D("1.33")
F_VERB = D("1.2")


def cint(x):
    """Convert.ToInt32(decimal): 은행원 반올림."""
    return int(D(x).quantize(ONE, rounding="ROUND_HALF_EVEN"))


def heating_zones(ds, code):
    out = []
    for z in ds.rows("tbl_zone"):
        a = z.get("공조난방생산기기") == code and z.get("냉난방공조") != "기능없음" and (
            z.get("외기부하처리여부") == "예" or z.get("냉난방공조") in ("냉난방", "난방"))
        b = z.get("열생산난방생산기기") == code and z.get("냉난방방식") not in ("냉방", "기능없음")
        if a or b:
            out.append(z)
    return out


def emission_eff(kk, ceil):
    """(f_Radiant, eta_L, eta_C, eta_B) — 천장고 구간별 표."""
    sys_ = (kk.get("열공급시스템") or "").strip()
    g = lambda k: (kk.get(k) or "").strip()
    ceil_s = (ceil or "").strip()
    if ceil_s == "" or D(ceil_s) < 4:
        f = ONE
        if sys_ == "노출형방열기(열)":
            return f, D("0.94"), {"비제어": D("0.8"), "on/off제어": D("0.88"), "PI제어": D("0.97")}.get(g("노출형제어")), ONE
        if sys_ == "바닥난방(열)":
            return f, ONE, {"비제어": D("0.78"), "on/off제어": D("0.88"), "PI제어": D("0.95")}.get(g("바닥난방열제어")), \
                {"습식": D("0.94"), "반건식": D("0.95"), "건식": D("0.965")}.get(g("바닥난방열건축부위"))
        if sys_ == "바닥난방(전기)":
            return f, ONE, {"비제어": D("0.91"), "on/off제어": D("0.93"), "PI제어": D("0.93")}.get(g("바닥난방전기제어")), \
                {"습식": D("0.94"), "반건식": D("0.95"), "건식": D("0.965")}.get(g("바닥난방전기건축부위"))
        if sys_ == "전기난방":
            return f, D(2), {"비제어": D("-1.1235955"), "on/off제어": D("-1.1235955"), "PI제어": D("-1.07527")}.get(g("전기난방제어")), D(2)
        # 원본 CHeating: 4종 외 열공급시스템은 eta_L/eta_C/eta_B 를 갱신하지 않고 직전 값(최초 0)을 사용 → 순서 의존이라 미지원
        raise Unsupported(f"열공급시스템 {sys_!r}: 원본 목록(노출형방열기(열)/바닥난방(열)/바닥난방(전기)/전기난방) 밖. 원본은 이전 효율값(최초 0)을 재사용해 계산하므로 미지원")
    c = D(ceil_s)
    ctl = {"비제어": D("0.8"), "on/off제어": D("0.93"), "PI제어": D("0.97")}
    mid = c < 10
    if sys_ == "노출형방열기(열)":
        return ONE, D("0.9") if mid else D("0.72"), ctl.get(g("노출형제어")), ONE
    if sys_ == "바닥난방(열)":
        return D("0.85"), D("0.98") if mid else D("0.92"), ctl.get(g("바닥난방열제어")), D("0.95")
    if sys_ == "바닥난방(전기)":
        return D("0.85"), D("0.98") if mid else D("0.92"), ctl.get(g("바닥난방전기제어")), D("0.95")
    if sys_ == "전기난방":   # 원본은 이 구간에서 바닥난방전기제어 값을 사용
        return ONE, D("0.935") if mid else D("0.78"), ctl.get(g("바닥난방전기제어")), ONE
    raise Unsupported(f"열공급시스템 {sys_!r}: 원본 목록 밖(천장고 4m 이상 구간, 원본 해당 분기 없음·원본 대조 안 됨)이라 미지원")


class HeatState:
    def __init__(self):
        self.Q_h_outg = self.Q_h_g = self.Q_h_f = ZERO
        self.Q_h_d_aux = self.Q_h_s_aux = self.Q_h_g_aux = self.Q_h_ce_aux = ZERO
        self.use = {"등유": ZERO, "LNG": ZERO, "LPG": ZERO, "지역": ZERO, "전력": ZERO}
        self.W_sol = ZERO
        self.ren = {}           # [port_re] 신재생 연결 생산량(prod)·열병합전력(chp_el) 누적


def calc_heating_month(ds, dem, wx, m):
    """반환 dict(난방, 난방보조, 연료별). m=1..12"""
    te = wx.theta_e[m]
    st = HeatState()
    st.wx = wx
    if sum(v["monthly"][m]["난방요구량열"] + v["monthly"][m]["난방요구량공조"] for v in dem.values()) == 0:
        return {"난방": ZERO, "난방보조": ZERO, "연료": dict(st.use), "skipped": True}   # 원본: 요구량 0이면 설비계산 생략
    gens = ds.rows("tbl_nanbangkiki")
    hdr = [g for g in gens if is_true(g.get("헤더적용"))]
    cap_sum, a_Qhb = ZERO, ZERO
    for g in hdr:      # 원본 Calc_HeatingSystem 헤더 선계산: 용량 합, 헤더기기 존 요구량 합
        c = gen_capacity(g)
        cap_sum += c if c is not None else ZERO
        for z in heating_zones(ds, g["code"]):
            if z.get("열생산난방생산기기") == g["code"] and z.get("냉난방방식") in ("냉난방", "난방"):
                mo = dem[z["code"]]["monthly"][m]
                sc = (D(z.get("입력존의수")) or ONE) if is_true(g.get("개별기기적용")) else ONE
                if z.get("냉난방공조") in ("환기", "냉방") and z.get("외기부하처리여부") == "예":
                    a_Qhb += mo["난방요구량열"] / sc
                else:
                    a_Qhb += (mo["난방요구량열"] + mo["난방요구량공조"]) / sc
            ha = z.get("냉난방공조") or ""
            if z.get("공조난방생산기기") == g["code"] and (ha in ("냉난방", "난방") or (ha in ("환기", "냉방") and z.get("외기부하처리여부") == "예")):
                # 원본 헤더 선계산 L0970~L0ADB: (환기|냉방)+외기부하처리 → 난방요구량공조, 그 외 → 공조요구량난방 (/system_count)
                mo = dem[z["code"]]["monthly"][m]
                sc = (D(z.get("입력존의수")) or ONE) if is_true(g.get("개별기기적용")) else ONE
                oa = ha in ("환기", "냉방") and z.get("외기부하처리여부") == "예"
                a_Qhb += (mo["난방요구량공조"] if oa else mo.get("공조요구량난방", ZERO)) / sc
    for g in gens:
        c = gen_capacity(g)
        ratio = ONE if cap_sum == 0 else (c / cap_sum if c is not None else None)
        if ratio is None and is_true(g.get("헤더적용")):
            raise Unsupported("헤더 비율 미정(알 수 없는 열생산기기방식)")
        _generator(ds, dem, g, m, te, st, ratio or ONE, a_Qhb)
    st.Q_h_f = st.Q_h_f + st.Q_h_outg + st.Q_h_g
    # 열공급시스템 보조동력
    for z in ds.rows("tbl_zone"):
        if (z.get("냉난방열공급시스템") or "0") == "0":
            continue
        n_sys = D(z.get("입력존의수"))
        prof = ds.get("tbl_profile", z.get("프로필"))
        d_op = int(D(prof.get(f"day{m:02}")))
        kk = ds.get("tbl_kongkub", z.get("냉난방열공급시스템"))
        if kk is None:
            continue
        pk = dem[z["code"]]["peak"]
        t_h = cint(pk["난방최대가동시간"] * D(d_op))
        f_L_WA = ONE - (D(10) - te) / (D(10) - THETA_E_MIN)
        d_h_rB = ZERO if d_op == 0 else D(d_op) * ((D(365) - f_L_WA * D(365 - D_NUTZ_A)) / D(365)) * (D(t_h) / D(d_op * 24))
        t_h_op_d = cint(pk["난방최대가동시간"])
        f_L_NA = ONE - (D(10) - te) / (D(10) - THETA_E_MIN)
        t_rL_T = D(24) - f_L_NA * D(24 - t_h_op_d)
        t_rL = t_rL_T * d_h_rB
        Q_V_P = (D(kk.get("팬송풍기정격전력")) * D(kk.get("팬송풍기수")) + D(kk.get("펌프정격전력")) * D(kk.get("추가펌프수"))) * t_rL / D(1000)
        Q_c = D(kk.get("제어기의정격전력")) * D(d_op) * D(24) / D(1000)
        st.Q_h_ce_aux += (Q_c + Q_V_P) * D(z.get("냉난방열공급시스템수")) * n_sys
    aux = st.Q_h_ce_aux + st.Q_h_d_aux + st.Q_h_s_aux + st.Q_h_g_aux + st.W_sol      # 원본: ... + W_sol_aux (난방 시작 시 0)
    st.use["전력"] += aux
    return {"난방": st.Q_h_f, "난방보조": aux, "연료": dict(st.use), "생산": st.ren.get("prod", {}), "열병합전력": st.ren.get("chp_el", ZERO)}


def is_true(v):
    return str(v or "").strip().lower() in ("1", "true")


def gen_capacity(g):
    k = (g.get("열생산기기방식") or "").strip().upper()
    return D(g.get({"보일러": "보일러정격출력", "지역난방": "열교환기정격출력", "히트펌프": "히트난방용량", "전기보일러": "보일러정격출력"}.get(k, "x")) if k in ("보일러", "지역난방", "히트펌프", "전기보일러") else None)


def cheat_state(ds):
    """원본 CHeating 인스턴스 필드 중 호출 간 유지되는 값(급탕·난방 공유). 원본처럼 월마다 급탕→난방 순서로 호출해야 함."""
    S = getattr(ds, "_cheat", None)
    if S is None:
        S = {"beta_h": ZERO, "e": ZERO, "P100": ZERO, "Ppl": ZERO, "D_DS": ZERO, "th_prim": ZERO, "B_DS": ZERO, "Q_w_d": ZERO, "Q_w_s": ZERO}
        ds._cheat = S
    return S


def _gen_pass(ds, dem, g, m, te, st, zones, V, indiv, ratio, a_Qhb):
    """원본 Calc_난방_개별기기(미)적용시 본문 1회. V: 호출(개별이면 존 루프) 동안 유지되는 필드."""
    code = g["code"]
    S = cheat_state(ds)
    kind = (g.get("열생산기기방식") or "").strip().upper()
    for z in zones:
        v2 = z.get("열생산난방생산기기") == code
        v3 = z.get("공조난방생산기기") == code
        Q_h_ce_i = ZERO
        if v2 and z.get("냉난방방식") in ("냉난방", "난방"):
            mo = dem[z["code"]]["monthly"][m]
            pk = dem[z["code"]]["peak"]
            V["sc"] = (D(z.get("입력존의수")) or ONE) if indiv else ONE
            if z.get("냉난방공조") in ("환기", "냉방") and z.get("외기부하처리여부") == "예":
                Q_b_i = mo["난방요구량열"]
            else:
                Q_b_i = mo["난방요구량열"] + mo["난방요구량공조"]
            if indiv:
                Q_b_i = Q_b_i / V["sc"]
                V["Q_h_b"] = Q_b_i
            else:
                V["Q_h_b"] += Q_b_i
            V["Q_dot_h_max"] += pk["최대난방기기부하"]
            prof = ds.get("tbl_profile", z.get("프로필"))
            d_op = int(D(prof.get(f"day{m:02}")))
            if V["t_h"] < pk["난방최대가동시간"] * D(d_op):
                V["t_h"] = D(cint(pk["난방최대가동시간"] * D(d_op)))
            V["d_op_max"] = max(V["d_op_max"], d_op)
            if V["t_h"] > V["t_h_max"]:
                V["t_h_max"] = cint(V["t_h"])
            if D(V["t_h_op_d"]) < pk["난방최대가동시간"]:
                V["t_h_op_d"] = cint(pk["난방최대가동시간"])
            if (z.get("냉난방열공급시스템") or "0") != "0":
                kk = ds.get("tbl_kongkub", z.get("냉난방열공급시스템"))
                fR, eL, eC, eB = emission_eff(kk, z.get("천장고"))
                if eC is None or eB is None:
                    # 원본 CHeating: 목록 밖 제어/건축부위(빈값→Set_Null "(없음)" 포함)는 eta_C/eta_B 필드를 갱신하지 않아
                    # 직전 존·월 값(최초 0)이 쓰인다 → 입력 순서 의존 값이라 지원하지 않음(더 엄격한 검증)
                    raise Unsupported(f"열공급시스템 {kk.get('code')}({kk.get('열공급시스템')}) 제어/건축부위 값이 원본 목록 밖"
                                      f"(제어 효율={eC}, 건축부위 효율={eB}). 원본은 이전 값(최초 0)을 재사용해 계산하므로 미지원")
                eta = ONE / (D(4) - (eL + eC + eB))
                Q_h_ce_i = ((fR * ONE * ONE) / eta - ONE) * Q_b_i
                if indiv:
                    V["Q_h_ce"] = Q_h_ce_i
                else:
                    V["Q_h_ce"] += Q_h_ce_i
        hz_a = z.get("냉난방공조") or ""
        if v3 and (hz_a in ("냉난방", "난방") or (hz_a in ("환기", "냉방") and z.get("외기부하처리여부") == "예")):
            # [port_air] 원본 L160D: (환기|냉방)+외기부하처리 → Q_h_b_i=난방요구량공조, 방열손실 생략
            #   그 외(냉난방|난방 공조) → 공조요구량난방, 천장고≥4m 표 손실(Q_h_ce_i 는 존 내에서 이어짐), 최대부하에 존 피크 재가산
            # 개별기기적용시(원본 L164E~L1C1E): system_count=입력존의수, Q_h_b·Q_h_ce 는 누적이 아니라 대입
            mo = dem[z["code"]]["monthly"][m]
            pk = dem[z["code"]]["peak"]
            V["sc"] = (D(z.get("입력존의수")) or ONE) if indiv else ONE
            oa = hz_a in ("환기", "냉방") and z.get("외기부하처리여부") == "예"
            Q_b_i3 = (mo["난방요구량공조"] if oa else mo.get("공조요구량난방", ZERO)) / V["sc"]
            if indiv:
                V["Q_h_b"] = Q_b_i3
            else:
                V["Q_h_b"] += Q_b_i3
            if not oa:
                hp = D(z.get("천장고p"))
                if hp >= 4:
                    f = (0.32000000000000028 if hp >= 20 else 0.25 if hp >= 15 else 0.18999999999999995 if hp >= 12 else
                         0.16000000000000014 if hp >= 10 else 0.12000000000000011 if hp >= 8 else 0.070000000000000284 if hp >= 6 else 0.040000000000000036)
                    Q_h_ce_i = to_dec(f * fl(Q_b_i3))
                if indiv:
                    V["Q_h_ce"] = Q_h_ce_i
                else:
                    V["Q_h_ce"] += Q_h_ce_i
            V["Q_dot_h_max"] = (V["Q_dot_h_max"] + pk["최대난방기기부하"]) / V["sc"]
            prof = ds.get("tbl_profile", z.get("프로필"))
            d_op = int(D(prof.get(f"day{m:02}")))
            if V["t_h"] < pk["난방최대가동시간"] * D(d_op):
                V["t_h"] = D(cint(pk["난방최대가동시간"] * D(d_op)))
            V["d_op_max"] = max(V["d_op_max"], d_op)
            if V["t_h"] > V["t_h_max"]:
                V["t_h_max"] = cint(V["t_h"])
            if D(V["t_h_op_d"]) < pk["난방최대가동시간"]:
                V["t_h_op_d"] = cint(pk["난방최대가동시간"])
    if is_true(g.get("헤더적용")) and not indiv:
        V["Q_h_b"] = a_Qhb * ratio
    Q_h_b, Q_h_ce, t_h, t_h_max, t_h_op_d, d_op_max = V["Q_h_b"], V["Q_h_ce"], V["t_h"], V["t_h_max"], V["t_h_op_d"], V["d_op_max"]
    system_count = V["sc"]
    d_nutz = d_op_max
    if kind == "히트펌프":
        V["Q_dot_h_max"] = D(g.get("히트난방용량")) * (D(g.get("보일러대수")) if (g.get("운전방식") or "").strip() == "동시가동" else ONE)
    elif kind not in ("전기보일러", "보일러", "지역난방"):
        raise Unsupported(f"열생산기기 {kind}")
    Q_dot_h_max = V["Q_dot_h_max"]
    beta = ZERO if (t_h_max == 0 or Q_dot_h_max == 0) else (Q_h_b + Q_h_ce) / (Q_dot_h_max * D(t_h_max))
    if beta > ONE:
        beta = ONE
    th_VA, th_RA = D(g.get("급수온도")), D(g.get("환수온도"))
    pw = math.pow(fl(beta), fl(ONE / N_EXP))
    th_VL = to_dec(fl(th_VA - THETA_SOLL) * pw + fl(THETA_SOLL))
    th_RL = to_dec(fl(th_RA - THETA_SOLL) * pw + fl(THETA_SOLL))
    th_HK = to_dec(0.5 * fl(th_VL + th_RL))
    f_L_WA = ONE - (D(10) - te) / (D(10) - THETA_E_MIN)
    d_h_rB = ZERO if d_op_max == 0 else D(d_op_max) * ((D(365) - f_L_WA * D(365 - D_NUTZ_A)) / D(365)) * (t_h / D(d_op_max * 24))
    f_L_NA = ONE - (D(10) - te) / (D(10) - THETA_E_MIN)
    t_rL_T = D(24) - f_L_NA * D(24 - t_h_op_d)
    t_rL = t_rL_T * d_h_rB
    Q_h_d = V["Q_h_d"]
    for nb in [r for r in ds.rows("tbl_nbunbae") if r.get("생산기기구분") == code]:
        mode = (nb.get("표준치적용") or "").strip()
        if mode == "상세입력":
            L, U = D(nb.get("배관구간길이")), D(nb.get("열관류율"))
            place = (nb.get("배관설치장소") or "").strip()
            ref = {"표준난방존": THETA_SOLL, "표준비난방존": D(13), "외부": te}.get(place)
            if ref is not None:
                Q_h_d = (Q_h_d + U * (th_HK - ref) * L * t_rL) / D(1000)
        elif mode == "표준치조건":
            LG, BG, nG, hG = (fl(D(nb.get(k))) for k in ("건물길이x", "건물길이y", "층수", "층고"))
            if (g.get("배관망유형") or "") == "이중배관":
                if (nb.get("지관장소") or "") == "외부":
                    L = (2 * LG + 0.01625 * LG * BG * BG) * 0.2 + 0.025 * LG * BG * hG * nG * 0.255 + 0.55 * LG * BG * nG * 0.255
                else:
                    L = (2 * LG + 0.0325 * LG * BG + 6) * 0.2 + 0.025 * LG * BG * hG * nG * 0.255 + 0.55 * LG * BG * nG * 0.255
            else:
                L = (2 * LG + 0.0325 * LG * BG + 6) * 0.2 + (0.025 * LG * BG * hG * nG + 2 * (LG + BG) * nG) * 0.255 + 0.1 * LG * BG * nG * 0.255
            Q_h_d = (Q_h_d + (th_HK - THETA_SOLL) * to_dec(L) * t_rL) / D(1000)
        else:
            raise Unsupported(f"표준치적용 {nb.get('표준치적용')!r}(원본 경고창)")
    V["Q_h_d"] = Q_h_d
    Q_h_s = ZERO
    if (g.get("축열탱크방식") or "") != "축열탱크없음":
        V_s = D(g.get("축열제척"))
        q_B_S = to_dec(0.4 + 0.14 * math.pow(fl(V_s), 0.45))
        Q_h_s = F_VERB * (th_VA - D(13)) / D(45) * D(d_op_max) * q_B_S     # theta_i=13
    Q_out_i = Q_h_b + Q_h_ce + Q_h_d + Q_h_s
    if kind == "전기보일러":
        Q_out_i = Q_out_i / (D(g.get("정격보일러효율")) * ONE / D(100))
    st.Q_h_outg += Q_out_i * system_count
    Q_w_out_i = ZERO
    if kind == "보일러":
        wz = [z for z in ds.rows("tbl_zone") if z.get("열생산급탕생산기기") == code]
        if wz:      # 난방·급탕 겸용 보일러: 급탕 존이 운전시간·일수를 갱신
            Q_w_b = ZERO
            for z in wz:
                scw = (D(z.get("입력존의수")) or ONE) if is_true(g.get("개별기기적용")) else ONE
                wd = dem[z["code"]]["monthly"][m]["급탕요구량"]
                Q_w_b = wd / scw if indiv else (Q_w_b + wd) / scw
                prof = ds.get("tbl_profile", z.get("프로필"))
                d_op = int(D(prof.get(f"day{m:02}")))
                pkh = dem[z["code"]]["peak"]["난방최대가동시간"]
                if t_h < pkh * D(d_op):
                    t_h = D(cint(pkh * D(d_op)))
                d_op_max = max(d_op_max, d_op)
            V["t_h"], V["d_op_max"] = t_h, d_op_max
            Q_w_out_i = _combi_dhw(g, Q_w_b, d_nutz, S)
    if (g.get("신재생연결여부") == "시스템연결") and (g.get("연결된시스템") or "").strip() not in ("", "0"):
        # [port_edges] 개별기기: 원본 Calc_난방_개별기기적용시 L29AA 블록이 비개별과 동일(system_count 곱 포함)
        from .renewables import heat_link       # [port_re] 원본 L2A17: 지열·수열·열병합
        acc = st.ren
        acc["outg"], acc["f"], acc["use"] = st.Q_h_outg, st.Q_h_f, st.use
        Q_out_i = heat_link(ds, st.wx, g, m, 1, 1, d_op_max, t_h, th_VA, D(13), Q_out_i, system_count, acc)
        st.Q_h_outg, st.Q_h_f = acc["outg"], acc["f"]
    if kind == "보일러" and (g.get("신재생연결여부") == "시스템연결") and (g.get("연결된시스템") or "").strip() not in ("", "0"):
        from .renewables import solar_boiler_link     # 원본 L3F35: 보일러 + 태양열(난방+급탕)
        sol = solar_boiler_link(ds, st.wx, g, m, d_op_max, Q_out_i, Q_w_out_i, st.ren)
        if sol is not None:
            QH, QW, Wa = sol
            st.Q_h_outg -= QH
            Q_out_i -= QH
            Q_w_out_i -= QW
            st.W_sol += Wa * system_count
    if kind == "히트펌프":
        Q_HP = D(g.get("히트난방용량"))
        c7, c10 = D(g.get("히트난방정격7")), D(g.get("히트난방정격10"))
        L_HP = D(g.get("히트배관길이"))
        tt = D(15) if te > 15 else te
        cop = (c7 - c10) / D(22) * tt + c7 - D(7) * (c7 - c10) / D(22)
        if te < 7:
            if te >= 0:
                cop = to_dec(fl(cop) * (0.02 * fl(te) + 0.86))
            else:
                cop = to_dec(fl(cop) * (0.017142857142857144 * fl(-te) + 0.86))
        if not Q_HP > 20:
            cop = to_dec(fl(cop) * (1 - fl(L_HP) * 0.002))
        elif not Q_HP > 100:
            cop = to_dec(fl(cop) * (1 - fl(L_HP) * 0.0009))
        else:
            cop = to_dec(fl(cop) * (1 - fl(L_HP) * 0.0014))
        st.Q_h_outg -= Q_out_i
        op = (g.get("운전방식") or "").strip()
        n_unit = D(g.get("보일러대수"))
        if op in ("동시가동", "순차가동"):
            Q_HP = Q_HP * n_unit
        if t_h_max == 0 or Q_HP == 0:
            Q_out_i = ZERO
        elif Q_out_i / (Q_HP * D(t_h_max)) >= 1 or g.get("히트펌프시스템종류") == "실내외분리시스템":
            Q_out_i = Q_out_i / cop
        elif op == "순차가동":
            unit = Q_HP * D(t_h_max) / n_unit
            for i in range(1, cint(n_unit) + 1):
                if not Q_out_i > unit * D(i):
                    a = Q_out_i / cop * D(i - 1)
                    b = fl(Q_out_i) / (fl(cop) * (fl(Q_out_i / unit) * 0.5 + 0.5))
                    Q_out_i = to_dec((fl(a) + b) / i)
                    break
        else:
            r = Q_out_i / (Q_HP * D(t_h_max))
            Q_out_i = to_dec(fl(Q_out_i) / (fl(cop) * (fl(r) * 0.5 + 0.5)))
        st.Q_h_outg += Q_out_i * system_count
    Q_h_g_i = ZERO
    if kind == "보일러":
        Q_h_g_i = _boiler_loss(g, Q_out_i, d_nutz, d_op_max, d_h_rB, t_rL_T, t_rL, st, system_count, Q_w_out_i, S, indiv)
    elif kind == "지역난방":
        st.Q_h_g += _dh_loss(g, S) * system_count
        st.use["지역"] += _dh_loss(g, S) * system_count
    # 분배 펌프
    P_pump = D(g.get("펌프동력"))
    cp = {"비제어": (D("0.25"), D("0.75")), "정압": (D("0.75"), D("0.25")), "변압": (D("0.9"), D("0.1"))}.get((g.get("펌프제어유형") or "").strip(), (ZERO, ZERO))
    if beta == 0 or P_pump == 0:
        Qd_aux_i = ZERO
    else:
        Qd_aux_i = P_pump / D(1000) * beta * t_h * (cp[0] + cp[1] / beta)
    f_P_A = {"정상가동": ONE, "감소가동": D("0.6"), "가동정지": ZERO}.get((g.get("펌프교정계수") or "").strip(), ZERO)
    if not (t_h == 0 or Qd_aux_i == 0):
        st.Q_h_d_aux += Qd_aux_i * (to_dec(1.03 * fl(t_rL)) + f_P_A * (t_h - t_rL)) / t_h * system_count
    # 축열 펌프
    P_P = ZERO if g.get("축열탱크방식") == "축열탱크없음" else D(g.get("펌프정격전력"))
    if P_P != 0:
        if kind == "히트펌프":
            Qmax = D(g.get("히트난방용량")) * (D(g.get("보일러대수")) if (g.get("운전방식") or "").strip() == "동시가동" else ONE)
        else:
            Qmax = Q_dot_h_max
        b_s = ZERO if (Qmax == 0 or t_h == 0) else min(ONE, (Q_h_b + Q_h_ce + Q_h_d) / (Qmax * t_h))
        st.Q_h_s_aux += P_P * (b_s * D(24) * D(d_op_max)) / D(1000) * system_count
    # 연료
    if kind == "보일러":
        key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get((g.get("사용연료") or "").strip())
        if key:
            st.use[key] += (Q_out_i + Q_h_g_i) * system_count
    elif kind == "지역난방":
        st.use["지역"] += Q_out_i * system_count
    elif kind == "전기보일러":
        st.use["전력"] += to_dec(fl(Q_out_i) + fl(Q_out_i) * 0.09) * system_count
        st.Q_h_outg += to_dec(fl(Q_out_i) * 0.09) * system_count
    elif kind == "히트펌프":
        fuel = g.get("히트연료")
        key = {"전기": "전력", "천연가스": "LNG", "액화가스": "LPG"}.get(fuel)
        if key:
            st.use[key] += Q_out_i * system_count


def _generator(ds, dem, g, m, te, st, ratio=ONE, a_Qhb=ZERO):
    zones = heating_zones(ds, g["code"])
    if not zones:
        return
    V = {"Q_h_b": ZERO, "Q_h_ce": ZERO, "Q_dot_h_max": ZERO, "Q_h_d": ZERO, "t_h": ZERO, "t_h_max": 0, "t_h_op_d": 0, "d_op_max": 0, "sc": ONE}
    if is_true(g.get("개별기기적용")):
        for z in zones:          # 원본: 존별로 본문 반복, 누적 필드는 유지
            _gen_pass(ds, dem, g, m, te, st, [z], V, True, ratio, a_Qhb)
    else:
        _gen_pass(ds, dem, g, m, te, st, zones, V, False, ratio, a_Qhb)


def _combi_dhw(g, Q_w_b, d_nutz, S):
    """겸용 보일러 난방측 급탕 출력 Q_w_outg_i (theta_i=13, t_Nutz_d=24; Q_w_d/Q_w_s는 급탕 계산에서 남은 필드를 이어 사용)."""
    TI, TN = 13, 24
    if g.get("분배시스템방식") == "중앙식":
        LG, BG, nG, hG = (fl(D(g.get(k))) for k in ("건물길이", "건물넓이", "열공급층수", "층고"))
        L_i = to_dec(((2 * LG + 0.0325 * LG * BG) + 6) * 0.2 + ((0.025 * LG * BG * hG * nG) + 2 * (LG + BG) * nG) * 0.255 + (0.1 * LG * BG * nG) * 0.255)
        if g.get("순환유무") == "무":
            Q_w_d_i = to_dec(0.001 * fl(L_i) * ((31.733782213607942 - TI) * d_nutz * 24))
        else:
            Q_w_d_i = to_dec(0.001 * fl(L_i) * d_nutz * ((50 - TI) * TN + 0.5 * (31.733782213607942 - TI) * (24 - TN)))
        S["Q_w_d"] = S["Q_w_d"] + Q_w_d_i
    tank = (g.get("축열탱크방식") or "").strip()
    V_s = D(g.get("축열제척"))
    if tank == "전기가열식":
        S["Q_w_s"] = to_dec((55 - TI) / 45 * d_nutz * fl(to_dec(0.29 + 0.019 * math.pow(fl(V_s), 0.8))))
    elif tank == "가스가열식":
        S["Q_w_s"] = to_dec((55 - TI) / 50 * d_nutz * fl(to_dec(2 + 0.033 * math.pow(fl(V_s), 1.1))))
    elif tank == "간접가열식":
        q = to_dec(0.8 + 0.02 * math.pow(fl(V_s), 0.77)) if V_s < 1000 else to_dec(0.39 * math.pow(fl(V_s), 0.35) + 0.5)
        S["Q_w_s"] = F_VERB * D(50 - TI) / D(45) * D(d_nutz) * q
    return Q_w_b + ZERO + S["Q_w_d"] + S["Q_w_s"]

BETA_K_PL = D("0.3")
P_AUX_SB = D("0.02")
BOILER_E = {"가스보일러": D("8.5"), "기름보일러": D("8.5"), "저온가스보일러": D("4.5"), "저온기름보일러": D("4.25"), "콘덴싱보일러": D(4)}


def boiler_paux(btype, QN):
    """(P_aux_100, P_aux_pl) — 가스계열은 정격식, 기름·콘덴싱은 지수식(double)."""
    if btype in ("가스보일러", "저온가스보일러"):
        v = to_dec((0.148 * fl(QN) + 40) / 1000)
        return v, v
    if btype in ("기름보일러", "저온기름보일러", "콘덴싱보일러"):
        return to_dec(0.045 * math.pow(fl(QN), 0.48)), to_dec(0.015 * math.pow(fl(QN), 0.48))
    raise Unsupported(f"보일러방식 {btype!r}")


def _boiler_loss(g, Q_out_i, d_nutz, d_op_max, d_h_rB, t_rL_T, t_rL, st, sc, Q_w_out_i, S, indiv):
    """원본 난방 보일러 구간: 생산손실 Q_h_g, 보조동력 Q_h_g_aux. beta_h/e/P_aux 는 미정 분기에서 이전 값 유지(S)."""
    QN = D(g.get("보일러정격출력"))
    cond = (d_nutz == 0) if indiv else (d_nutz == 0 or QN == 0 or d_h_rB == 0)
    if cond:
        t_w = Q_din = ZERO
    else:
        t_w = Q_w_out_i / (QN * D(d_nutz))
        Q_din = Q_out_i / (d_h_rB * (t_rL_T - t_w))
        if not Q_din > 0:
            t_w = Q_din = ZERO
    op = (g.get("운전방식") or "").strip()
    n_beta = 0
    if op == "단독가동":
        S["beta_h"] = Q_din / QN
    elif op == "동시가동":
        S["beta_h"] = Q_din / (QN * D(g.get("보일러대수")))
    elif op == "순차가동":
        for i in range(1, cint(g.get("보일러대수")) + 1):
            if not Q_din > QN * D(i):
                S["beta_h"] = (Q_din - QN * D(i - 1)) / QN * D(i)
                n_beta = i - 1
                break
    beta_h = S["beta_h"]
    eta = D(g.get("정격보일러효율")) * ONE / D(100)
    btype = (g.get("보일러방식") or "").strip()
    if btype in BOILER_E:
        S["e"] = BOILER_E[btype]
    q_B = to_dec(fl(S["e"]) * math.pow(fl(QN), -0.4) / 100)
    Q_B_h = q_B * (QN / eta) * ONE
    V100 = ((ONE - eta) / eta) * QN
    Vpl = ((ONE - eta) / eta) * BETA_K_PL * QN
    if beta_h > BETA_K_PL:
        Qv = ((beta_h - BETA_K_PL) / (ONE - BETA_K_PL) * (V100 - Vpl) + Vpl) * (t_rL_T - t_w)
        Qv = Qv + ((V100 - Vpl) + Vpl) * (t_rL_T - t_w) * D(n_beta)
    elif beta_h == 0:
        Qv = ZERO
    else:
        Qv = ((beta_h / BETA_K_PL) * (Vpl - Q_B_h) + Q_B_h) * (t_rL_T - t_w)
    st.Q_h_g += Qv * d_h_rB * sc
    Q_h_g_i = Qv * d_h_rB
    try:
        S["P100"], S["Ppl"] = boiler_paux(btype, QN)
    except Unsupported:
        pass                     # 원본: 미정 보일러방식은 이전 P_aux 값 유지
    P100, Ppl = S["P100"], S["Ppl"]
    if beta_h > BETA_K_PL:
        P = (beta_h - BETA_K_PL) / (ONE - BETA_K_PL) * (P100 - Ppl) + Ppl
    else:
        P = (beta_h / BETA_K_PL) * (Ppl - P_AUX_SB) + P_AUX_SB
    t_w2 = ZERO if d_nutz == 0 else Q_w_out_i / (QN * D(d_nutz))
    st.Q_h_g_aux += (P * (t_rL - t_w2 * D(d_op_max) * D(D_NUTZ_A) / D(365)) + P_AUX_SB * (D(24 * d_op_max) - t_rL)) * sc
    return Q_h_g_i

DH_TABLE = {"중온수": (D("0.6"), D(105), {"기본단열": D("4.9"), "등급2/3": D("4.4"), "등급3/4": D(4), "등급4/5": D("3.5")}),
            "고온수": (D("0.4"), D(150), {"기본단열": D("4.3"), "등급2/3": D("3.9"), "등급3/4": D("3.5"), "등급4/5": D("3.1")})}


def dh_HDS_theta(g, S=None):
    """지역난방 열교환기: (H_DS, theta_DS). 미정 방식/등급은 원본처럼 이전 값(S) 유지, S 없으면 Unsupported."""
    t = DH_TABLE.get((g.get("지역난방방식") or "").strip())
    B = t[2].get((g.get("단열등급") or "").strip()) if t else None
    if S is None:
        if t is None or B is None:
            raise Unsupported(f"지역난방방식/단열등급 {g.get('지역난방방식')!r}/{g.get('단열등급')!r}")
        S = {}
    if t is not None:
        S["D_DS"], S["th_prim"] = t[0], t[1]
        if B is not None:
            S["B_DS"] = B
    theta_DS = S["D_DS"] * S["th_prim"] + (ONE - S["D_DS"]) * D(55)
    H_DS = to_dec(fl(S["B_DS"]) * math.pow(fl(D(g.get("열교환기정격출력"))), 0.33333333333333331))
    return H_DS, theta_DS

def _dh_loss(g, S=None, theta_i=13):
    """원본: Q_h_g += H_DS*(theta_DS-theta_i) (월 시간 곱 없음, 원본 그대로)."""
    H, th = dh_HDS_theta(g, S)
    return H * (th - D(theta_i))
