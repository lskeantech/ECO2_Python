"""급탕 설비 소요량 (원본 CHeating.Calc_WaterheatingSystem / Calc_급탕_개별기기미적용시 독립 구현).

지원: 전기보일러, 히트펌프(전기/가스) / 중앙식 배관손실 / 축열(전기·가스·간접) / 급탕펌프·축열펌프 보조동력.
추가: 보일러(5종) 생산손실·보조동력, 지역난방 열교환기 손실, 보일러/지역난방 간접가열 축열펌프.
추가: 헤더/개별기기(port_heat), 신재생 연결(태양열 급탕형·지열·수열·열병합, port_re renewables.water_link), 개별기기+신재생(port_edges).
"""
import math
from .num import D, to_dec, fl, ZERO, ONE
from .demand import Unsupported
from .heating import THETA_E_MIN, cint, BOILER_E, boiler_paux, dh_HDS_theta, is_true, gen_capacity, cheat_state

THETA_I = 22
T_NUTZ_D = 11


def calc_water_month(ds, dem, wx, m):
    te = wx.theta_e[m]
    st = {"outg": ZERO, "g": ZERO, "f": ZERO, "aux": ZERO, "use": {"등유": ZERO, "LNG": ZERO, "LPG": ZERO, "지역": ZERO, "전력": ZERO}}
    # 신재생 생산량·외부전기도입은 renewables.calc_production 에서 처리(원본 Calc_Photovoltaic/Wind/ImportData)
    gens = ds.rows("tbl_nanbangkiki")
    wz = lambda g: [z for z in ds.rows("tbl_zone") if z.get("열생산급탕생산기기") == g["code"]]
    hdr = [g for g in gens if is_true(g.get("헤더적용")) and wz(g)]
    # [port_edges] 헤더+개별 혼용: 원본 Calc_WaterheatingSystem 은 시작에서 system_count=1 로 초기화한 뒤 헤더 선계산(a_Q_w_b)을
    # 하므로 이전 호출 상태와 무관. 개별기기 함수는 비율 인자를 쓰지 않음.
    cap_sum, a_Qwb = ZERO, ZERO
    for g in hdr:
        c = gen_capacity(g)
        cap_sum += c if c is not None else ZERO
        for z in wz(g):
            a_Qwb += dem[z["code"]]["monthly"][m]["급탕요구량"]
    for g in gens:
        c = gen_capacity(g)
        ratio = ONE if cap_sum == 0 else (c / cap_sum if c is not None else None)
        if ratio is None and is_true(g.get("헤더적용")):
            raise Unsupported("급탕 헤더 비율 미정")
        zs = wz(g)
        if not zs:
            continue
        S = cheat_state(ds)
        S["Q_w_d"] = S["Q_w_s"] = ZERO       # 원본: 기기마다 초기화
        V = {"t_h": ZERO, "d_op_max": 0, "Q_w_d_aux": ZERO, "Q_w_s_aux": ZERO}
        if is_true(g.get("개별기기적용")):
            for z in zs:
                _gen(ds, dem, g, m, te, st, wx, [z], V, True, ONE, ZERO)
        else:
            _gen(ds, dem, g, m, te, st, wx, zs, V, False, ratio or ONE, a_Qwb)
    st["f"] = st["f"] + st["outg"] + st["g"]
    return {"급탕": st["f"], "급탕보조": st["aux"], "연료": st["use"], "생산": st.get("prod", {}), "열병합전력": st.get("chp_el", ZERO)}


