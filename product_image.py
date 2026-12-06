"""카드에 쓸 상품 사진 고르기. 쿠팡은 직접 열지 않는다.

1순위: 알구몬이 가진 원본(대개 100px라 탈락)
2순위: 네이버 통합검색 쇼핑 칸의 상품 사진(상품명 일치하는 것만)
없으면 작은 알구몬 썸네일을 그대로 돌려주고, 카드가 글자 중심 배치로 바꾼다.
"""
import io
import json
import logging
import re

import requests
from PIL import Image

MIN_SIDE = 500
log = logging.getLogger("radar")


def _tokens(s):
    return {t.lower() for t in re.findall(r"[가-힣A-Za-z0-9.]+", re.sub(r"<[^>]+>", " ", s)) if len(t) >= 2}


def _get_image(url, ua, timeout):
    r = requests.get(url, headers={"User-Agent": ua}, timeout=timeout)
    r.raise_for_status()
    im = Image.open(io.BytesIO(r.content))
    im.load()
    return r.content, im.size


def naver_candidates(query, ua, timeout):
    """네이버 통합검색 HTML 속 쇼핑 칸 초기 데이터 → [(상품명, 사진주소, 가로, 세로)]."""
    r = requests.get("https://search.naver.com/search.naver", params={"where": "nexearch", "query": query},
                     headers={"User-Agent": ua, "Accept-Language": "ko-KR,ko;q=0.9"}, timeout=timeout)
    r.raise_for_status()
    m = re.search(r'newshopping\["shopping"\]\._INITIAL_STATE=(\{.*?\})\s*\n', r.text)
    if not m:
        return []
    out = []
    for page in json.loads(m.group(1)).get("initProps", {}).get("pagedSlot", []):
        for slot in page.get("slots", []):
            d = slot.get("data") or {}
            for img in (d.get("images") or [])[:1]:
                out.append((re.sub(r"<[^>]+>", "", d.get("productName", "")), img.get("imageUrl"),
                            img.get("width") or 0, img.get("height") or 0,
                            d.get("discountedSalePrice") or d.get("salePrice")))
    return out


def pick_naver(title, keyword, cands):
    """검색어 낱말이 전부 들어 있고 제목과 가장 비슷한 상품. 너무 다르면 None."""
    need = _tokens(keyword)
    tt = _tokens(title)
    best, best_score = None, 0.3  # 이보다 덜 비슷하면 엉뚱한 상품일 수 있어 안 쓴다
    for name, url, w, h, *_ in cands:
        nt = _tokens(name)
        flat = name.replace(" ", "").lower()
        if not url or min(w, h) < MIN_SIDE or not all(t in flat for t in need):
            continue
        score = len(tt & nt) / len(tt | nt)
        if score > best_score:
            best, best_score = (name, url), score
    return best


def naver_ref_price(title, keyword, cands):
    """사양·개수 숫자까지 모두 같은 상품들의 네이버 최저가. 확실하지 않으면 None.
    개수가 다르면(500ml 24개 vs 6개) 할인율이 엉터리가 되므로 숫자 낱말은 전부 일치해야 한다."""
    need, tt = _tokens(keyword), _tokens(title)
    spec = {t for t in tt if re.search(r"\d", t)}
    if not spec:  # 제목에 용량·개수가 없으면 어떤 묶음과 비교될지 몰라 비교하지 않는다
        return None
    prices = []
    for name, _, _, _, price in cands:
        flat = name.replace(" ", "").lower()
        if price and all(t in flat for t in need | spec) and len(tt & _tokens(name)) / len(tt | _tokens(name)) >= 0.4:
            prices.append(int(price))
    return min(prices) if prices else None


