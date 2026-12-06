"""Threads 공식 API 발행.

앱 ID·시크릿은 ~/.config/hotdeal-radar/app.json, 토큰은 macOS 키체인(credential_store.py)에 둔다.
"""
import datetime as dt
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from partners import FTC_TEXT, coupang_search_url, first_comment, has_short_link, product_url
from units import DUP_DAYS, dup_check  # noqa: E402

from credential_store import load_config, store_config  # noqa: E402

API = "https://graph.threads.net"
KST = ZoneInfo("Asia/Seoul")
APP = Path.home() / ".config/hotdeal-radar/app.json"
CONFIG = Path.home() / ".config/hotdeal-radar/threads.json"
REDIRECT = os.environ.get("THREADS_REDIRECT_URI", "")  # 메타 앱에 등록한 콜백 주소(경로에 threads-callback 포함)
SCOPES = "threads_basic,threads_content_publish,threads_manage_replies"
TIMEOUT = 30
log = logging.getLogger("radar")


def _req(method, path, **params):
    r = requests.request(method, API + path, params=params, timeout=TIMEOUT)
    if r.status_code >= 300:
        # 토큰이 섞여 나오지 않게 오류 본문만 짧게
        raise RuntimeError(f"Threads API {r.status_code}: {r.text[:200]}")
    return r.json()


# ---------- 로그인 ----------
def login(wait_min=15):
    if not REDIRECT:
        raise SystemExit("THREADS_REDIRECT_URI를 .env에 넣으세요")
    app = load_config(APP)
    url = "https://threads.net/oauth/authorize?" + urllib.parse.urlencode(
        {"client_id": app["app_id"], "redirect_uri": REDIRECT, "scope": SCOPES, "response_type": "code"}, safe=",")
    before = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
    subprocess.run(["open", url], check=True)
    print("브라우저에서 게시할 계정으로 로그인·승인한 뒤, 이동한 페이지 주소를 복사하세요.", flush=True)
    code, end = None, time.time() + wait_min * 60
    while time.time() < end and not code:  # 클립보드에 승인 주소가 들어오길 기다린다(내용은 출력 안 함)
        time.sleep(2)
        clip = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout.strip()
        if clip != before and "threads-callback" in clip and "code=" in clip:
            code = urllib.parse.parse_qs(urllib.parse.urlsplit(clip.removesuffix("#_")).query).get("code", [""])[0]
    if not code:
        raise SystemExit("승인 주소를 못 받음(시간 초과)")
    subprocess.run(["pbcopy"], input="", text=True)  # 일회용 코드라도 클립보드에 남기지 않는다

    short = requests.post(API + "/oauth/access_token", data={
        "client_id": app["app_id"], "client_secret": app["app_secret"], "grant_type": "authorization_code",
        "redirect_uri": REDIRECT, "code": code}, timeout=TIMEOUT)
    if short.status_code >= 300:
        raise SystemExit(f"승인 코드 교환 실패 {short.status_code}: {short.text[:200]}")
    short = short.json()
    long = _req("GET", "/access_token", grant_type="th_exchange_token",
                client_secret=app["app_secret"], access_token=short["access_token"])
    me = _req("GET", "/v1.0/me", fields="id,username", access_token=long["access_token"])

    expected = os.environ.get("THREADS_USERNAME", "").strip().lstrip("@")
    if expected and me.get("username") != expected:
        raise SystemExit(f"@{me.get('username')}로 승인됨, 기대한 계정은 @{expected} → 저장 안 함")

    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    store_config(CONFIG, {
        "access_token": long["access_token"], "user_id": str(me["id"]), "username": me.get("username"),
        "expires_at": (dt.datetime.now(KST) + dt.timedelta(seconds=int(long["expires_in"]))).isoformat()})
    os.chmod(CONFIG, 0o600)
    print(f"저장 완료: @{me.get('username')} (만료 {int(long['expires_in']) // 86400}일 뒤)")


# ---------- 세션 ----------
def session():
    """저장된 토큰 확인·필요하면 갱신. (config, username)"""
    if not CONFIG.exists():
        raise RuntimeError("스레드 로그인 정보 없음: radar.py --login-threads 먼저")
    cfg = load_config(CONFIG)
    now = dt.datetime.now(KST)
    expires = dt.datetime.fromisoformat(cfg["expires_at"])
    if expires <= now:
        raise RuntimeError("스레드 토큰 만료: --login-threads 다시")
    if expires - now < dt.timedelta(days=7):
        data = _req("GET", "/refresh_access_token", grant_type="th_refresh_token", access_token=cfg["access_token"])
        cfg["access_token"] = data["access_token"]
        cfg["expires_at"] = (now + dt.timedelta(seconds=int(data["expires_in"]))).isoformat()
        store_config(CONFIG, cfg)
        log.info("스레드 토큰 갱신")
    me = _req("GET", "/v1.0/me", fields="id,username", access_token=cfg["access_token"])
    if str(me["id"]) != str(cfg["user_id"]):
        raise RuntimeError("저장된 계정과 토큰 계정이 다름")
    expected = os.environ.get("THREADS_USERNAME", "").strip().lstrip("@")
    if expected and me.get("username") != expected:
        raise RuntimeError(f"토큰 계정 @{me.get('username')} ≠ 설정 @{expected}")
    return cfg, me.get("username")


