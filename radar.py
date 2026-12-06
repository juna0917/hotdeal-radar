"""쿠팡 생필품·식품 핫딜 레이더.

알구몬의 쿠팡 딜 목록 → 생필품·식품만 → 단가 계산 → 카드 이미지 + 초안 JSON → 디스코드.
python radar.py --once [--dry-run] [--limit N]
"""
import argparse
import datetime as dt
import json
import logging
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from card import make_card
from partners import coupang_search_url, first_comment, resolve_product_url
from product_image import find_image, naver_lookup
from units import DUP_DAYS, RE_MEASURE, dup_check, parse_price, parse_quantity, quantity_label, same_item, unit_prices

ROOT = Path(__file__).resolve().parent
KST = ZoneInfo("Asia/Seoul")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
LIST_URL = "https://www.algumon.com/n/deal/__data.json"
COOLDOWN = ROOT / "data" / "cooldown_until"
TIMEOUT = 20

# (코드, 카드·글에 쓰는 이름, 단가 계산 여부, 키워드). 위에서부터 처음 맞는 것으로 정한다.
CATEGORIES = [
    ("pet", "반려동물", True, ["배변패드", "고양이", "강아지", "반려", "애견", "애묘", "츄르", "사료"]),
    ("appliance", "생활가전", False, ["로봇청소기", "무선청소기", "청소기", "가습기", "제습기", "공기청정기", "에어프라이어",
                                    "드라이기", "헤어드라이어", "면도기", "커피머신", "전기포트", "믹서기", "블렌더",
                                    "선풍기", "서큘레이터", "전기요", "전기장판", "음식물처리기", "TV", "티비", "냉장고",
                                    "세탁기", "건조기", "식기세척기", "전자레인지", "밥솥", "에어컨", "히터",
                                    "안마기", "마사지기", "전동칫솔"]),
    ("tech", "테크", False, ["GaN", "충전기", "보조배터리", "SSD", "외장하드", "HDD", "키보드", "마우스", "이어폰", "버즈",
                            "에어팟", "헤드폰", "헤드셋", "모니터", "멀티허브", "USB", "케이블", "웹캠", "스피커",
                            "노트북", "태블릿", "아이패드", "갤럭시탭", "스마트워치", "워치", "갤럭시워치", "애플워치",
                            "프로젝터", "그래픽카드", "RTX", "라이젠", "인텔", "CPU", "메인보드", "데스크탑", "미니PC",
                            "공유기", "NAS", "닌텐도", "스위치2", "플레이스테이션", "PS5", "게임패드", "스마트폰",
                            "갤럭시 S", "아이폰", "맥북", "카메라", "액션캠", "블랙박스"]),
    ("health", "운동·건강", True, ["닭가슴살", "프로틴", "단백질", "쉐이크", "셰이크", "BCAA", "비타민", "영양제", "유산균",
                                 "오메가", "루테인", "마그네슘", "콜라겐", "캡슐커피", "제로"]),
    ("food", "식품", True, ["햇반", "즉석밥", "냉동", "만두", "너겟", "치킨", "피자", "음료", "사이다", "콜라", "탄산",
                            "주스", "커피", "캡슐", "원두", "아메리카노", "라면", "라멘", "컵라면", "우동", "간편식", "도시락", "국밥", "곰탕",
                            "찌개", "볶음", "우유", "두유", "요거트", "계란", "달걀", "참치", "스팸", "김치", "조미김", "과자",
                            "비스켓", "초콜릿", "초콜렛", "드링크", "아이스티", "녹차", "홍차", "쌀", "견과", "소스", "밀키트",
                            "짱구", "새우깡", "포카칩", "감자칩", "스낵", "쿠키", "젤리", "사탕", "빵", "케이크",
                            "아이스크림", "시리얼", "그래놀라", "떡", "육포", "간식", "이온음료", "에너지드링크",
                            "생수", "보리차", "옥수수수염차", "두유", "식혜", "선과", "크래커", "웨하스",
                            # 12-03 추가: 상품명에 분류 단어가 없는 흔한 식품·브랜드
                            "짜파게티", "짜장", "교자", "돈까스", "돈가스", "야끼소바", "볶음면", "파스타", "스파게티",
                            "링귀니", "리가토니", "펜네", "누룽지", "감귤", "한라봉", "과일", "고구마", "다이제", "파이",
                            "크런키", "고래밥", "꽃게랑", "몰티져스", "토피", "카라멜", "캐러멜", "칩", "파워에이드",
                            "게토레이", "포카리", "아몬드브리즈", "소시지", "베이컨", "한우", "삼겹", "목살",
                            "농심", "오뚜기", "삼양", "오리온", "빙그레", "크라운", "해태", "롯데웰푸드", "비비고", "풀무원"]),
    ("living", "생필품", True, ["휴지", "화장지", "키친타월", "물티슈", "티슈", "세제", "섬유유연제", "생수", "샴푸", "린스",
                              "컨디셔너", "바디워시", "치약", "칫솔", "비누", "핸드워시", "기저귀", "생리대", "면도날",
                              "쓰레기봉투", "지퍼백", "위생랩", "크린랩", "호일", "모래", "폼클렌저", "클렌징", "수세미", "고무장갑"]),
]
# 키워드가 겹쳐도 다루지 않는 것(옷·잡화·가구)
EXCLUDE = ["여권", "캐리어", "의자", "책상", "스웨트", "청바지", "셔츠", "자켓", "신발", "패딩", "바지", "니트", "코트"]