def naver_lookup(deal, keyword, ua, timeout=20):
    """네이버 검색 1회 → {query, cands, ref(비교 최저가), photo(500px 이상 맞는 사진 있음)}"""
    vol = re.search(r"\d+(?:\.\d+)?\s*(?:ml|l|kg|g|리터)(?![a-z])", deal["title"], re.I)
    query = f"{keyword} {vol.group(0)}" if vol else keyword
    try:
        cands = naver_candidates(query, ua, timeout)
    except Exception as e:
        log.warning("네이버 쇼핑 검색 실패(%s): %s", query, e)
        cands = []
    return {"query": query, "cands": cands, "ref": naver_ref_price(deal["title"], keyword, cands),
            "photo": bool(pick_naver(deal["title"], keyword, cands))}


def find_image(deal, keyword, ua, timeout=20, lookup=None):
    """(사진 bytes 또는 None, 정보 dict). 정보에 네이버 비교 최저가(naver_ref_price)도 담는다."""
    lk = lookup or naver_lookup(deal, keyword, ua, timeout)
    query, cands, ref = lk["query"], lk["cands"], lk["ref"]

    thumb = deal.get("thumbnailUrl") or ""
    fallback = None
    if thumb:
        try:
            data, size = _get_image(thumb.split("?")[0], ua, timeout)  # d= 없이 = 알구몬 원본 크기
            if min(size) >= MIN_SIDE:
                return data, {"source": "algumon", "url": thumb.split("?")[0], "size": size, "naver_ref_price": ref}
            fallback = (data, {"source": "algumon_small", "url": thumb.split("?")[0], "size": size, "naver_ref_price": ref})
        except Exception as e:
            log.warning("알구몬 사진 실패(%s): %s", deal.get("id"), e)

    try:
        hit = pick_naver(deal["title"], keyword, cands)
        if hit:
            data, size = _get_image(hit[1], ua, timeout)
            if min(size) >= MIN_SIDE:
                return data, {"source": "naver_shopping", "url": hit[1], "size": size, "matched": hit[0],
                              "query": query, "naver_ref_price": ref}
        log.info("네이버 쇼핑에서 맞는 사진 없음: %s", query)
    except Exception as e:
        log.warning("네이버 쇼핑 사진 실패(%s): %s", query, e)
    return fallback or (None, {"source": None, "naver_ref_price": ref})


if __name__ == "__main__":  # 자체 점검: python product_image.py
    c = [("티로그 아이스티 스파클링 납작복숭아, 355ml, 24개", "u1", 1000, 1000),
         ("티로그 아이스티 납작복숭아, 500ml, 24개", "u2", 1000, 1000),
         ("에이치케이이노엔 이노엔 티로그 납작복숭아 아이스티, 500ml, 24개", "u3", 1000, 1000),
         ("티로그 아이스티 납작복숭아, 500ml, 24개", "small", 300, 300)]
    t = "티로그 납작복숭아 아이스티 홍차 제로, 500ml, 24개"
    assert pick_naver(t, "티로그 납작복숭아 아이스티", c)[1] == "u2"
    assert pick_naver(t, "삼양라면", c) is None
    c5 = [(n, u, w, h, 20000) for n, u, w, h in c]
    assert naver_ref_price(t, "티로그 납작복숭아 아이스티", c5) == 20000
    bat = "쿡테크 55W 20000mAh 대용량 일체형 보조배터리"
    other = [("쿡테크 10 mini 파워뱅크 10000mAh 55W 고속 충전 보조배터리", "x", 1000, 1000, 49900)]
    assert naver_ref_price(bat, "쿡테크 보조배터리", other) is None  # 용량 다른 모델과 비교 금지
    same = [("쿡테크 55W 20000mAh 일체형 보조배터리", "y", 1000, 1000, 39900)]
    assert naver_ref_price(bat, "쿡테크 보조배터리", same) == 39900
    six = [("티로그 아이스티 납작복숭아, 500ml, 6개", "z", 1000, 1000, 6000)]
    assert naver_ref_price(t, "티로그 납작복숭아 아이스티", six) is None  # 개수 다르면 비교 금지
    kel = [("켈로그 단백질바K 450g 3개", "k", 1000, 1000, 16900)]
    assert naver_ref_price("켈로그 단백질바K", "켈로그 단백질바K", kel) is None  # 사양 없는 제목은 비교 금지
    print("product_image 자체 점검 통과")