def _publish(cfg, text, reply_to=None, image_url=None):
    params = {"media_type": "IMAGE" if image_url else "TEXT", "text": text, "access_token": cfg["access_token"]}
    if image_url:
        params["image_url"] = image_url
    if reply_to:
        params["reply_to_id"] = reply_to
    container = _req("POST", "/v1.0/me/threads", **params)["id"]
    time.sleep(30 if image_url else 5)  # 메타 권장: 컨테이너 처리 대기
    return _req("POST", "/v1.0/me/threads_publish", creation_id=container, access_token=cfg["access_token"])["id"]


# ---------- 카드 이미지 공개 주소(Cloudflare Pages) ----------
WRANGLER = Path(shutil.which("wrangler") or "wrangler")


def card_url(image_path):
    project = os.environ.get("CF_PAGES_PROJECT", "").strip()
    if not project:
        return None
    p = Path(image_path)
    return f"https://{project}.pages.dev/{p.parent.name}/{p.name}"


def host_card(root, image_path):
    """카드 한 장만 담은 사이트를 Pages에 배포하고 주소가 열릴 때까지 확인. 실패하면 예외.
    스레드가 게시할 때 사진을 받아 가므로 지난 카드는 남겨 둘 필요 없다."""
    url = card_url(image_path)
    site = root / "output" / "_site"
    shutil.rmtree(site, ignore_errors=True)
    dest = site / Path(image_path).parent.name
    dest.mkdir(parents=True)
    shutil.copy(image_path, dest / Path(image_path).name)
    env = os.environ  # wrangler가 CLOUDFLARE_API_TOKEN·CLOUDFLARE_ACCOUNT_ID를 환경변수에서 읽는다
    r = subprocess.run([str(WRANGLER), "pages", "deploy", str(site), "--project-name",
                        os.environ["CF_PAGES_PROJECT"], "--branch", "main", "--commit-dirty=true"],
                       env=env, capture_output=True, text=True, timeout=180)
    if r.returncode:
        raise RuntimeError(f"카드 배포 실패: {(r.stderr or r.stdout).strip().splitlines()[-1:]}")
    for _ in range(12):  # 배포 직후엔 잠깐 404일 수 있다
        h = requests.head(url, timeout=TIMEOUT)
        if h.status_code == 200 and h.headers.get("content-type", "").startswith("image/"):
            return url
        time.sleep(5)
    raise RuntimeError(f"카드 주소가 열리지 않음: {url}")


def _is_bad_link(err):
    return "4279047" in str(err)  # 스레드가 링크 미리보기를 못 만들어 거부(쿠팡이 메타 수집기를 막는 듯)


def post_reply(cfg, parent_id, text, keyword, wait=5, retries=2, gap=3, destination=None):
    """첫 댓글. 본문 발행 뒤 wait초 기다렸다가 답글로 단다.
    일시 오류는 gap초 간격으로 retries번 더. 링크 거부면 일반 검색 링크 또는 https://를 뺀 주소를 거쳐 검색 안내로 대체한다.
    (답글 ID, 실제로 단 문구) — 다 실패하면 예외."""
    variants = [text]
    if has_short_link(text):
        variants.append(product_url(destination) or coupang_search_url(keyword))
    elif "https://" in text:
        variants.append(text.replace("https://", ""))
    variants.append(f"쿠팡에서 '{keyword}' 검색하면 나옴")
    time.sleep(wait)
    last = None
    for v_i, body in enumerate(variants, 1):
        for attempt in range(1 + retries):
            try:
                rid = _publish(cfg, body, reply_to=parent_id)
                log.info("첫 댓글 성공(%d번째 문구, %d번째 시도) → %s", v_i, attempt + 1, rid)
                return rid, body
            except Exception as e:
                last = e
                log.warning("첫 댓글 실패(%d번째 문구, %d번째 시도): %s", v_i, attempt + 1, str(e)[:300])
                if _is_bad_link(e):
                    break  # 같은 링크로 다시 해도 안 됨 → 다음 문구
                time.sleep(gap)
    raise RuntimeError(f"첫 댓글 전부 실패: {last}")


