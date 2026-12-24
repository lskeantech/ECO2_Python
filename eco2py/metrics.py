"""화면 보고서·입력폼의 계산 부분 독립 이식 (원본 결과 미사용, 표준 라이브러리만).

원본 위치(.NET IL):
- Report_그래프.MakeGraphTable : 그래프용 1차소요량/소요량/요구량/CO2/등급용1차소요량 표, 에너지자립률(+offsite)
- Report_pyonga.MakeGraphTable : 일차에너지소요량합계(등급용, Single 연산), 신재생에너지(), 단위면적당CO2배출량합계()
- Pub.평가결과등급(isjugo, 합계)  : 등급 1~10
- C1차소요량.get_난방면적2/급탕면적2 (MIdx=0): 등급용 1차(주거는 화석연료에 지역난방 계수 적용)
- Frm_Zone.tblColumnChanged    : 조명부하산출방법='계산치'일 때 실지수→조명기기효율·조명률→조명에너지부하율계산치
입력: engine.calculate() 결과(treq, usage_wf, prod, ds).
"""
import math
import struct
from decimal import Decimal, localcontext, ROUND_HALF_EVEN, InvalidOperation

from .num import ZERO, ONE, to_dec
from .summary import PEF

Q1 = Decimal("0.1")
MINUS_ONE = Decimal(-1)


class ReportError(Exception):
    """원본 보고서 계산이 예외로 끝나는 조건(값을 만들지 않음)."""


# ---------- .NET 수치 규칙 ----------
_MAX96 = 1 << 96


def _fit(q):
    """정확(고정밀) 값 -> .NET System.Decimal(96bit 가수, scale<=28, 은행원 반올림, 후행 0 제거)."""
    if q == 0:
        return ZERO
    with localcontext() as c:
        c.prec = 80
        for s in range(28, -1, -1):
            m = q.scaleb(s).to_integral_value(rounding=ROUND_HALF_EVEN)
            if abs(m) < _MAX96:
                break
        else:
            raise OverflowError(q)
        t = Decimal(int(m)).scaleb(-s).normalize()        # 원본 Divide 는 결과 후행 0 제거
        return t if t.as_tuple().exponent <= 0 else t.quantize(ONE)


def ndiv(a, b):
    """Decimal.Divide (0 나누기 -> ZeroDivisionError)."""
    if b == 0:
        raise ZeroDivisionError
    with localcontext() as c:
        c.prec = 80
        q = a / b
    return _fit(q)


def nmul(a, b):
    """Decimal.Multiply: 정확한 곱(scale 합)을 유지, 96bit 초과·scale>28 이면 한 번에 10^k 로 나눠 은행원 반올림(후행 0 유지)."""
    with localcontext() as c:
        c.prec = 80
        p = a * b
    t = p.as_tuple()
    m = int("".join(map(str, t.digits)) or "0")
    sc = -t.exponent
    if sc < 0:
        m, sc = m * 10 ** (-sc), 0
    k = max(0, sc - 28)
    while True:
        q, r = divmod(m, 10 ** k)
        h = 10 ** k
        if 2 * r > h or (2 * r == h and q % 2):
            q += 1
        if q < _MAX96:
            break
        k += 1
        if k > sc:
            raise OverflowError(p)
    return Decimal((t.sign, tuple(int(x) for x in str(q)), -(sc - k)))


def ndbl(d):
    """Convert.ToDouble(Decimal) (.NET Framework VarR8FromDec: (double(lo64) + hi32*2^64) / 10^scale, 정확반올림 아님)."""
    t = d.as_tuple()                      # scale(후행 0 포함) 그대로 사용
    m = int("".join(map(str, t.digits)) or "0")
    sc = -t.exponent if t.exponent < 0 else 0
    if t.exponent > 0:
        m *= 10 ** t.exponent
    lo, hi = m & ((1 << 64) - 1), m >> 64
    x = (float(lo) + float(hi) * 18446744073709551616.0) / float(10 ** sc)
    return -x if t.sign else x


def f32(x):
    """float -> Single 반올림."""
    return struct.unpack("f", struct.pack("f", x))[0]


def dec_from_single(f):
    """new Decimal(Single): 유효숫자 7자리."""
    if f == 0:
        return ZERO
    return Decimal(format(f, ".7g")).normalize()


def dbl_round1(x):
    """Math.Round(Double, 1): x*10 -> 은행원 정수 반올림 -> /10."""
    if abs(x) >= 1e16:
        return x
    return round(x * 10.0) / 10.0


def dround1(d):
    """Math.Round(Decimal, 1) ToEven (scale 이 1 이하면 그대로)."""
    if d.as_tuple().exponent >= -1:
        return d
    return d.quantize(Q1, rounding=ROUND_HALF_EVEN)


