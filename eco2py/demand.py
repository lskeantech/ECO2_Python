"""존별 에너지요구량 (원본 CZone.Calc_LoadOfZones 의 월별 열평형 수식을 독립 구현).

출력 단위: 월별 kWh, 0월 = 설계외기 조건 최대부하(kW).
"""
import math
from .num import D, to_dec, fl, I, ZERO, ONE

ORIENT = {"수평": 0, "남": 1, "남동": 2, "남서": 3, "동": 4, "서": 5, "북동": 6, "북서": 7, "북": 8}
BLIND_RHO = {  # 빛종류 -> (투과 tau, {색상: 반사 rho})
    "불투과(t=0.0)": (ZERO, {"흰색": D("0.7"), "밝은색": D("0.5"), "어두운색": D("0.3"), "검은색": D("0.1")}),
    "약투과(t=0.2)": (D("0.2"), {"흰색": D("0.6"), "밝은색": D("0.4"), "어두운색": D("0.2"), "검은색": D("0.1")}),
    "반투과(t=0.4)": (D("0.4"), {"흰색": D("0.4"), "밝은색": D("0.3"), "어두운색": D("0.2"), "검은색": D("0.1")}),
}


class Unsupported(Exception):
    """원본에 있으나 아직 이식하지 않은 분기."""


def u_value(ds, s):
    """Calculator.Get_열관류율: 열관류율2(자재코드)가 양수 숫자면 tbl_yk 값, 아니면 면 직접값."""
    c = (s.get("열관류율2") or "").strip()
    try:
        is_code = c != "" and float(c) > 0
    except ValueError:
        is_code = False
    if is_code:
        yk = ds.get("tbl_yk", c)
        if yk is None:
            raise ValueError(f"열관류율코드값({c}) 값오류")
        return D(yk.get("열관류율"))
    return D(s.get("열관류율"))


def _is(v, *names):
    return (v or "") in names


def zone_conditioned(z):
    return (not _is(z.get("냉난방방식"), "기능없음")) or (
        (not _is(z.get("냉난방공조"), "기능없음")) and ((not _is(z.get("냉난방공조"), "환기")) or _is(z.get("외기부하처리여부"), "예")))