# ---------- 발행 단계 ----------
def _db(root):
    con = sqlite3.connect(root / "data" / "seen.db")
    con.execute("CREATE TABLE IF NOT EXISTS threads_posts (post_id TEXT PRIMARY KEY, status TEXT, "
                "threads_id TEXT, reply_id TEXT, posted_at TEXT, note TEXT)")
    return con


def pick_candidate(root, con, max_age_h, exclude=()):
    """아직 안 올린 초안 중 priority_score가 가장 높은 것(max_age_h 이내)."""
    now = dt.datetime.now(KST)
    done = {r[0] for r in con.execute("SELECT post_id FROM threads_posts")} | set(exclude)
    best = None
    for day in (now, now - dt.timedelta(days=1)):  # _dryrun 폴더는 보지 않는다
        for f in (root / "output" / day.strftime("%Y%m%d")).glob("algumon_*.json"):
            p = json.loads(f.read_text(encoding="utf-8"))
            created = dt.datetime.fromisoformat(p["created_at"])
            if p["post_id"] in done or now - created > dt.timedelta(hours=max_age_h):
                continue
            key = (p.get("priority_score", 0), created)  # 점수 높은 것 먼저, 같으면 최근 것
            if not best or key > (best.get("priority_score", 0), dt.datetime.fromisoformat(best["created_at"])):
                best = p
    return best


def posted_history(root, con, days=DUP_DAYS):
    """최근 days일 실제 발행 [(제목, 가격, 발행 시각, post_id)]. 제목·가격은 output 초안 JSON에서."""
    since = (dt.datetime.now(KST) - dt.timedelta(days=days)).isoformat(timespec="seconds")
    out = []
    for pid, at in con.execute("SELECT post_id, posted_at FROM threads_posts WHERE status='posted' AND posted_at >= ?",
                               (since,)):
        f = next((root / "output").glob(f"[0-9]*/{pid}.json"), None)
        p = json.loads(f.read_text(encoding="utf-8")) if f else {}
        out.append((p.get("title") or "", p.get("price"), at, pid))
    return out


def drop_line(text, prev_price, price, prev_at, now, seed=None):
    """7일 안 다시 올릴 때 직전 글 대비 하락을 둘째 줄 앞에 한 구절로 넣는다(이모지 없이 음슴체)."""
    import random
    d = prev_price - price
    when = "지난번" if now - dt.datetime.fromisoformat(prev_at) < dt.timedelta(days=2) else "며칠 전"
    phrase = random.Random(seed).choice([f"{when}보다 {d:,}원 더 내려감", f"{when} 올린 가격보다 {d:,}원 더 떨어짐",
                                         f"{when} {prev_price:,}원이었는데 {d:,}원 더 빠짐"])
    lines = text.split("\n", 1)
    return lines[0] + "\n" + (f"{phrase}. {lines[1]}" if len(lines) > 1 and lines[1] else phrase)


def check_post(p, partners):
    """게시 직전 안전 점검. 문제 있으면 사유 문자열."""
    if "http" in p["thread_text"]:
        return "본문에 링크가 있음"
    c = p.get("first_comment") or ""
    if not partners and ("link.coupang.com" in c or "파트너스" in c or "수수료" in c):
        return "워밍업 중인데 첫 댓글에 쿠파스 링크·대가성 문구"
    if has_short_link(c) and FTC_TEXT not in c:
        return "첫 댓글에 파트너스 대가성 문구 없음"
    if not Path(p["image_path"]).exists():
        return "카드 이미지 없음"
    return None


