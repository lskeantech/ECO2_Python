"""결과 집계: 사용면적(C사용면적), 소요량/1차에너지/CO2 (C에너지요구량·C에너지소요량·C1차소요량·CCo2발생량 대응).
M00 은 월별 값의 합(원본과 동일한 구성). 신재생 생산량·차감은 apply_production(renewables.py 생산량 사용).
"""
from .num import D, ZERO, ONE
from .treq_table import TREQ

PEF = {"등유": D("1.1"), "LNG": D("1.1"), "LPG": D("1.1"), "지역난방": D("0.728"), "지역냉방": D("0.937"), "전력": D("2.75")}
CO2F = {"등유": D("0.259"), "LNG": D("0.202"), "LPG": D("0.227"), "지역난방": D("0.164"), "지역냉방": D("0.14"), "전력": D("0.4691")}
FUEL_FIELDS = {"난방": ["등유", "LNG", "LPG", "지역", "전력"], "냉방": ["등유", "LNG", "LPG", "지역난방열", "지역냉방열", "전력"],
               "급탕": ["등유", "LNG", "LPG", "지역", "전력"]}


def areas(ds):
    desc = ds.first("tbl_Desc")
    H = C = L = W = V = ZERO
    for z in ds.rows("tbl_zone"):
        prof = ds.get("tbl_profile", z.get("프로필")) or {}
        a = D(z.get("면적")) * D(z.get("입력존의수"))
        hz, az = z.get("냉난방방식") or "", z.get("냉난방공조") or ""
        if "난" in hz or "난" in az:
            H += a
        if "냉" in hz or "냉" in az:
            C += a
        q = D(prof.get("일일급탕요구량"))
        if (prof.get("설명") or "").startswith(("00", "27")):
            Az = D(z.get("면적"))
            rng = 71 if Az > 165 else 70 if Az > 130 else 69 if Az > 100 else 68 if Az > 60 else 67 if Az > 40 else 66 if Az > 20 else 65
            q = {65: D("2333.2"), 66: D("3051.2"), 67: D("4307.5"), 68: D("5025.4"), 69: D("5743.4"), 70: D("6281.8")}.get(rng, D("8794.5")) / Az
        if q > 0:
            W += a
        if (z.get("조명에너지부하율계산치") or "") != "0" or (z.get("조명에너지부하율입력치") or "") != "0":
            L += a
        if az != "기능없음":
            V += a
    return {"H": H, "C": C, "L": L, "W": W, "V": V}


def _div(a, b):
    return ZERO if b == 0 else a / b