log = logging.getLogger("radar")


def load_env():
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env_bool(k, default=False):
    return os.environ.get(k, str(default)).strip().lower() in ("1", "true", "yes", "on")


# ---------- 수집 ----------
def _unflatten(nodes):
    """SvelteKit(devalue) 납작 배열 → 파이썬 객체. 정수는 배열 위치를 가리킨다."""
    def walk(i):
        if i < 0:
            return None
        v = nodes[i]
        if isinstance(v, dict):
            return {k: walk(j) for k, j in v.items()}
        if isinstance(v, list):
            return [walk(j) for j in v]
        return v
    return walk(0)


def fetch_deals():
    r = requests.get(LIST_URL, params={"keyword": "쿠팡"}, timeout=TIMEOUT,
                     headers={"User-Agent": UA, "Accept": "application/json"})
    if r.status_code in (403, 429):
        # 봇 확인·요청 과다. 우회하지 않고 한동안 쉰다(계속 두드리면 더 오래 막힘)
        until = time.time() + int(os.environ.get("BLOCK_COOLDOWN_MIN", "120")) * 60
        COOLDOWN.write_text(str(int(until)))
        raise RuntimeError(f"알구몬 접근 거부 {r.status_code}: {r.text[:120]} → {os.environ.get('BLOCK_COOLDOWN_MIN', '120')}분 쉼")
    r.raise_for_status()
    for node in r.json().get("nodes", []):
        if node and node.get("type") == "data":
            root = _unflatten(node["data"])
            if isinstance(root, dict) and "deals" in root:
                return root["deals"]["contents"]
    raise RuntimeError("알구몬 응답에서 딜 목록을 못 찾음(페이지 구조 바뀜?)")


def reaction(d):
    return (d.get("originalLikes") or 0) + (d.get("originalComments") or 0) + (d.get("wantCount") or 0)


def category(d):
    """(코드, 이름, 단가계산여부) 또는 None"""
    hay = (d.get("title") or "") + " " + " ".join(d.get("searchKeywords") or [])
    for code, label, unit, kws in CATEGORIES:
        if any(k.lower() in hay.lower() for k in kws):
            return code, label, unit
    return None


def basic_check(d):
    """네트워크 없이 거르는 것. (통과, 사유)"""
    title = d.get("title") or ""
    hay = title + " " + " ".join(d.get("searchKeywords") or [])
    if d.get("storeName") != "쿠팡":
        return False, "쿠팡 아님"
    if d.get("ended") or d.get("removed"):
        return False, "종료/삭제"
    if re.search(r"품절|종료|마감", title):
        return False, "품절 표기"
    if any(x.lower() in hay.lower() for x in EXCLUDE) or not category(d):
        return False, "대상 카테고리 아님"
    price = parse_price(d.get("price"))
    if price is None:
        return False, "원화 가격 없음"
    q = parse_quantity(title, d.get("perPriceText") or "")
    if "소스" in title and q["count"] <= 1:
        return False, "단일 소스류"
    if price < MIN_PRICE and not is_bundle(category(d)[0], q):
        return False, f"{MIN_PRICE:,}원 미만 단품"
    return True, ""


