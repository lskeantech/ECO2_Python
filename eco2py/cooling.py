"""냉방 설비 소요량 (원본 CCooling.Calc_CoolingSystem / Calc_개별기기미적용시 독립 구현).

지원: 압축식/압축식(LNG) — 수냉식·공냉식·실내공조시스템(콤팩트/실내외분리/멀티) 부분부하(PLV, DS tbl_buha 계수),
      수냉식 냉각탑 동력, 냉수 분배펌프(tbl_bunbae).
추가: 흡수식(직화식 / 외부연결: 보일러·지역난방·전기보일러 열원), 지역냉방.
미지원: 흡수식의 태양열·열병합 열구동, 헤더/개별기기 경로의 공조·신재생. (공조 냉방=port_air, 지열·수열 연결=renewables.cool_link)
"""
import math
from .num import D, to_dec, fl, ZERO, ONE
from .demand import Unsupported
from .heating import cint, is_true
import struct


def f32(x):
    """System.Single 반올림."""
    return struct.unpack("f", struct.pack("f", x))[0]


def dec_from_single(x):
    """Convert.ToDecimal(Single): 유효숫자 7자리."""
    return D(0) if x == 0 else D(format(x, ".7g"))

ETA_C_D, ETA_C_CE, ETA_C_CE_SENS = D("0.9"), ONE, D("0.9")
ETA_CS_D, ETA_CS_CE, ETA_CS_CE_SENS = D("0.95"), D("0.9"), ONE


def _vbint(x):
    """VB Conversion.Int: 내림."""
    return D(math.floor(x))


