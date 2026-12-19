"""Клиент Google Cloud Speech-to-Text: распознавание речи для «Зав. отделения».

Использует тот же ключ, что и озвучка (GOOGLE_TTS_API_KEY), но нужно отдельно
включить в проекте «Cloud Speech-to-Text API». Запись с микрофона приходит в
разных форматах (webm/opus на Android, m4a/AAC на iPhone), а Google STT не
принимает m4a напрямую — поэтому любой вход перекодируем в FLAC 16кГц моно через
ffmpeg, затем шлём на speech:recognize (синхронно, для коротких реплик).

Авторизация — заголовок X-goog-api-key. Док: https://cloud.google.com/speech-to-text/docs
"""
from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import tempfile

import httpx

from .config import settings


class GoogleSTTError(Exception):
    """Ошибка вызова Google STT. message — что показать пользователю."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def is_enabled() -> bool:
    """Распознавание доступно, если задан ключ Google (общий с озвучкой)."""
    return bool(settings.google_tts_api_key)


def _ext(content_type: str, filename: str) -> str:
    ct = (content_type or "").lower()
    fn = (filename or "").lower()
    for key, ext in (("mp4", ".m4a"), ("m4a", ".m4a"), ("aac", ".m4a"), ("ogg", ".ogg"),
                     ("mpeg", ".mp3"), ("mp3", ".mp3"), ("wav", ".wav"), ("webm", ".webm")):
        if key in ct or fn.endswith(ext) or fn.endswith("." + key):
            return ext
    return ".webm"


def _to_flac(audio: bytes, content_type: str, filename: str) -> bytes:
    """Перекодирует любой вход в FLAC 16кГц моно через ffmpeg (блокирующе —
    вызывать через asyncio.to_thread)."""
    src = dst = None
    try:
        with tempfile.NamedTemporaryFile(suffix=_ext(content_type, filename), delete=False) as f:
            f.write(audio)
            src = f.name
        dst = src + ".flac"
        p = subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-i", src, "-ac", "1", "-ar", "16000", "-f", "flac", dst],
            capture_output=True, timeout=30)
        if p.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
            raise GoogleSTTError("Не удалось обработать запись (ffmpeg).")
        with open(dst, "rb") as g:
            return g.read()
    except subprocess.TimeoutExpired:
        raise GoogleSTTError("Обработка записи заняла слишком долго.")
    except FileNotFoundError:
        raise GoogleSTTError("На сервере нет ffmpeg для обработки записи.")
    finally:
        for path in (src, dst):
            if path:
                try:
                    os.unlink(path)
                except OSError:
                    pass


async def transcribe(audio: bytes, *, filename: str = "voice.webm",
                     content_type: str = "audio/webm", language: str | None = None) -> dict:
    """Распознаёт речь через Google STT. Возвращает {text, language}."""
    key = settings.google_tts_api_key
    if not key:
        raise GoogleSTTError("Распознавание (Google) не подключено.")
    flac = await asyncio.to_thread(_to_flac, audio, content_type, filename)
    config = {
        "encoding": "FLAC",
        "sampleRateHertz": 16000,
        "languageCode": language or settings.google_stt_lang,
        "enableAutomaticPunctuation": True,
    }
    if settings.google_stt_alt_langs:
        config["alternativeLanguageCodes"] = settings.google_stt_alt_langs
    body = {"config": config, "audio": {"content": base64.b64encode(flac).decode()}}
    url = "https://speech.googleapis.com/v1/speech:recognize"
    headers = {"X-goog-api-key": key, "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=15.0)) as client:
            r = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as e:
        raise GoogleSTTError(f"Google STT недоступен: {e}")
    if r.status_code != 200:
        raise GoogleSTTError(_err_text(r, "Не удалось распознать запись"))
    j = r.json() or {}
    parts = []
    for res in (j.get("results") or []):
        alts = res.get("alternatives") or []
        if alts and alts[0].get("transcript"):
            parts.append(alts[0]["transcript"].strip())
    return {"text": " ".join(parts).strip(), "language": config["languageCode"]}


def _err_text(r: httpx.Response, fallback: str) -> str:
    try:
        j = r.json()
        err = j.get("error")
        msg = err.get("message") if isinstance(err, dict) else None
        if msg:
            return f"{fallback}: {msg}"
    except Exception:
        pass
    return f"{fallback} (код {r.status_code})."
