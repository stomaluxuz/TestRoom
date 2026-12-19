"""Настройки проекта. Все значения берутся из файла .env или переменных окружения."""
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _ids(value: str) -> set[int]:
    return {int(x) for x in value.replace(" ", "").split(",") if x}


def _library_dir() -> str:
    """Папка для файлов библиотеки. Явный LIBRARY_DIR, иначе рядом с файлом SQLite-базы."""
    env = os.getenv("LIBRARY_DIR", "").strip()
    if env:
        return env
    url = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./testbot.db")
    if url.startswith("sqlite") and ":///" in url:
        db_path = url.split(":///", 1)[-1]
        if db_path:
            return os.path.join(os.path.dirname(db_path) or ".", "library")
    return "./library"


def _webapp_url() -> str:
    """Публичный адрес Mini App. На Railway берётся автоматически из RAILWAY_PUBLIC_DOMAIN."""
    url = os.getenv("WEBAPP_URL", "").strip()
    if url:
        return url
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    return f"https://{domain}" if domain else ""


@dataclass
class Settings:
    # Токен бота от @BotFather
    bot_token: str = field(default_factory=lambda: os.getenv("BOT_TOKEN", ""))
    # Telegram ID админов через запятую (узнать свой ID: @userinfobot)
    admin_ids: set[int] = field(default_factory=lambda: _ids(os.getenv("ADMIN_IDS", "")))
    # Публичный https-адрес, по которому открывается Mini App
    webapp_url: str = field(default_factory=_webapp_url)
    # Юзернейм бота (без @), для ссылки на карточке результата. По умолчанию — рабочий бот;
    # при старте getMe подтвердит/обновит его автоматически (см. setup_bot).
    bot_username: str = field(default_factory=lambda: os.getenv("BOT_USERNAME", "testroom_ai").lstrip("@"))
    # База данных. По умолчанию SQLite-файл рядом с проектом.
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./testbot.db")
    )
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "8080")))
    # Запускать ли Telegram-бота вместе с сервером (0 — только сервер Mini App)
    run_bot: bool = field(default_factory=lambda: os.getenv("RUN_BOT", "1") == "1")
    # Режим разработки: вход в Mini App из обычного браузера без Telegram.
    # НИКОГДА не включайте на рабочем сервере.
    dev_auth: bool = field(default_factory=lambda: os.getenv("DEV_AUTH", "0") == "1")

    # ИИ (Anthropic Claude) для генерации презентаций по теме. Пусто — ИИ-режим выключен.
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"))

    # RAG: эмбеддинги библиотеки (Voyage AI). Пусто — RAG выключен, генерация как раньше.
    voyage_api_key: str = field(default_factory=lambda: os.getenv("VOYAGE_API_KEY", ""))
    voyage_model: str = field(default_factory=lambda: os.getenv("VOYAGE_MODEL", "voyage-3.5-lite"))

    # Видео-презентации: озвучка + клон голоса (NeuronAI). Пусто — фича выключена (кнопка скрыта).
    neuronai_api_key: str = field(default_factory=lambda: os.getenv("NEURONAI_API_KEY", ""))
    neuronai_base: str = field(default_factory=lambda: os.getenv("NEURONAI_BASE", "https://my.neuronai.uz/api/v1"))
    # Параметры сборки видео (лёгкие под 1 ГБ VPS): разрешение, лимит слайдов/длины, очередь=1.
    videopres_height: int = field(default_factory=lambda: int(os.getenv("VIDEOPRES_HEIGHT", "720")))
    videopres_max_slides: int = field(default_factory=lambda: int(os.getenv("VIDEOPRES_MAX_SLIDES", "25")))
    # Скорость озвучки (0.5–2; <1 — медленнее/разборчивее). По умолчанию чуть медленнее обычного.
    videopres_speed: float = field(default_factory=lambda: float(os.getenv("VIDEOPRES_SPEED", "0.9")))
    # Видео-презентация ВРЕМЕННО СКРЫТА (дорабатываем). Вернуть — "0"→"1" ниже или env VIDEOPRES_ENABLED=1.
    videopres_enabled: bool = field(default_factory=lambda: os.getenv("VIDEOPRES_ENABLED", "0") not in ("0", "false", "False", ""))

    # Фича «ИИ-репетитор». Модель диалога — дешёвая (персонаж держится на системном промпте).
    ai_tutor_model: str = field(default_factory=lambda: os.getenv("AI_TUTOR_MODEL", "claude-haiku-5-5"))
    # Озвучка реплик (ElevenLabs). Пока доступ только у админа.
    # Отдельный движок от NeuronAI. Пусто (ключ ИЛИ голос) — фича выключена (кнопка скрыта).
    # КОНКРЕТНЫЙ голос выбираем позже — вписать его id в ELEVENLABS_VOICE_ID, код не трогать.
    elevenlabs_api_key: str = field(default_factory=lambda: os.getenv("ELEVENLABS_API_KEY", ""))
    elevenlabs_base: str = field(default_factory=lambda: os.getenv("ELEVENLABS_BASE", "https://api.elevenlabs.io/v1"))
    # Модель. eleven_turbo_v2_5 — быстрая (задержка ~0.4 с против ~2.8 с у v3 на короткой реплике;
    # на проде v3 как preview-модель ещё и стоит в очереди → отставание голоса на десятки секунд).
    # Для живого диалога важна скорость → turbo. Тёплое русское произношение сохраняется.
    # Варианты: eleven_flash_v2_5 — ещё быстрее, качество чуть ниже; eleven_v3 — выразительная и
    # понимает актёрские теги [sarcastic]/[yelling], но МЕДЛЕННАЯ (теги работают только на v3).
    # eleven_multilingual_v2 — ровная, средняя по скорости. Задаётся через env ELEVENLABS_MODEL.
    elevenlabs_model: str = field(default_factory=lambda: os.getenv("ELEVENLABS_MODEL", "eleven_turbo_v2_5"))
    # Голос заведующего. По умолчанию — George (JBFqnCBsd6RMkjVDRZzb): глубокий зрелый мужской,
    # стандартный (premade) голос — работает даже на БЕСПЛАТНОМ тарифе ElevenLabs, русский
    # произносит через eleven_multilingual_v2 (с лёгким акцентом). Для нативного русского нужен
    # платный план + «библиотечный» голос, напр. Alexey LlfRWlOnd3NaQBSoUtnl или Maximus
    # GCJjzoSdli4nhmBTHdxv — задать через env ELEVENLABS_VOICE_ID. Голос должен быть доступен ключу.
    elevenlabs_voice_id: str = field(
        default_factory=lambda: os.getenv("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb").strip())
    # Экспрессия (0..1). Для v3 низкий stability = «Creative» режим: максимум эмоций, ярости и
    # резких всплесков. Высокий style усиливает актёрскую подачу.
    elevenlabs_stability: float = field(default_factory=lambda: float(os.getenv("ELEVENLABS_STABILITY", "0.2")))
    elevenlabs_similarity: float = field(default_factory=lambda: float(os.getenv("ELEVENLABS_SIMILARITY", "0.85")))
    elevenlabs_style: float = field(default_factory=lambda: float(os.getenv("ELEVENLABS_STYLE", "0.8")))
    # Актёрские теги подачи для eleven_v3 — добавляются в начало ТОЛЬКО озвучки (в тексте реплики
    # не видны). perf_tag — базовый тон (сарказм); rage_tag — для самых злых реплик (крик/ярость).
    # Пусто в perf_tag → подача выключена целиком. Только для моделей v3.
    elevenlabs_perf_tag: str = field(default_factory=lambda: os.getenv("ELEVENLABS_PERF_TAG", "[sarcastic]"))
    elevenlabs_rage_tag: str = field(default_factory=lambda: os.getenv("ELEVENLABS_RAGE_TAG", "[yelling]"))
    # Лимит длины одной реплики (символы) — защита от случайного дорогого запроса.
    elevenlabs_max_chars: int = field(default_factory=lambda: int(os.getenv("ELEVENLABS_MAX_CHARS", "600")))
    # Распознавание речи (Scribe). У API-ключа должно быть разрешение speech_to_text.
    elevenlabs_stt_model: str = field(default_factory=lambda: os.getenv("ELEVENLABS_STT_MODEL", "scribe_v1"))

    # Google Cloud Text-to-Speech — ОСНОВНОЙ движок озвучки тьютора, если задан ключ
    # (символьный тариф: Wavenet 4 млн/мес бесплатно, хватает с запасом). Ключ отправляется
    # в заголовке X-goog-api-key. Голос по умолчанию — ru-RU-Wavenet-D (мужской, зрелый);
    # у русского нет Neural2, зато Wavenet стабилен. Можно поменять на ru-RU-Chirp3-HD-<Name>
    # через GOOGLE_TTS_VOICE. Пусто в ключе → используется ElevenLabs.
    google_tts_api_key: str = field(default_factory=lambda: os.getenv("GOOGLE_TTS_API_KEY", ""))
    # Голос. Chirp3-HD — новейшее, живое поколение (мужские ru-RU: Charon, Fenrir, Orus, Puck;
    # Charon — глубокий, солидный). Wavenet звучит «по-роботски». Меняется через GOOGLE_TTS_VOICE.
    google_tts_voice: str = field(default_factory=lambda: os.getenv("GOOGLE_TTS_VOICE", "ru-RU-Chirp3-HD-Charon"))
    google_tts_lang: str = field(default_factory=lambda: os.getenv("GOOGLE_TTS_LANG", "ru-RU"))
    google_tts_rate: float = field(default_factory=lambda: float(os.getenv("GOOGLE_TTS_RATE", "1.0")))
    # Google Cloud Speech-to-Text — распознавание речи «Зав. отделения» тем же ключом
    # (нужно включить Cloud Speech-to-Text API в проекте). Запись перекодируется в FLAC 16к
    # через ffmpeg (iPhone пишет m4a, его Google напрямую не принимает). Основной язык + запасные.
    google_stt_lang: str = field(default_factory=lambda: os.getenv("GOOGLE_STT_LANG", "ru-RU"))
    google_stt_alt_langs: list = field(default_factory=lambda: [
        s.strip() for s in os.getenv("GOOGLE_STT_ALT_LANGS", "uz-UZ,en-US").split(",") if s.strip()])

    # Генерация песен (по умолчанию fal.ai — оплата по факту, без месячного минимума).
    # Пусто — услуга «Песня» выключена (кнопка скрыта, списаний нет).
    song_api_key: str = field(default_factory=lambda: os.getenv("SONG_API_KEY", "") or os.getenv("FAL_KEY", ""))
    song_model: str = field(default_factory=lambda: os.getenv("SONG_MODEL", "fal-ai/minimax-music"))
    song_base: str = field(default_factory=lambda: os.getenv("SONG_BASE", "https://queue.fal.run"))
    # Формат ключа в заголовке: fal — «Key», bearer — «Bearer».
    song_auth_scheme: str = field(default_factory=lambda: os.getenv("SONG_AUTH_SCHEME", "Key"))
    # Размерность векторов (Voyage voyage-3.5-lite: 256/512/1024/2048). 512 — компромисс память/качество.
    embed_dim: int = field(default_factory=lambda: int(os.getenv("EMBED_DIM", "512")))
    # Сколько кусков библиотеки отдавать в контекст генерации.
    rag_top_k: int = field(default_factory=lambda: int(os.getenv("RAG_TOP_K", "6")))
    # Картинки ИЗ КНИГ библиотеки как источник фото для слайдов (вырезаем иллюстрации из PDF,
    # подписываем зрением, ищем по теме). Выключено по умолчанию: включать LIBRARY_FIGURES=1.
    # ВНИМАНИЕ: это копирайтные учебники — включать на усмотрение оператора.
    # Включать ОСОЗНАННО через LIBRARY_FIGURES=1 (стартует фоновая резка фигур из книг — тяжело).
    library_figures_enabled: bool = field(default_factory=lambda: os.getenv("LIBRARY_FIGURES", "0") == "1")
    # Сколько фигур из книги подмешивать в кандидаты на слайд (их финально оценит зрение).
    library_figures_topk: int = field(default_factory=lambda: int(os.getenv("LIBRARY_FIGURES_TOPK", "3")))
    # Когда резать иллюстрации из одобренной книги (режет = тяжело: 1 vision + 1 эмбеддинг на фигуру):
    #   background — сразу в фоне (одобрение не ждёт, книги обрабатываются по одной за раз);
    #   night      — откладывать до ночного часа (под нагрузкой: днём ничего не режем).
    library_figures_mode: str = field(default_factory=lambda: os.getenv("LIBRARY_FIGURES_MODE", "background"))
    # Час (местный, 0–23), в который в режиме night обрабатываются накопившиеся книги.
    library_figures_night_hour: int = field(default_factory=lambda: int(os.getenv("LIBRARY_FIGURES_NIGHT_HOUR", "3")))
    # Фото-этап: защита от зависаний при медленном/мёртвом источнике. Одна генерация не должна
    # занимать минуты и подвешивать Mini App на маленьком сервере.
    #   PHOTO_BUDGET_SEC — общий лимит времени на подбор фото для всей презентации (потом
    #     слайды, что не успели, остаются без фото; логика выбора та же);
    #   PHOTO_DL_TIMEOUT / PHOTO_API_TIMEOUT — таймаут одной загрузки картинки / запроса к источнику.
    photo_budget_sec: int = field(default_factory=lambda: int(os.getenv("PHOTO_BUDGET_SEC", "75")))
    photo_dl_timeout: float = field(default_factory=lambda: float(os.getenv("PHOTO_DL_TIMEOUT", "7")))
    photo_api_timeout: float = field(default_factory=lambda: float(os.getenv("PHOTO_API_TIMEOUT", "8")))
    # Порог косинусной близости: ниже — считаем, что в библиотеке релевантного нет.
    # 0.55 — чтобы по чужой теме (нет подходящих книг) не подсовывались нерелевантные куски.
    rag_min_score: float = field(default_factory=lambda: float(os.getenv("RAG_MIN_SCORE", "0.55")))
    # Пауза (сек) между запросами при БЭКОФИЛЛЕ. На платном тарифе Voyage лимиты высокие —
    # пейсинг почти не нужен. На бесплатном (3 RPM) поднимите RAG_BACKFILL_PACE=22 в .env.
    rag_backfill_pace: float = field(default_factory=lambda: float(os.getenv("RAG_BACKFILL_PACE", "0.5")))
    # Макс. оценка токенов на один запрос эмбеддингов. Платный Voyage допускает большие запросы;
    # на бесплатном (без карты) выставьте EMBED_MAX_TOKENS_PER_REQ=3000 в .env.
    embed_max_tokens_per_req: int = field(default_factory=lambda: int(os.getenv("EMBED_MAX_TOKENS_PER_REQ", "100000")))

    # OCR сканов: сканированные PDF (картинки без текстового слоя) распознаём в фоне, чтобы они
    # тоже попадали в поиск по библиотеке (RAG). Нужен системный tesseract-ocr + языковые пакеты
    # (rus/uzb/uzb_cyrl/eng) на сервере; если его нет — фича тихо выключается (скан просто не
    # индексируется, как раньше). Распознаём ТОЛЬКО одобренные книги, по одной за раз, в фоне.
    ocr_enabled: bool = field(default_factory=lambda: os.getenv("OCR_ENABLED", "1") == "1")
    ocr_langs: str = field(default_factory=lambda: os.getenv("OCR_LANGS", "rus+uzb+eng"))
    ocr_dpi: int = field(default_factory=lambda: int(os.getenv("OCR_DPI", "200")))
    ocr_max_pages: int = field(default_factory=lambda: int(os.getenv("OCR_MAX_PAGES", "500")))
    # Порог «это скан»: если из PDF извлеклось меньше этого числа символов на страницу —
    # считаем страницы сканом и ставим книгу в очередь на OCR.
    ocr_min_chars_per_page: int = field(default_factory=lambda: int(os.getenv("OCR_MIN_CHARS_PER_PAGE", "80")))
    # Троттлинг OCR, чтобы фоновое распознавание сканов НЕ забивало процессор маленького сервера
    # и бот/генерация не тормозили: пауза между страницами и между книгами (отдаём CPU боту).
    ocr_page_pause: float = field(default_factory=lambda: float(os.getenv("OCR_PAGE_PAUSE", "0.5")))
    ocr_book_pause: float = field(default_factory=lambda: float(os.getenv("OCR_BOOK_PAUSE", "5")))

    # Лимиты бесплатного тарифа
    # Сколько запусков теста (для группы) в день на бесплатном тарифе. 0 — без ограничения.
    free_max_sessions_per_day: int = field(default_factory=lambda: int(os.getenv("FREE_MAX_SESSIONS_PER_DAY", "1")))
    free_max_students: int = field(default_factory=lambda: int(os.getenv("FREE_MAX_STUDENTS", "30")))
    # Сколько презентаций в НЕДЕЛЮ можно создать бесплатному преподавателю (0 — без ограничения).
    free_max_pres_per_week: int = field(default_factory=lambda: int(os.getenv("FREE_MAX_PRES_PER_WEEK", "1")))
    # Максимум вопросов в ИИ-тесте на бесплатном тарифе. Больше (до 150) — только Pro/Pro+.
    free_max_questions: int = field(default_factory=lambda: int(os.getenv("FREE_MAX_QUESTIONS", "30")))
    # Часовой пояс для границы «дня» (Узбекистан = UTC+5).
    tz_offset_hours: int = field(default_factory=lambda: int(os.getenv("TZ_OFFSET_HOURS", "5")))

    # Сколько генераций (презентация/тест) обрабатывать ОДНОВРЕМЕННО. Остальные ждут в очереди —
    # чтобы при наплыве сервер не падал по памяти. Значение под ~2 ГБ RAM; на мощнее — поднимайте.
    max_concurrent_gen: int = field(default_factory=lambda: int(os.getenv("MAX_CONCURRENT_GEN", "8")))

    # Папка для файлов электронной библиотеки. По умолчанию — рядом с файлом базы
    # (на хостинге — /var/lib/testroom/library, переживает деплой; локально — ./library).
    library_dir: str = field(default_factory=lambda: _library_dir())

    # Ежедневный бэкап базы: бот присылает копию файлом админам. 0 — выключить.
    backup_enabled: bool = field(default_factory=lambda: os.getenv("BACKUP_ENABLED", "1") == "1")
    # Час локального времени (UTC+tz_offset_hours), когда отправлять бэкап.
    backup_hour: int = field(default_factory=lambda: int(os.getenv("BACKUP_HOUR", "4")))

    # Монитор задержек event loop: ловит «подвисания» (когда что-то надолго заняло общий цикл
    # и бот/Mini App перестают отвечать всем). Отдельный поток следит за «пульсом» цикла и при
    # зависании дольше порога пишет в журнал (journalctl -u testroom | grep watchdog) предупреждение
    # и стек — КАКОЙ код застопорил цикл. Почти бесплатно; выключить — WATCHDOG=0.
    watchdog_enabled: bool = field(default_factory=lambda: os.getenv("WATCHDOG", "1") == "1")
    # Порог зависания в миллисекундах: дольше — пишем в журнал со стеком.
    watchdog_stall_ms: int = field(default_factory=lambda: int(os.getenv("WATCHDOG_STALL_MS", "500")))


settings = Settings()
