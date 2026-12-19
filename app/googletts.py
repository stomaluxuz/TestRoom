"""Клиент Google Cloud Text-to-Speech: озвучка (TTS) для фичи «ИИ-репетитор».

Основной движок озвучки, если задан GOOGLE_TTS_API_KEY. Символьный тариф Google
щедрый (Wavenet — 4 млн символов/мес бесплатно), поэтому подходит для живого
диалога лучше, чем маленькая бесплатная квота ElevenLabs. Голос ровный (дикторский),
характер заведующего несёт сам текст реплики.

Авторизация — заголовок X-goog-api-key (API-ключ Google Cloud с включённым
Cloud Text-to-Speech API). Док: https://cloud.google.com/text-to-speech/docs
"""
from __future__ import annotations

import asyncio
import base64

import httpx

from .config import settings


class GoogleTTSError(Exception):
    """Ошибка вызова Google TTS. message — что показать пользователю."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def is_enabled() -> bool:
    """Движок включён, только если задан API-ключ."""
    return bool(settings.google_tts_api_key)


async def synthesize(text: str, *, voice: str | None = None, lang: str | None = None,
                     fmt: str = "MP3") -> bytes:
    """Озвучивает text голосом из настроек. Возвращает mp3-байты."""
    key = settings.google_tts_api_key
    if not key:
        raise GoogleTTSError("Озвучка (Google TTS) не подключена.")
    voice_name = voice or settings.google_tts_voice
    lang_code = lang or settings.google_tts_lang
    audio_config = {"audioEncoding": fmt}
    # speakingRate шлём только если он отличается от 1.0 — у Chirp3-HD этот параметр
    # поддержан не всегда, а на значении по умолчанию он всё равно ничего не меняет.
    if abs(settings.google_tts_rate - 1.0) > 1e-6:
        audio_config["speakingRate"] = settings.google_tts_rate
    body = {
        "input": {"text": text},
        "voice": {"languageCode": lang_code, "name": voice_name},
        "audioConfig": audio_config,
    }
    url = "https://texttospeech.googleapis.com/v1/text:synthesize"
    headers = {"X-goog-api-key": key, "Content-Type": "application/json"}
    last: Exception | None = None
    for attempt in range(2):  # ретрай при серверных сбоях (5xx)
        try:
            # жёсткий тайм-аут: одна застрявшая озвучка не должна подвешивать цикл
            async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=15.0)) as client:
                r = await client.post(url, headers=headers, json=body)
        except httpx.HTTPError as e:
            last = GoogleTTSError(f"Google TTS недоступен: {e}")
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        if r.status_code == 200:
            b64 = (r.json() or {}).get("audioContent")
            if not b64:
                raise GoogleTTSError("Google TTS вернул пустой ответ.")
            return base64.b64decode(b64)
        if r.status_code >= 500 and attempt < 1:
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        raise GoogleTTSError(_err_text(r, "Не удалось озвучить текст"))
    raise last or GoogleTTSError("Не удалось озвучить текст.")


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
