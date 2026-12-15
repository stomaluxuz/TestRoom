"""Клиент Runware: клон голоса + озвучка (TTS) и lipsync (видео говорящего по аудио).

Назначение — переработанная «видео-презентация»: студент записывает короткое видео
и пишет текст; Runware клонирует его голос (HeyGen Voice), озвучивает текст этим
голосом и накладывает речь на видео (lip-sync), чтобы губы попадали в слова.

Почему вынесено на сторонний сервис: тяжёлая обработка (генерация видео) идёт на
серверах Runware, а не на нашем маленьком VPS — бот не виснет.

API Runware (raw REST):
  POST https://api.runware.ai/v1   Authorization: Bearer <KEY>
  тело — JSON-МАССИВ задач [{taskType, taskUUID, model, ...}], ответ {data:[...], errors:[...]}.
  Долгие задачи (видео) — deliveryMethod="async" + опрос getResponse по taskUUID.
  Статусы в data: processing / success / error.

Модели (ID — «AIR»), настраиваются через ENV:
  голос   RUNWARE_VOICE_MODEL   = heygen:voice@1.0-turbo   (клон + TTS, ~$0.000004/символ)
  lipsync RUNWARE_LIPSYNC_MODEL = pixverse:lipsync@1        (видео+аудио→видео, ~$0.0136/сек)

Ключ — RUNWARE_API_KEY. Нет ключа → функции выключены (как у neuronai/song).
Док: https://runware.ai/docs/models-api/
"""
from __future__ import annotations

import asyncio
import base64
import uuid

import httpx

from .config import settings