def calc_cooling_month(ds, dem, wx, m):
    te = wx.theta_e[m]
    out = {"냉방": ZERO, "냉방보조": ZERO, "연료": {"등유": ZERO, "LNG": ZERO, "LPG": ZERO, "지역난방열": ZERO, "지역냉방열": ZERO, "전력": ZERO}}
    if sum(v["monthly"][m]["냉방요구량열"] + v["monthly"][m]["냉방요구량공조"] for v in dem.values()) == 0:
        out["skipped"] = True
        return out
    Q_c_f = Q_c_aux = ZERO
    ren = {}
    use = out["연료"]
    buha = ds.tables.get("tbl_buha", [])
    def czones(c):
        """원본 존 선택식: (공조냉방생산기기=기기 & 냉난방공조≠기능없음 & (외기부하처리=예 | 냉난방 | 냉방)) | (열생산냉방생산기기=기기 & 냉난방방식∉{난방,기능없음})."""
        out = []
        for z in ds.rows("tbl_zone"):
            a = z.get("냉난방공조") or ""
            if (z.get("공조냉방생산기기") == c["code"] and a != "기능없음" and (z.get("외기부하처리여부") == "예" or a in ("냉난방", "냉방"))) or (
                    z.get("열생산냉방생산기기") == c["code"] and z.get("냉난방방식") not in ("난방", "기능없음")):
                out.append(z)
        return out
    cap_sum = A_cb = A_cs = ZERO
    for c in ds.rows("tbl_nangbangkiki"):      # 원본 헤더 선계산 (system_count=입력존의수)
        if not is_true(c.get("헤더적용")) or not czones(c):
            continue
        cap_sum += D(c.get("냉동기용량"))
        for z in czones(c):
            if z.get("열생산냉방생산기기") == c["code"] and z.get("냉난방방식") in ("냉난방", "냉방"):
                A_cb += dem[z["code"]]["monthly"][m]["냉방요구량열"] / D(z.get("입력존의수"))
            a = z.get("냉난방공조") or ""
            oa = a in ("환기", "난방") and z.get("외기부하처리여부") == "예"
            if (z.get("공조냉방생산기기") == c["code"] and a == "냉난방") or a == "냉방" or oa:
                # 원본 헤더 선계산 L0402~L054B: A_Q*c,b += (외기부하 ? 냉방요구량공조 : 공조요구량냉방) / system_count
                mo = dem[z["code"]]["monthly"][m]
                A_cs += (mo["냉방요구량공조"] if oa else mo.get("공조요구량냉방", ZERO)) / D(z.get("입력존의수"))
    for c in ds.rows("tbl_nangbangkiki"):
        zones = czones(c)
        if not zones:
            continue
        ratio = ONE if cap_sum == 0 else D(c.get("냉동기용량")) / cap_sum
        indiv = is_true(c.get("개별기기적용"))
        passes = [[z] for z in zones] if indiv else [zones]
        t_h_max = d_op_max = 0
        sc = ONE
        Q_c_b = Q_cs_b = ZERO               # 원본: 기기 호출 시작에 한 번 초기화(개별기기 존 사이에는 이어짐)
        for zs in passes:
            if not indiv:
                Q_c_b = Q_cs_b = ZERO
            for z in zs:
                if indiv:
                    sc = D(z.get("입력존의수"))     # 원본 L0130: 존마다 system_count = 입력존의수
                if z.get("열생산냉방생산기기") == c["code"] and z.get("냉난방방식") in ("냉난방", "냉방"):
                    if indiv:
                        sc = D(z.get("입력존의수"))
                        Q_c_b = dem[z["code"]]["monthly"][m]["냉방요구량열"] / sc
                    else:
                        Q_c_b += dem[z["code"]]["monthly"][m]["냉방요구량열"]
                a = z.get("냉난방공조") or ""
                # [port_air] 원본 Calc_개별기기미적용시: (공조생산기기 연결 & 냉난방) | 냉방 | ((환기|난방) & 외기부하처리) 이면 Q*c,b 가산
                cs_hit = (z.get("공조냉방생산기기") == c["code"] and a == "냉난방") or a == "냉방" or (
                    a in ("환기", "난방") and z.get("외기부하처리여부") == "예")
                if cs_hit:
                    oa = a in ("환기", "난방") and z.get("외기부하처리여부") == "예"
                    part = dem[z["code"]]["monthly"][m]["냉방요구량공조"] if oa else dem[z["code"]]["monthly"][m].get("공조요구량냉방", ZERO)
                    if indiv:       # 원본 Calc_개별기기적용시 L02A5~L0345: 대입, /입력존의수
                        sc = D(z.get("입력존의수"))
                        Q_cs_b = part / sc
                    else:
                        Q_cs_b += part
                prof = ds.get("tbl_profile", z.get("프로필"))
                d_op = int(D(prof.get(f"day{m:02}")))
                d_op_max = max(d_op_max, d_op)
                if D(t_h_max) < D(prof.get("일일운전시간")) * D(d_op):
                    t_h_max = cint(D(prof.get("일일운전시간")) * D(d_op))
            if is_true(c.get("헤더적용")) and not indiv:
                Q_c_b = dec_from_single(f32(f32(fl(A_cb)) * f32(fl(ratio))))
                Q_cs_b = dec_from_single(f32(f32(fl(A_cs)) * f32(fl(ratio))))      # 원본 L1192
            Q_c_d = (ONE - ETA_C_D) * Q_c_b
            Q_c_ce = ((ONE - ETA_C_CE) + (ONE - ETA_C_CE_SENS)) * Q_c_b
            Q_c_outg = Q_c_b + Q_c_ce + Q_c_d
            Q_cs_outg = Q_cs_b + ((ONE - ETA_CS_CE) + (ONE - ETA_CS_CE_SENS)) * Q_cs_b + (ONE - ETA_CS_D) * Q_cs_b
            Q_total = Q_c_outg + Q_cs_outg
            if c.get("신재생연결여부") == "시스템연결" and (c.get("연결된시스템") or "0") != "0":
                from .renewables import cool_link     # [port_re] 원본: 지열·수열 히트펌프만 냉방 부하 분담
                # [port_edges] 개별기기: 원본 Calc_개별기기적용시 L0294 블록 동일(system_count 미적용).
                # 흡수식 냉동기 자체의 태양열·열병합 연결: 원본 두 경로 모두 해당 분기 무처리(cool_link 도 무처리).
                Q_total, Q_c_f = cool_link(ds, wx, c, m, d_op_max, t_h_max, Q_total, Q_c_f, use, ren)
            EER = D(c.get("열성능비"))
            Qdot = D(c.get("냉동기용량"))
            k_n = ZERO if (t_h_max == 0 or (Qdot == 0 and not indiv)) else Q_total / (Qdot * D(t_h_max))
            if k_n > ONE:
                k_n = ONE
            method = (c.get("냉동기방식") or "").strip()
            if method == "흡수식":
                ul = {k: ZERO for k in use}
                ex = {"wx": wx, "m": m, "d_op": d_op_max, "ren": ren, "indiv": indiv, "W_sol": ZERO, "chp_use": {}}
                Q_th, Q_g, Q_R = _absorption(ds, c, Q_total, Qdot, EER, k_n, t_h_max, buha, ul, ex)
                Q_c_aux += ex["W_sol"]          # 원본: Q_c_aux += W_sol_aux_m (system_count 미적용)
                for k in use:
                    use[k] += ul[k] * sc
                for k, v in ex["chp_use"].items():
                    use[k] += v
                Q_c_f += (Q_R + Q_th + Q_g) * sc
                use["전력"] += Q_R * sc
            elif method == "지역냉방":
                use["지역냉방열"] += Q_total * sc
                Q_c_f += Q_total * sc
            elif method not in ("압축식", "압축식(LNG)"):
                raise Unsupported(f"냉동기방식 {method}")
            else:
                T_W1 = D(c.get("냉각탑입구온도"))
                kind = (c.get("냉동기종류") or "").strip()
                comp = (c.get("냉동기압축방식") or "").strip()
                wet = (c.get("증발식건식냉각기") or "").strip()
                idx, f2 = 100, ONE

                def f2wet(a_ev, b_ev, a_dr, b_dr):
                    if wet == "증발식":
                        return to_dec(a_ev - b_ev * fl(T_W1))
                    if wet == "건식":
                        return to_dec(a_dr - b_dr * fl(T_W1))
                    raise ValueError("증발식건식냉각기 값 없음")
                if kind == "수냉식":
                    if comp == "왕복동/스크롤 압축기":
                        ctl = (c.get("압축기제어방식") or "").strip()
                        if ctl == "on/off제어":
                            idx, f2 = 7, ONE
                        elif ctl in ("다단제어", "실린더off"):
                            idx, f2 = (8 if ctl == "다단제어" else 9), f2wet(2.0614, 0.0307, 2.1181, 0.0249)
                        elif ctl == "바이패스제어":
                            idx, f2 = 10, ONE
                    elif comp == "스크류압축기":
                        idx, f2 = 11, f2wet(2.0614, 0.0307, 3.1851, 0.0486)
                    elif comp == "터보압축기":
                        idx, f2 = 12, f2wet(2.0614, 0.0307, 2.1181, 0.0249)
                elif kind == "공냉식":
                    if comp == "왕복동/스크롤 압축기":
                        ctl = (c.get("압축기제어방식") or "").strip()
                        idx = {"on/off제어": 0, "다단제어": 1}.get(ctl, 100)
                    elif comp == "스크류압축기":
                        idx = 2
                elif kind == "실내공조시스템":
                    sys_ = (c.get("냉동기설비시스템") or "").strip()
                    ctl = (c.get("제어방식") or "").strip()
                    if sys_ == "콤팩트형시스템":
                        idx = 3
                    elif sys_ == "실내외분리시스템":
                        idx = {"on/off제어": 3, "회전수제어": 5}.get(ctl.lower(), 100)
                    elif sys_ == "멀티분리시스템":
                        idx = {"on/off제어": 4, "회전수제어": 6}.get(ctl, 100)
                if k_n == 0:
                    k_n = D("0.001")
                if idx >= 100:
                    break           # 원본: 종류 미확인 시 해당 기기 계산 종료
                row = buha[idx]
                cols = list(row.values())     # code, 설명, n01..n10 (DS 열 순서)
                hi = int(D(9) - _vbint((ONE - k_n) * D(10)) + D(2))
                up = D(cols[hi])
                dn = up if fl(k_n) < 0.1 else D(cols[hi - 1])
                f1 = up - (up - dn) * (ONE - (k_n * D(10) - _vbint(k_n * D(10))))
                PLV = f1 * f2
                Q_el = Q_therm = Q_R = ZERO
                if PLV != 0:
                    if method == "압축식":
                        Q_el = Q_total / (EER * PLV)
                    else:
                        Q_therm = Q_total / (EER * PLV)
                        use["LNG"] += Q_therm
                if kind == "수냉식":
                    Q_R_outg = Qdot * (ONE + ONE / EER)
                    if wet == "증발식":
                        f_R = ZERO if (Qdot == 0 or t_h_max == 0) else min(ONE, Q_total * D(4) / (Qdot * D(t_h_max)))
                        typ, sil = (c.get("증발식냉각기") or "").strip(), (c.get("보조방음기유무") or "").strip()
                        q_R = {("폐쇄형", "아니오"): D("0.033"), ("폐쇄형", "예"): D("0.04"), ("개방형", "아니오"): D("0.018"), ("개방형", "예"): D("0.021")}.get((typ, sil), ZERO)
                    elif wet == "건식":
                        f_R, q_R = ONE, D("0.045")
                    else:
                        f_R = q_R = ZERO
                    Q_R = Q_R_outg * q_R * f_R * D(t_h_max)
                Q_c_f += (Q_el + Q_R + Q_therm) * sc
                use["전력"] += (Q_el + Q_R) * sc
            # 냉수 분배 펌프
            for b in [r for r in ds.rows("tbl_bunbae") if r.get("냉동기") == c["code"]]:
                Qz = Qdot * (ONE + ONE / EER)
                V = D(3600) * Qz / (D(b.get("설정점에서의온도차")) * D(b.get("냉매의비열")) * D(b.get("냉매의밀도")))
                L_max = D(2) * ((D(b.get("공급범위의길이")) + D(b.get("공급범위의넓이")) / D(2)) + D(b.get("층고")) * D(b.get("열층의수")) + D(10))
                dp = D(b.get("배관의압력손실")) * L_max * (ONE + D(b.get("개별저항비율"))) + D(b.get("생산기기압력손실")) + D(b.get("제어밸브압력손실")) + D(b.get("사용기기압력손실"))
                P_hydr = D(1000) * dp * V / D(3600)
                f_e = ZERO if P_hydr == 0 else D(b.get("펌프동력")) / P_hydr
                cp1, cp2 = {"제어": (D("0.85"), D("0.15")), "대수제어": (D("0.75"), D("0.25"))}.get(b.get("펌프운전제어유무"), (D("0.25"), D("0.75")))
                if Q_total != 0 and not (Qz == 0 or t_h_max == 0):
                    beta = Q_total / (Qz * D(t_h_max))
                    e = f_e * (cp1 + cp2 / beta)
                    W = P_hydr / D(1000) * D(t_h_max) * beta * ONE
                    Q_c_aux += W * e * sc
    use["전력"] += Q_c_aux
    out["냉방"], out["냉방보조"] = Q_c_f, Q_c_aux
    out["생산"], out["열병합전력"] = ren.get("prod", {}), ren.get("chp_el", ZERO)
    return out