def build_treq(ds, dem, heat, cool, water, air=None, prod=None):
    """heat/cool/water: {m: dict}. 반환 {code: {"desc","unit","grp","values":{M00..M12}}}"""
    A = areas(ds)
    vals = {}   # key -> [M00..M12]

    def put(key, monthly, m00=None):
        vals[key] = [sum(monthly, ZERO) if m00 is None else m00] + monthly

    zs = list(dem.values())
    mon = range(1, 13)
    g = lambda k: [sum((z["monthly"][m][k] for z in zs), ZERO) for m in mon]
    put("E요구량.난방열", g("난방요구량열")); put("E요구량.난방공조", g("난방요구량공조"))
    put("E요구량.냉방열", g("냉방요구량열")); put("E요구량.냉방공조", g("냉방요구량공조"))
    put("E요구량.조명요구량", g("조명요구량")); put("E요구량.급탕요구량", g("급탕요구량"))
    hreq = [a + b for a, b in zip(vals["E요구량.난방열"][1:], vals["E요구량.난방공조"][1:])]
    creq = [a + b for a, b in zip(vals["E요구량.냉방열"][1:], vals["E요구량.냉방공조"][1:])]
    put("E요구량.난방요구량", hreq); put("E요구량.냉방요구량", creq)
    put("E요구량.난방면적", [_div(x, A["H"]) for x in hreq]); put("E요구량.냉방면적", [_div(x, A["C"]) for x in creq])
    put("E요구량.조명면적", [_div(x, A["L"]) for x in vals["E요구량.조명요구량"][1:]])
    put("E요구량.급탕면적", [_div(x, A["W"]) for x in vals["E요구량.급탕요구량"][1:]])
    put("E요구량.요구량", [vals["E요구량.난방요구량"][m] + vals["E요구량.냉방요구량"][m] + vals["E요구량.조명요구량"][m] + vals["E요구량.급탕요구량"][m] for m in mon])
    put("E요구량.면적당요구량", [vals["E요구량.난방면적"][m] + vals["E요구량.냉방면적"][m] + vals["E요구량.조명면적"][m] + vals["E요구량.급탕면적"][m] for m in mon])
    for k in "HCLWV":
        vals[f"사용면적.{k}"] = [A[k]] + [ZERO] * 12    # 원본: 면적 행은 M00 만 기록
    # 소요량
    for use, src, key, ar in (("난방", heat, "난방", "H"), ("냉방", cool, "냉방", "C"), ("급탕", water, "급탕", "W")):
        main = [src[m][key] for m in mon]
        aux = [src[m][key + "보조"] for m in mon]
        put(f"E소요량.{use}", main); put(f"E소요량.{use}보조", aux)
        put(f"E소요량.{use}S", [a + b for a, b in zip(main, aux)])
        put(f"E소요량.{use}면적", [_div(x, A[ar]) for x in vals[f"E소요량.{use}S"][1:]])
    put("E소요량.조명S", vals["E요구량.조명요구량"][1:])
    put("E소요량.조명면적", [_div(x, A["L"]) for x in vals["E소요량.조명S"][1:]])
    put("E소요량.환기S", [sum(air[m].values(), ZERO) if air else ZERO for m in mon]); put("E소요량.환기면적", [_div(x, A["V"]) for x in vals["E소요량.환기S"][1:]])
    uses = ("난방", "냉방", "조명", "환기", "급탕")
    put("E소요량.소요량", [sum((vals[f"E소요량.{u}S"][m] for u in uses), ZERO) for m in mon])
    put("E소요량.면적소요량", [sum((vals[f"E소요량.{u}면적"][m] for u in uses), ZERO) for m in mon])
    # 1차 에너지 / CO2
    fac_key = {"등유": "등유", "LNG": "LNG", "LPG": "LPG", "지역": "지역난방", "지역난방열": "지역난방", "지역냉방열": "지역냉방", "전력": "전력"}
    for use, src, ar in (("난방", heat, "H"), ("냉방", cool, "C"), ("급탕", water, "W")):
        tot_p = [ZERO] * 12
        tot_c = [ZERO] * 12
        for f in FUEL_FIELDS[use]:
            mv = [src[m]["연료"].get(f, ZERO) for m in mon]
            put(f"일차E소요량.{use}{f}", mv)
            put(f"Co2발생량.{use}{f}", [x * CO2F[fac_key[f]] for x in mv])
            tot_p = [a + x * PEF[fac_key[f]] for a, x in zip(tot_p, mv)]
            tot_c = [a + x * CO2F[fac_key[f]] for a, x in zip(tot_c, mv)]
        m00p = sum((vals[f"일차E소요량.{use}{f}"][0] * PEF[fac_key[f]] for f in FUEL_FIELDS[use]), ZERO)
        m00c = sum((vals[f"Co2발생량.{use}{f}"][0] for f in FUEL_FIELDS[use]), ZERO)
        put(f"일차E소요량.{use}소요량", tot_p, m00p)
        put(f"Co2발생량.{use}발생량", tot_c, m00c)
        put(f"일차E소요량.{use}면적", [_div(x, A[ar]) for x in tot_p], _div(m00p, A[ar]))
        put(f"Co2발생량.{use}면적", [_div(x, A[ar]) for x in tot_c], _div(m00c, A[ar]))
    for use, srcS, ar in (("조명", "E소요량.조명S", "L"), ("환기", "E소요량.환기S", "V")):
        el = vals[srcS][1:]
        put(f"일차E소요량.{use}전력", el)
        put(f"Co2발생량.{use}전력", [x * CO2F["전력"] for x in el])
        p = [x * PEF["전력"] for x in el]
        c = vals[f"Co2발생량.{use}전력"][1:]
        m00p = vals[f"일차E소요량.{use}전력"][0] * PEF["전력"]
        m00c = vals[f"Co2발생량.{use}전력"][0]
        put(f"일차E소요량.{use}소요량", p, m00p)
        put(f"Co2발생량.{use}발생량", c, m00c)
        put(f"일차E소요량.{use}면적", [_div(x, A[ar]) for x in p], _div(m00p, A[ar]))
        put(f"Co2발생량.{use}면적", [_div(x, A[ar]) for x in c], _div(m00c, A[ar]))
    put("일차E소요량.소요량", [sum((vals[f"일차E소요량.{u}소요량"][m] for u in uses), ZERO) for m in mon])
    vals["일차E소요량.단위면적"] = [sum((vals[f"일차E소요량.{u}면적"][0] for u in uses), ZERO)] + [ZERO] * 12
    put("Co2발생량.발생량", [sum((vals[f"Co2발생량.{u}발생량"][m] for u in uses), ZERO) for m in mon],
        sum((vals[f"Co2발생량.{u}발생량"][0] for u in uses), ZERO))
    put("Co2발생량.단위면적", [sum((vals[f"Co2발생량.{u}면적"][m] for u in uses), ZERO) for m in mon],
        sum((vals[f"Co2발생량.{u}면적"][0] for u in uses), ZERO))
    if prod is None:
        from .renewables import KEYS
        prod = {m: dict.fromkeys(KEYS, ZERO) for m in mon}
    apply_production(vals, A, prod)
    out = {}
    for code, grp, desc, unit, key in TREQ:
        v = vals.get(key)
        out[code] = {"grp": grp, "desc": desc, "unit": unit, "key": key,
                     "values": None if v is None else {f"M{i:02}": v[i] for i in range(13)}}
    return out