def calc_demand(ds, wx, basis=ZERO):
    """반환: {zone_code: {"monthly": {m: {...kWh}}, "peak": {...}}}"""
    # 상수 (원본 초기값)
    F_U = ONE              # v4 열관류율 보정
    h24 = 24
    F_F, F_W, F_S, F_C = D("0.7"), ONE, D("0.9"), ONE   # 창틀, 기타 보정(v17,v20,v23,v22)
    F_f, h_r, d_er = D("0.5"), D("4.5"), D("10")      # 하늘복사(v18,v30,v11)
    c_air = D("0.34")
    a_sol = D("0.4")      # 외벽 일사흡수율
    R_se = D("0.043")
    n_win = D("0.1")       # 창문 환기(v47)
    f_inf = D("0.07")      # v15
    k_ue = D("0.6")        # v46 (H_V_ue, 열평형에 미사용)

    zones = ds.rows("tbl_zone")
    res = {z["code"]: {"monthly": {m: {"난방요구량열": ZERO, "난방요구량공조": ZERO, "냉방요구량열": ZERO, "냉방요구량공조": ZERO,
                                        "조명요구량": ZERO, "급탕요구량": ZERO} for m in range(1, 13)}, "peak": {}} for z in zones}
    theta_e = list(wx.theta_e)
    eta_prev = ZERO
    for hc in (1, 2):                 # 1 난방, 2 냉방
        for m in range(0, 13):
            if m == 0:
                theta_e[0] = wx.theta_e_min if hc == 1 else wx.theta_e_max
            te = theta_e[m]
            q_vh_op = ZERO     # v50 은 존 간 공유 변수(원본과 동일하게 유지)
            Q_out = ZERO
            for z in zones:
                n_zone = D(z.get("입력존의수"), ONE) if (z.get("입력존의수") or "").strip() != "" else ONE
                prof = ds.get("tbl_profile", z.get("프로필"))
                if prof is None:
                    raise ValueError(f"존={z['code']} 의 프로필={z.get('프로필')} 의 데이터가 존재하지않습니다")
                A = D(z.get("면적"))
                d_op = 0 if m == 0 else int(D(prof.get(f"day{m:02}")))
                light_rate = D(z.get("조명에너지부하율계산치") if z.get("조명부하산출방법") == "계산치" else z.get("조명에너지부하율입력치"))
                t_light = D(prof.get("일일사용시간"))
                q_w_day = D(prof.get("일일급탕요구량"))
                Q_vh_op = ZERO
                if zone_conditioned(z):
                    V = D(z.get("순실체적"))
                    t_op = I(prof.get("운전시간난방"))
                    th_h = D(prof.get("난방설정온도"))
                    th_c = D(prof.get("냉방설정온도"))
                    dth_NA = D(prof.get("야간최저허용온도"))
                    dth_WE = D(prof.get("주말최저허용온도"))
                    q_I_p = D(prof.get("사람")) * A
                    q_I_fac = D(prof.get("작업보조기기")) * A + basis
                    V_mech = D(prof.get("최소도입외기량")) * A
                    f_mech = ONE
                    if (not _is(z.get("냉난방방식"), "기능없음")) and (not _is(z.get("냉난방공조"), "기능없음")) and _is(z.get("외기부하처리여부"), "예"):
                        if hc == 2 and not _is(z.get("냉난방공조"), "냉방", "냉난방") and th_c < te:   # IL 확인: '냉방/냉난방이 아닐 때'(환기·난방 외기부하)
                            Q_vh_op = V_mech * (te - th_c) * D(t_op) * c_air * D(d_op) * n_zone
                            f_mech = ZERO
                    n_inf = D(z.get("침기율")) * f_inf
                    q_light_day = light_rate * t_light * A
                    # 전열
                    H_T_ext = H_T_u = H_T_iz = ZERO
                    dU_WB = D("0.15") if z.get("열교가산치") == "내단열" else D("0.1")
                    surfs = [s for s in ds.rows("tbl_myoun", skip0=False) if s.get("존분류") == z["code"]]
                    for s in surfs:
                        if s.get("code") == "0":
                            continue
                        kind = (s.get("건축부위방식") or "").strip()
                        Asf = D(s.get("건축부위면적"))
                        U = u_value(ds, s)
                        if kind == "외벽":
                            H_T_ext += U * F_U * Asf + dU_WB * Asf
                        elif kind in ("외부창", "내부창"):
                            if s.get("블라인드유무") == "유":
                                Ueff = _blind_u(U * F_U, (s.get("블라인드위치") or "").strip())
                            else:
                                Ueff = U * F_U
                            if kind == "외부창":
                                H_T_ext += Ueff * Asf + dU_WB * Asf
                            else:
                                H_T_u += Ueff * Asf
                        elif kind == "내벽":
                            H_T_u += U * F_U * Asf
                        elif kind == "간벽":
                            H_T_iz += U * F_U * Asf
                        else:
                            raise ValueError("입력면 건축부위방식이 없습니다")
                    H_V_inf = ZERO if H_T_ext == 0 else n_inf * V * c_air
                    H_V_win = n_win * V * c_air
                    H_V_mech = V_mech * c_air
                    H_V_ue = k_ue * ONE * c_air
                    if (z.get("열저장능력") or "") == "":
                        raise ValueError(f"{z.get('설명')}의 열저장능력이 입력되어 있지않습니다")
                    C_wirk = D(z.get("열저장능력")) * A
                    tau = C_wirk / (H_T_ext + H_T_u + H_T_iz + (H_V_inf + H_V_mech + H_V_ue + H_V_win))
                    if tau < 48:
                        tau = D(48)
                    if A == 0:
                        # 원본 L0F23 직후 f_tb = 0.8*(1-Exp(-v51/(면적*35))): v51 미할당(0) → Decimal 0/0 → DivideByZeroException(결과 없음)
                        raise ValueError(f"존 {z.get('code')}({z.get('설명')})의 면적이 0입니다(원본: f_tb 식 0/(면적×35) Decimal 0 나눗셈 예외, 결과 없음)")
                    a = ONE + tau / D(16)
                    t_NA = h24 - t_op
                    night = (z.get("야간운전방식") or "").strip()
                    if night == "정상가동":
                        f_NA = ZERO
                    elif night == "감소가동":
                        f_NA = to_dec(0.13 * t_NA * math.exp(fl(-tau / D(250))) / 24)
                    elif night == "가동정지":
                        f_NA = to_dec(0.26 * t_NA * math.exp(fl(-tau / D(250))) / 24)
                    else:
                        f_NA = ZERO
                    th_i_h = th_h - f_NA * (th_h - te)
                    if th_i_h < th_h - dth_NA * D(t_NA) / D(24):
                        th_i_h = th_h - dth_NA * D(t_NA) / D(24)
                    we = (z.get("주말운전방식") or "").strip()
                    if we == "감소가동":
                        f_WE = to_dec(0.2 * (1 - 0.4 * fl(tau) / 250))
                    elif we == "가동정지":
                        f_WE = to_dec(0.3 * (1 - 0.2 * fl(tau) / 250))
                    else:
                        f_WE = ZERO
                    # 원본: 주말 계산이 야간 결과를 덮어씀
                    th_i_h = th_h - f_WE * (th_h - te)
                    if th_i_h < th_h - dth_WE:
                        th_i_h = th_h - dth_WE
                    if hc == 1:
                        th_i = th_iz = th_i_h
                        th_u = to_dec(fl(th_h) - 0.7 * fl(th_h - te))
                    else:
                        th_i = th_iz = th_c
                        th_u = to_dec(fl(th_c) - 0.7 * fl(th_c - te))
                    from .air import supply_temp
                    th_supply = supply_temp(ds, z, te, th_i, wx, m)   # 환기 처리시스템 열회수(CZone theta_V_mech)
                    H24 = D(h24)
                    # 환기 열원/열손실
                    Qv_sink = Qv_src = ZERO
                    if th_i > te:
                        Qv_sink += H_V_inf * (th_i - te) * H24 + H_V_win * (th_i - te) * H24
                    else:
                        Qv_src += H_V_inf * (te - th_i) * H24 + H_V_win * (te - th_i) * H24
                    if th_i > th_supply:
                        Qv_sink += H_V_mech * f_mech * (th_i - th_supply) * D(t_op)
                    else:
                        Qv_src += H_V_mech * f_mech * (th_supply - th_i) * D(t_op)
                    # 전열 열원/열손실
                    Qt_sink = Qt_src = ZERO
                    if th_i > te:
                        Qt_sink += H_T_ext * (th_i - te) * H24
                    else:
                        Qt_src += H_T_ext * (te - th_i) * H24
                    if th_i > th_u:
                        Qt_sink += H_T_u * (th_i - th_u) * H24
                    else:
                        Qt_src += H_T_u * (th_u - th_i) * H24
                    # 일사
                    Qs_sink = Qs_src = ZERO
                    for s in surfs:
                        if s.get("code") == "0":
                            continue
                        o = ORIENT.get((s.get("방위") or "").strip(), -1)
                        if o == -1:
                            continue
                        kind = (s.get("건축부위방식") or "").strip()
                        Asf = D(s.get("건축부위면적"))
                        Is = wx.I_s[o][m]
                        if kind == "외벽":
                            sky = F_f * h_r * d_er
                            if a_sol * Is < sky:
                                Qs_sink += R_se * u_value(ds, s) * F_U * Asf * (sky - a_sol * Is) * H24
                            else:
                                Qs_src += R_se * u_value(ds, s) * F_U * Asf * (a_sol * Is - sky) * H24
                        elif kind in ("외부창", "내부창"):
                            hsa = D(s.get("수평차양각"))
                            if not hsa < D("67.5"):
                                continue
                            g = D(s.get("투과율"))
                            if s.get("블라인드유무") == "유":
                                g = _blind_g(ds, s, g, u_value(ds, s) * F_U, wx, o, m, hc)
                            term = fl(F_F * Asf * F_W * F_S * F_C * g) * math.cos(1.33 * fl(hsa) * 3.141592 / 180) \
                                * fl(ONE - D(s.get("수직차양각")) / D(300)) * fl(Is) * h24
                            Qs_src = to_dec(fl(Qs_src) + term)
                    q_I = q_I_p + q_I_fac + q_light_day
                    Q_src = Qs_src + Qt_src + Qv_src + q_I
                    Q_sink = Qt_sink + Qv_sink + Qs_sink
                    if m == 0 and hc == 1:
                        Q_src = ZERO      # 난방 설계부하: 열취득 미반영
                    if Q_sink == 0:
                        eta = ZERO
                    else:
                        gam = Q_src / Q_sink
                        if math.pow(fl(gam), fl(a)) > 1000000:
                            eta = ONE / gam
                        elif gam == ONE:
                            eta = a / (a + ONE)
                        else:
                            eta = to_dec((1 - math.pow(fl(gam), fl(a))) / (1 - math.pow(fl(gam), fl(a + ONE))))
                        if fl(ONE - eta * gam) < 0.01:
                            eta = ONE / gam
                        if fl((ONE - eta) * gam) < 0.01:
                            eta = ONE
                    Q_b = (Q_sink - eta * Q_src) if hc == 1 else ((ONE - eta) * Q_src)
                    if fl(Q_b) < 0.001:
                        Q_b = ZERO
                    if m == 0:
                        q_vh_op = (Q_b / D(t_op) * n_zone) if t_op != 0 else (Q_b * n_zone)
                    else:
                        q_vh_op = Q_b * D(d_op) * n_zone
                Q_light = light_rate * t_light * A * D(d_op) * n_zone
                Q_w = q_w_day * A * D(d_op) * n_zone
                r = res[z["code"]]
                if m == 0:
                    key = "난방" if hc == 1 else "냉방"
                    r["peak"][f"최대{key}기기부하"] = q_vh_op / D(1000)
                    r["peak"][f"{key}최대가동시간"] = D(I(prof.get("운전시간난방"))) if z.get("야간운전방식") == "가동정지" else D(24)
                    continue
                mo = r["monthly"][m]
                if hc == 1:
                    if _is(z.get("냉난방방식"), "냉난방", "난방"):
                        mo["난방요구량열"], mo["난방요구량공조"] = q_vh_op / D(1000), Q_vh_op / D(1000)
                    elif _is(z.get("냉난방공조"), "냉난방", "난방"):
                        mo["난방요구량공조"] = q_vh_op / D(1000)
                    elif _is(z.get("냉난방공조"), "냉방", "환기") and _is(z.get("외기부하처리여부"), "예"):
                        mo["난방요구량공조"] = Q_vh_op / D(1000)
                    mo["조명요구량"] = Q_light / D(1000)
                    mo["급탕요구량"] = Q_w / D(1000)
                else:
                    qc, qa = q_vh_op, Q_vh_op
                    if z.get("프로필") == "0000":
                        qc, qa = to_dec(fl(qc) * 3.8 / 24), to_dec(fl(qa) * 3.8 / 24)
                    if _is(z.get("냉난방방식"), "냉난방", "냉방"):
                        mo["냉방요구량열"], mo["냉방요구량공조"] = qc / D(1000), qa / D(1000)
                    elif _is(z.get("냉난방공조"), "냉난방", "냉방"):
                        mo["냉방요구량공조"] = qc / D(1000)
    return res