def _gen(ds, dem, g, m, te, st, wx, zones, V, indiv, ratio, a_Qwb):
    S = cheat_state(ds)
    kind = (g.get("열생산기기방식") or "").strip()
    Q_w_b = ZERO
    t_h, d_op_max = V["t_h"], V["d_op_max"]
    d_op = 0
    sc = ONE
    for z in zones:
        if indiv:
            sc = D(z.get("입력존의수")) or ONE
            Q_w_b = dem[z["code"]]["monthly"][m]["급탕요구량"] / sc
        else:
            Q_w_b += dem[z["code"]]["monthly"][m]["급탕요구량"]
        prof = ds.get("tbl_profile", z.get("프로필"))
        if prof is not None:
            d_op = cint(prof.get(f"day{m:02}"))
        pk = dem[z["code"]]["peak"]["난방최대가동시간"]
        if t_h < pk * D(d_op):
            t_h = pk * D(d_op)
        d_op_max = max(d_op_max, d_op)
    V["t_h"], V["d_op_max"] = t_h, d_op_max
    if is_true(g.get("헤더적용")) and not indiv:
        Q_w_b = a_Qwb * ratio
    d_nutz = d_op_max
    th_gm = D(40)
    if g.get("분배시스템방식") == "중앙식":
        L = g.get("배관길이") or ""
        if L not in ("", "0"):
            L_i = to_dec(fl(D(L)) * 0.255)
        else:
            LG, BG, nG, hG = D(g.get("건물길이")), D(g.get("건물넓이")), D(g.get("열공급층수")), D(g.get("층고"))
            L_i = to_dec(((2 * fl(LG) + 0.0325 * fl(LG) * fl(BG)) + 6) * 0.2 + ((0.025 * fl(LG) * fl(BG) * fl(hG) * fl(nG))
                          + 2 * fl(LG + BG) * fl(nG)) * 0.255 + (0.1 * fl(LG) * fl(BG) * fl(nG)) * 0.255)
        for nb in [r for r in ds.rows("tbl_nbunbae") if r.get("배관망유형") == "급탕" and r.get("생산기기구분") == g["code"]]:
            L_i += D(nb.get("배관구간길이")) * D(nb.get("열관류율"))
        if g.get("순환유무") == "무":
            Q_w_d_i = to_dec(0.001 * fl(L_i) * ((31.733782213607942 - THETA_I) * d_nutz * 24))
            th_gm = D(40)
        else:
            Q_w_d_i = to_dec(0.001 * fl(L_i) * d_nutz * ((50 - THETA_I) * T_NUTZ_D + 0.5 * (31.733782213607942 - THETA_I) * (24 - T_NUTZ_D)))
            th_gm = D(50)
        S["Q_w_d"] = S["Q_w_d"] + Q_w_d_i
    tank = (g.get("축열탱크방식") or "").strip()
    V_s = D(g.get("축열제척"))
    if tank == "전기가열식":
        q = to_dec(0.29 + 0.019 * math.pow(fl(V_s), 0.8))
        S["Q_w_s"] = to_dec((55 - THETA_I) / 45 * d_nutz * fl(q))
    elif tank == "가스가열식":
        q = to_dec(2 + 0.033 * math.pow(fl(V_s), 1.1))
        S["Q_w_s"] = to_dec((55 - THETA_I) / 50 * d_nutz * fl(q))
    elif tank == "간접가열식":
        q = to_dec(0.8 + 0.02 * math.pow(fl(V_s), 0.77)) if V_s < 1000 else to_dec(0.39 * math.pow(fl(V_s), 0.35) + 0.5)
        S["Q_w_s"] = D("1.2") * D(50 - THETA_I) / D(45) * D(d_nutz) * q
    Q_out_i = Q_w_b + ZERO + S["Q_w_d"] + S["Q_w_s"]
    st["outg"] += Q_out_i * sc
    if g.get("신재생연결여부") == "시스템연결" and (g.get("연결된시스템") or "0") != "0":
        from .renewables import water_link      # [port_re] 원본 태양열/열병합/지열/수열 분기
        # [port_edges] 개별기기: 원본 Calc_급탕_개별기기적용시 동일 블록(존마다, 연료·Q_w_f 에 system_count 곱)
        Q_out_i = water_link(ds, wx, g, m, wx.d_full[m], d_nutz, t_h, th_gm, Q_out_i, st, sc if indiv else ONE, indiv)
    if kind == "히트펌프":
        Q_HP = D(g.get("히트난방용량"))
        c7, c10, L_HP = D(g.get("히트난방정격7")), D(g.get("히트난방정격10")), D(g.get("히트배관길이"))
        tt = D(15) if te > 15 else te
        cop = (c7 - c10) / D(22) * tt + c7 - D(7) * (c7 - c10) / D(22)
        if te < 7:
            cop = to_dec(fl(cop) * ((0.02 * fl(te) + 0.86) if te >= 0 else (0.017142857142857144 * fl(-te) + 0.86)))
        k = 0.002 if not Q_HP > 20 else (0.0009 if not Q_HP > 100 else 0.0014)
        cop = to_dec(fl(cop) * (1 - fl(L_HP) * k))
        st["outg"] -= Q_out_i          # 원본: 앞에서 +Q*sc, 여기서 -Q, 아래 +Q (sc 미적용)
        if Q_HP == 0 or t_h == 0:
            Q_out_i = ZERO
        elif Q_out_i / (Q_HP * t_h) > 1 or g.get("히트펌프시스템종류") == "실내외분리시스템":
            Q_out_i = Q_out_i / cop
        else:
            Q_out_i = to_dec(fl(Q_out_i) / (fl(cop) * (fl(Q_out_i / (Q_HP * t_h)) * 0.5 + 0.5)))
        st["outg"] += Q_out_i
    elif kind == "보일러":
        QN, eta = D(g.get("보일러정격출력")), D(g.get("정격보일러효율")) / D(100)
        Q_g100 = ZERO if (d_nutz == 0 or eta == 0) else ((ONE - eta) / eta * Q_out_i) / D(d_nutz)
        t_w = ZERO if (d_nutz == 0 or QN == 0) else Q_out_i / (QN * D(d_nutz))
        btype = (g.get("보일러방식") or "").strip()
        if btype not in BOILER_E:
            raise Unsupported(f"급탕 보일러방식 {btype!r} (원본 경고창)")
        q70 = to_dec(fl(BOILER_E[btype]) * math.pow(fl(QN), -0.4) / 100)
        q_th = q70 * (th_gm - D(THETA_I)) / D(50)
        Q_B_w = ZERO if eta == 0 else q_th * QN / eta * (D(T_NUTZ_D) - t_w) * ONE
        f_L_WA = ONE - (D(10) - te) / (D(10) - THETA_E_MIN)
        d_mth = int(wx.d_full[m])
        d_h_rB = ZERO if d_mth == 0 else D(d_mth) * ((D(365) - f_L_WA * D(0)) / D(365)) * (t_h / D(d_mth * 24))
        if d_h_rB > D(d_nutz):
            d_nutz = cint(d_h_rB)
        Q_w_g_i = Q_g100 * D(d_nutz) + Q_B_w * (D(d_nutz) - d_h_rB)
        st["g"] += Q_w_g_i * sc
    elif kind == "지역난방":
        H, th = dh_HDS_theta(g, S)
        st["g"] += H * (th - D(THETA_I)) * sc
        st["use"]["지역"] += H * (th - D(THETA_I)) * sc
    elif kind != "전기보일러":
        raise Unsupported(f"급탕 열생산기기 {kind!r}")
    # 보조동력
    P_w = D(g.get("펌프동력급탕"))
    pc = (g.get("펌프제어") or "").strip()
    cps = {"비제어": (D("0.25"), D("0.94")), "제어": (D("0.5"), D("0.63")), "(없음)": (ZERO, ZERO)}
    if pc not in cps:
        raise ValueError(f"[난방기기:{g['code']}] 알수없는 펌프제어 값={g.get('펌프제어')} — 계산을 중단하시겠습니까?(원본 확인창)")
    c1, c2 = cps[pc]
    V["Q_w_d_aux"] += P_w / D(1000) * D(d_nutz) * D(T_NUTZ_D) * (c1 + c2)
    if tank == "간접가열식":
        if kind in ("전기보일러", "히트펌프"):
            t_P = ONE
        elif kind == "보일러":
            t_P = to_dec(fl(Q_out_i) * 1.1 / fl(D(g.get("보일러정격출력"))))
        else:
            t_P = to_dec(fl(Q_out_i) * 1.1 / fl(D(g.get("열교환기정격출력"))))
        V["Q_w_s_aux"] = to_dec(fl(V["Q_w_s_aux"]) + 0.001 * fl(P_w) * fl(t_P))
    Q_g_aux = ZERO
    if kind == "보일러":
        QN = D(g.get("보일러정격출력"))
        P100 = boiler_paux((g.get("보일러방식") or "").strip(), QN)[0]
        t_w = ZERO if (d_nutz == 0 or QN == 0) else Q_out_i / (QN * D(d_nutz))
        Q_g_aux = P100 * t_w * D(d_nutz)
        key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get((g.get("사용연료") or "").strip())
        if key:
            st["use"][key] += (Q_out_i + Q_w_g_i) * sc
    elif kind == "지역난방":
        st["use"]["지역"] += Q_out_i * sc
    if kind == "전기보일러":
        if sc == 1:
            st["use"]["전력"] = to_dec(fl(st["use"]["전력"] + Q_out_i) + fl(Q_out_i) * 0.09)
            st["outg"] = to_dec(fl(st["outg"]) + fl(Q_out_i) * 0.09)
        else:
            st["use"]["전력"] = to_dec(fl(st["use"]["전력"]) + (fl(Q_out_i) + fl(Q_out_i) * 0.09) * fl(sc))
            st["outg"] = to_dec(fl(st["outg"]) + fl(Q_out_i) * 0.09 * fl(sc))
    elif kind == "히트펌프":
        key = {"전기": "전력", "천연가스": "LNG", "액화가스": "LPG"}.get(g.get("히트연료"))
        if key:
            st["use"][key] += Q_out_i * sc       # 원본: (Q_w_outg_i + Q_w_g_i)*sc, Q_w_g_i 는 기기 시작 시 0
    # [port_re] +W_sol_aux(월 내 누적값). [port_edges] 원본 L2C24: (… + W_sol_aux) 전체에 system_count 곱(비개별은 sc=1)
    aux = (V["Q_w_d_aux"] + V["Q_w_s_aux"] + Q_g_aux + st.get("W_sol", ZERO)) * sc
    st["use"]["전력"] += aux
    st["aux"] += aux