def _absorption_ren(ds, h, Q_th, t_h_max, use, ex):
    """원본 CCooling L20D9~L23B3: 흡수식 외부 열원(온수열생산기기)의 신재생 연결.
    태양열(급탕형) → Calc_ThermalSolarSystem_EN(i_sys=2) 출력만큼 Q_c_outg_therm 차감, W_sol_aux 는 Q_c_aux 가산.
    열병합 → Calc_CogenerationSystemEN(i_sys=2) 출력 차감, 연료(use)만 가산(원본 Q_c_f 에는 미포함).
    태양광·풍력·지열·수열 등은 원본상 처리 없음."""
    from .renewables import _kind, calc_solar, calc_chp
    if ex is None:
        raise Unsupported("흡수식 열원 신재생 연결 문맥 없음")
    code = (h.get("연결된시스템") or "").strip()
    rs = [r for r in ds.rows("tbl_new") if r.get("code") == code]
    if not rs:
        raise Unsupported(f"연결된 신재생 시스템 {code} 없음(원본 인덱스 예외)")
    r = rs[0]
    kind = _kind(r)
    if kind == "태양열" and Q_th > 0:
        a7, _a8, a9 = calc_solar(ds, ex["wx"], ex["ren"], 2, r, ex["m"], ex["d_op"], ZERO, Q_th)
        Q_th = Q_th - a7
        ex["W_sol"] += a9
    elif kind == "열병합" and Q_th > 0:
        key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get((r.get("가동연료") or "").strip())
        if key is not None:
            Qo, Ein = calc_chp(ds, ex["ren"], r, 2, Q_th, t_h_max, ex["m"])
            Q_th = Q_th - Qo
            if ex["indiv"]:     # [port_edges] 원본 개별기기 L2222: use += Q_c_f_chp (system_count 미적용)
                ex["chp_use"][key] = ex["chp_use"].get(key, ZERO) + Ein
            else:
                use[key] += Ein
    return Q_th


