"""Тематическое оформление презентаций: единый «дорогой» макет, но свой акцентный цвет
под предмет. Предмет определяется АВТОМАТИЧЕСКИ по словам в теме (detect_theme) — писать
предмет не нужно. Промах классификатора = просто нейтральная тема, презентацию не ломает.

Макет (как в образце «бордо»): чистый тёплый фон, боковая акцентная полоса, эйбрау с
разрядкой, крупный заголовок с акцентной линией, воздушный список без «плашек», фото в
белой карточке с мягкой тенью, цветной блок на титуле. Шрифт Segoe UI (у всех Windows).
Остаётся редактируемым .pptx.
"""
from __future__ import annotations

import io

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

PW, PH = 13.333, 7.5
HEAD, SANS = "Segoe UI Semibold", "Segoe UI"

# Общие нейтрали (одинаковы во всех темах — меняется только акцент)
BG    = RGBColor(0xFB, 0xFA, 0xF9)
INK   = RGBColor(0x24, 0x1A, 0x1C)
BODY  = RGBColor(0x41, 0x39, 0x3A)
MUTED = RGBColor(0x8A, 0x7E, 0x80)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
HAIR  = RGBColor(0xEC, 0xE6, 0xE6)

# Темы: ключ → (акцентный цвет, подпись-эйбрау). Нейтрали общие.
THEMES = {
    "surgery":   (RGBColor(0x86, 0x26, 0x33), "ХИРУРГИЧЕСКАЯ СТОМАТОЛОГИЯ"),
    "therapy":   (RGBColor(0x1F, 0x5A, 0xA8), "ТЕРАПЕВТИЧЕСКАЯ СТОМАТОЛОГИЯ"),
    "prosth":    (RGBColor(0x0E, 0x7C, 0x86), "ОРТОПЕДИЯ · ОРТОДОНТИЯ"),
    "anatomy":   (RGBColor(0x1E, 0x7A, 0x4D), "АНАТОМИЯ"),
    "histology": (RGBColor(0x6D, 0x4A, 0xA6), "ГИСТОЛОГИЯ"),
    "pharm":     (RGBColor(0x39, 0x49, 0xAB), "ФАРМАКОЛОГИЯ"),
    "default":   (RGBColor(0x3A, 0x3F, 0x47), "УЧЕБНАЯ ПРЕЗЕНТАЦИЯ"),
}

# Ключевые слова для авто-определения предмета по теме (корни, регистр не важен).
_KW = {
    "surgery": ("хирург", "удал", "остеомиел", "периостит", "абсцесс", "флегмон", "имплант",
                "резекц", "челюст", "перелом", "вывих", "экстракц", "гнойн", "одонтоген",
                "чло", "лоскут", "секвестр", "операц", "альвеолит"),
    "therapy": ("терап", "кариес", "пульпит", "периодонтит", "эндодонт", "пломб", "реставрац",
                "депульп", "корнев", "гиперестез", "некариозн"),
    "prosth":  ("ортопед", "коронк", "протез", "мостовид", "вкладк", "винир", "ортодонт",
                "брекет", "прикус", "элайнер", "окклюз", "артикул", "съёмн"),
    "anatomy": ("анатом", "строение зуб", "костн", "мышц", "сосуд", "нерв", "сустав", "череп",
                "топограф", "связк", "скелет"),
    "histology": ("гистолог", "клетк", "ткан", "эпители", "эмбриолог", "цитолог", "органелл",
                  "мембран", "дентиногенез", "амелогенез"),
    "pharm":   ("фармаколог", "лекарств", "доза", "дозир", "фармакокинет", "фармакодинам",
                "антибиотик", "анальгетик", "анестетик", "побочн", "НПВС", "антисептик"),
}

# Подписи на языке презентации (промах → ru): под картинкой, на титуле и на слайде литературы.
_L = {
    "ru": {"mat": "По материалам", "src": "Источник", "refs": "Источники и литература"},
    "uz": {"mat": "Manbalar asosida", "src": "Manba", "refs": "Foydalanilgan adabiyotlar"},
    "en": {"mat": "Based on", "src": "Source", "refs": "References"},
}


