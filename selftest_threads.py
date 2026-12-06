"""threads.py 발행 단계 자체 점검(네트워크·실제 게시 없음): python selftest_threads.py"""
import datetime as dt
import json
import os
import tempfile
from pathlib import Path

import threads
from partners import FTC_TEXT

KST = threads.KST
now = dt.datetime.now(KST)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "data").mkdir()
    day = root / "output" / now.strftime("%Y%m%d")
    day.mkdir(parents=True)
    (root / "output" / "_dryrun" / now.strftime("%Y%m%d")).mkdir(parents=True)

    def post(pid, hours_ago, comment="쿠팡 검색 링크예요\nhttps://www.coupang.com/np/search?q=x", text="본문", score=0):
        img = day / f"{pid}.jpg"
        img.write_bytes(b"x")
        p = {"post_id": pid, "thread_text": text, "first_comment": comment, "image_path": str(img),
             "created_at": (now - dt.timedelta(hours=hours_ago)).isoformat(timespec="seconds"), "priority_score": score}
        (day / f"{pid}.json").write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
        return p

    post("algumon_1", 1, score=0.9)
    post("algumon_2", 0.5, score=0.3)
    post("algumon_old", 8)
    (root / "output" / "_dryrun" / now.strftime("%Y%m%d") / "algumon_9.json").write_text("{}")  # 무시돼야 함

    con = threads._db(root)
    assert threads.pick_candidate(root, con, 6)["post_id"] == "algumon_1"  # 점수 높은 것, 6시간 넘은 건 제외
    con.execute("INSERT INTO threads_posts VALUES ('algumon_1','posted','t',NULL,?,NULL)", (now.isoformat(),))
    con.commit()
    assert threads.pick_candidate(root, con, 6)["post_id"] == "algumon_2"

    # 게시 직전 점검
    ok = post("algumon_ok", 0)
    assert threads.check_post(ok, partners=False) is None
    assert threads.check_post(post("a", 0, text="여기 http://x"), False) == "본문에 링크가 있음"
    bad = post("b", 0, comment="https://link.coupang.com/a/x\n이 포스팅은 쿠팡 파트너스 활동의 일환으로")
    assert "워밍업" in threads.check_post(bad, False)
    assert "대가성 문구 없음" in threads.check_post(bad, True)
    bad["first_comment"] = f"https://link.coupang.com/a/x\n\n{FTC_TEXT}"
    assert threads.check_post(bad, True) is None

    # 간격·하루 한도: 방금 올린 게 있으면 건너뜀(세션 확인 전에 멈춰야 함)
    os.environ.update(ENABLE_THREADS_POST="true", THREADS_MIN_INTERVAL_MIN="60", THREADS_DAILY_LIMIT="6")
    assert threads.publish_step(root, dry_run=True, partners=False, quiet=False) is None
    assert threads.publish_step(root, dry_run=True, partners=False, quiet=True) is None
    os.environ["ENABLE_THREADS_POST"] = "false"
    assert threads.publish_step(root, dry_run=True, partners=False, quiet=False) is None
    con.close()

# 첫 댓글: 링크 거부 → https 뺀 주소 → 검색 안내 순서, 일시 오류는 재시도
calls = []
def fake(cfg, body, reply_to=None, image_url=None):
    calls.append(body)
    if "http" in body or "coupang.com" in body:
        raise RuntimeError('Threads API 400: {"error_subcode":4279047}')
    return "r1"
orig = threads._publish
threads._publish = fake
rid, used = threads.post_reply({}, "p", "쿠팡 검색 링크\nhttps://www.coupang.com/np/search?q=x", "쿡테크", wait=0, gap=0)
assert rid == "r1" and used == "쿠팡에서 '쿡테크' 검색하면 나옴" and len(calls) == 3, calls
rid, used = threads.post_reply({}, "p", f"https://link.coupang.com/a/x\n\n{FTC_TEXT}", "쿡테크", wait=0, gap=0)
assert rid == "r1" and used == "쿠팡에서 '쿡테크' 검색하면 나옴", used
assert calls[-2] == threads.coupang_search_url("쿡테크")
n = {"i": 0}
def flaky(cfg, body, reply_to=None, image_url=None):
    n["i"] += 1
    if n["i"] < 3:
        raise RuntimeError("Threads API 500: temporary")
    return "r2"
threads._publish = flaky
assert threads.post_reply({}, "p", "쿠팡 검색 링크\nhttps://x", "k", wait=0, gap=0) == ("r2", "쿠팡 검색 링크\nhttps://x")
threads._publish = orig

# 7일 안 비슷한 상품: 같은 값이면 건너뛰고(다음 후보로), 더 싸면 하락 문구를 넣어 올린다
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "data").mkdir()
    day = root / "output" / now.strftime("%Y%m%d")
    day.mkdir(parents=True)
    def mk(pid, title, price, text="14,590원에 믈레코비타 아이러브밀크 1L 12개\n개당 1,216원꼴. 배송비 없음", score=0):
        img = day / f"{pid}.jpg"
        img.write_bytes(b"x")
        p = {"post_id": pid, "title": title, "price": price, "thread_text": text, "first_comment": "c",
             "image_path": str(img), "created_at": now.isoformat(timespec="seconds"), "priority_score": score}
        (day / f"{pid}.json").write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
    mk("algumon_old", "믈레코비타 멸균우유 1L, 12개입", 15660)
    mk("algumon_same", "믈레코비타 멸균우유 1L 12입 박스", 15660, score=0.9)
    mk("algumon_cheap", "믈레코비타 아이러브밀크 1.5% 저지방 멸균우유, 1L, 12개", 14590, score=0.5)
    con = threads._db(root)
    con.execute("INSERT INTO threads_posts VALUES ('algumon_old','posted','t',NULL,?,NULL)",
                ((now - dt.timedelta(hours=10)).isoformat(),))
    con.commit()
    con.close()
    os.environ.update(ENABLE_THREADS_POST="true", THREADS_MIN_INTERVAL_MIN="60", THREADS_DAILY_LIMIT="6")
    s_orig, c_orig = threads.session, threads.card_url
    threads.session, threads.card_url = (lambda: ({}, "test")), (lambda path: None)
    got = threads.publish_step(root, dry_run=True, partners=False, quiet=False)
    threads.session, threads.card_url = s_orig, c_orig
    assert got["post_id"] == "algumon_cheap", got["post_id"]
    line2 = got["thread_text"].split("\n")[1]
    assert line2.startswith("지난번") and "1,070원" in line2 and line2.endswith("배송비 없음"), got["thread_text"]
    print("[하락 문구 예]", got["thread_text"].replace("\n", " / "))
    os.environ["ENABLE_THREADS_POST"] = "false"

print("threads 자체 점검 통과")