class RunwareError(Exception):
    """Ошибка вызова Runware. message — текст для пользователя/лога."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def is_enabled() -> bool:
    return bool(settings.runware_api_key)


def _endpoint() -> str:
    return settings.runware_base.rstrip("/")


def _headers() -> dict:
    # На сервере ключ читаем из настроек; в облачной сессии прокси подставит реальный.
    return {"Authorization": f"Bearer {settings.runware_api_key}",
            "Content-Type": "application/json"}


def data_uri(blob: bytes, mime: str) -> str:
    """Собрать data-URI (base64) для передачи небольшого файла как input'а.

    В ПРОДЕ входные файлы лучше отдавать ссылкой (R2/S3) — Runware скачает сам,
    и большие видео не раздувают JSON. data-URI удобен для теста/маленьких аудио."""
    return f"data:{mime};base64," + base64.b64encode(blob).decode("ascii")


def _err(items: list, fallback: str) -> str:
    for e in items or []:
        msg = e.get("message") if isinstance(e, dict) else None
        if msg:
            return f"{fallback}: {msg}"
    return fallback


async def _run_task(task: dict, *, result_keys: tuple[str, ...], timeout: float,
                    poll_every: float = 3.0) -> dict:
    """Отправить ОДНУ задачу (async) и дождаться результата через getResponse.

    task — объект задачи БЕЗ taskUUID/deliveryMethod (их проставим сами).
    result_keys — какие поля ждём в успешном ответе (например ('videoURL',)).
    Возвращает success-объект из data. Бросает RunwareError при ошибке/таймауте."""
    if not is_enabled():
        raise RunwareError("Runware не подключён (нет ключа).")
    task_uuid = str(uuid.uuid4())
    task = {**task, "taskUUID": task_uuid, "deliveryMethod": "async", "includeCost": True}
    url = _endpoint()

    def _pick(data: list) -> dict | None:
        for it in data or []:
            if not isinstance(it, dict) or it.get("taskUUID") != task_uuid:
                continue
            if str(it.get("status", "")).lower() == "error":
                raise RunwareError(_err([it], "Runware вернул ошибку"))
            if any(it.get(k) for k in result_keys):
                return it
        return None

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0)) as client:
        # 1) отправка задачи
        try:
            r = await client.post(url, headers=_headers(), json=[task])
        except httpx.HTTPError as e:
            raise RunwareError(f"Runware недоступен: {e}")
        if r.status_code in (401, 403):
            raise RunwareError("Runware: неверный или просроченный ключ.")
        if r.status_code == 402:
            raise RunwareError("Runware: недостаточно средств на счёте.")
        try:
            body = r.json()
        except Exception:
            raise RunwareError(f"Runware: неожиданный ответ (код {r.status_code}).")
        if r.status_code >= 400 and not isinstance(body, dict):
            raise RunwareError(f"Runware отклонил запрос (код {r.status_code}).")
        data = body.get("data") if isinstance(body, dict) else None
        errors = body.get("errors") if isinstance(body, dict) else None
        if errors and not data:
            raise RunwareError(_err(errors, "Runware отклонил запрос"))
        got = _pick(data or [])
        if got:
            return got

        # 2) опрос getResponse, пока не success/timeout
        poll = {"taskType": "getResponse", "taskUUID": task_uuid}
        waited = 0.0
        while waited < timeout:
            await asyncio.sleep(poll_every)
            waited += poll_every
            try:
                pr = await client.post(url, headers=_headers(), json=[poll])
                pb = pr.json()
            except Exception:
                continue
            got = _pick(pb.get("data") if isinstance(pb, dict) else [])
            if got:
                return got
            errs = pb.get("errors") if isinstance(pb, dict) else None
            if errs:
                # ошибка именно нашей задачи — прекращаем
                for e in errs:
                    if isinstance(e, dict) and e.get("taskUUID") == task_uuid:
                        raise RunwareError(_err([e], "Runware вернул ошибку"))
    raise RunwareError("Runware слишком долго обрабатывает задачу — попробуйте позже.")


async def clone_and_speak(text: str, *, ref_audio: str | None = None,
                          voice_id: str | None = None, language: str | None = None,
                          fmt: str = "MP3") -> dict:
    """Озвучить text голосом студента.

    Первый раз: передать ref_audio (URL/UUID/data-URI записи голоса) — Runware клонирует
      голос, озвучит text и ВЕРНЁТ voiceId (его сохраняем и переиспользуем).
    Потом: передать voice_id (без записи) — быстрее и без повторного клона.

    Возвращает {audio_url, voice_id, cost}.  (voice_id присутствует только при клоне.)
    """
    if not is_enabled():
        raise RunwareError("Озвучка (Runware) не подключена.")
    if not ref_audio and not voice_id:
        raise RunwareError("Нужен либо образец голоса, либо voice_id.")
    speech: dict = {"text": text[:5000]}
    if language:
        speech["language"] = language
    task: dict = {"taskType": "audioInference",
                  "model": settings.runware_voice_model,
                  "outputType": "URL", "outputFormat": fmt,
                  "speech": speech}
    if ref_audio:
        task["inputs"] = {"audio": ref_audio}  # клон из записи
    else:
        speech["voice"] = voice_id              # уже склонированный голос
    got = await _run_task(task, result_keys=("audioURL",), timeout=180)
    return {"audio_url": got.get("audioURL"),
            "voice_id": (got.get("outputs") or {}).get("voiceId") or voice_id,
            "cost": got.get("cost")}


async def lipsync(video: str, audio: str, *, fmt: str = "MP4", quality: int = 95) -> dict:
    """Наложить речь audio на видео говорящего video (губы попадают в слова).

    video / audio — URL, UUID Runware или data-URI. Возвращает {video_url, cost}.
    Выход хранит исходное разрешение (до 1080p). Модель — settings.runware_lipsync_model.
    ВНИМАНИЕ по длине: у части моделей (напр. Pruna) ролик режется до 60 сек —
    для длиннее собирайте по сегментам или берите модель без такого лимита."""
    if not is_enabled():
        raise RunwareError("Lipsync (Runware) не подключён.")
    task = {"taskType": "videoInference",
            "model": settings.runware_lipsync_model,
            "outputType": "URL", "outputFormat": fmt, "outputQuality": quality,
            "inputs": {"referenceVideos": [video], "audio": audio}}
    got = await _run_task(task, result_keys=("videoURL",), timeout=settings.runware_video_timeout)
    return {"video_url": got.get("videoURL"), "cost": got.get("cost")}


async def download(url: str, *, timeout: float = 120) -> bytes:
    """Скачать готовый файл (аудио/видео) по ссылке результата Runware.
    Ссылки живут ~7 дней — забирать сразу после готовности."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.content