def detect_theme(topic: str) -> str:
    """Определяет предмет по словам в теме → ключ темы оформления. Не нашли — 'default'."""
    low = " ".join((topic or "").lower().split())
    best, score = "default", 0
    for key, kws in _KW.items():
        c = sum(1 for w in kws if w.lower() in low)
        if c > score:
            best, score = key, c
    return best


# ------------------------------------------------------------------ низкоуровневые помощники

def _bg(slide):
    slide.background.fill.solid(); slide.background.fill.fore_color.rgb = BG


def _font(run, name, size, color, bold=False):
    run.font.name = name; run.font.size = Pt(size); run.font.bold = bold; run.font.color.rgb = color


def _track(run, pts):
    run._r.get_or_add_rPr().set("spc", str(int(pts * 100)))


def _tb(slide, l, t, w, h, anchor=MSO_ANCHOR.TOP):
    tf = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h)).text_frame
    tf.word_wrap = True; tf.vertical_anchor = anchor
    return tf


def _rect(slide, l, t, w, h, color, shape=MSO_SHAPE.RECTANGLE, round_adj=None):
    sh = slide.shapes.add_shape(shape, Inches(l), Inches(t), Inches(w), Inches(h))
    sh.fill.solid(); sh.fill.fore_color.rgb = color
    sh.line.fill.background(); sh.shadow.inherit = False
    if round_adj is not None:
        try:
            sh.adjustments[0] = round_adj
        except Exception:
            pass
    return sh


def _soft_shadow(shape, blur=95000, dist=40000, alpha=22000):
    spPr = shape._element.spPr
    for el in spPr.findall(qn("a:effectLst")):
        spPr.remove(el)
    eff = spPr.makeelement(qn("a:effectLst"), {})
    shd = eff.makeelement(qn("a:outerShdw"),
                          {"blurRad": str(blur), "dist": str(dist), "dir": "5400000", "rotWithShape": "0"})
    clr = shd.makeelement(qn("a:srgbClr"), {"val": "000000"})
    al = clr.makeelement(qn("a:alpha"), {"val": str(alpha)})
    clr.append(al); shd.append(clr); eff.append(shd); spPr.append(eff)


def _mix(c, f, toward=(255, 255, 255)):
    """Смешать цвет c (RGBColor/hex) с `toward` на долю f (0..1). Для тёмных кругов на
    обложке — toward=(0,0,0); для светлого эйбрау/подписи — toward по умолчанию белый."""
    s = str(c); r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    tr, tg, tb = toward
    return RGBColor(int(r + (tr - r) * f), int(g + (tg - g) * f), int(b + (tb - b) * f))


def _num_cards(s, x, y, w, h, bullets, accent):
    """Пункты как пронумерованные белые карточки (число в акцентном кружке). Высота карточек
    адаптивна под количество (1..7), текст по центру по вертикали.

    ВАЖНО для совместимости рендереров (превью Telegram, не только PowerPoint): текст пункта
    пишем ВНУТРЬ самой карточки (через левый отступ под кружок), а номер — ВНУТРЬ кружка. Без
    «плавающих» текст-блоков поверх фигур — иначе некоторые рендереры их выбрасывают (пропадали
    цифры и текст). Текст и номер теперь жёстко привязаны к фигурам и видны везде одинаково."""
    items = [b for b in bullets if b and b.strip()][:7] or [" "]
    n = len(items)
    gap = 0.16 if n <= 5 else 0.12
    ch = max(0.5, (h - gap * (n - 1)) / n)
    fs = 16 if n <= 4 else (14 if n <= 5 else 13)
    numr = min(0.56, ch * 0.74)
    for i, b in enumerate(items):
        cy = y + i * (ch + gap)
        # карточка + текст пункта ВНУТРИ неё (левый отступ оставляет место под кружок-номер)
        card = _rect(s, x, cy, w, ch, WHITE, MSO_SHAPE.ROUNDED_RECTANGLE,
                     round_adj=min(0.5, 0.13 / ch))
        _soft_shadow(card, blur=60000, dist=22000, alpha=15000)
        ctf = card.text_frame
        ctf.word_wrap = True
        ctf.auto_size = MSO_AUTO_SIZE.NONE
        ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
        ctf.margin_left = Inches(0.3 + numr + 0.3)
        ctf.margin_right = Inches(0.22)
        ctf.margin_top = Inches(0.04); ctf.margin_bottom = Inches(0.04)
        cp = ctf.paragraphs[0]; cp.line_spacing = 1.05; cp.alignment = PP_ALIGN.LEFT
        cr = cp.add_run(); cr.text = b; _font(cr, SANS, fs, BODY)
        # кружок + номер ВНУТРИ кружка
        ox = x + 0.3
        oy = cy + (ch - numr) / 2.0
        ov = _rect(s, ox, oy, numr, numr, accent, MSO_SHAPE.OVAL)
        otf = ov.text_frame
        otf.word_wrap = False
        otf.auto_size = MSO_AUTO_SIZE.NONE
        otf.vertical_anchor = MSO_ANCHOR.MIDDLE
        otf.margin_left = otf.margin_right = 0
        otf.margin_top = otf.margin_bottom = 0
        op = otf.paragraphs[0]; op.alignment = PP_ALIGN.CENTER
        nr = op.add_run(); nr.text = str(i + 1)
        _font(nr, HEAD, int(numr * 26), WHITE, bold=True)


