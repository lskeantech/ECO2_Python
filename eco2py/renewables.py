"""신재생 생산량 (원본 CRenewable 독립 구현) 및 1차에너지·CO2 차감 규칙(C1차소요량·CCo2발생량).

지원: 태양광(Calc_PhotovoltaicSystem_EN), 외부전기도입(월별 mon=M01~M12, CZone+Calc_ImportData 이중 가산 -> M00 배분에만 사용),
      풍력(Calc_WindPowerGenerationSystem): 입력 weather_wind 의 해당 월 풍속 m01~m12 사용(decomp 의 "M00" 표기는 IL 상
      월.ToString("00") 의 오표기), 월 시간 = 24*d_full[m], 레일리 분포 4~16 m/s 적분.
미지원(Unsupported): 태양열, 지열, 수열, 열병합, 설비의 신재생 시스템 연결, 자립률(원본 계산 클래스에 없음).
월 루프는 원본처럼 m=1..12, d_full[m] 사용. 생산E[0](M00)는 월 합.
"""
import math, struct
from decimal import Decimal
from .num import D, to_dec, fl, ZERO, ONE
from .demand import Unsupported

PV_TYPE = {"밀착형": D("0.7"), "후면통풍형": D("0.75"), "기계환기형": D("0.8")}
PV_EFF = {"단결정": D("0.12"), "다결정": D("0.1"), "비정질박막형": D("0.04"), "기타박막형": D("0.035"),
          "CIS박막형": D("0.105"), "CdTe박막형": D("0.095")}
ILSA_CODE = {("수평", None): "0001",
             ("45도", "남"): "0010", ("45도", "남동"): "0011", ("45도", "남서"): "0012", ("45도", "동"): "0013", ("45도", "서"): "0014",
             ("수직", "남"): "0002", ("수직", "남동"): "0003", ("수직", "남서"): "0004", ("수직", "동"): "0005", ("수직", "서"): "0006"}
SUPPORTED = ("태양광", "풍력", "태양열", "지열", "수열", "열병합")
KEYS = ("태양광", "태양광_offsite", "풍력", "풍력_offsite", "열병합", "연료전지_offsite")
HEAT_KEYS = ("태양열", "태양열면적", "지열", "지열면적", "수열", "수열면적", "신재생열병합열", "신재생면적당열", "신재생열병합전력")


def _bool(row, col):
    v = (row.get(col) or "").strip().lower()
    if v in ("true", "1"):
        return True
    if v in ("false", "0"):
        return False
    raise Unsupported(f"신재생 {row.get('code')}: {col} 값 없음(원본 typed row Boolean 예외)")


def _kind(r):
    return (r.get("기기종류") or "").strip()


def active_rows(ds):
    return [r for r in ds.rows("tbl_new") if _kind(r) not in ("", "(없음)", "0")]


def check(ds):
    """미지원 신재생 입력 사유 리스트."""
    why = []
    for r in active_rows(ds):
        if _kind(r) not in SUPPORTED:
            why.append(f"신재생 {_kind(r)}(미이식)")
    return why


def _ilsa(ds, wx, code, m):
    rs = [x for x in ds.tables.get("weather_ilsa", []) if x.get("pcode") == wx.row.get("code") and x.get("code") == code]
    if not rs:
        raise Unsupported(f"weather_ilsa {code} 없음")
    return D(rs[0].get(f"m{m:02}"))


def _pv(ds, wx, m, d):
    on = off = ZERO
    v3 = v4 = v5 = ZERO                 # 원본: 루프 밖 지역변수(분기 불일치 시 이전 값 유지)
    for r in ds.rows("tbl_new"):
        if _kind(r) != "태양광":
            continue
        area = D(r.get("태양광모듈면적"))
        v4 = PV_TYPE.get((r.get("태양광모듈적용타입") or "").strip(), v4)
        tilt = (r.get("태양광모듈기울기") or "").strip()
        az = None if tilt == "수평" else (r.get("태양광모듈방위") or "").strip()
        code = ILSA_CODE.get((tilt, az))
        if code:
            v3 = _ilsa(ds, wx, code, m) * D(d) * D(24) / D(1000)
        kind = (r.get("태양광모듈종류") or "").strip()
        if kind in PV_EFF:
            v5 = PV_EFF[kind]
        elif kind == "성능치 입력":
            try:
                v5 = D(r.get("태양광모듈효율"))
            except ValueError:
                raise Unsupported(f"태양광모듈효율 알 수 없음: {r.get('태양광모듈효율')!r}(원본 경고창)")
        else:
            raise Unsupported(f"알수없는 태양광모듈종류 {kind!r}(원본 경고창)")
        v6 = v5 * area
        if _bool(r, "대지외설치여부"):
            off = off + v3 * v6 * v4
        else:
            on = on + v3 * v6 * v4
    return on, off