MIN_PRICE = 8000  # 이보다 싼 건 묶음·대용량 생필품만(11-26)


def is_bundle(cat_code, q):
    """10개 이상 묶음, 또는 생필품 3개 이상·2kg(2L) 이상."""
    return q["count"] >= 10 or (cat_code == "living" and (q["count"] >= 3 or (q["total"] or 0) >= 2000))


def discounts(d, price, ref_price):
    """(제목 할인율, 네이버 대비 할인율) 퍼센트. 없으면 0."""
    m = re.search(r"(\d{1,2})\s*%", d.get("title") or "")
    naver = round((1 - price / ref_price) * 100) if ref_price else 0
    return (int(m.group(1)) if m else 0), max(naver, 0)


def verdict(d, price, ref_price):
    """반응과 할인을 같이 본다(11-26 강화). (통과, 사유)
    정가성(네이버값이 있는데 10% 미만 싸고 제목 할인 20%↑·역대가도 없음)은 탈락.
    통과: 반응 강함(추천 5↑ / 댓글 10↑ / 추천 3↑+댓글 6↑), 또는 뚜렷한 할인(25%↑·역대가)+반응 보통(추천 3↑ / 댓글 5↑)."""
    likes, comments = d.get("originalLikes") or 0, d.get("originalComments") or 0
    title_pct, naver_pct = discounts(d, price, ref_price)
    best = re.search(r"역대\s*(가|최저)", d.get("title") or "")
    if ref_price and naver_pct < 10 and title_pct < 20 and not best:
        return False, f"정가성(네이버 대비 {naver_pct}%)"
    react = f"추천 {likes}·댓글 {comments}"
    if likes >= 5 or comments >= 10 or (likes >= 3 and comments >= 6):
        return True, react
    top = max(title_pct, naver_pct)
    sale = "역대가 표기" if best else (f"할인 {top}%" if top >= 25 else "")
    if sale and (likes >= 3 or comments >= 5):
        return True, f"{sale} · {react}"
    return False, f"검증 부족({react}·할인 {top}%)"


def priority(d, price, ref_price, has_photo):
    """추천·할인 균형 점수(0~1.15). 사진 있으면 가산."""
    likes, comments = d.get("originalLikes") or 0, d.get("originalComments") or 0
    engage = min(likes + comments / 3, 10) / 10
    disc = min(max(discounts(d, price, ref_price)), 40) / 40
    return round(0.5 * engage + 0.5 * disc + (0.15 if has_photo else 0), 3)


# ---------- 중복 ----------
def recent_drafts(con, days=DUP_DAYS):
    """최근 days일 초안 [(제목, 가격, 시각)]. 가격은 그날 output JSON에서 읽고, 없으면 None(=무조건 건너뜀)."""
    since = (dt.datetime.now(KST) - dt.timedelta(days=days)).isoformat(timespec="seconds")
    out = []
    for title, pid, at in con.execute("SELECT title, post_id, seen_at FROM seen WHERE seen_at >= ?", (since,)):
        f = ROOT / "output" / at[:10].replace("-", "") / f"{pid}.json"
        price = json.loads(f.read_text(encoding="utf-8")).get("price") if f.exists() else None
        out.append((title or "", price, at))
    return out


def db():
    con = sqlite3.connect(ROOT / "data" / "seen.db")
    con.execute("CREATE TABLE IF NOT EXISTS seen (deal_id TEXT PRIMARY KEY, title TEXT, post_id TEXT, seen_at TEXT)")
    return con


# ---------- 초안 ----------
def search_keyword(d):
    kws = d.get("searchKeywords") or []
    if kws:
        return kws[0]
    return re.split(r"[,(\[]", d["title"])[0].strip()


def deal_badges(d, price, ref_price):
    """단가를 안 쓰는 가전·테크용 배지. 확인된 근거가 있는 것만."""
    t = d["title"]
    out = []
    m = re.search(r"(\d{1,2})\s*%", t)
    if m:
        out.append(f"{m.group(1)}% 할인")
    if re.search(r"역대\s*(가|최저)", t):
        out.append("역대가")
    elif "최저가" in t:
        out.append("최저가")
    if ref_price and price <= ref_price * 0.97:
        out.append(f"네이버보다 {round((1 - price / ref_price) * 100)}% 저렴")
    if not out and (d.get("originalLikes") or 0) > 0:
        out.append(f"커뮤니티 추천 {d['originalLikes']}")
    return out[:2]


