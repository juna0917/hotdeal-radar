"""제목에서 총 수량·용량을 뽑아 단가를 계산한다."""
import re

NUM = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
MEASURE = {"ml": ("ml", 1), "l": ("ml", 1000), "리터": ("ml", 1000),
           "g": ("g", 1), "kg": ("g", 1000)}
PACK = "개입|개|병|캔|팩|롤|봉지|봉|포|박스|box|ea|입|구|통|정|캡슐|컵|팩입"
SHEET = "매|장"
RE_MEASURE = re.compile(NUM + r"\s*(ml|l|리터|kg|g)(?![a-z])", re.I)
RE_PACK = re.compile(NUM + r"\s*(" + PACK + r")(?![가-힣a-z])", re.I)
RE_SHEET = re.compile(NUM + r"\s*(" + SHEET + r")(?![가-힣])")
RE_BARE_MULT = re.compile(r"[x×\*]\s*" + NUM + r"(?!\s*[0-9a-z가-힣.,])", re.I)


def _n(s):
    return float(s.replace(",", ""))


def _part(text):
    """'+' 로 나뉜 한 조각 → (용량, 단위, 개수, 매수)."""
    m = RE_MEASURE.search(text)
    amount, unit = (None, None)
    if m:
        unit, mul = MEASURE[m.group(2).lower()]
        amount = _n(m.group(1)) * mul
    count = 1.0
    packs = [_n(p.group(1)) for p in RE_PACK.finditer(text)]
    packs += [_n(p.group(1)) for p in RE_BARE_MULT.finditer(text)]
    for p in packs:
        count *= p
    s = RE_SHEET.search(text)
    sheets = _n(s.group(1)) if s else None
    return amount, unit, count, sheets, bool(m or packs or s)


def parse_quantity(title, per_price_text=""):
    """총 개수·총 용량(ml/g)·매수를 돌려준다. 못 찾으면 count=1, total=None."""
    parts = [_part(p) for p in title.split("+")]
    parts = [p for p in parts if p[4]] or [(None, None, 1.0, None, False)]
    units = {p[1] for p in parts if p[1]}
    unit = units.pop() if len(units) == 1 else None
    count = sum(p[2] for p in parts)
    total = sum((p[0] or 0) * p[2] for p in parts) if unit else None
    if unit and any(p[0] is None for p in parts):  # 용량 없는 조각(사은품 등)이 섞이면 용량 합계는 버린다
        total = None
    sheets = parts[0][3]
    # 제목에 개수가 없으면 알구몬의 "(10 x 554원)" 표기를 쓴다
    if count == 1:
        m = re.match(r"\(\s*(\d+)\s*x", per_price_text or "")
        if m and int(m.group(1)) > 1:
            count = float(m.group(1))
            if unit and total:
                total *= count
    return {"count": count, "total": total, "unit": unit, "sheets": sheets}


def parse_price(text):
    m = re.search(NUM + r"\s*원", text or "")
    return int(_n(m.group(1))) if m else None


def unit_prices(price, q):
    """사람이 읽는 단가 문구 목록."""
    out = []
    if q["unit"] and q["total"]:
        per = price / q["total"] * 100
        out.append(f"100{q['unit']}당 {per:,.0f}원")
    if q["count"] > 1:
        label = "개당"
        out.append(f"{label} {price / q['count']:,.0f}원")
    return out


def quantity_label(q):
    parts = []
    if q["unit"] and q["total"]:
        t = q["total"]
        if t >= 1000:
            parts.append(f"총 {t / 1000:g}{'L' if q['unit'] == 'ml' else 'kg'}")
        else:
            parts.append(f"총 {t:g}{q['unit']}")
    if q["count"] > 1:
        parts.append(f"{q['count']:g}개")
    return " · ".join(parts)


if __name__ == "__main__":  # 자체 점검: python units.py
    def chk(title, ppt, count, total, unit):
        q = parse_quantity(title, ppt)
        assert (q["count"], q["total"], q["unit"]) == (count, total, unit), (title, q)
    chk("삼양라면 120g 10팩", "", 10, 1200, "g")
    chk("제주삼다수 2L x 12병", "", 12, 24000, "ml")
    chk("티로그 납작복숭아 아이스티 홍차 제로, 500ml, 24개", "", 24, 12000, "ml")
    chk("천연사이다 제로 250ml x 30캔", "", 30, 7500, "ml")
    chk("라보에이치 샴푸 400ml*2개 + 100ml", "", 3, 900, "ml")
    chk("더단백 드링크 8종 18팩+18팩 골라담기", "", 36, None, None)
    chk("오리온 비쵸비 비스켓, 125g", "(2 x 2,000원)", 2, 250, "g")
    chk("크리넥스 물티슈 100매 x 10팩", "", 10, None, None)
    chk("코카콜라 제로 355ml x 24", "", 24, 8520, "ml")
    chk("깨끗한나라 화장지 30m 30롤", "", 30, None, None)
    chk("햇반 210g, 36개", "", 36, 7560, "g")
    chk("사료 1.5kg", "", 1, 1500, "g")
    assert parse_price("5,540원") == 5540 and parse_price("$12") is None
    assert unit_prices(5540, parse_quantity("삼양라면 120g 10팩")) == ["100g당 462원", "개당 554원"]
    print("units 자체 점검 통과")


# ---------- 같은·비슷한 상품(radar 초안 단계, threads 발행 단계 공용) ----------
DUP_DAYS = 7
_WORD = re.compile(r"[0-9a-z가-힣]+")


def _words(title):
    return _WORD.findall(re.sub(r"\[[^\]]*\]", " ", (title or "").lower()))  # [로켓배송] 같은 머리표 제외


def item_key(title):
    """브랜드(첫 낱말) + 규격(단위, 개당 용량, 개수). 규격을 못 읽으면 None."""
    w = _words(title)
    q = parse_quantity(title or "")
    if not w or not (q["unit"] or q["count"] > 1):
        return None
    per = round(q["total"] / q["count"]) if q["total"] else None
    return w[0], q["unit"], per, int(q["count"])


def same_item(a, b):
    """같은·비슷한 상품인가. ① 제목 낱말 60%↑ 겹침 ② 브랜드+규격이 같고 품목 낱말(한글 2자↑)이 하나 이상 겹침.
    예: '믈레코비타 수입 멸균우유 1L 12입 박스' ≈ '믈레코비타 아이러브밀크 1.5% 저지방 멸균우유, 1L, 12개'."""
    ta, tb = set(_words(a)), set(_words(b))
    if ta and tb and len(ta & tb) / len(ta | tb) >= 0.6:
        return True
    ka, kb = item_key(a), item_key(b)
    return bool(ka) and ka == kb and any(re.fullmatch(r"[가-힣]{2,}", x) for x in (ta & tb) - {ka[0]})


def cheaper_enough(prev, price):
    """직전 가격보다 5% 이상 또는 1,000원 이상 싸졌나. 같거나 비싸면 False."""
    d = (prev or 0) - (price or 0)
    return bool(prev and price) and d > 0 and (d >= 1000 or d >= prev * 0.05)


def dup_check(title, price, history):
    """history: [(제목, 가격, 시각 iso)]. 가장 최근의 비슷한 상품과 비교해
    (None, None)=처음 / ('skip', 그 항목)=건너뜀 / ('drop', 그 항목)=더 싸져서 허용."""
    hits = [h for h in history if same_item(title, h[0])]
    if not hits:
        return None, None
    prev = max(hits, key=lambda h: h[2])
    return ("drop" if cheaper_enough(prev[1], price) else "skip"), prev