def _wind(ds, wx, m, d):
    rows = [r for r in ds.rows("tbl_new") if _kind(r) == "풍력"]
    on = off = ZERO
    if not rows:
        return on, off
    acc = ZERO                          # 원본: v11 은 기기 간 초기화되지 않음
    k, alpha, rho, h0 = 2, D("0.14"), D("1.225"), D(10)
    for r in rows:
        ws = [x for x in ds.tables.get("weather_wind", []) if x.get("pcode") == wx.row.get("code")]
        if not ws:
            raise Unsupported("weather_wind 지역 행 없음")
        A, H = D(r.get("풍력로우터회전면적")), D(r.get("풍력허브높이"))
        v14 = D(ws[0].get(f"m{m:02}"))      # 원본 IL: "M" + i_count_wp_month.ToString("00") (월별 풍속, 입력 weather_wind)
        v15 = to_dec(fl(v14) * math.pow(fl(H / h0), fl(alpha)))
        c = to_dec(fl(D(2) * v15) / math.sqrt(3.1415926535897931))
        for v in range(4, 17):
            x = (v - 0.5) / fl(c)
            p = to_dec(fl(D(k) / c) * math.pow(x, k - 1) * math.exp(-math.pow(x, k)))
            hrs = D(24 * d) * p
            P = to_dec(0.5 * fl(rho) * fl(A) * math.pow(v, 3))
            Pe = to_dec(0.2 * fl(P))
            acc = acc + Pe * hrs / D(1000)
        if _bool(r, "대지외설치여부_풍력"):
            off = off + acc
        else:
            on = on + acc
    return on, off


def _import(ds, m):
    """원본 CZone 소요량 루프와 Calc_ImportData 가 각각 tbl_importdata(mon='M'+월 2자리)를 1건일 때 연료전지_offsite 에 가산(결과 2배)."""
    rs = [r for r in ds.tables.get("tbl_importdata", []) if (r.get("mon") or "") == f"M{m:02}"]
    return D(rs[0].get("외부전기도입량")) if len(rs) == 1 else ZERO


def calc_production(ds, wx):
    """반환 {m: {KEYS}} (m=1..12). 원본 CZone 소요량 루프 순서: CZone importdata 가산 -> PV -> 풍력 -> ImportData."""
    out = {}
    for m in range(1, 13):
        d = int(wx.d_full[m])
        p = dict.fromkeys(KEYS, ZERO)
        imp = _import(ds, m)
        p["연료전지_offsite"] = p["연료전지_offsite"] + imp
        p["태양광"], p["태양광_offsite"] = _pv(ds, wx, m, d)
        p["풍력"], p["풍력_offsite"] = _wind(ds, wx, m, d)
        p["연료전지_offsite"] = p["연료전지_offsite"] + imp
        out[m] = p
    return out


def m00(prod, key):
    return sum((prod[m][key] for m in range(1, 13)), ZERO)


def share(num, den, part):
    """원본 M00 배분 (num/den)*part. den=0 이면 원본 예외 처리로 해당 getter 결과가 0 이 되므로 None 반환."""
    try:
        if den == 0:
            return None
        return num / den * part
    except ArithmeticError:
        return None


# ---------------- 열 생산 신재생 (설비의 신재생연결여부=시스템연결) ----------------
def _f32(x):
    return struct.unpack("f", struct.pack("f", float(x)))[0]


def _dec_single(x):
    """new Decimal(Single): 유효숫자 7자리."""
    return ZERO if x == 0 else Decimal(format(x, ".7g")).normalize()


def _areas(ds):
    from .summary import areas
    return areas(ds)


def _per_area(ds, i_sys, v):
    A = _areas(ds)
    ar = A[{1: "H", 2: "C", 3: "W"}[i_sys]]
    if ar == 0:
        raise Unsupported("신재생 면적당 생산량: 사용면적 0(원본 0 나눗셈 예외)")
    return v / ar