def net_str(d):
    """Decimal.ToString() (지수표기 없음)."""
    return format(d, "f")


def dbl_str(x):
    """Double.ToString() (.NET Framework, G15)."""
    if math.isnan(x) or math.isinf(x):
        raise ReportError(f"Double {x}")
    s = format(x, ".15g")
    return s.replace("e", "E")


def tosg(v):
    """Pub.TOSG(Object) -> Decimal. 숫자 아니면 원본은 대화상자 후 0 -> 여기선 ReportError."""
    if v is None:
        return ZERO
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v) or abs(v) >= 7.9e28:
            raise ReportError("TOSG: Double->Decimal 변환 불가(원본 대화상자)")
        return to_dec(v)
    s = str(v)
    if s == "":
        return ZERO
    try:
        return Decimal(s.strip())
    except InvalidOperation:
        raise ReportError(f"TOSG: 숫자형식 아님 {v!r}(원본 대화상자)")


# ---------- 조명 계산치 (Frm_Zone.tblColumnChanged) ----------
EFFICACY = {"형광등": 65, "백열등": 15, "할로겐등": 21, "고압수은등": 52, "메탈할라이드등": 72, "고압나트륨등": 108}


def lighting_calc(z):
    """z: tbl_zone 행(dict, 문자열 값). '계산치'면 원본 폼이 기록하는 4개 열 문자열을 반환, 아니면 None.
    폼 이벤트 순서(실깊이 등 변경 -> 실지수 -> 조명기기효율·조명률 -> 계산치)의 최종 상태."""
    if (z.get("조명부하산출방법") or "") != "계산치":
        return None
    out = {}
    # 1) 실지수 = (깊이*너비)/((천장고-작업면높이)*(깊이+너비)), 예외 -> 0
    try:
        d, w = tosg(z.get("실깊이")), tosg(z.get("실너비"))
        h, wp = tosg(z.get("천장고")), tosg(z.get("작업면높이"))
        out["실지수"] = net_str(ndiv(nmul(d, w), nmul(h - wp, d + w)))
    except (ZeroDivisionError, OverflowError):
        out["실지수"] = "0"
    # 2) 조명기기효율(인공광원 Trim), 조명률(조명방식='직접'이면 인공광원 원문='백열등' 여부)
    method = z.get("조명방식") or ""
    src = z.get("인공광원") or ""
    out["조명기기효율"] = str(EFFICACY.get(src.strip(), 0))
    ri = out["실지수"]
    try:
        if ri == "" or ri == "NaN":
            out["조명률"] = "0"
        else:
            x = float(tosg(ri))
            if method == "직접":
                a = tosg(78 - 32 / (x + 0.47))          # IIf: 두 식 모두 평가(TOSG 경유 Decimal)
                b = tosg(70 - 38 / (x + 0.35))
                u = float(a if src == "백열등" else b) * 0.01
            else:
                u = (52 - 60 / (x + 1.02)) * 0.01
            out["조명률"] = dbl_str(u)
    except ZeroDivisionError:      # .NET Double 0 나누기는 무한대 -> TOSG 대화상자 경로
        raise ReportError("조명률: 실지수가 극값(원본 TOSG 대화상자)")
    # 3) 계산치 = 요구조도 / ((조명률*보수율)*조명기기효율), 예외 -> 0
    try:
        mf, ef = tosg(z.get("보수율")), tosg(out["조명기기효율"])
        uf, lx = tosg(out["조명률"]), tosg(z.get("요구조도"))
        out["조명에너지부하율계산치"] = net_str(ndiv(lx, nmul(nmul(uf, mf), ef)))
    except (ZeroDivisionError, OverflowError):
        out["조명에너지부하율계산치"] = "0"
    return out


def apply_lighting_calc(ds):
    """DS 의 '계산치' 존에 산출식을 적용(원본 폼과 같은 열 갱신). 반환: {zone code: 결과}."""
    done = {}
    for z in ds.rows("tbl_zone"):
        r = lighting_calc(z)
        if r is not None:
            z.update(r)
            done[z.get("code")] = r
    return done


# ---------- 보고서 지표 ----------
U = ("난방", "냉방", "급탕", "조명", "환기")
AR = {"난방": "H", "냉방": "C", "급탕": "W", "조명": "L", "환기": "V"}


