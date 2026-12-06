#!/usr/bin/env python3
"""
coupang_link_bridge.py — 레이더 ↔ 크롬 확장 사이 로컬 작업 큐 (표준 라이브러리만 사용)

  레이더  ──make_short_link(url)──▶  브리지(127.0.0.1:8765)  ◀──롱폴링──  크롬 확장
          ◀────── 단축링크 ────────                          ── 결과 ──▶

명령
  python3 coupang_link_bridge.py serve                 브리지 서버 실행 (launchd 로 상주)
  python3 coupang_link_bridge.py token                 확장 팝업에 넣을 토큰 출력
  python3 coupang_link_bridge.py health                확장 연결 상태 확인
  python3 coupang_link_bridge.py link <상품URL>        단축링크 1건 발급 (테스트용)
  python3 coupang_link_bridge.py locktest <상품URL>    잠금 상태 검증용 — 발급 결과와 화면 잠금 여부를 로그에 기록

레이더에서 쓰기
  from coupang_link_bridge import make_short_link, ShortLinkError
  try:
      short = make_short_link("https://www.coupang.com/vp/products/...")
  except ShortLinkError as e:
      ...  # e.code: no_template / not_logged_in / extension_offline / timeout ...  → 댓글 달지 말고 알림
"""
from __future__ import annotations

import argparse
import re
import datetime as dt
import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOME = Path(os.environ.get("CPLB_HOME", Path.home() / ".coupang_link_bridge"))
DEFAULT_PORT = int(os.environ.get("CPLB_PORT", "8765"))
JOB_TTL_SEC = 600          # 이 시간 안에 확장이 가져가지 않으면 만료
TAKEN_RETRY_SEC = 120      # 가져간 뒤 결과가 없으면 다시 대기열로
EXT_OFFLINE_SEC = 90       # 확장이 이 시간 넘게 안 오면 오프라인으로 판단


# ─────────────────────────────────────────────────────────────
# 토큰
# ─────────────────────────────────────────────────────────────
def load_token() -> str:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = HOME / "token"
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(24))
    return p.read_text(encoding="utf-8").strip()


# ─────────────────────────────────────────────────────────────
# 작업 큐
# ─────────────────────────────────────────────────────────────
class JobQueue:
    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.jobs: dict[str, dict] = {}
        self.pending: list[str] = []
        self.ext_last_seen: float | None = None
        self.ext_state: str | None = None

    def _housekeep(self) -> None:
        now = time.time()
        for jid, job in list(self.jobs.items()):
            if job["status"] == "pending" and now - job["created"] > JOB_TTL_SEC:
                job.update(status="done", result={"ok": False, "error": "expired",
                                                  "message": "확장이 작업을 가져가지 않았습니다"})
                if jid in self.pending:
                    self.pending.remove(jid)
            elif job["status"] == "taken" and now - job["taken_at"] > TAKEN_RETRY_SEC:
                job["status"] = "pending"
                self.pending.append(jid)
            elif job["status"] == "done" and now - job["created"] > 3600:
                del self.jobs[jid]

    def add(self, url: str) -> dict:
        with self.cond:
            self._housekeep()
            jid = uuid.uuid4().hex[:12]
            job = {"id": jid, "url": url, "status": "pending", "created": time.time(),
                   "taken_at": None, "result": None}
            self.jobs[jid] = job
            self.pending.append(jid)
            self.cond.notify_all()
            return job

    def next(self, wait: float, ext_state: str | None) -> dict | None:
        with self.cond:
            self.ext_last_seen = time.time()
            if ext_state:
                self.ext_state = ext_state
            self._housekeep()
            end = time.time() + max(0.0, min(wait, 30.0))
            while not self.pending:
                left = end - time.time()
                if left <= 0:
                    return None
                self.cond.wait(left)
                self.ext_last_seen = time.time()
                self._housekeep()
            jid = self.pending.pop(0)
            job = self.jobs[jid]
            job.update(status="taken", taken_at=time.time())
            return {"id": jid, "url": job["url"]}

    def set_result(self, jid: str, result: dict) -> bool:
        with self.cond:
            job = self.jobs.get(jid)
            if not job:
                return False
            job.update(status="done", result=result)
            self.cond.notify_all()
            return True

    def get(self, jid: str) -> dict | None:
        with self.cond:
            self._housekeep()
            job = self.jobs.get(jid)
            return dict(job) if job else None

    def health(self) -> dict:
        with self.cond:
            ago = None if self.ext_last_seen is None else round(time.time() - self.ext_last_seen, 1)
            return {
                "extension_last_seen_sec": ago,
                "extension_online": ago is not None and ago < EXT_OFFLINE_SEC,
                "extension_state": self.ext_state,
                "pending": len(self.pending),
            }