def _add(st, k, v):
    p = st.setdefault("prod", dict.fromkeys(HEAT_KEYS, ZERO))
    p[k] = p[k] + v


def calc_hp(ds, st, i_sys, hc, r, Q, d_h, t_hp, theta_VA, theta_i, hydro, m, wx):
    """CRenewable.Calc_HeatpumpSystem(지열) / Calc_HydroHeatpumpSystem(수열). 반환 (Q_h_outg, Q_h_f_hp, Q_h_g_aux)."""
    elec = r.get("가동연료") == "전기"
    if hydro:
        src = (r.get("수열_수열원") or "하천수")
        if src == "하천수":
            rs = [x for x in ds.tables.get("weather_river", []) if x.get("pcode") == wx.row.get("code")]
        else:
            rs = ds.tables.get("weather_water", [])
        if not rs:
            raise Unsupported("수열 수온 자료(weather_river/water) 없음")
        T = _f32(D(rs[0].get(f"m{m:02}")))
        cap = D(r.get("수열_수열히트펌프용량"))
        hx, tank, Vt = r.get("수열_열교환기설치여부"), r.get("수열_수열팽창탱크설치여부"), r.get("수열_수열팽창탱크체적")
        p1, p2 = D(r.get("수열_1차펌프동력")), D(r.get("수열_2차펌프동력"))
    else:
        cap = D(r.get("지열히트펌프용량"))
        hx, tank, Vt = r.get("열교환기설치여부"), r.get("팽창탱크설치여부"), r.get("팽창탱크체적")
        p1, p2 = D(r.get("펌프용량1차")), D(r.get("펌프용량2차"))
    v2 = D("0.4") if ((not elec) and hc == 1 and hx == "예") else ZERO
    lim = cap * D(t_hp) * (ONE + v2)
    Qo = Q if Q < lim else lim
    v7 = ZERO
    if hc in (1, 3):
        if tank == "예":
            v6 = to_dec(0.4 + 0.14 * math.pow(fl(D(Vt)), 0.45))
            v7 = D("1.2") * (theta_VA - theta_i) / D(45) * D(d_h) * v6
        if hydro:
            c5, c15 = D(r.get("수열_열성능비_난방5도")), D(r.get("수열_열성능비_난방15도"))
            v1 = c5 - (c15 - c5) / D(10) * D(5)
            cop = _dec_single(_f32(_f32(_f32((c15 - c5) / D(10)) * _f32(T - _f32(5))) + _f32(v1)))
        else:
            cop = D(r.get("열성능비난방"))
    else:
        if hydro:
            c25, c35 = D(r.get("수열_열성능비_냉방25도")), D(r.get("수열_열성능비_냉방35도"))
            v1 = c25 - (c35 - c25) / D(10) * D(25)
            cop = _dec_single(_f32(_f32(_f32((c35 - c25) / D(10)) * _f32(T + _f32(5))) + _f32(v1)))
        else:
            cop = D(r.get("열성능비냉방"))
    Qf = (Qo + v7) / cop if elec else Qo / cop
    aux = to_dec((fl(p1 + p2) * 0.001) * fl(Qo / cap))
    if elec:
        prod = to_dec(fl(Qo) - fl(Qf + aux) * 2.75)
    else:
        prod = to_dec(fl(Qo) - (fl(Qf) * 1.1 + fl(aux) * 2.75))
    if prod < 0:
        prod = ZERO
    k = "수열" if hydro else "지열"
    _add(st, k, prod)
    _add(st, k + "면적", _per_area(ds, i_sys, prod))
    return Qo, Qf, aux