RE_COUNT_WORD = re.compile(r"(\d+)\s*(개입|개|병|캔|팩|롤|봉|포|입|구|매|정|캡슐|컵)(?![가-힣])")
BODY_NOISE = re.compile(
    r"(?:커뮤니티|커뮤|알구몬|algumon|아카라이브|아카\s*라\s*이브|arca\.live|뽐뿌|ppomppu|"
    r"딜바다|클리앙|펨코|에펨코리아|루리웹|퀘이사존|출처)"
    r"(?:\s*(?:에서|발))?"
    r"|추천\s*(?:수\s*[:：]?\s*)?(?:\d+\s*(?:개|건)(?:\s*붙(?:음|은\s*딜))?|\d+(?!\w))|추천\s*수"
    r"|초\s*특가|역대\s*급|서두르세요|역대\s*(?:최저가|가)|최저가",
    re.IGNORECASE,
)
BODY_EMOJI = re.compile(
    r"[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF"
    r"\u2B00-\u2BFF\u200D\u20E3\uFE0E\uFE0F©®™]"
)


def composition(title, q):
    """총 구성: '1L 12개', '120g 10개', '24개', '480ml'. 섞인 묶음(+)은 '총 900ml · 3개'."""
    def amt(v):
        return f"{v / 1000:g}{'L' if q['unit'] == 'ml' else 'kg'}" if v >= 1000 else f"{v:g}{q['unit']}"
    n = int(q["count"]) if q["count"] > 1 else 0
    if q["unit"] and q["total"]:
        if n and "+" in title:
            return quantity_label(q)
        return f"{amt(round(q['total'] / max(n, 1), 1))} {n}개" if n else amt(q["total"])
    return f"{n}개" if n else ""


STYLES = 4


def draft_text(d, kw, price, badges, qty, cat, style=None, naver_pct=0):
    """2줄: 상품·구성·가격 / 왜 괜찮은지(네이버 대비·할인·단가)와 배송.
    문장 틀 4가지를 style(0~3)로 돌려 써서 연달아 올라가는 글이 같은 모양이 되지 않게 한다."""
    rnd = random.Random(d.get("id"))
    style = rnd.randrange(STYLES) if style is None else style % STYLES
    product = BODY_NOISE.sub(" ", BODY_EMOJI.sub("", kw))
    product = re.sub(r"\[\s*\]|\(\s*\)", "", product)
    comp = composition(d["title"], parse_quantity(d["title"], d.get("perPriceText") or "")) if cat[2] else ""
    if comp:  # 구성은 따로 쓰니 상품명에서 수량·용량을 뺀다(같은 말 두 번 방지)
        product = RE_MEASURE.sub(" ", RE_COUNT_WORD.sub(" ", product))
    product = " ".join(product.split()).strip(" :：|·-,") or cat[1]
    if not comp:
        counts = RE_COUNT_WORD.findall(d["title"])
        if counts and not RE_COUNT_WORD.search(product):
            product = f"{product} {''.join(counts[-1])}"
    item = f"{product} {comp}".strip()
    won = f"{price:,}원"

    m = next((m for b in badges if (m := re.fullmatch(r"네이버보다 (\d+)% 저렴", b))), None)
    naver_pct = int(m[1]) if m else naver_pct
    units = [b for b in badges if re.fullmatch(r"(?:개|100g|100ml)당 [\d,]+원", b)]
    unit = next((b for b in units if b.startswith("개당")), units[0] if units else None)
    discount = next((b for b in badges if re.fullmatch(r"\d+% 할인", b)), None)
    if not discount and (td := re.search(r"(?<!\d)([1-9]\d?)\s*%\s*할인", d["title"])):
        discount = f"{td[1]}% 할인"
    reasons = []
    if naver_pct >= 10:
        reasons.append(rnd.choice([f"네이버보다 {naver_pct}% 쌈", f"네이버 가격보다 {naver_pct}% 낮음"]))
    elif discount:
        reasons.append(rnd.choice([f"{discount} 들어감", f"{discount} 붙은 가격"]))
    if unit:
        reasons.append(f"{unit}꼴")
    why = ", ".join(reasons[:2])

    delivery = (d.get("deliveryInfo") or "").strip()
    ship = (rnd.choice(["무배", "무료배송", "배송비 없음"]) if delivery in ("무료", "무료배송")
            else "배송비 따로" if delivery in ("유료", "유료배송") else "")
    cta = rnd.choice(["링크는 첫 댓글", "구매 링크는 댓글에", "첫 댓글에 링크 남김"])
    j = lambda sep, *xs: sep.join(x for x in xs if x)

    if style == 0:    # 상품 먼저
        lines = [f"{item} {won}", j(". ", j(", ", why, ship), cta)]
    elif style == 1:  # 가격 먼저
        lines = [f"{won}에 {item}", j(". ", why, ship, cta)]
    elif style == 2:  # 구성 강조
        lines = [f"{product} {comp}짜리 {won}" if comp else f"{product} 지금 {won}", j(" · ", why, ship, cta)]
    else:             # 한 줄 소개 + 숫자
        lines = [f"{product} 가격 괜찮게 나옴", j(". ", j(", ", f"{comp} {won}".strip(), why), ship, cta)]
    return "\n".join(x for x in lines if x)


