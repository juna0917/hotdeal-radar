"""쿠팡 검색 링크와 파트너스 첫 댓글."""
import logging
import os
import re
import socket
import subprocess
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import requests

FTC_TEXT = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
SHORT_LINK = re.compile(r"https://link\.coupang\.com/a/[A-Za-z0-9]+")


def coupang_search_url(kw):
    return "https://www.coupang.com/np/search?" + urlencode({"q": kw})


def product_url(url):
    """쿠팡 상세 주소의 상품·옵션 번호만 보존한다."""
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return None
    if (parsed.scheme != "https" or parsed.netloc not in {"www.coupang.com", "coupang.com"}
            or not re.fullmatch(r"/vp/products/[0-9]+/?", parsed.path)):
        return None
    options = {key: value for key, value in parse_qsl(parsed.query)
               if key in {"itemId", "vendorItemId"} and re.fullmatch(r"[0-9]+", value)}
    return "https://www.coupang.com" + parsed.path.rstrip("/") + ("?" + urlencode(options) if options else "")


def resolve_product_url(outbound, *, user_agent):
    """원본 딜이 지정한 이동 주소에서 쿠팡 상세 주소를 확인한다."""
    if not isinstance(outbound, str) or not outbound.strip():
        return None
    try:
        url = urljoin("https://www.algumon.com/", outbound.strip())
    except ValueError:
        return None
    redirects = {"www.algumon.com", "algumon.com", "link.coupang.com", "coupa.ng"}
    for _ in range(5):
        exact = product_url(url)
        if exact:
            return exact
        try:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.netloc not in redirects:
                return None
            with requests.get(url, allow_redirects=False, stream=True, timeout=6,
                              headers={"User-Agent": user_agent}) as response:
                location = response.headers.get("Location")
                if not response.is_redirect or not location:
                    return None
                url = urljoin(url, location)
        except (requests.RequestException, ValueError):
            return None
    return product_url(url)


def browser_link(url):
    """이미 열려 있는 크롬에서 간편 링크를 만든다."""
    script = Path(__file__).with_name("partners.cjs")
    log = logging.getLogger(__name__)
    if os.environ.get("COUPANG_LINK_EXTENSION", "").strip().lower() == "true":
        from coupang_link_bridge import ShortLinkError, request_link

        try:
            return request_link(url)
        except ShortLinkError as error:
            code = error.code if re.fullmatch(r"[a-z_]{1,30}", error.code) else "unknown"
            log.warning("파트너스 확장 발급 실패(%s). 일반 검색 링크 사용", code)
            return None
        except OSError:
            log.warning("파트너스 브리지 실행 실패. 일반 검색 링크 사용")
            return None
    channel = script.parent / "data" / "partners.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(30)
        try:
            client.connect(str(channel))
        except (FileNotFoundError, ConnectionRefusedError):
            pass
        except OSError:
            log.warning("파트너스 연결 확인 실패. 일반 검색 링크 사용")
            return None
        else:
            try:
                client.sendall((url + "\n").encode("utf-8"))
                with client.makefile("rb") as reply:
                    link = reply.readline(512).decode("ascii").strip()
                return link if SHORT_LINK.fullmatch(link) else None
            except (OSError, UnicodeError):
                log.warning("파트너스 연결 응답 실패. 일반 검색 링크 사용")
                return None
    try:
        result = subprocess.run(
            ["/opt/homebrew/bin/node", str(script), url],
            capture_output=True, text=True, timeout=65, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        log.warning("쿠팡 파트너스 링크 도구 실행 실패. 일반 검색 링크 사용")
        return None
    if result.returncode != 0:
        reason = {
            "cdp-unavailable": "크롬 CDP 연결 불가",
            "cdp-address-denied": "macOS가 크롬 CDP 주소 파일 읽기를 차단",
            "partners-tab-unavailable": "열린 파트너스 탭 없음",
            "partners-page-unavailable": "간편 링크 페이지 열기 실패",
        }.get(result.stderr.strip(), "간편 링크 생성 실패")
        log.warning("쿠팡 파트너스 %s. 일반 검색 링크 사용", reason)
        return None
    return result.stdout.strip()


def has_short_link(comment):
    return any(SHORT_LINK.fullmatch(line.strip()) for line in comment.splitlines())


def first_comment(kw, partners, destination=None):
    url = coupang_search_url(kw)
    if not partners:
        return f"쿠팡 검색 링크\n{url}"
    exact = product_url(destination)
    # 알구몬은 커뮤니티 글로 넘겨서 상세 주소가 대부분 없다 → 검색 주소라도 파트너스로 바꾼다
    link = browser_link(exact or url)
    if link and SHORT_LINK.fullmatch(link):
        return f"쿠팡에서 보기\n{link}\n\n{FTC_TEXT}"
    return exact or url
