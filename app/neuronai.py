"""Клиент NeuronAI: клонирование голоса + озвучка (TTS) + распознавание (STT).

Используется для фичи «видео-презентация»: клон голоса студента читает слайды.
База и ключ — в настройках (NEURONAI_API_KEY). Авторизация — Bearer-токен.
Док: https://docs.neuronai.uz/api/reference/
"""
from __future__ import annotations

import asyncio

import httpx

from .config import settings


class NeuronAIError(Exception):
    """Ошибка вызова NeuronAI (сеть/валидация/сервер). message — что показать пользователю."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def is_enabled() -> bool:
    return bool(settings.neuronai_api_key)


def _headers() -> dict:
    # Прокси может подставлять ключ сам; но на сервере читаем из настроек напрямую.
    return {"Authorization": f"Bearer {settings.neuronai_api_key}"}


def _base() -> str:
    return settings.neuronai_base.rstrip("/")


async def create_voice(ref_audio: bytes, ref_text: str, name: str, language: str,
                       *, filename: str = "ref.mp3", content_type: str = "audio/mpeg",
                       category: str = "educational") -> str:
    """Создаёт клон голоса из записи 10–15 сек (+ её текст). Возвращает voice_id.

    ref_audio: WAV/MP3/OGG/FLAC, до 10 МБ, 10–15 сек. ref_text: что сказано, слово в слово."""
    if not is_enabled():
        raise NeuronAIError("Озвучка (NeuronAI) не подключена.")
    files = {"ref_audio": (filename, ref_audio, content_type)}
    data = {"name": name[:120], "language": language, "ref_text": ref_text[:1000], "category": category}
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(f"{_base()}/tts/voices", headers=_headers(), data=data, files=files)
    except httpx.HTTPError as e:
        raise NeuronAIError(f"NeuronAI недоступен: {e}")
    if r.status_code not in (200, 201):
        raise NeuronAIError(_err_text(r, "Не удалось создать клон голоса"))
    vid = (r.json().get("data") or {}).get("id")
    if not vid:
        raise NeuronAIError("NeuronAI не вернул id голоса.")
    return vid


async def synthesize(text: str, voice_id: str | None, *, language: str = "ru",
                     quality: str = "standard", speed: float | None = None,
                     fmt: str = "mp3") -> bytes:
    """Озвучивает text голосом voice_id (клон) или стоковым. Возвращает аудио-байты (mp3)."""
    if not is_enabled():
        raise NeuronAIError("Озвучка (NeuronAI) не подключена.")
    body: dict = {"text": text, "language": language, "quality": quality, "format": fmt}
    if voice_id:
        body["voice_id"] = voice_id
    if speed is not None:
        body["speed"] = max(0.5, min(float(speed), 2.0))
    last: Exception | None = None
    for attempt in range(2):  # ретрай при серверных сбоях NeuronAI («try again later» / 5xx)
        try:
            # жёсткий тайм-аут: один застрявший вызов не должен подвешивать всю сборку видео
            async with httpx.AsyncClient(timeout=httpx.Timeout(75.0, connect=15.0)) as client:
                r = await client.post(f"{_base()}/tts/synthesize", headers=_headers(), json=body)
        except httpx.HTTPError as e:
            last = NeuronAIError(f"NeuronAI недоступен: {e}")
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        if r.status_code == 200:
            return r.content
        if r.status_code >= 500 and attempt < 1:
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        raise NeuronAIError(_err_text(r, "Не удалось озвучить текст"))
    raise last or NeuronAIError("Не удалось озвучить текст.")


async def transcribe(audio: bytes, *, language: str = "auto",
                     filename: str = "a.mp3", content_type: str = "audio/mpeg") -> dict:
    """Распознаёт речь. Возвращает {text, language, duration_seconds}. Для авто-текста образца."""
    if not is_enabled():
        raise NeuronAIError("Распознавание (NeuronAI) не подключено.")
    files = {"file": (filename, audio, content_type)}
    data = {"language": language}
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(f"{_base()}/stt/transcribe", headers=_headers(), data=data, files=files)
    except httpx.HTTPError as e:
        raise NeuronAIError(f"NeuronAI недоступен: {e}")
    if r.status_code != 200:
        raise NeuronAIError(_err_text(r, "Не удалось распознать запись"))
    d = r.json().get("data") or {}
    return {"text": d.get("text", ""), "language": d.get("language", ""),
            "duration_seconds": d.get("duration_seconds", 0)}


async def balance() -> float:
    """Остаток кредитов (для проверки ключа/лимита)."""
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(f"{_base()}/balance", headers=_headers())
    if r.status_code != 200:
        raise NeuronAIError(_err_text(r, "Не удалось получить баланс"))
    return float((r.json().get("data") or {}).get("balance", 0))


def _err_text(r: httpx.Response, fallback: str) -> str:
    try:
        j = r.json()
        msg = (j.get("error") or {}).get("message") or j.get("message")
        if msg:
            return f"{fallback}: {msg}"
    except Exception:
        pass
    return f"{fallback} (код {r.status_code})."