def point_line(d, qty, cat=None):
    """카드 아래 한 줄: 수량·배송처럼 확인된 사실만."""
    parts = [qty] if qty else []
    if (d.get("deliveryInfo") or "").strip() == "무료":
        parts.append("무료배송")
    return " · ".join(parts)


def coupang_search_keyword(title, fallback):
    """상품명에 있는 맛·모델·용량·수량을 검색어에 남긴다."""
    return " ".join(title.replace(",", " ").split()) or fallback


# ---------- 디스코드 ----------
def send_discord(post, image_path):
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        log.info("DISCORD_WEBHOOK_URL 없음 → 로컬 저장만: %s", post["post_id"])
        return False
    lines = [post["thread_text"], "", f"단가: {', '.join(post['unit_prices']) or '계산 못 함'}",
             f"원문: <{post['source_url']}>"]
    if post.get("first_comment"):
        lines += ["", "첫 댓글:", post["first_comment"]]
    content = "\n".join(lines)[:1990]
    with open(image_path, "rb") as f:
        r = requests.post(url, data={"payload_json": json.dumps({"content": content})},
                          files={"files[0]": (Path(image_path).name, f, "image/jpeg")}, timeout=TIMEOUT)
    if r.status_code >= 300:
        log.error("디스코드 전송 실패 %s: %s", r.status_code, r.text[:200])
        return False
    return True