def calc_chp(ds, st, r, i_sys, Q, t_chp, m=None):
    """CRenewable.Calc_CogenerationSystemEN. 반환 (Q_chp_gen_out, E_chp_gen_in). 열병합전력생산량은 st['chp_el']."""
    cap, eff_h, eff_e = D(r.get("열생산능력")), D(r.get("열생산효율")), D(r.get("발전효율"))
    lim = cap * D(t_chp)
    Qo = lim if Q > lim else Q
    Ein = Qo / (eff_h / D(100))
    el = Ein * eff_e / D(100)
    st["chp_el"] = st.get("chp_el", ZERO) + el
    if (r.get("열병합신재생여부") or "").strip().lower() == "true":
        v4 = to_dec((fl(Qo) + fl(el) * 2.75) / (fl(Ein) * 1.1))
        v7 = to_dec(fl(Qo) / (fl(Qo) + fl(el) * 2.75))
        v5 = Qo * (v4 - ONE) * v7
        v1 = to_dec(fl(el) * 2.75 * fl(v4 - ONE) * fl(ONE - v7) / 2.75)
        v5 = ZERO if v5 < 0 else v5
        v1 = ZERO if v1 < 0 else v1
        # [port_edges] 원본 L0288~L03B6: Single.TryParse(외부공급비율) 실패→0, v8=Decimal(Double(v1)*(Double(v9)/100)),
        # v8≠0 이면 tbl_exportdata(M00) 기록 후 v1-=v8. tbl_exportdata 는 원본 계산 클래스 어디에서도 다시 읽지 않음(Calculator 시작 시 Clear 만).
        import struct
        txt = (r.get("외부공급비율") or "").strip()
        try:
            v9 = float(txt.replace(",", ""))
        except ValueError:
            v9 = 0.0
        if not math.isfinite(v9):
            raise Unsupported(f"열병합 외부공급비율 {txt!r}(비유한 값, 미검증)")
        v9 = struct.unpack("f", struct.pack("f", v9))[0]
        v8 = to_dec(fl(v1) * (v9 / 100.0))
        if v8 != 0:
            # 원본: Select("mon='03'")(접두어 M 없음)로 찾고, 없으면 mon='M03' 새 행 Add → 같은 실행·같은 월에 두 번째 기록이면
            # 기본키 중복 ConstraintException 으로 원본 계산 실패(E12 원본 실행으로 확인). 입력에 tbl_exportdata 가 있으면 미검증.
            if m is None or ds.rows("tbl_exportdata"):
                raise Unsupported("열병합 외부공급비율: 기존 tbl_exportdata/월 정보 상태 의존(미검증)")
            done = ds.__dict__.setdefault("_chp_export", set())
            if m in done:
                raise Unsupported(f"열병합 외부공급 같은 달(M{m:02}) 두 번째 기록: 원본 tbl_exportdata 기본키 중복 예외(결과 없음)")
            done.add(m)
            v1 = v1 - v8
        _add(st, "신재생열병합전력", v1)
        _add(st, "신재생열병합열", v5)
        _add(st, "신재생면적당열", _per_area(ds, i_sys, v5))
    return Qo, Ein


def _ilsa_by_desc(ds, wx, desc):
    return [x for x in ds.tables.get("weather_ilsa", []) if x.get("pcode") == wx.row.get("code") and x.get("설명") == desc]


