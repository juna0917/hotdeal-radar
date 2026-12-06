"""radar.py 분기 자체 점검: python selftest.py (네트워크 안 씀)"""
import tempfile
from pathlib import Path

import radar

D = lambda t, **k: {"id": 1, "title": t, "storeName": "쿠팡", "price": "1,000원", "originalLikes": 5, **k}

# 카테고리
assert radar.category(D("나르왈 플로우2 와이드 물걸레 로봇청소기"))[0] == "appliance"
assert radar.category(D("쿡테크 55W 20000mAh 대용량 일체형 보조배터리"))[0] == "tech"
assert radar.category(D("필립스 커피머신 3200"))[0] == "appliance"      # '커피'(식품)보다 가전 먼저
assert radar.category(D("허닭 닭가슴살 100g 30팩"))[0] == "health"
assert radar.category(D("이나바 츄르 14g 50개"))[0] == "pet"
assert radar.category(D("고양이 모래 7kg 3개"))[0] == "pet"
assert radar.category(D("삼양라면 120g 10팩"))[0] == "food"
assert radar.category(D("카펫 러그 200x300")) is None
for t in ["에이수스 TUF 게이밍 A18 라이젠7 지포스 RTX 5070", "레노버 스마트 워치 핏",
          "Hisense 하이센스 4K 트리플 컬러 레이저 스마트 미니 프로젝터", "인텔, 에이서, 레노버, 에이수스, HP 인텔 블랙프라이데이"]:
    assert radar.category(D(t))[0] == "tech", t
assert radar.category(D("삼양 짱구"))[0] == "food"
assert radar.category(D("LG 디오스 냉장고 870L"))[0] == "appliance"
for t in ["스파오 여성용 릴리 럭비 크롭 스웨트셔츠", "트루행센 해킹방지 가족 여권 케이스", "스파오 와이드 커브드 진 청바지"]:
    assert radar.basic_check(D(t, price="30,000원"))[1] == "대상 카테고리 아님", t

# 선별 기준(11-26 강화)
B = lambda t, price, **k: radar.basic_check(D(t, price=price, **k))
assert B("삼양라면 120g 10팩", "5,540원")[0] is True             # 10개 묶음은 8천 원 미만이어도 다음 단계로
assert B("해태제과 계란 과자, 45g, 5개", "3,780원") == (False, "8,000원 미만 단품")
assert B("젤오 인스턴트 푸딩 초콜릿, 59g, 1개", "4,460원") == (False, "8,000원 미만 단품")
assert B("깨끗한나라 화장지 30m 3롤", "6,900원")[0] is True        # 생필품 3개↑
assert B("켈로그 단백질바K", "8,000원")[0] is True
assert B("칙필에이 소스, 473ml", "18,490원") == (False, "단일 소스류")
assert B("스리라차 소스 482g 3개", "15,900원")[0] is True
V = lambda price, ref=None, **k: radar.verdict(D("쿡테크 보조배터리", **k), price, ref)
assert V(29900, originalLikes=5)[0] is True                     # 반응 강함
assert V(29900, originalLikes=0, originalComments=10)[0] is True
assert V(29900, originalLikes=3, originalComments=6)[0] is True
assert V(29900, originalLikes=3, originalComments=4)[0] is False  # 예전엔 통과, 이제 탈락
assert V(29900, originalLikes=2, originalComments=5)[0] is False
assert V(29900, ref=39900, originalLikes=3)[0] is True          # 네이버보다 25% + 반응 보통
assert V(29900, ref=39900, originalLikes=0)[0] is False         # 할인만으로는 안 됨
assert V(29900, ref=31000, originalLikes=9)[0] is False         # 정가성(4%)은 반응 커도 탈락
assert V(11170, ref=7700, originalLikes=9)[0] is False
assert radar.verdict(D("휴지 30롤 22% 할인", originalLikes=9), 15000, 15500)[0] is True  # 제목 할인 20%↑면 정가성 아님
assert radar.verdict(D("휴지 30롤 역대가", originalLikes=3), 15000, None)[0] is True
assert radar.verdict(D("휴지 30롤 역대가", originalLikes=1), 15000, None)[0] is False
assert radar.verdict(D("다이슨 V12 역대가 27% 할인", originalComments=5, originalLikes=0), 549000, None)[0] is True
assert radar.priority(D("x", originalLikes=10), 20000, None, True) > radar.priority(D("x", originalLikes=3), 20000, None, True)
assert radar.priority(D("x", originalLikes=3), 20000, None, True) > radar.priority(D("x", originalLikes=3), 20000, None, False)

# 가전·테크 배지: 단가 대신 할인·최저가 포인트
assert radar.deal_badges(D("다이슨 무선청소기 역대가 32% 할인"), 500000, None) == ["32% 할인", "역대가"]
assert radar.deal_badges(D("쿡테크 보조배터리"), 29900, 39900) == ["네이버보다 25% 저렴"]
assert radar.deal_badges(D("쿡테크 보조배터리"), 29900, 30000) == ["커뮤니티 추천 5"]  # 3% 미만 차이는 안 씀
assert radar.deal_badges(D("쿡테크 보조배터리", originalLikes=0), 29900, None) == []

# 첫 댓글: 워밍업은 일반 검색 링크만
c = radar.first_comment("쿡테크 보조배터리", partners=False)
assert "https://www.coupang.com/np/search?q=%EC%BF%A1" in c
assert "link.coupang.com" not in c and "파트너스" not in c and "수수료" not in c
from unittest.mock import patch
from partners import FTC_TEXT

with patch("partners.browser_link", return_value=None):
    c2 = radar.first_comment("쿡테크 보조배터리", partners=True)
    assert c2 == radar.coupang_search_url("쿡테크 보조배터리")