# ---------- 구글 드라이브 ----------
def sync_drive():
    """output/ 의 최근 2일 카드·JSON을 rclone으로 드라이브에 복사. 실패해도 다음 바퀴에 다시 시도된다."""
    dest = os.environ.get("DRIVE_REMOTE", "").strip()
    if not dest:
        return
    rclone = os.environ.get("RCLONE_BIN", "/opt/homebrew/bin/rclone")  # launchd PATH엔 홈브루가 없다
    cmd = [rclone, "copy", str(ROOT / "output"), dest, "--include", "*/algumon_*.{jpg,json}",
           "--max-age", "2d", "--no-traverse"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode:
            log.error("드라이브 동기화 실패(%s): %s", r.returncode, r.stderr.strip()[-300:])
        else:
            log.info("드라이브 동기화 끝 → %s", dest)
    except Exception as e:
        log.error("드라이브 동기화 실패: %s", e)


def cleanup_output(keep_days=7):
    """output/YYYYMMDD 중 keep_days일 지난 날짜 폴더 삭제. 이름이 날짜가 아닌 폴더는 건드리지 않는다."""
    cutoff = (dt.datetime.now(KST) - dt.timedelta(days=keep_days)).strftime("%Y%m%d")
    dirs = [ROOT / "output", ROOT / "output" / "_dryrun"]
    for p in (x for base in dirs if base.is_dir() for x in base.iterdir()):
        if p.is_dir() and re.fullmatch(r"\d{8}", p.name) and p.name < cutoff:
            shutil.rmtree(p)
            log.info("오래된 출력 폴더 삭제: %s", p.name)


# ---------- 한 바퀴 ----------
def quiet_now():
    """QUIET_HOURS=1-7 → 01:00~06:59(서울)."""
    spec = os.environ.get("QUIET_HOURS", "1-7").strip()
    if not spec:
        return False
    a, b = (int(x) for x in spec.split("-"))
    h = dt.datetime.now(KST).hour
    return a <= h < b if a < b else (h >= a or h < b)


def run_once(dry_run=False, limit=None):
    quiet = quiet_now()
    mode = os.environ.get("QUIET_MODE", "skip").lower()
    if quiet and mode == "skip":
        log.info("야간 시간이라 건너뜀")
        return []
    if COOLDOWN.exists() and time.time() < float(COOLDOWN.read_text() or 0):
        log.info("알구몬 차단 대기 중이라 건너뜀(%s까지)",
                 dt.datetime.fromtimestamp(float(COOLDOWN.read_text()), KST).strftime("%H:%M"))
        return []
    limit = limit or int(os.environ.get("MAX_POSTS_PER_RUN", "3"))
    partners = env_bool("ENABLE_COUPANG_PARTNERS")

    deals = fetch_deals()
    con = db()
    passed, report = [], []
    recent = recent_drafts(con)
    for d in deals:  # 1단계: 전부 평가(네트워크 드는 네이버 조회는 기본 통과분만)
        did = str(d.get("id"))
        ok, why = basic_check(d)
        if ok and con.execute("SELECT 1 FROM seen WHERE deal_id=?", (did,)).fetchone():
            ok, why = False, "이미 처리"
        if ok and (dup := dup_check(d.get("title") or "", parse_price(d["price"]), recent))[0] == "skip":
            ok, why = False, f"비슷한 상품 {DUP_DAYS}일 안에 처리(직전 {dup[1][1] or '?'}원, 더 안 싸짐)"
        lk = None
        if ok:
            price = parse_price(d["price"])
            lk = naver_lookup(d, search_keyword(d), UA, TIMEOUT)
            ok, why = verdict(d, price, lk["ref"])
        if ok:
            score = priority(d, price, lk["ref"], lk["photo"])
            passed.append((score, d, lk))
            why = f"{why} · 점수 {score}" + (" · 사진" if lk["photo"] else "")
        report.append((ok, d, why))
    for ok, d, why in report:
        log.info("%s %s | %s | %s | %s", "통과" if ok else "탈락", d.get("id"), (d.get("title") or "")[:34],
                 d.get("price"), why)

    made = []
    base_style = con.execute("SELECT COUNT(*) FROM seen").fetchone()[0]  # 초안마다 문장 틀을 하나씩 넘긴다
    for score, d, lk in sorted(passed, key=lambda x: -x[0]):  # 2단계: 점수 높은 순으로 생성
        if len(made) >= limit:
            break
        did = str(d.get("id"))
        price = parse_price(d["price"])
        if dup_check(d["title"], price, recent)[0] == "skip":  # 같은 바퀴에 같은 상품 글이 둘 올라온 경우
            log.info("같은 상품이라 건너뜀 %s | %s", d.get("id"), d["title"][:34])
            continue
        recent.append((d["title"], price, dt.datetime.now(KST).isoformat(timespec="seconds")))
        q = parse_quantity(d["title"], d.get("perPriceText") or "")
        cat = category(d)
        qty = quantity_label(q) if cat[2] else ""
        kw = search_keyword(d)
        link_kw = coupang_search_keyword(d["title"], kw)
        exact_url = resolve_product_url(d.get("outboundUrl"), user_agent=UA) if partners else None
        disc = re.search(r"(\d{1,2})\s*%", d["title"])
        now = dt.datetime.now(KST)
        day_dir = ROOT / "output" / ("_dryrun" if dry_run else "") / now.strftime("%Y%m%d")  # 시험분은 게시 대상과 분리
        day_dir.mkdir(parents=True, exist_ok=True)
        post_id = f"algumon_{did}"
        img_path = day_dir / f"{post_id}.jpg"

        thumb, img_info = find_image(d, kw, UA, TIMEOUT, lookup=lk)
        has_photo = img_info.get("source") in ("naver_shopping", "algumon")
        if cat[2]:
            badges = unit_prices(price, q)
        else:  # 가전·테크: 1대 단가 대신 할인·최저가 포인트
            badges = deal_badges(d, price, img_info.get("naver_ref_price"))
            disc = None  # 할인율은 배지에 들어감
        point = point_line(d, qty, cat)
        make_card(thumb, d["title"], price, badges, qty, disc and f"{disc.group(1)}%", img_path, point,
                  f"쿠팡 핫딜 · {cat[1]}")

        post = {
            "post_id": post_id, "deal_id": did, "title": d["title"], "search_keyword": kw,
            "price": price, "price_text": d["price"], "quantity": q, "quantity_label": qty,
            "category": cat[0], "category_label": cat[1],
            "unit_prices": badges if cat[2] else [], "deal_badges": [] if cat[2] else badges,
            "thread_text": draft_text(d, kw, price, badges, qty, cat, base_style + len(made),
                                      discounts(d, price, img_info.get("naver_ref_price"))[1]),
            "coupang_search_keyword": link_kw, "coupang_search_url": coupang_search_url(link_kw),
            "coupang_product_url": exact_url,
            "first_comment": first_comment(link_kw, partners, exact_url),
            "partners_enabled": partners, "image_path": str(img_path),
            "thumbnail_url": d.get("thumbnailUrl"), "image_info": img_info, "card_point": point, "source_url": f"https://www.algumon.com/n/deal/{did}",
            "source_site": d.get("siteName"), "reaction": reaction(d),
            "likes": d.get("originalLikes") or 0, "comments": d.get("originalComments") or 0,
            "naver_discount_pct": discounts(d, price, img_info.get("naver_ref_price"))[1],
            "has_photo": has_photo, "priority_score": priority(d, price, img_info.get("naver_ref_price"), has_photo),
            "deal_created_at": d.get("createdAt"), "created_at": now.isoformat(timespec="seconds"),
        }
        (day_dir / f"{post_id}.json").write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("생성 %s | %s | %s | %s원 | %s", post_id, cat[1], d["title"], f"{price:,}", ", ".join(badges))

        if not dry_run:
            if not (quiet and mode == "silent"):
                send_discord(post, img_path)
            con.execute("INSERT OR IGNORE INTO seen VALUES (?,?,?,?)", (did, d["title"], post_id, post["created_at"]))
            con.commit()
        made.append(post)
    con.close()
    log.info("이번 바퀴 %d건 생성(딜 %d개 확인)%s", len(made), len(deals), " [dry-run]" if dry_run else "")
    if not dry_run:
        cleanup_output(int(os.environ.get("KEEP_DAYS", "7")))
        sync_drive()
    return made


def main():
    ap = argparse.ArgumentParser(description="쿠팡 생필품·식품 핫딜 레이더")
    ap.add_argument("--once", action="store_true", help="한 바퀴만 돌고 끝(launchd용)")
    ap.add_argument("--dry-run", action="store_true", help="파일만 만들고 디스코드·중복 기록은 안 함")
    ap.add_argument("--limit", type=int, help="한 바퀴 최대 생성 수(기본 MAX_POSTS_PER_RUN)")
    ap.add_argument("--login-threads", action="store_true", help="스레드 계정 연결(브라우저 승인 후 주소 복사)")
    ap.add_argument("-v", "--verbose", action="store_true", help="제외 사유까지 기록")
    a = ap.parse_args()

    load_env()
    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "data").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "logs" / "radar.log", encoding="utf-8"),
                                  logging.StreamHandler(sys.stdout)])
    if a.login_threads:
        import threads
        threads.login()
        return
    while True:
        failed = False
        try:
            run_once(a.dry_run, a.limit)
        except Exception:
            log.exception("바퀴 실패")
            failed = True
        try:  # 수집이 막혀도 쌓인 초안 발행은 따로 진행
            import threads
            threads.publish_step(ROOT, a.dry_run, env_bool("ENABLE_COUPANG_PARTNERS"), quiet_now())
        except Exception:
            log.exception("스레드 발행 실패")
            failed = True
        if a.once:
            sys.exit(1 if failed else 0)
        time.sleep(int(os.environ.get("INTERVAL_MIN", "20")) * 60)

if __name__ == "__main__":
    main()