def calc_solar(ds, wx, st, i_sys, r, m, d, Q_H, Q_W, Q_H_out_prev=ZERO):
    """CRenewable.Calc_ThermalSolarSystem_EN (태양열종류=급탕 경로). 반환 (Q_W_sol_out, Q_H_sol_out, W_sol_aux)."""
    az = (r.get("집열판방위") or "").strip()
    if az not in ("동", "남동", "남", "남서", "서", "수평"):
        raise Unsupported("태양열 집열판 방위값 오류(원본 경고창)")
    desc = "수평면" if r.get("집열판방위") == "수평" else f"45도{r.get('집열판방위')}향"
    rows = _ilsa_by_desc(ds, wx, desc)
    if not rows:
        raise Unsupported(f"태양열 일사자료 없음 {desc}(원본 경고창)")
    tot = ZERO
    s12 = ZERO
    for i in range(1, 13):
        s12 = D(rows[0].get("m01")) if i == 1 else s12 + D(rows[0].get(f"m{i:02}"))
    tot = tot + s12
    v19 = D(rows[0].get(f"m{m:02}"))
    v37 = v19 / tot * D(2000)
    v41 = wx.theta_e[m]
    loc = (r.get("축열탱크설치장소") or "").strip()
    v39 = ZERO
    if loc == "난방공간":
        v39 = D(20)
    elif loc == "비난방공간":
        v39 = v41 + (D(20) - v41) / D(2)
    elif loc == "외부공간":
        v39 = v41
    v44, v40, v3, v14, v13, v38 = D(40), D(15), ZERO, D("0.8"), D("0.6"), D(d * 24)
    c0, c6, c7, c8, c12, c15 = D("1.029"), D("-0.065"), D("-0.245"), D("0.0018"), D("0.0215"), ZERO
    typ = (r.get("집열기유형") or "").strip()
    v2 = v20 = ZERO
    if typ == "평판형":
        v2, v20 = D(6), D("0.94")
    elif typ == "진공관형":
        v2, v20 = D(3), ONE
    if r.get("태양열시스템의성능") == "성능치":
        v13, v2, v3 = D(r.get("무손실효율계수")), D(r.get("열손실계수1차")), D(r.get("열손실계수2차"))
    kind = (r.get("태양열종류") or "").strip()
    if kind == "난방+급탕" and i_sys == 1:
        return _solar_hw(ds, st, r, v2, v3, v13, v14, v20, v19, v37, v38, v39, v41, v44, v40, (c0, c6, c7, c8, c12, c15), Q_H, Q_W)
    if kind != "급탕":
        raise Unsupported(f"태양열종류 {kind!r}(i_sys={i_sys}) 미이식")
    if i_sys == 1:
        raise Unsupported("태양열 급탕형의 난방 시스템 호출 미이식")
    v1 = D(r.get("집열판면적"))
    v46 = to_dec(5 + 0.5 * fl(v1))
    v45 = (v2 + v3 * D(40)) + v46 / v1
    v42 = to_dec(((11.6 + 1.18 * fl(v44)) + 3.86 * fl(v40)) - 1.32 * fl(v41))
    v9 = v42 - v41
    v48 = v1 * D(75)
    v49 = D(r.get("축열탱크체적급탕"))
    v16 = to_dec(math.pow(fl(v48 / v49), 0.25))
    a6 = Q_W
    if a6 != 0:
        v50 = v1 * v45 * v14 * v9 * v16 * v38 / (a6 * D(1000))
        v51 = v1 * v20 * v13 * v14 * v19 * v38 / (a6 * D(1000))
        a7 = (((((c0 * v51 + c6 * v50) + c7 * v51 * v51) + c8 * v50 * v50) + c12 * v51 * v51 * v51) + c15 * v50 * v50 * v50) * a6
    else:
        a7 = ZERO
    if a7 < 0:
        a7 = ZERO
    if a7 > a6:
        a7 = a6
    a9 = D(r.get("솔라펌프의정격출력")) * v37 / D(1000)
    a8 = Q_H_out_prev
    v17 = ZERO if (a8 + a7) == 0 else a8 / (a8 + a7)
    v35 = to_dec(fl(a7) + fl((ONE - v17) * a9) * 2.75)
    _add(st, "태양열", v35 + ZERO)
    if i_sys == 3 or (i_sys == 1 and a7 != 0):
        _add(st, "태양열면적", _per_area(ds, 3, v35))
    return a7, a8, a9