# ─────────────────────────────────────────────────────────────
# HTTP 서버
# ─────────────────────────────────────────────────────────────
def make_handler(queue: JobQueue, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "cplb/0.1"

        def log_message(self, fmt, *args):  # 롱폴링 로그가 너무 많아 조용히
            if os.environ.get("CPLB_VERBOSE"):
                super().log_message(fmt, *args)

        def _send(self, code: int, obj=None) -> None:
            body = b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _auth(self) -> bool:
            if secrets.compare_digest(self.headers.get("X-Bridge-Token", ""), token):
                return True
            self._send(401, {"error": "bad_token"})
            return False

        def _json(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return {}

        def do_GET(self):
            if not self._auth():
                return
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/health":
                return self._send(200, queue.health())
            if u.path == "/jobs/next":
                wait = float((q.get("wait") or ["0"])[0] or 0)
                job = queue.next(wait, (q.get("ext") or [None])[0])
                return self._send(200, job) if job else self._send(204)
            if u.path.startswith("/jobs/"):
                job = queue.get(u.path.split("/")[2])
                return self._send(200, job) if job else self._send(404, {"error": "not_found"})
            self._send(404, {"error": "not_found"})

        def do_POST(self):
            if not self._auth():
                return
            u = urlparse(self.path)
            data = self._json()
            if u.path == "/jobs":
                url = str(data.get("url") or "").strip()
                parsed = urlparse(url)
                if (parsed.scheme != "https" or parsed.netloc != "www.coupang.com"
                    or not re.fullmatch(r"/(?:np/search|vp/products/\d+)", parsed.path)):
                    return self._send(400, {"error": "bad_url"})
                job = queue.add(url)
                return self._send(200, {"id": job["id"]})
            parts = u.path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "result":
                ok = queue.set_result(parts[1], data)
                return self._send(200, {"ok": True}) if ok else self._send(404, {"error": "not_found"})
            self._send(404, {"error": "not_found"})

    return Handler


def serve(port: int) -> None:
    token = load_token()
    queue = JobQueue()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(queue, token))
    httpd.daemon_threads = True
    print(f"[cplb] 127.0.0.1:{port} 대기 중 (토큰 파일: {HOME / 'token'})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


# ─────────────────────────────────────────────────────────────
# 클라이언트 (레이더에서 import 해서 사용)
# ─────────────────────────────────────────────────────────────
class ShortLinkError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


def _call(method: str, path: str, body: dict | None = None, *, port: int, token: str, timeout: float = 10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data, method=method,
        headers={"Content-Type": "application/json", "X-Bridge-Token": token},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raise ShortLinkError("bridge_http", f"HTTP {e.code}") from None
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise ShortLinkError("bridge_offline", f"브리지 서버에 연결할 수 없습니다 ({e})") from None


def health(port: int = DEFAULT_PORT, token: str | None = None) -> dict:
    return _call("GET", "/health", port=port, token=token or load_token())


def make_short_link(product_url: str, *, timeout: float = 90, port: int = DEFAULT_PORT,
                    token: str | None = None, require_online: bool = True) -> str:
    """상품 URL → 단축링크. 실패하면 ShortLinkError(code) 를 던진다."""
    token = token or load_token()
    if require_online:
        h = health(port, token)
        if not h.get("extension_online"):
            raise ShortLinkError("extension_offline",
                                 f"확장이 {h.get('extension_last_seen_sec')}초 전 마지막 접속 — 크롬이 꺼졌거나 잠자기 상태")
        if h.get("extension_state") == "no_template":
            raise ShortLinkError("no_template", "확장에 학습된 요청이 없습니다")
    jid = _call("POST", "/jobs", {"url": product_url}, port=port, token=token)["id"]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        job = _call("GET", f"/jobs/{jid}", port=port, token=token)
        if job and job.get("status") == "done":
            res = job.get("result") or {}
            if res.get("ok") and res.get("shortUrl"):
                return res["shortUrl"]
            raise ShortLinkError(res.get("error") or "error", res.get("message") or "")
        time.sleep(1)
    raise ShortLinkError("timeout", f"{timeout:.0f}초 안에 결과가 오지 않았습니다")


def request_link(url: str, *, port: int = DEFAULT_PORT, timeout: float = 90) -> str:
    """새 링크가 감지되지 않은 경우에만 같은 주소로 한 번 다시 요청한다."""
    token = load_token()
    with ThreadingHTTPServer(("127.0.0.1", port), make_handler(JobQueue(), token)) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + timeout
            try:
                return make_short_link(url, timeout=timeout, port=server.server_port,
                                       token=token, require_online=False)
            except ShortLinkError as error:
                remaining = deadline - time.monotonic()
                if error.code != "no_short_link" or remaining <= 0:
                    raise
                logging.getLogger(__name__).info("새 단축링크 미감지. 같은 주소로 한 번 재시도")
            return make_short_link(url, timeout=remaining, port=server.server_port,
                                   token=token, require_online=False)
        finally:
            server.shutdown()
            worker.join()


# ─────────────────────────────────────────────────────────────
# 잠금 상태 검증
# ─────────────────────────────────────────────────────────────
def screen_locked() -> bool | None:
    """macOS 에서 화면 잠금 여부 (ioreg 의 IOConsoleLocked). 판별 불가면 None."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(["ioreg", "-n", "Root", "-d1"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return None
    for line in out.splitlines():
        if '"IOConsoleLocked"' in line:
            return line.rstrip().endswith("Yes")
    return None


def locktest(url: str, delay: float, log_path: Path, timeout: float, port: int = DEFAULT_PORT) -> int:
    if delay > 0:
        print(f"[locktest] {delay:.0f}초 뒤 실행합니다. 지금 화면을 잠그세요.", flush=True)
        time.sleep(delay)
    started = time.time()
    rec = {"time": dt.datetime.now().isoformat(timespec="seconds"), "url": url,
           "screen_locked": screen_locked()}
    try:
        rec.update(ok=True, short=make_short_link(url, timeout=timeout, port=port))
    except ShortLinkError as e:
        rec.update(ok=False, error=e.code, message=e.message)
    rec["elapsed_sec"] = round(time.time() - started, 1)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False), flush=True)
    return 0 if rec["ok"] else 1


# ─────────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description="쿠팡 파트너스 링크 브리지")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="브리지 서버 실행")
    sub.add_parser("prepare", help="로컬 연결 파일 준비")
    sub.add_parser("health", help="확장 연결 상태")
    p = sub.add_parser("link", help="단축링크 1건 발급")
    p.add_argument("url")
    p.add_argument("--timeout", type=float, default=90)
    p = sub.add_parser("locktest", help="잠금 상태 검증")
    p.add_argument("url")
    p.add_argument("--delay", type=float, default=0, help="실행 전 대기(초) — 그동안 화면 잠금")
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--log", type=Path, default=HOME / "locktest.jsonl")
    a = ap.parse_args()

    if a.cmd == "serve":
        serve(a.port)
        return 0
    if a.cmd == "prepare":
        load_token()
        print(HOME / "token")
        return 0
    try:
        if a.cmd == "health":
            print(json.dumps(health(a.port), ensure_ascii=False, indent=2))
            return 0
        if a.cmd == "link":
            print(make_short_link(a.url, timeout=a.timeout, port=a.port))
            return 0
        if a.cmd == "locktest":
            return locktest(a.url, a.delay, a.log, a.timeout, a.port)
    except ShortLinkError as e:
        print(f"실패 — {e.code}: {e.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
