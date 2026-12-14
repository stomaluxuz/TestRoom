"""PDF-версия презентации: каждый слайд рисуется КАРТИНКОЙ (Pillow) и всё собирается в PDF.

Зачем: pptx с текстом и фигурами мобильные просмотрщики (превью Telegram, iOS Quick Look)
рендерят НЕнадёжно — выбрасывают текст, съезжают рамки. Картинка же рисуется одинаково ВЕЗДЕ,
рвать нечего. Поэтому бот отдаёт PDF (для просмотра) + pptx (для редактирования).

Дизайн повторяет pptx-шаблон (themes.py): цветная шапка-полоса с номером, белая подложка с
акцентной полосой и номерными пунктами, фото справа в карточке с подписью, титул с заливкой,
слайд «Литература». Акцентный цвет — автоматически по теме (как в pptx).

Ни одного запроса к ИИ тут нет: рисуем уже готовый текст и фото. Легко по памяти (Pillow +
по одному слайду за раз), на сервере тянется легче OCR.
"""
from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .themes import THEMES, _L, _prep_image, detect_theme

# Холст 16:9. 1600×900 — чёткий текст, разумный размер PDF.
W, H = 1600, 900
BG = (251, 250, 249)
INK = (36, 26, 28)
BODY = (65, 57, 58)
MUTED = (138, 126, 128)
WHITE = (255, 255, 255)

_FONTS_DIR = os.path.join(os.path.dirname(__file__), "assets", "fonts")
_REG = os.path.join(_FONTS_DIR, "DejaVuSans.ttf")
_BOLD = os.path.join(_FONTS_DIR, "DejaVuSans-Bold.ttf")
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    key = (_BOLD if bold else _REG, size)
    f = _font_cache.get(key)
    if f is None:
        f = ImageFont.truetype(key[0], size)
        _font_cache[key] = f
    return f


def _rgb(c) -> tuple[int, int, int]:
    """RGBColor (pptx, хранит hex-строку) → кортеж (r, g, b) для Pillow."""
    s = str(c)
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def _mix(c: tuple[int, int, int], f: float, toward=(255, 255, 255)) -> tuple[int, int, int]:
    return tuple(int(c[i] + (toward[i] - c[i]) * f) for i in range(3))


def _wrap(draw: ImageDraw.ImageDraw, text: str, fnt, maxw: float) -> list[str]:
    """Перенос по словам под ширину maxw. Длинное слово не рвём — пусть чуть вылезет (редко)."""
    out: list[str] = []
    for para in (text or " ").split("\n"):
        words = para.split()
        if not words:
            out.append("")
            continue
        cur = ""
        for w in words:
            t = (cur + " " + w).strip()
            if draw.textlength(t, font=fnt) <= maxw or not cur:
                cur = t
            else:
                out.append(cur)
                cur = w
        if cur:
            out.append(cur)
    return out


def _shadow_round(img: Image.Image, box, radius: int, fill, blur: int = 16, dy: int = 7, alpha: int = 45):
    """Мягкая тень + скруглённый прямоугольник заливкой fill."""
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(sh)
    x0, y0, x1, y1 = box
    d.rounded_rectangle((x0, y0 + dy, x1, y1 + dy), radius, fill=(0, 0, 0, alpha))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))
    ImageDraw.Draw(img).rounded_rectangle(box, radius, fill=fill)