def _solar_hw(ds, st, r, v2, v3, v13, v14, v20, v19, v37, v38, v39, v41, v44, v40, cs, a5, a6):
    """CRenewable.Calc_ThermalSolarSystem_EN '난방+급탕' 분기(L0E25~L15E1, 보일러 난방 경로 L3F35에서만 호출).
    a5=Q_h_outg_i, a6=Q_w_outg_i. 반환 (Q_W_sol_out=a7, Q_H_sol_out=a8, W_sol_aux=a9).
    v29·v27·v36·v34·v31·v32(축열·배관 손실 표시용)는 결과에 쓰이지 않아 생략. 원본 0 나눗셈 예외 조건은 Unsupported."""
    c0, c6, c7, c8, c12, c15 = cs
    if a5 + a6 == 0:
        raise Unsupported("태양열 난방+급탕: 난방·급탕 출력 합 0(원본 DivideByZeroException)")
    v23, v24 = a5 / (a5 + a6), a6 / (a5 + a6)
    v1 = D(r.get("집열판면적"))
    v4, v5 = v23 * v1, v24 * v1

    def poly(v50, v51, a):
        return (((((c0 * v51 + c6 * v50) + c7 * v51 * v51) + c8 * v50 * v50) + c12 * v51 * v51 * v51) + c15 * v50 * v50 * v50) * a

    def part(vx, tank):
        v46 = to_dec(5 + 0.5 * fl(vx))
        if vx == 0:
            raise Unsupported("태양열 난방+급탕: 집열면적 배분 0(원본 DivideByZeroException)")
        v45 = (v2 + v3 * D(40)) + v46 / vx
        v42 = to_dec(((11.6 + 1.18 * fl(v44)) + 3.86 * fl(v40)) - 1.32 * fl(v41))
        v49 = D(r.get(tank) or 0)
        if v49 == 0:
            raise Unsupported(f"태양열 난방+급탕: {tank} 0(원본 DivideByZeroException)")
        v16 = to_dec(math.pow(fl(vx * D(75) / v49), 0.25))
        return v45, v42 - v41, v16

    a7 = ZERO
    if v5 != 0:
        v45, v9, v16 = part(v5, "축열탱크체적급탕")
        if a6 != 0:
            v50 = v5 * v45 * v14 * v9 * v16 * v38 / (a6 * D(1000))
            v51 = v5 * v20 * v13 * v14 * v19 * v38 / (a6 * D(1000))
            a7 = poly(v50, v51, a6)
    a7 = min(max(a7, ZERO), a6)
    v45, v9, v16 = part(v4, "축열탱크체적난방")
    a8 = ZERO
    if a5 != 0:
        v50 = v4 * v45 * v14 * v9 * v16 * v38 / (a5 * D(1000))
        v51 = v4 * v20 * v13 * v14 * v19 * v38 / (a5 * D(1000))
        a8 = poly(v50, v51, a5)
    a8 = min(max(a8, ZERO), a5)
    a9 = D(r.get("솔라펌프의정격출력")) * v37 / D(1000)
    v17 = ZERO if (a8 + a7) == 0 else a8 / (a8 + a7)
    v35 = to_dec(fl(a7) + fl((ONE - v17) * a9) * 2.75)
    _add(st, "태양열", v35 + ZERO)          # 원본 v28 은 초기값 0 그대로
    if a7 != 0:
        _add(st, "태양열면적", _per_area(ds, 3, v35))   # i_sys=1: a7≠0 이면 v35/W, 아니면 v28/H=0
    return a7, a8, a9


def solar_boiler_link(ds, wx, g, m, d_op, Q_h_i, Q_w_i, acc):
    """CHeating L3F35: 보일러 난방기기에 '난방+급탕' 태양열 연결 시. 반환 (Q_H_sol_out, Q_W_sol_out, W_sol_aux) 또는 None."""
    code = (g.get("연결된시스템") or "").strip()
    rs = [r for r in ds.rows("tbl_new") if r.get("code") == code]
    if not rs or _kind(rs[0]) != "태양열" or (rs[0].get("태양열종류") or "") != "난방+급탕":
        return None
    a7, a8, a9 = calc_solar(ds, wx, acc, 1, rs[0], m, d_op, Q_h_i, Q_w_i)
    return a8, a7, a9


def water_link(ds, wx, g, m, d_mth, d_op, t_h, th_gm, Q, st, sc=ONE, indiv=False):
    """CHeating.Calc_급탕_개별기기미적용시 의 신재생 연결 분기(system_type=3). 반환 갱신된 Q_w_outg_i."""
    from .heating import cint
    code = (g.get("연결된시스템") or "").strip()
    rs = [r for r in ds.rows("tbl_new") if r.get("code") == code]
    if not rs:
        raise Unsupported(f"연결된 신재생 시스템 {code} 없음(원본 인덱스 예외)")
    r = rs[0]
    kind = _kind(r)
    if kind == "태양열":
        if (r.get("태양열종류") or "") == "급탕":
            a7, _, a9 = calc_solar(ds, wx, st, 3, r, m, d_mth, ZERO, Q, st.get("Q_H_sol", ZERO))
            st["outg"] -= a7
            Q -= a7
            st["W_sol"] = st.get("W_sol", ZERO) + a9
    elif kind == "열병합":
        key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get((r.get("가동연료") or "").strip())
        if key is None:
            raise Unsupported("신재생에너지의 가동연료를 확인할 수 없습니다(원본 경고창)")
        Qo, Ef = calc_chp(ds, st, r, 3, Q, cint(t_h), m)
        st["outg"] -= Qo
        Q -= Qo
        st["use"][key] += Ef * sc
        st["f"] += Ef * sc
    elif kind in ("지열", "수열"):
        fuel = (r.get("가동연료") or "").strip()
        if fuel in ("전기", "천연가스", "액화가스"):
            Qo, Qf, aux = calc_hp(ds, st, 3, 3, r, Q, d_op, cint(t_h), th_gm, D(22), kind == "수열", m, wx)
            st["outg"] -= Qo
            Q -= Qo
            if fuel == "전기":
                st["use"]["전력"] += (Qf + aux) * sc
            else:
                st["use"]["LNG" if fuel == "천연가스" else "LPG"] += Qf * sc
                st["use"]["전력"] += aux * sc
            st["f"] += (Qf + aux) * sc
    elif indiv:
        pass        # [port_edges] 원본 Calc_급탕_개별기기적용시: 알수없는 기기종류 확인창 없음(무처리)
    else:
        raise Unsupported(f"알수없는 기기종류 {kind!r}(원본 확인창)")
    return Q