def _absorption(ds, c, Q_total, Qdot, EER, k_n, t_h_max, buha, use, ex=None):
    """원본 Calc_개별기기미적용시 흡수식 구간. 반환 (Q_c_outg_therm, Q_c_g, Q_c_f_R_elektr)."""
    from .heating import BOILER_E, BETA_K_PL
    Q_R_outg = Qdot * (ONE + ONE / EER)
    T_W1 = D(c.get("냉각탑입구온도"))
    wet = (c.get("증발식건식냉각기") or "").strip()
    if wet == "증발식":
        f_R = ZERO if (Qdot == 0 or t_h_max == 0) else min(ONE, Q_total * D(4) / (Qdot * D(t_h_max)))
        q_R = {("폐쇄형", "아니오"): D("0.033"), ("폐쇄형", "예"): D("0.04"), ("개방형", "아니오"): D("0.018"), ("개방형", "예"): D("0.021")}.get(
            ((c.get("증발식냉각기") or "").strip(), (c.get("보조방음기유무") or "").strip()))
        if q_R is None:
            raise Unsupported("흡수식 증발식냉각기/보조방음기 값 미확인(원본은 이전 값 사용)")
        f2 = to_dec(1.7174 - 0.0217 * fl(T_W1))
    elif wet == "건식":
        f_R, q_R = ONE, D("0.045")
        f2 = to_dec(2.3235 - 0.0294 * fl(T_W1))
    else:
        raise Unsupported("흡수식 증발식건식냉각기 미지정(원본은 이전 값 사용)")
    Q_R = Q_R_outg * q_R * f_R * D(t_h_max)
    if k_n == 0:
        k_n = D("0.01")
    cols = list(buha[13].values())
    hi = int(D(9) - _vbint((ONE - k_n) * D(10)) + D(2))
    up = D(cols[hi])
    dn = up if fl(k_n) < 0.1 else D(cols[hi - 1])
    f1 = up - (up - dn) * (ONE - (k_n * D(10) - _vbint(k_n * D(10))))
    PLV = f1 * f2
    Q_th = ZERO if PLV == 0 else Q_total / (EER * PLV)
    Q_g = ZERO
    conn = (c.get("열생산연결방식") or "").strip()
    if conn == "외부연결":
        for h in [r for r in ds.rows("tbl_nanbangkiki") if r["code"] == c.get("온수열생산기기")]:
            if h.get("신재생연결여부") == "시스템연결" and (h.get("연결된시스템") or "0") != "0":
                Q_th = _absorption_ren(ds, h, Q_th, t_h_max, use, ex)
            hk = (h.get("열생산기기방식") or "").strip()
            Q_g = ZERO
            if hk == "보일러":
                QN = D(h.get("정격보일러효율"))      # 원본: Q_dot_N 에 정격보일러효율을 대입
                CS = ds.__dict__.setdefault("_ccool", {"beta": ZERO, "n_beta": 0, "e": ZERO})   # CCooling 필드(호출 간 유지)
                n_beta = CS["n_beta"]
                beta = CS["beta"]
                if t_h_max == 0:
                    beta = ZERO
                else:
                    Qdin = Q_th / D(t_h_max)
                    op = (h.get("운전방식") or "").strip()
                    if op == "단독가동":
                        beta = Qdin / QN
                    elif op == "동시가동":
                        beta = Qdin / (QN * D(h.get("보일러대수")))
                    elif op == "순차가동":
                        for i in range(1, cint(h.get("보일러대수")) + 1):
                            if not Qdin > QN * D(i):
                                beta = (Qdin - QN * D(i - 1)) / QN * D(i); n_beta = i - 1
                                break
                CS["beta"], CS["n_beta"] = beta, n_beta
                eta = D(h.get("정격보일러효율")) * ONE / D(100)
                bt = (h.get("보일러방식") or "").strip()
                if bt in BOILER_E:
                    CS["e"] = BOILER_E[bt]
                q_B = to_dec(fl(CS["e"]) * math.pow(fl(QN), -0.4) / 100)
                Q_B_h = q_B * (QN / eta) * ONE
                V100 = ((ONE - eta) / eta) * QN
                Vpl = ((ONE - eta) / eta) * BETA_K_PL * QN
                if beta > BETA_K_PL:
                    Qv = (beta - BETA_K_PL) / (ONE - BETA_K_PL) * (V100 - Vpl) + Vpl
                    Qv = Qv + ((V100 - Vpl) + Vpl) * D(n_beta)
                else:
                    Qv = (beta / BETA_K_PL) * (Vpl - Q_B_h) + Q_B_h
                Q_g = Qv * D(t_h_max)
                key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get((h.get("사용연료") or "").strip())
                if key:
                    use[key] += Q_g + Q_th
            elif hk == "지역난방":
                use["지역난방열"] += Q_th
            elif hk == "전기보일러":
                use["전력"] += Q_th
    elif conn == "직화식":
        key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get((c.get("사용연료") or "").strip())
        if key is None:
            raise Unsupported("흡수식 직화식 사용연료 없음(원본 경고창)")
        use[key] += Q_th
    else:
        raise Unsupported(f"흡수식 열생산연결방식 {conn!r}(원본 경고창)")
    return Q_th, Q_g, Q_R
