"""Видео-презентация: слайды + озвучка клон-голосом (NeuronAI) + опционально камера в углу.

Пайплайн (всё на нашем стеке, без дорогого AI-видео):
  1) рисуем слайды картинками (slides_pdf.render_slides);
  2) каждый слайд озвучиваем голосом voice_id (NeuronAI) → аудио + длительность;
  3) FFmpeg: слайд показывается ровно под свою озвучку, в углу — опц. клип студента (PiP);
  4) отдаём mp4.

Нагрузка: озвучка — на стороне NeuronAI (сеть), тяжёлый только FFmpeg. Поэтому склейка идёт
через очередь = 1 (один рендер за раз) — чтобы не положить бота на 1 ГБ VPS. Разрешение,
лимит слайдов — из настроек.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
import tempfile

from . import neuronai
from .config import settings
from .slides_pdf import render_slides

# Очередь = 1: одновременно идёт только ОДНА FFmpeg-склейка (защита 1 ГБ VPS от перегруза/OOM).
_render_lock = asyncio.Semaphore(1)

# Сколько видео сейчас в работе (для сообщения «ты N-й в очереди»).
jobs_in_progress = 0


@contextlib.asynccontextmanager
async def job_slot():
    """Отмечает, что одно видео в работе (для подсчёта очереди). Position берут ДО входа."""
    global jobs_in_progress
    jobs_in_progress += 1
    try:
        yield
    finally:
        jobs_in_progress -= 1
# Озвучку слайдов делаем параллельно, но не больше 3 запросов к NeuronAI разом (скорость без перегруза).
_tts_lock = asyncio.Semaphore(3)

# Префиксы строк-подписей к фото/рисункам/таблицам/источникам — их НЕ озвучиваем.
_CAPTION_PREFIXES = (
    "рис.", "рис ", "рисунок", "рис:", "фото", "изображение", "илл.", "иллюстрация",
    "табл.", "таблица", "таблиц", "схема", "диаграмма", "график",
    "источник", "источники", "source", "sources", "fig.", "fig ", "figure",
    "photo", "image", "table", "©", "http://", "https://", "www.",
    "слайд ", "слайд№", "slide ", "ресм", "жадвал",  # uz: rasm/jadval
)
# Строки-колонтитулы/мусор, которые часто попадают из PDF.
_JUNK_EXACT = {"testroom", "test room", "содержание", "оглавление", "contents", "план"}

# На ТИТУЛЬНОМ листе читаем только тему — выкидываем автора/группу/вуз/источник/футер.
_TITLE_DROP = ("выполнил", "подготовил", "bajardi", "tayyorladi", "prepared by", "author",
               "группа", "guruh", "group", "по материалам", "источник", "манба", "manba",
               "sources", "source", "университет", "universitet", "кафедра", "kafedra",
               "факультет", "fakultet", "курс", "kurs", "студент", "talaba")


def _letters(s: str) -> int:
    """Сколько в строке букв/цифр (кириллица+латиница+узб.) — чтобы отсеять OCR-мусор из значков."""
    return len(re.sub(r"[^0-9A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ]", "", s))


def _clean_narration(raw: str) -> str:
    """Чистит сырой текст слайда из PDF для озвучки:
      • выкидывает номера страниц, одиночные обрывки, колонтитулы («TestRoom»);
      • НЕ читает подписи к фото/рисункам/таблицам и источники («Рис.», «Фото», «Источник», ссылки);
      • склеивает оставшееся в предложения с точками → у TTS появляются паузы/интонация.
    """
    lines: list[str] = []
    for ln in re.split(r"[\r\n]+", raw or ""):
        s = " ".join(ln.split()).strip()
        s = re.sub(r"\bTestRoom\b", "", s, flags=re.I).strip()  # логотип/футер — не читаем
        # номер карточки/списка в начале («1.», «4)»), включая мис-OCR цифры в букву («L.», «З.»)
        s = re.sub(r"^(?:\d{1,3}|[A-Za-zА-Яа-яЁё])\s*[.)]\s+", "", s).strip()
        if len(s) < 3:
            continue  # обрывки, одиночные буквы/цифры
        if re.fullmatch(r"[\d.\-–—/№:()%\s]+", s):
            continue  # только цифры/пунктуация — номер слайда/страницы
        low = s.lower()
        if low in _JUNK_EXACT:
            continue
        if any(low.startswith(p) for p in _CAPTION_PREFIXES):
            continue  # подпись к фото/источник — пропускаем (не комментируем фото)
        # внутристрочные ссылки/копирайты убираем, но строку оставляем
        s = re.sub(r"https?://\S+|www\.\S+", "", s).strip()
        s = s.strip(" •-–—*·|").strip()
        if _letters(s) < 3:
            continue  # OCR-мусор (одиночные символы, значки) — не читаем
        s = s.rstrip(" .;:!?")
        # Перенос строки ВНУТРИ пункта (OCR разбил предложение): продолжение идёт со строчной
        # буквы → приклеиваем к предыдущему, чтобы не было паузы в середине фразы.
        if lines and s[:1].islower():
            lines[-1] = lines[-1] + " " + s
        else:
            lines.append(s)
    if not lines:
        return ""
    # Между смысловыми пунктами — точка (пауза/интонация при чтении).
    return ". ".join(lines) + "."


def _narration(sl: dict) -> str:
    """Текст озвучки слайда: заголовок + пункты, без маркеров, с паузами-точками."""
    parts = []
    t = (sl.get("title") or "").strip()
    if t:
        parts.append(t.rstrip(".") + ".")
    for b in (sl.get("bullets") or []):
        b = (b or "").strip().lstrip("•-–—* ").strip()
        if b:
            parts.append(b.rstrip(".") + ".")
    return " ".join(parts) or " "


async def _run(cmd: list[str], *, timeout: float = 300.0) -> None:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:  # защита: не висим вечно на кривом/огромном входе
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        raise RuntimeError("ffmpeg: превышено время обработки")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg: {err.decode('utf-8', 'replace')[-400:]}")


async def prepare_sample(data: bytes, *, max_sec: int = 14) -> bytes:
    """Готовит образец голоса под клонирование: в mono mp3 44.1k, обрезка до max_sec секунд.
    NeuronAI-клон принимает WAV/MP3/OGG/FLAC и запись 10–15 сек — поэтому конвертим и режем."""
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in")
        with open(src, "wb") as f:
            f.write(data)
        out = os.path.join(td, "ref.mp3")
        await _run(["ffmpeg", "-y", "-i", src, "-t", str(max_sec),
                    "-ac", "1", "-ar", "44100", "-b:a", "128k", out])
        with open(out, "rb") as f:
            return f.read()


async def _probe_duration(path: str) -> float:
    proc = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", path, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    try:
        return float(out.decode().strip())
    except Exception:
        return 0.0


def _ocr_langs(lang: str) -> str:
    """Какие языки распознавать: берём по языку озвучки, +eng для латиницы. Меньше языков —
    быстрее OCR (важно на слабом сервере и для презентаций на 25 листов)."""
    return {"ru": "rus+eng", "uz": "uzb+eng", "en": "eng"}.get(lang, "rus+eng")


def _ocr_page(page, langs: str = "rus+eng") -> str:
    """Распознать текст страницы (если нет текстового слоя — слайды-картинки). tesseract на сервере."""
    try:
        import io

        import pytesseract

        from . import ocr as ocrmod
        from PIL import Image
        if not ocrmod.tesseract_available():
            return ""
        # Наши слайды ~1280×720 — dpi 110 близок к родному разрешению (dpi 150 только зря
        # апскейлил и замедлял). Меньше пикселей + меньше языков → OCR в разы быстрее.
        pix = page.get_pixmap(dpi=110, alpha=False)
        im = Image.open(io.BytesIO(pix.tobytes("png")))
        # большой timeout: на слабом сервере OCR небыстрый, но резать его нельзя (иначе пусто → «нет текста»)
        txt = pytesseract.image_to_string(im, lang=langs, timeout=90) or ""
        # ВАЖНО: сохраняем разбивку по строкам (чистим пробелы внутри строки, но НЕ склеиваем
        # строки в одну) — иначе _clean_narration не сможет отсеять подписи/номера и расставить паузы.
        lines = [" ".join(ln.split()) for ln in txt.splitlines()]
        return "\n".join(ln for ln in lines if ln)
    except Exception:
        return ""


def _page_topic(page) -> str:
    """Тема с титульного листа: берём только текст самым КРУПНЫМ шрифтом (заголовок),
    отбрасывая ФИО, группу, вуз, год — их на озвучке быть не должно."""
    try:
        d = page.get_text("dict")
    except Exception:
        return ""
    sized: list[tuple[float, str]] = []
    for block in d.get("blocks", []):
        for ln in block.get("lines", []):
            spans = ln.get("spans", [])
            txt = " ".join(" ".join((s.get("text") or "").split()) for s in spans).strip()
            if not txt:
                continue
            size = max((float(s.get("size", 0.0)) for s in spans), default=0.0)
            sized.append((size, txt))
    if not sized:
        return ""
    top = max(s for s, _ in sized)
    if top <= 0:
        return ""
    picked = [t for s, t in sized if s >= top * 0.82]  # допускаем многострочный заголовок
    return _clean_narration(" ".join(picked))  # заголовок — одной фразой, без лишней точки


def _title_only(raw: str) -> str:
    """Только ТЕМА с титульного листа: чистим текст и выкидываем автора, группу, вуз, кафедру,
    источник и футер — остаётся сам заголовок (целиком, в т.ч. перенесённый на 2 строки)."""
    lines: list[str] = []
    for ln in re.split(r"[\r\n]+", raw or ""):
        s = " ".join(ln.split()).strip()
        s = re.sub(r"\bTestRoom\b", "", s, flags=re.I).strip()
        s = re.sub(r"^(?:\d{1,3}|[A-Za-zА-Яа-яЁё])\s*[.)]\s+", "", s).strip()
        if len(s) < 3 or re.fullmatch(r"[\d.\-–—/№:()%\s]+", s):
            continue
        low = s.lower()
        if any(low.startswith(p) for p in _TITLE_DROP):
            continue
        if _letters(s) < 3:
            continue  # OCR-мусор (значки/одиночные символы)
        lines.append(s.strip(" •-–—*·|.:;"))
    return " ".join(lines).strip()  # заголовок — одной фразой


def pdf_to_slides(pdf_bytes: bytes, *, max_slides: int, height: int,
                  lang: str = "ru") -> tuple[list[bytes], list[str]]:
    """PDF → (картинки страниц PNG, текст каждой страницы). Если у страницы нет текстового слоя
    (слайды-картинки) — распознаём OCR, иначе озвучивать было бы нечего. Тяжёлое — звать в потоке."""
    import pymupdf
    ol = _ocr_langs(lang)  # языки OCR по языку озвучки — быстрее, чем всё сразу

    imgs: list[bytes] = []
    texts: list[str] = []
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        for i in range(min(doc.page_count, max_slides)):
            page = doc.load_page(i)
            rect = page.rect
            scale = min(max(height / max(float(rect.height), 1.0), 0.3), 3.0)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            imgs.append(pix.tobytes("png"))
            if i == 0:  # титульный лист — озвучиваем ТОЛЬКО тему (заголовок), без ФИО/группы/вуза
                raw0 = (page.get_text("text") or "").strip()
                if len(raw0) >= 3:  # есть текстовый слой: берём крупный шрифт, иначе чистим как титул
                    topic = _page_topic(page) or _title_only(raw0)
                else:  # слайд-картинка → OCR и оставляем только заголовок
                    topic = _title_only(_ocr_page(page, ol))
                texts.append(topic)
                continue
            text = (page.get_text("text") or "").strip()
            if len(text) < 3:  # нет текстового слоя → OCR картинки страницы
                text = _ocr_page(page, ol) or text
            texts.append(_clean_narration(text))  # чистим: без номеров/подписей к фото, с паузами
    finally:
        doc.close()
    if not imgs:
        raise neuronai.NeuronAIError("В PDF нет страниц.")
    return imgs, texts


async def _normalize_corner(src: str, td: str, camh: int, *, max_sec: float = 25.0) -> str:
    """Ужимает клип камеры ОДИН раз до размера уголка (высота camh, 30 fps, без звука, обрезка
    по длине). Иначе наложение зацикливало бы большой клип в полном разрешении на всю
    презентацию — это минуты CPU и риск OOM на маленьком VPS."""
    out = os.path.join(td, "cam_norm.mp4")
    # crf 18 (почти без потерь) + lanczos — чтобы лектор в углу был чётким, а не «мыльным».
    # ВАЖНО: НЕ добавлять force_original_aspect_ratio к scale=-2 — он отменяет округление
    # ширины до чётной, и для вертикального клипа с телефона выходит нечётная ширина (напр. 137),
    # а libx264+yuv420p её не кодирует («Error while opening encoder … width or height»).
    # scale=-2:{camh} сам держит высоту camh и чётную ширину по пропорции.
    await _run(["ffmpeg", "-y", "-t", f"{max_sec}", "-i", src, "-an",
                "-vf", f"scale=-2:{camh}:flags=lanczos,fps=30,setsar=1",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", out], timeout=180.0)
    return out


async def _silence(path: str, sec: float = 2.2) -> None:
    """Короткая тишина (для слайда без текста — чтобы он просто подержался на экране)."""
    await _run(["ffmpeg", "-y", "-f", "lavfi", "-t", f"{sec}", "-i",
                "anullsrc=r=44100:cl=mono", "-c:a", "libmp3lame", "-b:a", "96k", path])


async def build_from_images(slide_images: list[bytes], narrations: list[str], voice_id: str, *,
                            lang: str = "ru", corner_clip_path: str | None = None,
                            title: str = "presentation", speed: float | None = None) -> tuple[str, bytes]:
    """Собирает видео из ГОТОВЫХ картинок слайдов + озвучки клоном (narrations[i] на слайд).
    Пустой текст слайда → короткая тишина. Общий движок для PDF-загрузки и ИИ-слайдов."""
    if not neuronai.is_enabled():
        raise neuronai.NeuronAIError("Озвучка (NeuronAI) не подключена.")
    n = min(len(slide_images), settings.videopres_max_slides)
    slide_images = slide_images[:n]
    narrations = (list(narrations) + [""] * n)[:n]
    if not slide_images:
        raise neuronai.NeuronAIError("Нет слайдов для видео.")

    # Скорость: если не задана явно — берём из настроек (по умолчанию чуть медленнее, разборчивее).
    if speed is None:
        speed = settings.videopres_speed

    H = max(360, settings.videopres_height)
    W = (H * 16 // 9) // 2 * 2  # чётная ширина 16:9

    with tempfile.TemporaryDirectory() as td:
        audio_paths: list[str] = []
        durations: list[float] = []
        img_paths: list[str] = []
        had_text = any((t or "").strip() for t in narrations)
        voiced_ok = [False] * len(narrations)
        fail_reasons: list[str] = []

        async def _voice_slide(i: int, text: str) -> None:
            """Озвучить один слайд в a{i}.mp3 (или тишина при пустом тексте/сбое)."""
            ap = os.path.join(td, f"a{i}.mp3")
            spoken = (text or "").strip()
            if not spoken:
                await _silence(ap)
                return
            async with _tts_lock:  # ограничиваем одновременные запросы к NeuronAI
                try:
                    audio = await neuronai.synthesize(spoken[:900], voice_id, language=lang,
                                                      speed=speed, quality="high")
                except Exception as e:  # ЛЮБОЙ сбой слайда → тишина, всё видео не рушим
                    fail_reasons.append(str(e))
                    await _silence(ap)
                    return
            with open(ap, "wb") as f:
                f.write(audio)
            voiced_ok[i] = True

        # Озвучиваем слайды ПАРАЛЛЕЛЬНО (с ограничением) — последовательно это главный тормоз.
        await asyncio.gather(*(_voice_slide(i, t) for i, t in enumerate(narrations)))

        # был текст, но ничего не озвучилось — не отдаём немое видео, объясняем причину
        if had_text and not any(voiced_ok):
            if any(("balance" in r.lower() or "кредит" in r.lower()) for r in fail_reasons):
                raise neuronai.NeuronAIError(
                    "Закончились кредиты озвучки (NeuronAI). Пополните баланс на my.neuronai.uz "
                    "и попробуйте снова.")
            raise neuronai.NeuronAIError("Не удалось озвучить презентацию, попробуйте ещё раз.")

        # Длительности и картинки — строго по порядку слайдов
        for i, img in enumerate(slide_images):
            ap = os.path.join(td, f"a{i}.mp3")
            durations.append(max(1.2, await _probe_duration(ap)) + 0.35)  # хвост-пауза между слайдами
            audio_paths.append(ap)
            p = os.path.join(td, f"s{i}.png")
            with open(p, "wb") as f:
                f.write(img)
            img_paths.append(p)

        # список кадров с длительностями (concat demuxer) — последний кадр дублируем (требование формата)
        with open(os.path.join(td, "imgs.txt"), "w") as f:
            for p, d in zip(img_paths, durations):
                f.write(f"file '{p}'\nduration {d:.3f}\n")
            f.write(f"file '{img_paths[-1]}'\n")
        # список аудио для склейки
        with open(os.path.join(td, "auds.txt"), "w") as f:
            for p in audio_paths:
                f.write(f"file '{p}'\n")

        out = os.path.join(td, "out.mp4")
        # 3) ТЯЖЁЛАЯ часть — под очередью (один рендер за раз)
        async with _render_lock:
            # склеиваем аудио в одну дорожку
            voice = os.path.join(td, "voice.m4a")
            await _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", os.path.join(td, "auds.txt"),
                        "-c:a", "aac", "-b:a", "128k", voice])
            # финальная сборка: слайды (под длительности) + голос + опц. камера в углу
            cmd = ["ffmpeg", "-y",
                   "-f", "concat", "-safe", "0", "-i", os.path.join(td, "imgs.txt"),
                   "-i", voice]
            if corner_clip_path:
                camh = int(H * 0.34) // 2 * 2  # уголок покрупнее → лектор виден чётче
                # ужимаем клип камеры заранее (до уголка) — тогда наложение дешёвое и не висит
                cam_src = await _normalize_corner(corner_clip_path, td, camh)
                cmd += ["-stream_loop", "-1", "-i", cam_src]
                # с камерой нужен нормальный fps (плавное видео в углу); fps на фоне ОБЯЗАТЕЛЕН:
                # слайды дают 1 кадр на слайд, а overlay синхронит выдачу по кадрам фона.
                # Качественнее кодируем (лектор не должен быть «мыльным»): preset veryfast + crf 20.
                fps, preset, vq = 25, "veryfast", ["-crf", "20"]
                fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                      f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}[bg];"
                      f"[2:v]setsar=1[cam];"
                      f"[bg][cam]overlay=W-w-24:H-h-24:shortest=0[v]")
                maps = ["-map", "[v]", "-map", "1:a"]
            else:
                # Слайд-шоу из статичных картинок: 30 fps не нужен. Низкий fps + tune stillimage
                # кратно ускоряют кодирование на слабом VPS (меньше кадров) — главная защита от «зависания».
                fps, preset, vq = 10, "ultrafast", ["-tune", "stillimage"]
                fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                      f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[v]")
                maps = ["-map", "[v]", "-map", "1:a"]
            cmd += ["-filter_complex", fc, *maps,
                    "-c:v", "libx264", "-preset", preset, *vq, "-threads", "0",
                    "-pix_fmt", "yuv420p", "-r", str(fps),
                    "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", out]
            # до 25 слайдов + камера → видео длинное, даём больше времени на кодирование
            await _run(cmd, timeout=600.0)

        with open(out, "rb") as f:
            data = f.read()
    safe = "".join(ch for ch in title if ch.isalnum() or ch in " -_").strip() or "presentation"
    return f"{safe[:50]}.mp4", data


async def build(title: str, subtitle: str, slides: list[dict], voice_id: str, *,
                lang: str = "ru", corner_clip_path: str | None = None,
                sources: list[str] | None = None, theme: str | None = None,
                speed: float | None = None) -> tuple[str, bytes]:
    """ИИ-слайды (из текста) → видео: рисуем слайды картинками и озвучиваем заголовок+пункты."""
    import io

    slides = [s for s in (slides or []) if (s.get("title") or s.get("bullets"))][: settings.videopres_max_slides]
    if not slides:
        raise neuronai.NeuronAIError("Нет слайдов для видео.")
    pil = render_slides(title, subtitle, slides, sources=sources, theme=theme, lang=lang,
                        cover=False, references=False)
    images: list[bytes] = []
    for im in pil[: len(slides)]:
        b = io.BytesIO(); im.save(b, "PNG"); images.append(b.getvalue())
    narrations = [_narration(sl) for sl in slides]
    return await build_from_images(images, narrations, voice_id, lang=lang,
                                   corner_clip_path=corner_clip_path, title=title, speed=speed)


async def assemble_hybrid(intro_path: str, slideshow_path: str, out_path: str, *,
                          width: int = 1280, height: int = 720, fps: int = 25,
                          crf: int = 20, timeout: float = 420.0) -> str:
    """Склеить гибрид: вступление (lipsync-видео студента на весь экран) + слайд-шоу.

    Оба куска приводим к одному формату (WxH, fps, yuv420p, аудио AAC стерео) и соединяем
    фильтром concat — устойчиво к разным разрешениям/частоте/ориентации входов. Если у куска
    нет аудио — ffmpeg это обработать не сможет, поэтому гарантируем дорожку заранее (anullsrc).

    Возвращает out_path. Тяжёлая операция — под нашим _render_lock у вызывающего.
    """
    W, H = width, height

    async def _has_audio(p: str) -> bool:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
            "stream=index", "-of", "csv=p=0", p,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await proc.communicate()
        return bool(out.strip())

    # Нормализуем видео+аудио каждого куска по отдельности (общий формат), потом конкатенируем.
    td = os.path.dirname(out_path) or "."
    norm: list[str] = []
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
          f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p")
    for i, src in enumerate((intro_path, slideshow_path)):
        dst = os.path.join(td, f"_seg{i}.mp4")
        cmd = ["ffmpeg", "-y", "-i", src]           # вход 0 — всегда сам кусок
        if await _has_audio(src):
            audio_map, extra = "0:a", []
        else:                                        # нет дорожки — подставляем тишину (вход 1)
            cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
            audio_map, extra = "1:a", ["-shortest"]
        cmd += ["-map", "0:v", "-map", audio_map,
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                *extra, dst]
        await _run(cmd, timeout=timeout)
        norm.append(dst)

    # concat demuxer: куски уже в едином формате -> быстрая склейка без перекодирования.
    listf = os.path.join(td, "_hybrid_list.txt")
    with open(listf, "w") as f:
        for p in norm:
            f.write(f"file '{os.path.abspath(p)}'\n")
    await _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listf,
                "-c", "copy", "-movflags", "+faststart", out_path], timeout=timeout)
    for p in (*norm, listf):
        with contextlib.suppress(Exception):
            os.remove(p)
    return out_path
