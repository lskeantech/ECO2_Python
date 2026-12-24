"""수치 규칙: 원본은 Decimal(28~29자리)과 Double을 혼용한다.
- Decimal 연산은 Python Decimal(prec=28)
- Double 연산(Math.Exp/Pow/Cos, 실수 리터럴 포함식)은 float 로 계산 후 to_dec(15 유효숫자 변환, .NET Convert.ToDecimal(double) 규칙)
"""
from decimal import Decimal, getcontext, ROUND_HALF_EVEN, InvalidOperation
import math

getcontext().prec = 28
getcontext().rounding = ROUND_HALF_EVEN
ZERO, ONE = Decimal(0), Decimal(1)


def D(x, default=ZERO):
    """DS 값 -> Decimal (원본 TOSG: 공백/None -> 0)."""
    if x is None:
        return default
    if isinstance(x, Decimal):
        return x
    if isinstance(x, float):
        return to_dec(x)
    s = str(x).strip()
    if s == "":
        return default
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(f"숫자형식 필요: {x!r}")


def to_dec(f):
    """double -> decimal (.NET: 유효숫자 15자리 반올림)."""
    if f == 0:
        return ZERO
    if math.isnan(f) or math.isinf(f):
        raise OverflowError(f)
    return Decimal(format(f, ".15g")).normalize() if abs(f) >= 1e-28 else ZERO


def fl(x):
    """decimal -> double."""
    return float(x)


def I(x):
    """TOIT/정수 변환 (VB CInt: 은행원 반올림)."""
    v = D(x)
    return int(v.quantize(ONE, rounding=ROUND_HALF_EVEN))
