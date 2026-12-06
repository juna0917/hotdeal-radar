"""1080×1350 카드. 사진이 크면 사진 중심, 작으면 글자 중심. 어느 쪽도 1.3배 넘게 키우지 않는다."""
import io
from PIL import Image, ImageChops, ImageDraw, ImageFont

W, H = 1080, 1350
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
BG = (248, 246, 241)
INK = (28, 28, 30)
SUB = (110, 110, 115)
RED = (226, 59, 46)
BADGE = (34, 99, 230)
MAX_UPSCALE = 1.3
HIRES = 500  # 짧은 변이 이 이상이면 사진 중심 배치


def _f(size, weight="bold"):
    return ImageFont.truetype(FONT, size, index={"regular": 0, "medium": 2, "bold": 6, "xbold": 14}[weight])


def _wrap(draw, text, font, width, max_lines):
    """띄어쓰기 단위로 줄바꿈, 한 단어가 너무 길면 글자 단위."""
    lines, cur = [], ""
    for word in text.split(" "):
        cand = f"{cur} {word}" if cur else word
        if draw.textlength(cand, font=font) <= width:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        cur = word
        while draw.textlength(cur, font=font) > width:
            i = len(cur)
            while draw.textlength(cur[:i], font=font) > width:
                i -= 1
            lines.append(cur[:i])
            cur = cur[i:]
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip()[:-1] + "…"
    return lines


def _pill(draw, xy, text, font, fill, fg=(255, 255, 255), pad=(26, 14)):
    x, y = xy
    tw = draw.textlength(text, font=font)
    box = (x, y, x + tw + pad[0] * 2, y + font.size + pad[1] * 2)
    draw.rounded_rectangle(box, radius=(box[3] - box[1]) // 2, fill=fill)
    draw.text((x + pad[0], y + pad[1] - 2), text, font=font, fill=fg)
    return box


def _fit(im, box_w, box_h):
    """상자에 맞추되 원본의 1.3배를 넘지 않게."""
    s = min(box_w / im.width, box_h / im.height, MAX_UPSCALE)
    size = (max(1, round(im.width * s)), max(1, round(im.height * s)))
    return im.resize(size, Image.LANCZOS) if size != im.size else im


def _open(img_bytes):
    if not img_bytes:
        return None
    try:
        im = Image.open(io.BytesIO(img_bytes))
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            return bg
        return im.convert("RGB")
    except Exception:
        return None  # 사진이 깨져도 글자 카드는 만든다


def _badges_right(d, y, unit_lines):
    for u in unit_lines[:2]:
        f = _f(40, "bold")
        tw = d.textlength(u, font=f) + 52
        _pill(d, (W - 70 - tw, y), u, f, BADGE)
        y += f.size + 40


def _photo_layout(img, d, im, title, price, unit_lines, qty_label, discount, point, tag):
    # 위 60%: 흰 판 + 사진
    d.rounded_rectangle((60, 60, W - 60, 810), radius=40, fill=(255, 255, 255))
    p = _fit(im, W - 200, 670)
    img.paste(p, ((W - p.width) // 2, 75 + (720 - p.height) // 2))
    _pill(d, (90, 90), tag, _f(34, "bold"), INK)
    if discount:
        f = _f(40, "xbold")
        _pill(d, (W - 90 - d.textlength(discount, font=f) - 52, 90), discount, f, RED)

    y = 850
    for line in _wrap(d, title, _f(50, "bold"), W - 140, 2):
        d.text((70, y), line, font=_f(50, "bold"), fill=INK)
        y += 64
    y = max(y + 16, 1000)
    d.text((70, y), f"{price:,}원", font=_f(110, "xbold"), fill=RED)
    _badges_right(d, y + 6, unit_lines)
    if point:
        d.text((70, y + 150), point, font=_f(38, "medium"), fill=SUB)


def _type_layout(img, d, im, title, price, unit_lines, qty_label, discount, point, tag):
    # 사진이 작을 때: 글자 중심. 썸네일은 오른쪽 위 작은 둥근 사각(최대 360px, 1.3배 이하)
    _pill(d, (70, 80), tag, _f(40, "bold"), INK)
    if discount:
        f = _f(40, "xbold")
        _pill(d, (70 + d.textlength(tag, font=_f(40)) + 80, 80), discount, f, RED)
    title_w = W - 140
    t = None
    if im:
        t = _fit(im, 360, 360)
        mask = Image.new("L", t.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, t.width - 1, t.height - 1), radius=min(28, t.width // 5), fill=255)
        x = W - 70 - t.width
        d.rounded_rectangle((x - 12, 68, x + t.width + 12, 80 + t.height + 12), radius=36, fill=(255, 255, 255))
        img.paste(t, (x, 80), mask)
    # 제목은 썸네일 아래에서 시작하므로 늘 전체 폭을 쓴다
    y = max(220, 80 + t.height + 60) if im else 220
    for line in _wrap(d, title, _f(84, "xbold"), title_w, 4):
        d.text((70, y), line, font=_f(84, "xbold"), fill=INK)
        y += 104
    y += 50
    d.line((70, y, W - 70, y), fill=(220, 217, 210), width=3)
    y += 60
    d.text((70, y), f"{price:,}원", font=_f(140, "xbold"), fill=RED)
    y += 200
    if qty_label and not point:
        d.text((70, y), qty_label, font=_f(44, "medium"), fill=SUB)
        y += 80
    x = 70
    for u in unit_lines[:2]:
        box = _pill(d, (x, y), u, _f(46, "bold"), BADGE, pad=(30, 16))
        x = box[2] + 20
    if point:
        d.text((70, y + (130 if unit_lines else 0)), point, font=_f(46, "medium"), fill=INK)


def make_card(img_bytes, title, price, unit_lines, qty_label, discount=None, path=None, point=None, tag="쿠팡 핫딜"):
    """unit_lines: 파란 배지 문구(단가 또는 할인 포인트), 최대 2개."""
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    im = _open(img_bytes)
    if im and min(im.size) >= HIRES:
        _photo_layout(img, d, im, title, price, unit_lines, qty_label, discount, point, tag)
    else:
        _type_layout(img, d, im, title, price, unit_lines, qty_label, discount, point, tag)
        # 글자 카드는 내용이 위로 몰리니 세로 가운데로 옮긴다
        box = ImageChops.difference(img, Image.new("RGB", (W, H), BG)).getbbox()
        if box and box[3] - box[1] < H - 60:  # 넘치면 그대로 둔다
            body = img.crop((0, box[1], W, box[3]))
            img = Image.new("RGB", (W, H), BG)
            img.paste(body, (0, (H - body.height) // 2))
    if path:
        img.save(path, "JPEG", quality=92)
    return img