class _Ctx:
    def __init__(self, result):
        self.t = {v["key"]: v["values"] for v in result["treq"].values() if v.get("values")}
        self.wf = result["usage_wf"]
        self.prod = result["prod"]
        ds = result["ds"]
        self.isjugo = int((ds.first("tbl_Desc") or {}).get("isjugo") or 0)

    def v(self, key):                     # Result1.X[0].Y (TReqUse 와 같은 getter 값)
        return self.t[key]["M00"]

    def p(self, key):                     # 생산E[0].* = 월 합
        return sum((self.prod[m].get(key, ZERO) for m in range(1, 13)), ZERO)

    def area(self, k):
        return Decimal(self.wf[k])

    def el(self):                         # 난방+냉방+급탕+조명+환기 전력(원본 합산 순서)
        e = [self.v(f"일차E소요량.{u}전력") for u in U]
        return (((e[0] + e[1]) + e[2]) + e[3]) + e[4]


def _area_div(cx, ratio, u):
    """IIf(H<>0, IIf(x=0, 0, x/H), 0): x = ratio*용도전력."""
    x = ratio * cx.v(f"일차E소요량.{u}전력")
    a = cx.area(AR[u])
    if a == 0 or x == 0:
        return ZERO
    return x / a


def _sum_hclwv(cx, ratio):
    s = [_area_div(cx, ratio, u) for u in ("난방", "냉방", "조명", "급탕", "환기")]
    return (((s[0] + s[1]) + s[2]) + s[3]) + s[4]


def area2(cx, use):
    """C1차소요량.get_난방면적2 / 급탕면적2 (MIdx=0)."""
    a = cx.area(AR[use])
    if a == 0:
        return ZERO
    f = lambda k: cx.v(f"일차E소요량.{use}{k}")
    if cx.isjugo < 10:
        k = PEF["지역난방"]
        base = (((f("등유") * k + f("LNG") * k) + f("LPG") * k) + f("지역") * k) + f("전력") * PEF["전력"]
    else:
        base = ((((f("등유") * PEF["등유"]) + f("LNG") * PEF["LNG"]) + f("LPG") * PEF["LPG"]) + f("지역") * PEF["지역난방"]) \
            + f("전력") * PEF["전력"]
    num = (((cx.p("태양광") + cx.p("풍력")) + cx.p("열병합")) + cx.p("태양광_offsite")) + cx.p("연료전지_offsite")
    den = cx.el()
    if den == 0:                          # 원본 try/catch -> 결과 0
        v = ZERO
    else:
        v = base - num / den * f("전력") * PEF["전력"]
    return v / a


def grade(isjugo, total):
    """Pub.평가결과등급."""
    lim = (60, 90, 120, 150, 190, 230, 270, 320, 370) if isjugo <= 10 else (80, 140, 200, 260, 320, 380, 450, 520, 610)
    for i, t in enumerate(lim):
        if total < t:
            return i + 1
    return 10


