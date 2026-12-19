"""Клиент ElevenLabs: озвучка (TTS) для фичи «ИИ-репетитор».

Отдельный движок от NeuronAI (тот — для клона голоса студента в видео-презентациях).
Здесь — выразительный голос преподавателя-персонажа: короткие реплики читаются голосом
из настроек. Голос (voice_id) и модель задаются в .env — КОНКРЕТНЫЙ голос выбираем позже,
код от выбора не зависит. Пока доступ к фиче только у админа.

Ключ и база — в настройках (ELEVENLABS_API_KEY). Авторизация — заголовок xi-api-key.
Док: https://elevenlabs.io/docs/api-reference/text-to-speech
"""
from __future__ import annotations

import asyncio
import re

import httpx

from .config import settings


class ElevenLabsError(Exception):
    """Ошибка вызова ElevenLabs. message — что показать пользователю."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def is_enabled() -> bool:
    """Движок включён, только если задан и ключ, и голос по умолчанию.

    Пока голос не выбран (ELEVENLABS_VOICE_ID пуст) — фича тихо выключена, кнопка скрыта."""
    return bool(settings.elevenlabs_api_key and settings.elevenlabs_voice_id)


def _headers() -> dict:
    return {"xi-api-key": settings.elevenlabs_api_key, "Content-Type": "application/json"}


def stt_enabled() -> bool:
    """Распознавание речи (Scribe) требует только ключ (голос не нужен).

    Важно: у самого API-ключа в кабинете ElevenLabs должно быть включено разрешение
    speech_to_text — иначе вернётся 401 missing_permissions."""
    return bool(settings.elevenlabs_api_key)


async def transcribe(audio: bytes, *, filename: str = "voice.webm",
                     content_type: str = "audio/webm", language: str | None = None) -> dict:
    """Распознаёт речь через ElevenLabs Scribe. Возвращает {text, language}."""
    if not settings.elevenlabs_api_key:
        raise ElevenLabsError("Распознавание (ElevenLabs) не подключено.")
    data = {"model_id": settings.elevenlabs_stt_model}
    if language:
        data["language_code"] = language
    files = {"file": (filename, audio, content_type)}
    try:
        # multipart: заголовок только с ключом, Content-Type выставит httpx (boundary)
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=15.0)) as client:
            r = await client.post(f"{_base()}/speech-to-text",
                                  headers={"xi-api-key": settings.elevenlabs_api_key},
                                  data=data, files=files)
    except httpx.HTTPError as e:
        raise ElevenLabsError(f"ElevenLabs недоступен: {e}")
    if r.status_code != 200:
        raise ElevenLabsError(_err_text(r, "Не удалось распознать запись"))
    j = r.json()
    return {"text": (j.get("text") or "").strip(), "language": j.get("language_code", "")}


def _base() -> str:
    return settings.elevenlabs_base.rstrip("/")


# Сигналы настроения в самой реплике (чат и озвучка — разные вызовы, настроение не передаётся,
# поэтому определяем его по тексту ответа заведующего).
_RE_PROFAN = re.compile(r"чёрт|черт|блин|хрень|дерьм|задолбал|балбес|олух|двоечник|какого хрена|ни черта|офиге", re.I)
_RE_SIGH = re.compile(r"(^|[\s,—-])эх\b|ну вот|опять|снова|как всегда|боже|о господи|за что мне", re.I)
_RE_CAPS = re.compile(r"[А-ЯЁ]{4,}")  # слово капсом = акцент/напор


def _mood_tag(text: str) -> str:
    """Подбирает актёрский тег eleven_v3 по накалу реплики:
    — ЯРОСТЬ/КРИК ([shouting]) — когда реплика кричит: «?!», три и более «!», несколько слов
      КАПСОМ, или брань вместе с капсом;
    — раздражение ([annoyed]) — напор послабее: два «!», брань или одно слово капсом;
    — досада ([sighs]) — «эх», «опять», «снова» и т.п.;
    — иначе базовый тон ([sarcastic]).
    Пустой perf_tag → подача выключена. Все теги в образе циничного зава, мимо не бьёт."""
    base = (settings.elevenlabs_perf_tag or "").strip()
    if not base:
        return ""
    rage = (settings.elevenlabs_rage_tag or "").strip()
    caps = len(_RE_CAPS.findall(text))
    bang = text.count("!")
    hot = ("?!" in text) or bang >= 3 or caps >= 2 or bool(_RE_PROFAN.search(text) and _RE_CAPS.search(text))
    if rage and hot:
        return rage
    if bang >= 2 or _RE_PROFAN.search(text) or caps >= 1:
        return "[annoyed]"
    if _RE_SIGH.search(text):
        return "[sighs]"
    return base


def _stage(text: str, model: str) -> str:
    """Для моделей eleven_v3 добавляет актёрский тег подачи по настроению (напр. [sarcastic],
    [annoyed], [sighs]) в начало — это задаёт характер заведующего. Тег идёт ТОЛЬКО в озвучку,
    в тексте реплики его нет. Для не-v3 моделей теги читались бы вслух буквально — не добавляем."""
    if "v3" not in (model or ""):
        return text
    if text.lstrip().startswith("["):   # модель сама вставила ремарку — не дублируем
        return text
    tag = _mood_tag(text)
    return f"{tag} {text}" if tag else text


def _voice_settings() -> dict:
    """Настройки экспрессии. Ниже stability + выше style = живее и язвительнее."""
    return {
        "stability": settings.elevenlabs_stability,
        "similarity_boost": settings.elevenlabs_similarity,
        "style": settings.elevenlabs_style,
        "use_speaker_boost": True,
    }


async def synthesize(text: str, voice_id: str | None = None, *,
                     model_id: str | None = None, fmt: str = "mp3_44100_128") -> bytes:
    """Озвучивает text. voice_id/model_id не заданы — берём из настроек. Возвращает mp3-байты."""
    if not settings.elevenlabs_api_key:
        raise ElevenLabsError("Озвучка (ElevenLabs) не подключена.")
    vid = voice_id or settings.elevenlabs_voice_id
    if not vid:
        raise ElevenLabsError("Голос ещё не выбран (ELEVENLABS_VOICE_ID).")
    model = model_id or settings.elevenlabs_model
    body = {
        "text": _stage(text, model),
        "model_id": model,
        "voice_settings": _voice_settings(),
    }
    url = f"{_base()}/text-to-speech/{vid}"
    params = {"output_format": fmt}
    last: Exception | None = None
    for attempt in range(2):  # ретрай при серверных сбоях (5xx)
        try:
            # жёсткий тайм-аут: одна застрявшая озвучка не должна подвешивать цикл
            async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=15.0)) as client:
                r = await client.post(url, headers=_headers(), params=params, json=body)
        except httpx.HTTPError as e:
            last = ElevenLabsError(f"ElevenLabs недоступен: {e}")
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        if r.status_code == 200:
            return r.content
        if r.status_code >= 500 and attempt < 1:
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        raise ElevenLabsError(_err_text(r, "Не удалось озвучить текст"))
    raise last or ElevenLabsError("Не удалось озвучить текст.")


async def synthesize_timed(text: str, voice_id: str | None = None, *,
                           model_id: str | None = None, fmt: str = "mp3_44100_128") -> dict:
    """Озвучивает text и возвращает аудио ВМЕСТЕ с посимвольными таймкодами —
    для синхронного появления текста под речь (endpoint /with-timestamps).

    Возврат: {"audio_base64": str, "chars": [str], "starts": [float]}, где starts[i] —
    момент (сек) начала произнесения chars[i]. Для turbo/flash/multilingual теги не
    добавляются, поэтому chars совпадают с исходным текстом один-в-один."""
    if not settings.elevenlabs_api_key:
        raise ElevenLabsError("Озвучка (ElevenLabs) не подключена.")
    vid = voice_id or settings.elevenlabs_voice_id
    if not vid:
        raise ElevenLabsError("Голос ещё не выбран (ELEVENLABS_VOICE_ID).")
    model = model_id or settings.elevenlabs_model
    body = {
        "text": _stage(text, model),
        "model_id": model,
        "voice_settings": _voice_settings(),
    }
    url = f"{_base()}/text-to-speech/{vid}/with-timestamps"
    params = {"output_format": fmt}
    last: Exception | None = None
    for attempt in range(2):  # ретрай при серверных сбоях (5xx)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=15.0)) as client:
                r = await client.post(url, headers=_headers(), params=params, json=body)
        except httpx.HTTPError as e:
            last = ElevenLabsError(f"ElevenLabs недоступен: {e}")
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        if r.status_code == 200:
            j = r.json()
            al = j.get("alignment") or {}
            return {
                "audio_base64": j.get("audio_base64") or "",
                "chars": al.get("characters") or [],
                "starts": al.get("character_start_times_seconds") or [],
            }
        if r.status_code >= 500 and attempt < 1:
            await asyncio.sleep(1.0 * (attempt + 1))
            continue
        raise ElevenLabsError(_err_text(r, "Не удалось озвучить текст"))
    raise last or ElevenLabsError("Не удалось озвучить текст.")


def _err_text(r: httpx.Response, fallback: str) -> str:
    try:
        j = r.json()
        det = j.get("detail")
        if isinstance(det, dict):
            msg = det.get("message") or det.get("status")
        else:
            msg = det or j.get("message")
        if msg:
            return f"{fallback}: {msg}"
    except Exception:
        pass
    return f"{fallback} (код {r.status_code})."
