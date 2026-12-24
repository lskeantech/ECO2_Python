"""기상자료(CShared 대응): DS의 tbl_Desc.buildarea -> weather_group -> tbl_weather, weather_ilsa(일사), weather_cha(차양감소)."""
from .num import D, ZERO

D_FULL = [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
MONTHS = [f"m{i:02}" for i in range(1, 13)]


class Weather:
    def __init__(self, ds):
        desc = ds.first("tbl_Desc")
        if desc is None:
            raise ValueError("건물개요데이터가 없습니다.")
        grp = [r for r in ds.tables.get("weather_group", []) if r.get("code") == desc.get("buildarea")]
        if not grp:
            raise ValueError("건물개요의 지역정보를 찾을수없습니다.")
        area = grp[0].get("area")
        w = [r for r in ds.tables.get("tbl_weather", []) if r.get("건물위치") == area]
        if not w:
            raise ValueError("건물개요의 지역정보를 찾을수없습니다.")
        w = w[0]
        self.row = w
        self.theta_e_min = D(w.get("난방기"))
        self.theta_e_max = D(w.get("냉방기"))
        self.theta_e = [ZERO] + [D(w.get(m)) for m in MONTHS]
        ilsa = sorted([r for r in ds.tables.get("weather_ilsa", []) if r.get("pcode") == w.get("code")], key=lambda r: r["code"])
        if len(ilsa) < 9:
            raise ValueError(f"월별평균일사데이터중 {w.get('code')}에 해당되는 지역이 없습니다")
        # I_s[방위][월]: 방위 0 수평,1 남,2 남동,3 남서,4 동,5 서,6 북동,7 북서,8 북 / 월 0 = 최대부하
        self.I_s = [[D(r.get("최대부하"))] + [D(r.get(m)) for m in MONTHS] for r in ilsa[:9]]
        cha = sorted([r for r in ds.tables.get("weather_cha", []) if r.get("pcode") == w.get("code")], key=lambda r: r["code"])
        if len(cha) < 8:
            raise ValueError(f"월별차양감소데이터중 {w.get('code')}에 해당되는 지역이 없습니다")
        self.F_sh_gl = [[D(r.get(m)) for m in MONTHS] for r in cha[:8]]
        self.d_full = D_FULL