def _eyebrow(tf, text, accent):
    r = tf.paragraphs[0].add_run(); r.text = text.upper(); _font(r, SANS, 11, accent, bold=True); _track(r, 2.2)


def _bullets(slide, l, t, w, h, items, accent):
    items = [b for b in items if b][:7] or [" "]  # не больше 7 пунктов — иначе слайд перегружен
    tf = _tb(slide, l, t, w, h)
    # «Ужимать текст при переполнении»: PowerPoint/Google Slides сами уменьшат шрифт, чтобы
    # список НИКОГДА не вылезал за блок (на подвал/фото). Это убирает наложение текста.
    tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    n = len(items)
    size = 18 if n <= 4 else (16 if n <= 5 else 14)
    space = Pt(16) if n <= 4 else (Pt(12) if n <= 6 else Pt(9))
    for i, b in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = space; p.line_spacing = 1.1
        r1 = p.add_run(); r1.text = "—  "; _font(r1, HEAD, size, accent, bold=True)
        r2 = p.add_run(); r2.text = b; _font(r2, SANS, size, BODY)


def _prep_image(img_bytes, max_px=1400):
    """Проверяет и перекодирует картинку в чистый JPEG, который python-pptx надёжно встроит.
    Возвращает (bytes, aspect) или None, если картинка битая/неподдерживаемая — тогда слайд
    останется БЕЗ фото (а не с пустой белой рамкой)."""
    try:
        from PIL import Image as _PILImage
        im = _PILImage.open(io.BytesIO(img_bytes))
        im.load()
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        if max(im.size) > max_px:  # не тащим гигантские картинки в файл
            im.thumbnail((max_px, max_px))
        iw, ih = im.size
        if iw < 8 or ih < 8:
            return None
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
        return buf.getvalue(), (iw / ih)
    except Exception:
        return None


def _photo_card(slide, l, t, w, h, img_bytes, ar):
    """Белая карточка ОБЛЕГАЕТ фото: одинаковый тонкий кант со всех сторон, по центру
    отведённой области (l,t,w,h). Так рамка выглядит ровно на всех слайдах независимо от
    соотношения сторон картинки (раньше карточка была фиксированной → неровные белые поля)."""
    pad = 0.14
    cx, cy = l + w / 2.0, t + h / 2.0  # центр области под фото
    ar = ar if ar and ar > 0 else 4 / 3
    maxw, maxh = w - 2 * pad, h - 2 * pad
    dw = maxw; dh = dw / ar
    if dh > maxh:
        dh = maxh; dw = dh * ar
    card_w, card_h = dw + 2 * pad, dh + 2 * pad
    cl, ct = cx - card_w / 2.0, cy - card_h / 2.0
    card = _rect(slide, cl, ct, card_w, card_h, WHITE, MSO_SHAPE.ROUNDED_RECTANGLE, round_adj=0.055)
    _soft_shadow(card)
    try:
        slide.shapes.add_picture(io.BytesIO(img_bytes), Inches(cl + pad), Inches(ct + pad),
                                 width=Inches(dw), height=Inches(dh))
    except Exception:
        # фото всё же не встроилось → убираем пустую белую рамку (её быть не должно)
        try:
            card._element.getparent().remove(card._element)
        except Exception:
            pass


