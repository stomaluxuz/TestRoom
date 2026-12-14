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
import os
import tempfile

from . import neuronai
from .config import settings
from .slides_pdf import render_slides

# Очередь = 1: одновременно идёт только ОДНА FFmpeg-склейка (защита 1 ГБ VPS от перегруза/OOM).
_render_lock = asyncio.Semaphore(1)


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


async def _run(cmd: list[str]) -> None:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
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


async def build(title: str, subtitle: str, slides: list[dict], voice_id: str, *,
                lang: str = "ru", corner_clip_path: str | None = None,
                sources: list[str] | None = None, theme: str | None = None,
                speed: float | None = None) -> tuple[str, bytes]:
    """Собирает видео-презентацию. voice_id — клон голоса студента (NeuronAI).
    corner_clip_path — путь к клипу «камера в углу» (опц.). Возвращает (имя.mp4, байты)."""
    if not neuronai.is_enabled():
        raise neuronai.NeuronAIError("Озвучка (NeuronAI) не подключена.")
    slides = [s for s in (slides or []) if (s.get("title") or s.get("bullets"))][: settings.videopres_max_slides]
    if not slides:
        raise neuronai.NeuronAIError("Нет слайдов для видео.")

    H = max(360, settings.videopres_height)
    W = (H * 16 // 9) // 2 * 2  # чётная ширина 16:9

    # 1) картинки слайдов (без обложки/литературы — ровно 1 картинка на озвученный слайд)
    images = render_slides(title, subtitle, slides, sources=sources, theme=theme, lang=lang,
                           cover=False, references=False)

    with tempfile.TemporaryDirectory() as td:
        # 2) озвучка каждого слайда + длительности
        audio_paths: list[str] = []
        durations: list[float] = []
        for i, sl in enumerate(slides):
            audio = await neuronai.synthesize(_narration(sl), voice_id, language=lang, speed=speed)
            ap = os.path.join(td, f"a{i}.mp3")
            with open(ap, "wb") as f:
                f.write(audio)
            d = await _probe_duration(ap)
            durations.append(max(1.2, d) + 0.35)  # маленький хвост-пауза между слайдами
            audio_paths.append(ap)

        # картинки на диск
        img_paths: list[str] = []
        for i, im in enumerate(images[: len(slides)]):
            p = os.path.join(td, f"s{i}.png")
            im.save(p)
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
                cmd += ["-stream_loop", "-1", "-i", corner_clip_path]
                camh = int(H * 0.30) // 2 * 2
                fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                      f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[bg];"
                      f"[2:v]scale=-2:{camh},setsar=1[cam];"
                      f"[bg][cam]overlay=W-w-24:H-h-24[v]")
                maps = ["-map", "[v]", "-map", "1:a"]
            else:
                fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                      f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[v]")
                maps = ["-map", "[v]", "-map", "1:a"]
            cmd += ["-filter_complex", fc, *maps,
                    "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", "30",
                    "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", out]
            await _run(cmd)

        with open(out, "rb") as f:
            data = f.read()
    safe = "".join(ch for ch in title if ch.isalnum() or ch in " -_").strip() or "presentation"
    return f"{safe[:50]}.mp4", data