def _draw_bullets(img: Image.Image, box, bullets: list[str], accent) -> None:
    """Номерные пункты в подложке box с АВТО-подгонкой размера шрифта, чтобы влезли по высоте."""
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    # акцентная полоса слева
    d.rounded_rectangle((x0 + 14, y0 + 20, x0 + 24, y1 - 20), 5, fill=accent)
    inner_x = x0 + 58
    inner_w = x1 - inner_x - 40
    avail_h = (y1 - y0) - 56
    items = [b for b in bullets if (b or "").strip()] or [" "]
    # подбираем размер шрифта сверху вниз, пока пункты не влезут по высоте
    chosen = None
    for fs in range(30, 15, -1):
        fnum = _font(fs + 1, bold=True)
        fbody = _font(fs)
        lh = int(fs * 1.42)
        gap = int(fs * 0.95)
        blocks = []
        for i, b in enumerate(items):
            num = f"{i + 1}. "
            numw = d.textlength(num, font=fnum)
            lines = _wrap(d, b, fbody, inner_w - numw)
            blocks.append((num, numw, lines, fnum, fbody))
        total = sum(len(l) * lh for _, _, l, _, _ in blocks) + gap * (len(blocks) - 1)
        if total <= avail_h or fs == 16:
            chosen = (blocks, lh, gap, total)
            break
    blocks, lh, gap, total = chosen
    y = y0 + 28 + max(0, (avail_h - total) // 2)
    for num, numw, lines, fnum, fbody in blocks:
        d.text((inner_x, y), num, font=fnum, fill=accent)
        for j, ln in enumerate(lines):
            d.text((inner_x + numw, y), ln, font=fbody, fill=BODY)
            y += lh
        y += gap


def _cover(title: str, subtitle: str, accent, sources, L) -> Image.Image:
    img = Image.new("RGBA", (W, H), accent + (255,))
    d = ImageDraw.Draw(img)
    # декоративные круги (темнее)
    c1 = _mix(accent, 0.16, (0, 0, 0))
    c2 = _mix(accent, 0.10, (0, 0, 0))
    d.ellipse((W - 360, -260, W + 300, 380), fill=c1)
    d.ellipse((W - 260, H - 250, W + 250, H + 280), fill=c2)
    # марка + TestRoom
    d.rounded_rectangle((112, 96, 170, 154), 14, fill=WHITE)
    d.text((190, 108), "TestRoom", font=_font(32, bold=True), fill=WHITE)
    # заголовок (авто-уменьшение под длину)
    fs = 64 if len(title) <= 42 else (50 if len(title) <= 84 else 40)
    ftitle = _font(fs, bold=True)
    lines = _wrap(d, title, ftitle, W - 420)
    y = 300
    for ln in lines[:4]:
        d.text((112, y), ln, font=ftitle, fill=WHITE)
        y += int(fs * 1.18)
    if subtitle:
        d.text((112, 640), subtitle, font=_font(26), fill=_mix(accent, 0.62))
    if sources:
        src = L["mat"] + ": " + "; ".join(sources[:2])
        d.text((112, H - 64), src[:140], font=_font(19), fill=_mix(accent, 0.55))
    return img.convert("RGB")


def _content(idx: int, title: str, bullets, accent, photo, caption) -> Image.Image:
    img = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(img)
    band_h = 185
    d.rectangle((0, 0, W, band_h), fill=accent)
    d.text((112, 52), f"{idx:02d}", font=_font(22, bold=True), fill=_mix(accent, 0.55))
    # заголовок (ужать при длинном)
    fs = 46 if len(title) <= 52 else (38 if len(title) <= 82 else 31)
    d.text((112, 92), title, font=_font(fs, bold=True), fill=WHITE)
    top = band_h + 68
    bot = H - 70
    has_photo = photo is not None
    panel_x1 = 840 if has_photo else W - 112
    _shadow_round(img, (112, top, panel_x1, bot), 28, WHITE)
    _draw_bullets(img, (112, top, panel_x1, bot), bullets, accent)
    if has_photo:
        data, ar = photo
        px0, py0, px1, py1 = 884, top, W - 112, top + 430
        _shadow_round(img, (px0, py0, px1, py1), 22, WHITE)
        try:
            ph = Image.open(io.BytesIO(data)).convert("RGB")
            pad = 16
            maxw, maxh = px1 - px0 - 2 * pad, py1 - py0 - 2 * pad
            ar = ar if ar and ar > 0 else maxw / maxh
            dw = maxw
            dh = int(dw / ar)
            if dh > maxh:
                dh = maxh
                dw = int(dh * ar)
            ph = ph.resize((max(1, dw), max(1, dh)))
            img.paste(ph, (px0 + (px1 - px0 - dw) // 2, py0 + (py1 - py0 - dh) // 2))
        except Exception:
            pass
        if caption:
            ImageDraw.Draw(img).text((px0, py1 + 20), caption[:120], font=_font(20), fill=MUTED)
    ImageDraw.Draw(img).text((112, H - 44), "TestRoom", font=_font(18), fill=MUTED)
    return img.convert("RGB")


def _references(accent, uniq, L) -> Image.Image:
    img = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(img)
    band_h = 185
    d.rectangle((0, 0, W, band_h), fill=accent)
    d.text((112, 86), L["refs"], font=_font(44, bold=True), fill=WHITE)
    y = 300
    fnum = _font(26, bold=True)
    fbody = _font(26)
    for i, src in enumerate(uniq[:14], 1):
        num = f"{i}. "
        d.text((112, y), num, font=fnum, fill=accent)
        numw = d.textlength(num, font=fnum)
        for ln in _wrap(d, src, fbody, W - 112 - numw - 112)[:2]:
            d.text((112 + numw, y), ln, font=fbody, fill=BODY)
            y += 38
        y += 14
    ImageDraw.Draw(img).text((112, H - 44), "TestRoom", font=_font(18), fill=MUTED)
    return img.convert("RGB")


def render_slides(title: str, subtitle: str, slides: list[dict],
                  sources: list[str] | None = None, theme: str | None = None,
                  lang: str = "ru", cover: bool = True, references: bool = True) -> list[Image.Image]:
    """Рисует презентацию как СПИСОК картинок-слайдов (обложка + содержательные + литература).
    Используется и для PDF, и для видео-презентации (каждый слайд — кадр ролика)."""
    key = theme or detect_theme(" ".join([title] + [s.get("title", "") for s in slides]))
    accent = _rgb(THEMES.get(key, THEMES["default"])[0])
    L = _L.get(lang, _L["ru"])
    sources = [s for s in (sources or []) if s]

    pages: list[Image.Image] = [_cover(title, subtitle, accent, sources, L)] if cover else []
    for idx, sl in enumerate(slides, 1):
        imgs_raw = [b for b in (sl.get("images") or []) if b] or (
            [sl["img_bytes"]] if sl.get("img_bytes") else [])
        meta_raw = sl.get("image_src") or []
        photo = None
        caption = ""
        for i, b in enumerate(imgs_raw):
            v = _prep_image(b)
            if v:
                photo = v  # (bytes, aspect)
                m = meta_raw[i] if i < len(meta_raw) else {}
                cap = (m.get("caption") or "").strip()
                src = (m.get("source") or "").strip()
                caption = (cap + " — " + src) if (cap and src) else (cap or (L["src"] + ": " + src if src else ""))
                if not cap and not src:
                    caption = (sl.get("img_caption") or "").strip()
                break
        if photo is None:
            caption = (sl.get("img_caption") or "").strip()
        bullets = [b for b in (sl.get("bullets") or []) if (b or "").strip()] or [" "]
        pages.append(_content(idx, sl.get("title") or " ", bullets, accent, photo, caption))

    if references:
        uniq: list[str] = []
        for src in sources:
            src = (src or "").strip()
            if src and src not in uniq:
                uniq.append(src)
        if uniq:
            pages.append(_references(accent, uniq, L))
    return pages


def build_pdf(title: str, subtitle: str, slides: list[dict],
              sources: list[str] | None = None, theme: str | None = None,
              lang: str = "ru") -> tuple[str, bytes]:
    """Собирает презентацию как PDF (каждый слайд — картинка). Вход — как у assemble_themed."""
    pages = render_slides(title, subtitle, slides, sources=sources, theme=theme, lang=lang)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=96.0)
    safe = "".join(ch for ch in title if ch.isalnum() or ch in " -_").strip() or "presentation"
    return f"{safe[:50]}.pdf", buf.getvalue()