with patch("partners.browser_link", return_value="https://link.coupang.com/a/Example") as m:
    c4 = radar.first_comment("쿡테크 보조배터리", partners=True)  # 상세 주소 없어도 검색 주소로 발급
    assert c4 == f"쿠팡에서 보기\nhttps://link.coupang.com/a/Example\n\n{FTC_TEXT}"
    assert m.call_args[0][0] == radar.coupang_search_url("쿡테크 보조배터리")
    c3 = radar.first_comment("쿡테크 보조배터리", partners=True, destination="https://www.coupang.com/vp/products/123")
    assert c3 == f"쿠팡에서 보기\nhttps://link.coupang.com/a/Example\n\n{FTC_TEXT}"

# 본문에는 링크 없음
t = radar.draft_text(D("쿡테크 보조배터리"), "쿡테크 보조배터리", 29900, ["네이버보다 25% 저렴"], "",
                     ("tech", "테크", False))
assert "http" not in t and "개당" not in t, t
import re as _re
EMOJI = _re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
cats = {"food": ("food", "식품", True), "living": ("living", "생필품", True), "pet": ("pet", "반려동물", True),
        "health": ("health", "운동·건강", True), "appliance": ("appliance", "생활가전", False),
        "tech": ("tech", "테크", False)}
samples = set()
for i in range(40):
    for c, cat in cats.items():
        dd = D("티로그 납작복숭아 아이스티 500ml, 24개", id=i, originalLikes=i % 6, deliveryInfo="무료")
        b = ["100ml당 120원", "개당 602원"] if cat[2] else ["32% 할인", "역대가"]
        tx = radar.draft_text(dd, "납작복숭아 아이스티", 14460, b, "총 12L · 24개", cat, style=i, naver_pct=i % 30)
        lines = tx.split("\n")
        assert 1 <= len(lines) <= 2 and all(lines) and not EMOJI.search(tx) and "http" not in tx, tx
        assert "  " not in tx and not radar.BODY_NOISE.search(tx), tx
        assert not _re.search(r"(습니다|에요|해요|세요|네요|어요|아요)", tx), tx  # 음슴체
        assert tx.count("24개") == 1, tx  # 구성은 한 번만
        if cat[2]:
            assert "500ml 24개" in tx, tx  # 총 구성이 드러남
        samples.add((c, _re.sub(r"[\d,]+", "#", lines[0].split(" ")[0] + "|" + lines[0][-4:])))
for c in cats:  # 카테고리마다 첫 줄 모양이 3가지 이상
    assert len({x for x in samples if x[0] == c}) >= 3, (c, samples)
assert radar.draft_text(D("x"), "삼양라면 120g 10팩", 5540, [], "", cats["food"], 0).startswith("삼양라면 1")
assert radar.composition("라보에이치 샴푸 400ml*2개 + 100ml", radar.parse_quantity("라보에이치 샴푸 400ml*2개 + 100ml")) == "총 900ml · 3개"

# 7일 정리
with tempfile.TemporaryDirectory() as tmp:
    radar.ROOT = Path(tmp)
    out = Path(tmp) / "output"
    import datetime as dt
    today = dt.datetime.now(radar.KST)
    for n in (0, 7, 8, 30):
        (out / (today - dt.timedelta(days=n)).strftime("%Y%m%d")).mkdir(parents=True)
    (out / "notes").mkdir()
    radar.cleanup_output(7)
    left = sorted(p.name for p in out.iterdir())
    assert len(left) == 3 and "notes" in left, left  # 오늘·7일 전·notes 남음

# 같은 상품 다른 글(11-26 벨킨 두 번 게시)
assert radar.same_item("벨킨 울트라차지 Qi2 25W 마그네틱 무선 고속 충전기 WIA014krWH",
                       "벨킨 울트라차지 Qi2 25W 마그네틱 무선 고속 충전기_와우")
assert not radar.same_item("삼양라면 120g 10팩", "삼양라면 120g 5팩")
assert not radar.same_item("파스퇴르 우유 바나나, 190ml, 24개", "믈레코비타 수입 멸균우유 1L 12입 박스")
assert not radar.same_item("", "")

print("radar 자체 점검 통과")

# 7일 비슷한 상품·가격 하락 예외(units.dup_check)
from units import cheaper_enough, dup_check, same_item as similar
M1, M2, M3 = ("믈레코비타 수입 멸균우유 1L 12입 박스", "믈레코비타 멸균우유 1L, 12개입",
              "믈레코비타 아이러브밀크 1.5% 저지방 멸균우유, 1L, 12개")
assert similar(M1, M2) and similar(M2, M3) and similar(M1, M3)
assert not similar(M3, "믈레코비타 멸균우유 200ml, 24개")  # 규격 다르면 다른 상품
assert not similar("CJ 햇반 210g 12개", "CJ 비비고 왕교자 210g 12개")  # 브랜드·규격 같아도 품목 낱말이 안 겹침
assert cheaper_enough(15660, 14590) and cheaper_enough(30000, 28900) and cheaper_enough(10000, 9500)
assert not cheaper_enough(15660, 15660) and not cheaper_enough(15660, 16000) and not cheaper_enough(10000, 9600)
h = [(M1, 15660, "2026-11-25T10:29:59+09:00")]
assert dup_check(M2, 15660, h)[0] == "skip"
h.append((M2, 15660, "2026-11-26T00:13:02+09:00"))
assert dup_check(M3, 14590, h) == ("drop", h[1])  # 가장 최근 것과 비교
assert dup_check(M3, 15200, h)[0] == "skip"  # 460원·2.9%는 부족
assert dup_check("파스퇴르 우유 바나나, 190ml, 24개", 9000, h) == (None, None)
print("중복·가격 하락 점검 통과")