def _blind_u(Uf, pos):
    if Uf == 0:
        raise ValueError("블라인드 사용이지만 열관류율 수치가 입력되지 않았습니다")
    if pos == "내부":
        return to_dec(1 / (fl(ONE / Uf) + 0.033333333333333333))
    if pos == "중간":
        return to_dec(1 / (fl(ONE / Uf) + 0.33333333333333331))
    if pos == "외부":
        return to_dec(1 / (fl(ONE / Uf) + 0.2 + 0.1))
    return ZERO


def _blind_g(ds, s, g, Uf, wx, o, m, hc):
    kind = (s.get("블라인드빛종류") or "").strip()
    if kind not in BLIND_RHO:
        # 원본 CZone: 3종 외 값(빈값→Set_Null "(없음)" 포함)은 어느 분기에도 안 들어가 tau·rho 지역변수를 갱신하지 않고
        # 직전 블라인드 면/월에서 남은 값(최초 0, 45도면 누적 변형)을 그대로 쓴다 → 입력 순서 의존 값이라 지원하지 않음(더 엄격한 검증)
        raise Unsupported(f"면 {s.get('code')} 블라인드빛종류 {kind!r}: 원본 목록(불투과/약투과/반투과) 밖. 원본은 이전 면 값(최초 0)을 재사용해 계산하므로 미지원")
    tau, rhos = BLIND_RHO[kind]
    rho = rhos.get((s.get("블라인드색상") or "").strip())
    if rho is None:
        raise ValueError("블라인드색상이 없습니다")
    if s.get("블라인드각도") == "45도":
        tau, rho = to_dec(0.65 * fl(tau) + 0.15 * fl(rho)), to_dec(fl(rho) * (0.75 + 0.7 * fl(tau)))
    pos = (s.get("블라인드위치") or "").strip()
    if pos == "" or Uf == 0:
        raise ValueError(f"{s.get('설명')}의 열관류율이 0입니다")
    if pos == "내부":
        U2 = 1 / (fl(ONE / Uf) + 0.033333333333333333)
        gt = to_dec(fl(g) * (fl(ONE - g * rho) - fl(ONE - tau - rho) * U2 / 30))
    elif pos == "중간":
        U2 = 1 / (fl(ONE / Uf) + 0.33333333333333331)
        gt = to_dec(fl(g * tau) + fl(g * ((ONE - tau - rho) + (ONE - g) * rho)) * U2 / 3)
    elif pos == "외부":
        U2 = 1 / (fl(ONE / Uf) + 0.2 + 0.1)
        gt = to_dec(fl(tau * g) + fl(ONE - tau - rho) * U2 / 10 + fl(tau * (ONE - g) * g) / 5)
    else:
        raise ValueError("블라인드위치가 없습니다")
    if o == 0:
        raise Unsupported("수평 창 블라인드: 원본도 F_sh_gl[방위-1=-1] 접근으로 IndexOutOfRangeException(원본 실행으로 확인), 결과 없음")
    col = (0 if hc == 1 else 6) if m == 0 else m - 1
    F = wx.F_sh_gl[o - 1][col]
    return (ONE - F) * g + F * gt