def publish_step(root, dry_run, partners, quiet):
    if os.environ.get("ENABLE_THREADS_POST", "false").lower() != "true":
        log.info("스레드 발행 꺼짐(ENABLE_THREADS_POST)")
        return None
    if quiet:
        log.info("야간이라 스레드 발행 안 함")
        return None
    con = _db(root)
    try:
        now = dt.datetime.now(KST)
        rows = [dt.datetime.fromisoformat(r[0]) for r in
                con.execute("SELECT posted_at FROM threads_posts WHERE status!='dry' AND posted_at IS NOT NULL")]
        gap = int(os.environ.get("THREADS_MIN_INTERVAL_MIN", "180"))
        limit = int(os.environ.get("THREADS_DAILY_LIMIT", "4"))
        today = [t for t in rows if t.date() == now.date()]
        if rows and now - max(rows) < dt.timedelta(minutes=gap):
            log.info("스레드 간격 %d분 안 지남", gap)
            return None
        if len(today) >= limit:
            log.info("오늘 스레드 %d건 채움", limit)
            return None
        history, passed = posted_history(root, con), []
        while True:  # 7일 안 비슷한 상품이 올라갔고 더 안 싸졌으면 건너뛰고 다음 후보
            p = pick_candidate(root, con, int(os.environ.get("THREADS_MAX_AGE_H", "6")), passed)
            if not p:
                log.info("스레드에 올릴 새 초안 없음")
                return None
            kind, prev = dup_check(p.get("title") or "", p.get("price"), history)
            if kind != "skip":
                break
            note = f"비슷한 상품 {DUP_DAYS}일 안에 발행: {prev[3]} {prev[1] or '?'}원 → {p.get('price')}원"
            log.info("스레드 건너뜀 %s: %s", p["post_id"], note)
            passed.append(p["post_id"])
            if not dry_run:
                con.execute("INSERT OR REPLACE INTO threads_posts VALUES (?,?,?,?,?,?)",
                            (p["post_id"], "skipped", None, None, None, note))
                con.commit()
        drop_note = None
        if kind == "drop":
            p["thread_text"] = drop_line(p["thread_text"], prev[1], p["price"], prev[2], now, p["post_id"])
            drop_note = f"가격 하락 재발행: {prev[3]} {prev[1]:,}원 → {p['price']:,}원"
            log.info("%s %s", p["post_id"], drop_note)
        p["thread_text"] = p["thread_text"].replace("주소는 첫 댓글", "링크는 첫 댓글")
        keyword = p.get("coupang_search_keyword") or p.get("search_keyword") or p.get("title") or ""
        comment = p.get("first_comment") or ""
        if partners:
            exact_url = product_url(p.get("coupang_product_url"))
            if has_short_link(comment):  # 초안 때 받은 단축링크는 상세 주소가 없어도 그대로 쓴다
                if FTC_TEXT not in comment:
                    p["first_comment"] = f"{comment.rstrip()}\n\n{FTC_TEXT}"
            else:
                p["first_comment"] = first_comment(keyword, partners=True, destination=exact_url)
        bad = check_post(p, partners)
        if bad:
            if not dry_run:
                con.execute("INSERT OR REPLACE INTO threads_posts VALUES (?,?,?,?,?,?)",
                            (p["post_id"], "blocked", None, None, None, bad))
                con.commit()
            log.error("스레드 게시 막음 %s: %s", p["post_id"], bad)
            return None
        image_url = card_url(p["image_path"])
        if dry_run:
            username = os.environ.get("THREADS_USERNAME", "").lstrip("@")
            log.info("[dry-run] @%s 에 올릴 글 %s (%s, 이미지 %s)\n%s\n[첫 댓글]\n%s", username, p["post_id"],
                     "IMAGE" if image_url else "TEXT", image_url or "없음(CF_PAGES_PROJECT 미설정)",
                     p["thread_text"], p["first_comment"])
            return p
        cfg, username = session()
        if image_url:  # 실패하면 여기서 멈추고 다음 바퀴에 다시(아직 pending 기록 전)
            image_url = host_card(root, p["image_path"])
        # 중복 게시를 막으려고 먼저 pending으로 적는다. 실패하면 pending으로 남아 자동 재시도 안 함
        con.execute("INSERT OR REPLACE INTO threads_posts VALUES (?,?,?,?,?,?)",
                    (p["post_id"], "pending", None, None, now.isoformat(timespec="seconds"), None))
        con.commit()
        tid = _publish(cfg, p["thread_text"], image_url=image_url)
        con.execute("UPDATE threads_posts SET status='posted', threads_id=?, note=? WHERE post_id=?",
                    (tid, drop_note, p["post_id"]))
        con.commit()
        log.info("스레드 게시 %s → %s", p["post_id"], tid)
        if p.get("first_comment"):
            try:
                rid, used = post_reply(cfg, tid, p["first_comment"], keyword, destination=p.get("coupang_product_url"))
                con.execute("UPDATE threads_posts SET reply_id=?, note=COALESCE(?, note) WHERE post_id=?",
                            (rid, None if used == p["first_comment"] else f"첫 댓글 대체 문구: {used}"[:300], p["post_id"]))
                con.commit()
            except Exception as e:
                con.execute("UPDATE threads_posts SET note=COALESCE(note || ' / ', '') || ? WHERE post_id=?", (f"첫 댓글 실패: {e}"[:600], p["post_id"]))
                con.commit()
                log.error("첫 댓글 최종 실패 %s: %s", p["post_id"], e)
        return p
    finally:
        con.close()