def apply_production(vals, A, prod):
    """신재생 생산량 반영 (원본 C생산에너지·C1차소요량·CCo2발생량 getter 식 그대로).
    월: 1차 총소요량 = 용도합 - (태양광+풍력)*전력계수 - 열병합*전력계수, CO2 발생량 = 용도합 - 저감량.
    M00: 용도별 = 용도값 - (생산합/전력합)*용도전력*계수 (전력합 0 이면 원본 예외 -> 0)."""
    from .renewables import m00, share
    mon = range(1, 13)
    K = PEF["전력"]
    col = lambda key: [m00(prod, key)] + [prod[m][key] for m in mon]
    pv, wd, chp, pvo, fco = col("태양광"), col("풍력"), col("열병합"), col("태양광_offsite"), col("연료전지_offsite")
    vals["생산E.태양광전력생산량"] = pv
    vals["생산E.풍력전력생산량"] = wd
    vals["생산E.열병합전력생산량"] = chp
    for row, key in (("태양열생산량", "태양열"), ("지열생산량", "지열"), ("수열생산량", "수열"), ("신재생열병합열생산량", "신재생열병합열"),
                     ("면적당생산량태양열", "태양열면적"), ("면적당생산량지열", "지열면적"), ("면적당생산량수열", "수열면적"),
                     ("신재생면적당열생산량", "신재생면적당열")):
        mv = [prod[m].get(key, ZERO) for m in mon]
        vals[f"생산E.{row}"] = [sum(mv, ZERO)] + mv
    for k, src in (("저감량태양광", pv), ("저감량풍력", wd), ("저감량열병합", chp)):
        mv = [x * CO2F["전력"] for x in src[1:]]
        vals[f"Co2발생량.{k}"] = [sum(mv, ZERO)] + mv
    U = ("난방", "냉방", "급탕", "조명", "환기")          # 원본 합산 순서
    AR = {"난방": "H", "냉방": "C", "급탕": "W", "조명": "L", "환기": "V"}
    # 소요량(C에너지소요량.Calc_Summary): M00 S 값 배분, 전력합 0 이면 배분 생략
    E = {u: vals[f"일차E소요량.{u}전력"][0] for u in U}
    den0 = (((E["난방"] + E["냉방"]) + E["조명"]) + E["급탕"]) + E["환기"]
    num0 = (((pv[0] + wd[0]) + chp[0]) + pvo[0]) + fco[0]
    if den0 != 0:
        for u in U:
            vals[f"E소요량.{u}S"][0] = vals[f"E소요량.{u}S"][0] - num0 / den0 * E[u]
    for u in U:
        ar = A[AR[u]]
        vals[f"E소요량.{u}면적"][0] = ZERO if ar == 0 else vals[f"E소요량.{u}S"][0] / ar
    S = lambda k: vals[f"E소요량.{k}"][0]
    vals["E소요량.소요량"][0] = (((S("난방S") + S("냉방S")) + S("조명S")) + S("환기S")) + S("급탕S")
    vals["E소요량.면적소요량"][0] = (((S("난방면적") + S("냉방면적")) + S("조명면적")) + S("급탕면적")) + S("환기면적")
    # 1차: 월 총소요량
    tot = [ZERO] * 13
    for m in mon:
        t = ZERO
        for u in U:
            t = t + vals[f"일차E소요량.{u}소요량"][m]
        tot[m] = (t - (pv[m] + wd[m]) * K) - chp[m] * K
    tot[0] = sum(tot[1:], ZERO)
    vals["일차E소요량.소요량"] = tot
    # 1차: M00 용도 배분
    den = E["난방"] + E["냉방"] + E["급탕"] + E["조명"] + E["환기"]
    num_h = (((pv[0] + pvo[0]) + fco[0]) + wd[0]) + chp[0]
    num_o = (((pv[0] + wd[0]) + chp[0]) + pvo[0]) + fco[0]
    unit = ZERO
    for u in U:
        a = share(num_h if u == "난방" else num_o, den, E[u])
        v = ZERO if a is None else vals[f"일차E소요량.{u}소요량"][0] - a * K
        vals[f"일차E소요량.{u}소요량"][0] = v
        ar = A[AR[u]]
        vals[f"일차E소요량.{u}면적"][0] = ZERO if ar == 0 else v / ar
        unit = unit + vals[f"일차E소요량.{u}면적"][0]
    vals["일차E소요량.단위면적"][0] = unit
    # CO2
    rp, rw, rc = vals["Co2발생량.저감량태양광"], vals["Co2발생량.저감량풍력"], vals["Co2발생량.저감량열병합"]
    C = {u: vals[f"Co2발생량.{u}전력"][0] for u in U}
    den2 = C["난방"] + C["냉방"] + C["조명"] + C["환기"] + C["급탕"]
    for u in U:
        a = share((rc[0] + rp[0]) + rw[0], den2, C[u])
        v = ZERO if a is None else vals[f"Co2발생량.{u}발생량"][0] - a
        vals[f"Co2발생량.{u}발생량"][0] = v
        ar = A[AR[u]]
        vals[f"Co2발생량.{u}면적"][0] = ZERO if ar == 0 else v / ar
    for i in range(13):
        t = ZERO
        for u in U:
            t = t + vals[f"Co2발생량.{u}발생량"][i]
        vals["Co2발생량.발생량"][i] = t if i == 0 else ((t - rp[i]) - rw[i]) - rc[i]
        t = ZERO
        for u in U:
            t = t + vals[f"Co2발생량.{u}면적"][i]
        vals["Co2발생량.단위면적"][i] = t