def merge_heat(prod, *uses):
    """설비 계산 결과({m: {"생산":{..}, "열병합전력":x}})의 열 생산 신재생을 prod 에 합산."""
    for m in range(1, 13):
        p = prod[m]
        for k in HEAT_KEYS:
            p.setdefault(k, ZERO)
        for u in uses:
            r = u[m]
            for k, v in (r.get("생산") or {}).items():
                p[k] = p[k] + v
            p["열병합"] = p["열병합"] + r.get("열병합전력", ZERO)


def heat_link(ds, wx, g, m, i_sys, hc, d_op, t_h, th_VA, th_i, Q, sc, acc):
    """CHeating.Calc_난방_개별기기미적용시(L2A17) / CCooling 의 지열·수열·열병합 분기.
    acc: dict(outg=, f=, use={..}, prod 누적용 st). 반환 갱신된 Q_outg_i. 태양열은 원본상 이 경로에서 처리 없음."""
    from .heating import cint
    code = (g.get("연결된시스템") or "").strip()
    rs = [r for r in ds.rows("tbl_new") if r.get("code") == code]
    if not rs:
        raise Unsupported(f"연결된 신재생 시스템 {code} 없음(원본 인덱스 예외)")
    r = rs[0]
    kind = _kind(r)
    fuel = (r.get("가동연료") or "").strip()
    if kind in ("지열", "수열"):
        if fuel in ("전기", "천연가스", "액화가스"):
            Qo, Qf, aux = calc_hp(ds, acc, i_sys, hc, r, Q, d_op, cint(t_h), th_VA, th_i, kind == "수열", m, wx)
            acc["outg"] -= Qo
            Q -= Qo
            if fuel == "전기":
                acc["use"]["전력"] += (Qf + aux) * sc
            else:
                acc["use"]["LNG" if fuel == "천연가스" else "LPG"] += Qf * sc
                acc["use"]["전력"] += aux * sc
            acc["f"] += (Qf + aux) * sc
    elif kind == "열병합":
        key = {"난방유": "등유", "천연가스": "LNG", "액화가스": "LPG"}.get(fuel)
        if key is None:
            raise Unsupported("신재생에너지의 가동연료를 확인할 수 없습니다(원본 경고창)")
        Qo, Ef = calc_chp(ds, acc, r, i_sys, Q, cint(t_h), m)
        acc["outg"] -= Qo
        Q -= Qo
        acc["use"][key] += Ef * sc
        acc["f"] += Ef * sc
    return Q


def cool_link(ds, wx, c, m, d_op, t_h_max, Q, Q_c_f, use, acc):
    """CCooling.Calc_개별기기미적용시 신재생 분기: 지열·수열만 계산(태양열·태양광·풍력·열병합은 원본상 처리 없음).
    반환 (Q_c_outg_total, Q_c_f)."""
    code = (c.get("연결된시스템") or "").strip()
    rs = [r for r in ds.rows("tbl_new") if r.get("code") == code]
    if not rs:
        raise Unsupported(f"연결된 신재생 시스템 {code} 없음(원본 인덱스 예외)")
    r = rs[0]
    kind, fuel = _kind(r), (r.get("가동연료") or "").strip()
    if kind in ("지열", "수열") and fuel in ("전기", "천연가스", "액화가스"):
        Qo, Qf, aux = calc_hp(ds, acc, 2, 2, r, Q, d_op, t_h_max, ZERO, ZERO, kind == "수열", m, wx)
        Q = Q - Qo
        Q_c_f = (Q_c_f + Qf) + aux
        if fuel == "전기":
            use["전력"] = (use["전력"] + Qf) + aux
        else:
            k = "LNG" if fuel == "천연가스" else "LPG"
            use[k] = use[k] + Qf
            use["전력"] = use["전력"] + aux
    return Q, Q_c_f
