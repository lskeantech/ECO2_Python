"""ECO2 DS XML(공식 입력 형식) 읽기. 표준 라이브러리만 사용."""
import xml.etree.ElementTree as ET

NS = "{http://tempuri.org/DS.xsd}"


class DS:
    def __init__(self, path):
        root = ET.parse(str(path)).getroot()
        self.tables = {}
        for el in root:
            t = el.tag[len(NS):] if el.tag.startswith(NS) else el.tag
            self.tables.setdefault(t, []).append({c.tag[len(NS):]: (c.text or "") for c in el})

    def rows(self, table, skip0=True, order="code"):
        rs = [r for r in self.tables.get(table, []) if not (skip0 and r.get("code", "") == "0")]
        if order:
            rs = sorted(rs, key=lambda r: r.get(order, ""))
        return rs

    def get(self, table, code):
        for r in self.tables.get(table, []):
            if r.get("code") == code and code != "0":
                return r
        return None

    def first(self, table):
        rs = self.tables.get(table, [])
        return rs[0] if rs else None