def graph_table(cx, import_same_address=False):
    """Report_그래프.MakeGraphTable -> (rows{(구분,종류):Decimal}, 지표 dict)."""
    rows, st = {}, {}
    den = cx.el()
    if den == 0:
        raise ReportError("전력 합 0: 원본 Decimal 0 나누기 예외(보고서 생성 실패)")
    # case 0: 1차소요량, 자립률
    r11 = ((cx.p("태양광") + cx.p("풍력")) + cx.p("신재생열병합전력")) / den
    r12 = ((cx.p("태양광_offsite") + cx.p("풍력_offsite")) + cx.p("연료전지_offsite")) / den
    v26, v27 = _sum_hclwv(cx, r11), _sum_hclwv(cx, r12)
    heat = ((cx.v("생산E.면적당생산량태양열") + cx.v("생산E.신재생면적당열생산량")) + cx.v("생산E.면적당생산량지열")) \
        + cx.v("생산E.면적당생산량수열")
    v5 = to_dec(dbl_round1(-1.0 * (ndbl(heat) + ndbl(v26) * 2.75)))
    v25 = to_dec(dbl_round1(-1.0 * (ndbl(v27) * 2.75)))
    re_on, re_off = MINUS_ONE * v5, MINUS_ONE * v25
    rows[("1차소요량", "신재생에너지")] = v5 + v25
    vals = {u: dround1(cx.v(f"일차E소요량.{u}면적")) for u in U}
    for u in U:
        rows[("1차소요량", f"{u}에너지")] = vals[u]
    s = (((vals["난방"] + vals["냉방"]) + vals["급탕"]) + vals["조명"]) + vals["환기"]
    rows[("1차소요량", "합계")] = s
    cons = (s + dround1(re_on)) + (-v25)
    st.update(단위면적당신재생1차에너지합=re_on, 단위면적당신재생1차에너지합offsite=re_off, 단위면적당1차에너소비량합=cons)
    if cons != 0:
        sr = ndbl(nmul(ndiv(dround1(re_on), cons), Decimal(100)))
        if import_same_address or not sr < 20:
            k = ONE
        elif not sr < 15:
            k = Decimal("0.9")
        elif not sr < 10:
            k = Decimal("0.8")
        else:
            k = Decimal("0.7")
        so = ndbl(nmul(ndiv(dround1(nmul(re_off, k)), cons), Decimal(100)))
        st.update(에너지자립률=sr + so, 에너지자립률offsite=so, offsite가중치=k)
    else:
        st.update(에너지자립률=0.0, 에너지자립률offsite=0.0)
    # case 1: 소요량
    r37 = (((((cx.p("태양광") + cx.p("풍력")) + cx.p("신재생열병합전력")) + cx.p("연료전지_offsite")) + cx.p("태양광_offsite"))
           + cx.p("풍력_offsite")) / den
    v44 = _sum_hclwv(cx, r37)
    heat2 = ((cx.v("생산E.면적당생산량태양열") + cx.v("생산E.신재생면적당열생산량")) + cx.v("생산E.면적당생산량지열")) \
        + cx.v("생산E.면적당생산량수열")
    v5 = dround1(MINUS_ONE * heat2 - v44)

    def block(name, src, re, zero_vent=False):
        rows[(name, "신재생에너지")] = re
        out = {}
        for u in U:
            out[u] = ZERO if (u == "환기" and zero_vent) else dround1(cx.v(f"{src}.{u}면적"))
            rows[(name, f"{u}에너지")] = out[u]
        rows[(name, "합계")] = (((out["난방"] + out["냉방"]) + out["급탕"]) + out["조명"]) + out["환기"]
    block("소요량", "E소요량", v5)
    block("요구량", "E요구량", ZERO, zero_vent=True)     # 원본: case 시작마다 신재생(v5)·환기(v7) initobj -> 0
    block("CO2발생량", "Co2발생량", ZERO)
    # case 4: 등급용1차소요량 (신재생 0, WF=0 인 용도는 initobj -> 0)
    rows[("등급용1차소요량", "신재생에너지")] = ZERO
    g = {}
    for u in U:
        wfk = AR[u] + "_WF"
        g[u] = ZERO
        if cx.area(wfk) != 0:
            base = area2(cx, u) if u in ("난방", "급탕") else cx.v(f"일차E소요량.{u}면적")
            g[u] = dround1(base * cx.area(AR[u]) / cx.area(wfk))
        rows[("등급용1차소요량", f"{u}에너지")] = g[u]
    rows[("등급용1차소요량", "합계")] = (((g["난방"] + g["냉방"]) + g["급탕"]) + g["조명"]) + g["환기"]
    return rows, st


def pyonga(cx):
    """Report_pyonga: 일차에너지소요량합계(Single), 신재생에너지(), CO2 합계, 등급."""
    sv = {}
    for u in U:
        wf = cx.area(AR[u] + "_WF")
        if wf == 0:
            sv[u] = 0.0
        else:
            base = area2(cx, u) if u in ("난방", "급탕") else cx.v(f"일차E소요량.{u}면적")
            sv[u] = f32(ndbl(base * cx.area(AR[u]) / wf))
    # 원본은 -platform:x86(JIT32, x87): Single 덧셈 중간값을 확장정밀도로 유지하고 Decimal(Single) 인자에서만 Single 로 좁힘
    t = (((sv["냉방"] + sv["난방"]) + sv["급탕"]) + sv["조명"]) + sv["환기"]
    total = dec_from_single(f32(t))
    den = cx.el()
    if den == 0:
        raise ReportError("전력 합 0: 원본 Decimal 0 나누기 예외")
    r0 = ((cx.p("태양광") + cx.p("풍력")) + cx.p("신재생열병합전력")) / den
    v7 = _sum_hclwv(cx, r0)
    heat = ((cx.v("생산E.면적당생산량태양열") + cx.v("생산E.면적당생산량수열")) + cx.v("생산E.면적당생산량지열")) \
        + cx.v("생산E.신재생면적당열생산량")
    re = MINUS_ONE * heat - v7
    co2 = cx.v("Co2발생량.단위면적")
    return {"일차에너지소요량합계": total, "등급": grade(cx.isjugo, total), "신재생에너지": re, "단위면적당CO2배출량합계": co2}


def report_metrics(result, import_same_address=False):
    """반환: {"graph": {(구분,종류): Decimal}, "자립률": {...}, "pyonga": {...}}. 실패 조건은 ReportError."""
    cx = _Ctx(result)
    rows, st = graph_table(cx, import_same_address)
    return {"graph": rows, "자립률": st, "pyonga": pyonga(cx)}