# ------------------------------------------------------------------ сборка

def assemble_themed(title: str, subtitle: str, slides: list[dict],
                    sources: list[str] | None = None, theme: str | None = None,
                    lang: str = "ru") -> tuple[str, bytes]:
    # Авто-подбор ЦВЕТА по теме (подпись предмета не показываем — чтобы промахи не вылезали текстом).
    key = theme or detect_theme(" ".join([title] + [s.get("title", "") for s in slides]))
    accent = THEMES.get(key, THEMES["default"])[0]
    L = _L.get(lang, _L["ru"])
    sources = [s for s in (sources or []) if s]

    prs = Presentation()
    prs.slide_width = Inches(PW); prs.slide_height = Inches(PH)
    blank = prs.slide_layouts[6]

    # ---- титул (акцентная заливка во весь слайд + декоративные круги) ----
    s0 = prs.slides.add_slide(blank); _bg(s0)
    _rect(s0, 0, 0, PW, PH, accent)                                    # полная акцентная заливка
    _rect(s0, PW - 3.0, -2.3, 5.6, 5.6, _mix(accent, 0.16, (0, 0, 0)), MSO_SHAPE.OVAL)   # круг сверху-справа
    _rect(s0, PW - 2.3, PH - 2.2, 4.4, 4.4, _mix(accent, 0.10, (0, 0, 0)), MSO_SHAPE.OVAL)  # круг снизу-справа
    # бренд: белая марка + «TestRoom» белым
    mk = _rect(s0, 0.9, 0.82, 0.52, 0.52, WHITE, MSO_SHAPE.ROUNDED_RECTANGLE, round_adj=0.22)
    _soft_shadow(mk, blur=50000, dist=20000, alpha=18000)
    wm = _tb(s0, 1.58, 0.84, 5.0, 0.5, MSO_ANCHOR.MIDDLE)
    wr = wm.paragraphs[0].add_run(); wr.text = "TestRoom"; _font(wr, HEAD, 18, WHITE, bold=True)
    # заголовок (белый, крупный)
    tf = _tb(s0, 0.9, 2.3, PW - 3.0, 2.2)
    tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE  # очень длинная тема ужмётся, не вылезет
    tf.paragraphs[0].line_spacing = 1.04
    r = tf.paragraphs[0].add_run(); r.text = title
    _font(r, HEAD, 44 if len(title) <= 42 else (34 if len(title) <= 84 else 27), WHITE, bold=True)
    if subtitle:
        sr = _tb(s0, 0.9, 5.2, PW - 3.2, 0.9).paragraphs[0].add_run()
        sr.text = subtitle; _font(sr, SANS, 19 if len(subtitle) <= 80 else 15, _mix(accent, 0.62))
    if sources:
        btf = _tb(s0, 0.9, PH - 0.9, PW - 1.8, 0.6, MSO_ANCHOR.MIDDLE)
        br = btf.paragraphs[0].add_run()
        br.text = L["mat"] + ": " + "; ".join(sources[:2]); _font(br, SANS, 11, _mix(accent, 0.55)); _track(br, 0.3)

    # ---- содержательные (акцентная полоса-шапка + номерные карточки) ----
    for idx, sl in enumerate(slides, 1):
        s = prs.slides.add_slide(blank); _bg(s)
        _rect(s, 0, 0, PW, 1.5, accent)                               # верхняя акцентная полоса
        etf = _tb(s, 0.9, 0.34, 4.0, 0.36)                           # эйбрау-номер «01»
        eir = etf.paragraphs[0].add_run(); eir.text = f"{idx:02d}"
        _font(eir, SANS, 13, _mix(accent, 0.55), bold=True); _track(eir, 2.4)
        imgs_raw = [b for b in (sl.get("images") or []) if b] or ([sl["img_bytes"]] if sl.get("img_bytes") else [])
        meta_raw = sl.get("image_src") or []  # подпись (что это) + источник (книга), выровнены с images
        # Проверяем и перекодируем каждую картинку. Битые/неподдерживаемые отбрасываем —
        # тогда слайд станет текстовым на всю ширину, а НЕ с пустой белой рамкой.
        imgs = []  # [(bytes, aspect, meta), ...]
        for i, b in enumerate(imgs_raw):
            v = _prep_image(b)
            if v:
                imgs.append((v[0], v[1], meta_raw[i] if i < len(meta_raw) else {}))
        htf = _tb(s, 0.9, 0.66, PW - 1.8, 0.78, MSO_ANCHOR.TOP)       # заголовок (белым, в полосе)
        htf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE  # длинный заголовок ужмётся, не вылезет из полосы
        title_txt = sl.get("title") or " "
        hsize = 28 if len(title_txt) <= 52 else (23 if len(title_txt) <= 82 else 19)
        hr = htf.paragraphs[0].add_run(); hr.text = title_txt; _font(hr, HEAD, hsize, WHITE, bold=True)
        bl = [b for b in (sl.get("bullets") or []) if b.strip()] or [" "]
        if imgs:
            _num_cards(s, 0.9, 1.95, 6.95, PH - 1.95 - 0.7, bl, accent)
            data0, ar0, m0 = imgs[0]
            _photo_card(s, 8.2, 1.9, 4.25, 3.75, data0, ar0)
            # подпись под картинкой: что это (caption) + из какой книги (source)
            cap = (m0.get("caption") or "").strip()
            src = (m0.get("source") or "").strip()
            cline = cap
            if src:
                cline = (cap + " — " if cap else L["src"] + ": ") + src
            if cline:
                ctf = _tb(s, 8.2, 5.78, 4.25, 0.95); ctf.word_wrap = True
                cr = ctf.paragraphs[0].add_run(); cr.text = cline[:150]
                cr.font.italic = True; _font(cr, SANS, 10, MUTED)
        else:
            _num_cards(s, 0.9, 1.95, PW - 1.8, PH - 1.95 - 0.7, bl, accent)
        ft = _tb(s, 0.9, PH - 0.5, PW - 1.8, 0.4).paragraphs[0].add_run()
        ft.text = "TestRoom"; _font(ft, SANS, 9, MUTED)

    # ---- слайд «Литература» (список книг-источников со ссылками) ----
    uniq = []
    for src in sources:
        src = (src or "").strip()
        if src and src not in uniq:
            uniq.append(src)
    if uniq:
        sr = prs.slides.add_slide(blank); _bg(sr)
        _rect(sr, 0, 0, PW, 1.5, accent)
        htf = _tb(sr, 0.9, 0.0, PW - 1.8, 1.5, MSO_ANCHOR.MIDDLE)
        hr = htf.paragraphs[0].add_run(); hr.text = "📚 " + L["refs"]; _font(hr, HEAD, 28, WHITE, bold=True)
        ltf = _tb(sr, 0.9, 2.0, PW - 1.8, PH - 2.7); ltf.word_wrap = True
        for i, src in enumerate(uniq[:14], 1):
            p = ltf.paragraphs[0] if i == 1 else ltf.add_paragraph()
            p.space_after = Pt(7)
            nr = p.add_run(); nr.text = f"{i}. "; _font(nr, SANS, 15, accent, bold=True)
            tr = p.add_run(); tr.text = src[:180]; _font(tr, SANS, 15, BODY)
        ft = _tb(sr, 0.9, PH - 0.5, PW - 1.8, 0.4).paragraphs[0].add_run()
        ft.text = "TestRoom"; _font(ft, SANS, 9, MUTED)

    buf = io.BytesIO(); prs.save(buf)
    safe = "".join(ch for ch in title if ch.isalnum() or ch in " -_").strip() or "presentation"
    return f"{safe[:50]}.pptx", buf.getvalue()
