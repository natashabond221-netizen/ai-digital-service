"""
Централизованная конфигурация через pydantic-settings.

Все секреты и параметры окружения читаются из backend/.env
и валидируются типами при старте приложения. Если обязательная
переменная не задана — приложение упадёт сразу, а не на первом
вызове.

Использование:
    from backend.core.settings import settings
    settings.openrouter_api_key
"""
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file="backend/.env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Общее окружение ---
    environment: Literal["dev", "staging", "prod"] = "dev"
    log_level: str = "INFO"

    # --- LLM-провайдеры ---
    openrouter_api_key: str | None = None
    # База OpenRouter API (без хвостового /v1). По умолчанию — прямой URL.
    # На VPS (РФ-IP) прямой маршрут к openrouter.ai режется ТСПУ (connect
    # timeout) — там в .env прописывается URL Cloudflare-Worker-прокси
    # (deploy/cloudflare/openrouter-proxy-worker.js), который ходит к
    # OpenRouter со своих не-РФ IP. Откат = убрать переменную из .env.
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Нативный Anthropic-эндпоинт ProxyAPI (Messages API, НЕ OpenAI-формат).
    # Зачем: с 13.08 прод ходит на ProxyAPI, а тот отдаёт 403 «Models for this
    # provider are maintained by our service separately» на ВСЕ модели
    # anthropic/openai/google через OpenAI-совместимый /openrouter/v1 — они
    # живут на отдельных нативных эндпоинтах. Цепочка молча спасалась
    # фолбэком на deepseek, то есть весь текст продукта девять дней шёл на
    # запасной модели. Пусто — маршрут выключен, модели `anthropic-native/*`
    # в цепочках не используются (откат = убрать переменную из .env).
    anthropic_native_base_url: str | None = None
    # Нативный OpenAI-маршрут ProxyAPI (тот же ключ OPENROUTER_API_KEY): распознавание голоса
    # ассистента Whisper'ом. 16.11: OpenRouter с прода — 403, gemini через ProxyAPI — тоже.
    proxyapi_openai_base_url: str = "https://api.proxyapi.ru/openai/v1"
    anthropic_api_key: str | None = None
    yandex_api_key: str | None = None
    yandex_folder_id: str | None = None
    sber_oauth_token: str | None = None  # Salute Speech / GigaChat

    # --- Источники данных ---
    dadata_api_key: str | None = None
    dadata_secret_key: str | None = None
    twogis_api_key: str | None = None
    # Демо-ключ 2ГИС не отдаёт бизнес-карточки (Places API): catalog возвращает
    # found=False даже на крупных компаниях. Нужна подписка «Показать бизнес на
    # карте» (от 21 700 ₽/мес). Пока не куплена — флаг false, 2ГИС пропускается.
    twogis_paid: bool = False

    # --- Apify: 2ГИС-карточки как источник контактов (спека 2026-08-04) ---
    # Kill-switch по умолчанию ВЫКЛ: актор платный (PAY_PER_EVENT), фича не
    # должна включаться сама после деплоя и не должна стрелять из тестов.
    apify_token: str | None = None
    apify_enabled: bool = False
    apify_actor_2gis: str = "m_mamaev~2gis-places-scraper"
    apify_actor_yandex: str = "m_mamaev~yandex-maps-places-scraper"  # Hunter «Найти по картам», 03.11
    # Старт актора стоит $0.03 против $0.003 за результат — отсюда батчинг.
    # Начинаем с 8: время прогона на пачку неизвестно, калибруется живой пробой.
    apify_batch_size: int = 8
    apify_max_charge_per_run_usd: float = 0.10
    apify_daily_budget_usd: float = 1.00
    apify_run_timeout_s: int = 300
    apify_min_match_score: float = 0.8
    # Защита от повторной оплаты за тех же лидов между прогонами.
    apify_recheck_ttl_days: int = 30

    # --- HH.ru API (с 2024 анонимный доступ закрыт, нужен OAuth-токен) ---
    # Регистрация приложения: https://dev.hh.ru/admin
    # Используется grant_type=client_credentials → access_token живёт ~14 дней.
    hh_client_id: str | None = None
    hh_client_secret: str | None = None

    # --- Outreach каналы ---
    tenchat_api_key: str | None = None
    unisender_go_api_key: str | None = None
    wazzup_api_key: str | None = None  # WhatsApp, отложен

    # --- Persistence ---
    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/ai_digital_service"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None

    # --- API / CORS ---
    # Список Origin'ов, которым разрешены CORS-запросы к API.
    # Tilda-страница для ROI-калькулятора живёт на *.tilda.ws — без её домена
    # браузер блокирует preflight (OPTIONS) и POST не уходит.
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "https://start-nascent-ram.tilda.ws",
            "https://tilda.ws",
            "https://tilda.cc",
            # Прод-домен Tilda-проекта (Sprint 7). С этой страницы Briefer
            # фетчит /webhooks/audit-tilda — без origin'а тут preflight 400.
            "https://aidigitalservice.ru",
            "https://www.aidigitalservice.ru",
        ]
    )

    # --- Поведение Pitch-Composer ---
    auto_send_outreach: bool = False  # human-in-the-loop по умолчанию
    pitch_daily_manual_review: int = 5  # первые N в день требуют ручного одобрения

    # --- Outreach (Sprint 3) ---
    # Канал по умолчанию для Outreach-узла. До POC TenChat — `manual` (без
    # реальной отправки). После — переключаем на `tenchat`. Email на Sprint 4.
    outreach_channel: str = "manual"
    # 152-ФЗ: список стадий, в которых отправка ЗАПРЕЩЕНА.
    outreach_blocked_stages: list[str] = Field(
        default_factory=lambda: ["unsubscribed", "lost"]
    )
    # Replies-агент: ниже этого confidence — стадия PENDING_REVIEW (ручная проверка).
    replies_autoclassify_threshold: float = 0.8
    # Tilda webhook: HMAC-секрет (sha256 от тела с этим ключом).
    tilda_webhook_secret: str | None = None
    # Audit webhook (Sprint 5 — Briefer/Tilda-аудит): простой Basic-Auth токен,
    # сверяется с заголовком `X-Audit-Token`. Tilda умеет добавлять кастомные
    # заголовки через JS-блок формы. Если секрет не задан — endpoint отдаёт 503
    # (в отличие от tilda_webhook_secret, тут жёстко: аудит-форма публичная,
    # без защиты можно заспамить базу).
    # DEPRECATED с v9.2 (2026-05-19): защита через статический токен была
    # небезопасной — приходилось класть его в публичный HTML-блок Tilda
    # (view-source = утечка). Заменён на HMAC-подпись URL (audit_hmac_secret).
    # Поле оставлено для отката; webhook на него больше не смотрит.
    audit_webhook_secret: str | None = None
    # HMAC-секрет для подписи audit-ссылок (v9.2, 2026-05-19).
    # Pain-Mapper при генерации URL подписывает (inn, type, exp) этим
    # секретом и вшивает &sig=… в ссылку. Webhook /webhooks/audit-tilda
    # проверяет подпись и не пускает submission без валидной sig.
    # Секрет живёт только на VPS, в pitch/HTML/браузер не уходит.
    # Если не задан — endpoint отдаёт 503 (как было с audit_webhook_secret).
    audit_hmac_secret: str | None = None
    # TTL для audit-ссылок в днях. После истечения exp в подписи URL
    # webhook возвращает 410 (gone). Дефолт 30 — холодные письма обычно
    # читают в первую неделю, 30 дней — щедрый запас.
    audit_link_ttl_days: int = 30

    # ==================== Sprint 12: Re-engagement Agent ====================
    # Re-engagement cron: kill-switch. По умолчанию OFF, чтобы первый деплой
    # прошёл без массовых рассылок. Включается отдельной операцией после
    # smoke-теста (см. Roll-out в spec).
    reengagement_enabled: bool = False
    # Лимит писем за один тик cron'а — защита от «лавины» если накопилась
    # очередь после простоя. 50 в час = до 1200 в сутки, что для одного
    # человека-оператора (Sprint 8 Delivery Pipeline ещё не запущен) более
    # чем достаточно.
    reengagement_hourly_limit: int = 50

    # ==================== Sprint 15: Site Reality Check ====================
    # Kill-switch: при False check_site_reality не вызывается совсем.
    # Пороги — для будущей настройки через .env; код сейчас читает константы
    # из backend/agents/site_reality/__init__.py и parser.py напрямую.
    site_reality_enabled: bool = True
    site_reality_confidence_threshold: float = 0.7
    site_reality_min_summary_len: int = 30

    # Tilda-страница с расширенным аудитом (5-7 вопросов). Briefer-runner
    # подставляет этот URL в авто-письма и в pitch'и после ROI-калькулятора.
    audit_url: str = "https://your-landing.tilda.ws/audit"
    # База нашего публичного API (без хвостового /). Используется для сборки
    # коротких ссылок /r/{slug} (Sprint 11). Если пусто — link-shortener
    # отключается и pitch отдаёт оригинальные длинные Tilda-URL.
    api_base_url: str = "https://api.aidigitalservice.ru"
    # Briefer: порог score для перехода в BRIEFED. Ниже — UNDER_QUALIFIED.
    # 0-10 шкала, см. backend/agents/briefer/runner.py::calculate_score.
    briefer_score_threshold: int = 6

    # Cold-lead приём (сайт-витрина, /webhooks/cold-lead):
    cold_lead_dedup_window_seconds: int = 120  # защита от двойного клика
    cold_lead_rate_limit_per_min: int = 5      # заявок с одного IP в минуту
    cold_lead_notify_email: str = "m.gorbunov@aidigitalservice.ru"
    cold_lead_min_fill_ms: int = 3000          # быстрее — бот (скрипт страницы шлёт ft)

    # SoW-Architect (Sprint 6): порог computed_confidence_score.
    # При score < порога — requires_human_review=True, в Inbox подсветка
    # красным. См. backend/agents/sow_architect/confidence.py.
    sow_architect_min_confidence: float = 0.7

    # SoW-Architect: «Enterprise-gate» по итоговой сумме ТЗ. Если
    # pricing.total_rub >= порога — requires_human_review=True даже при
    # высоком confidence. Предохранитель от репутационных рисков на
    # дорогих сделках. См. memory/feedback_sow_decisions.md.
    sow_force_review_total_rub: int = 500_000
    # Heartbeat: Telegram-бот для алертов о здоровье канала.
    alerts_telegram_bot_token: str | None = None
    alerts_telegram_chat_id: str | None = None
    # Группа с темами для бота Михаила (спека 2026-11-19-bot-topics): Биржи / Холодные / Instagram /
    # Ассистент. Пусто — как раньше, личный чат ALERTS_TELEGRAM_CHAT_ID. Откат = убрать.
    assistant_chat_id: str | None = None
    # База Telegram Bot API (без хвостового /). По умолчанию прямой URL.
    # На VPS (РФ-IP) api.telegram.org режется ТСПУ (connect timeout) — там в
    # .env прописывается URL Cloudflare-Worker-прокси (deploy/cloudflare/
    # telegram-proxy-worker.js). Откат = убрать переменную из .env.
    telegram_base_url: str = "https://api.telegram.org"
    # Секрет вебхука: задаётся при setWebhook, приходит в заголовке каждого
    # апдейта. Без него `/telegram/webhook` отвечает 503 — принимать
    # непроверенные апдейты нельзя, иначе чужой запрос с известным job_id
    # выманит ссылку на клип.
    telegram_webhook_secret: str | None = None
    # Токен бота СТУДИИ (клиентский, @Tamstdi_bot) — отдельно от
    # `alerts_telegram_bot_token`, которым идут служебные алерты. Клиентов и
    # админские алерты нельзя вести одним ботом: у них разные аудитории, и
    # клиент не должен видеть внутреннюю кухню. Пусто — доставка клипа
    # падает на бота алертов (прежнее поведение).
    studio_telegram_bot_token: str | None = None
    # Long polling вместо вебхука. Прод 03.09.2026: Telegram НЕ может
    # достучаться до российского VPS («Connection timed out» в
    # getWebhookInfo) — тот же фильтр, из-за которого LLM ходят через
    # ProxyAPI. Исходящее направление работает, поэтому спрашиваем сами.
    # Выключено по умолчанию: локально и в тестах фоновый цикл не нужен, а
    # два процесса с одним ботом конфликтуют (Telegram отдаёт апдейт
    # только одному).
    telegram_polling_enabled: bool = False
    # Имя бота без @ — из него собирается deep link
    # `t.me/<бот>?start=<токен>`. Пусто — кнопка «Получить в Telegram» на
    # форме не показывается (доставка остаётся почтой и «Мои клипы»).
    telegram_bot_username: str | None = None
    # Канал для кнопки подписки под готовым клипом. Пусто — кнопки нет.
    telegram_channel_url: str | None = None

    # Исполнитель очереди разборов (ассистент, этап 1; спека 2026-11-13-assistant-design.md
    # §3а). Ключ открывает ТОЛЬКО /runner: очередь и запись своей карточки — не отправку
    # писем и не Hunter. Пусто — /runner отвечает 503.
    kp_runner_token: str | None = None
    # Разборов очереди Hunter в сутки (МСК). Подписка Pro: лимиты общие с работой
    # Михаила в Claude Code. Письма по выбору Михаила лимитом не держатся.
    kp_runner_daily_limit: int = 5
    # Задача дольше этого считается упавшей (исполнитель умер на середине).
    kp_runner_job_timeout_min: int = 60
    # Утренний отчёт в Telegram в 08:00 МСК. Выключен по умолчанию: в тестах и
    # локально фоновый цикл не нужен.
    assistant_report_enabled: bool = False
    # Этап 2: команды голосом и текстом в чате Михаила → граф ассистента. Выключено —
    # бот отвечает как на этапе 1 (справка, «отчёт»). Откат = выключить.
    assistant_enabled: bool = False
    # Этап 3: слежка за FL.ru и Kwork на сервере сайта (перенос ~/fl-watch). Выключено —
    # цикл не стартует. Оценка заказов Haiku — не больше стольких в сутки.
    exchange_watch_enabled: bool = False
    exchange_score_daily_limit: int = 30
    # Этап 4: ответы голосом (ElevenLabs, включает Михаил командой боту). Потолок знаков озвучки
    # в сутки МСК — решение 17.11: котёл кредитов Creator общий с рилсами. Голос ассистента —
    # ASSISTANT_VOICE_ID (пусто — ELEVENLABS_VOICE_ID, клон голоса Михаила).
    assistant_voice_daily_chars: int = 1000
    assistant_voice_id: str = ""
    # Instagram (спека 2026-11-18): публикация по кнопке Михаила. Ключ системного пользователя
    # Meta (бессрочный), IG user id @gobunovmikhail. Пусто — публикация отвечает «не настроено».
    # META_GRAPH_BASE_URL: из РФ graph.facebook.com может резаться ТСПУ, как Telegram, — тогда
    # URL Cloudflare-Worker-прокси (deploy/cloudflare/meta-graph-proxy-worker.js).
    instagram_access_token: str | None = None
    instagram_app_secret: str | None = None
    instagram_user_id: str | None = None
    meta_graph_base_url: str = "https://graph.facebook.com"
    # Instagram этап 2 (спека 2026-11-19): директ раз в минуту — приветствие на «АССИСТЕНТ»,
    # черновик ответа с ТЗ Михаилу на кнопку. Выключено — цикл не стартует. Откат = выключить.
    ig_direct_enabled: bool = False

    # Вход в панель app.aidigitalservice.ru страницей вместо basic auth (14.11: iPhone с VPN
    # окно пароля не проходит). Cookie `aisdr_panel` = PANEL_COOKIE_SECRET — тот же секрет
    # сверяет nginx (deploy/nginx/panel-login.sh). Пусто — /panel/login отвечает 503.
    panel_login_user: str | None = None
    panel_login_password: str | None = None
    panel_cookie_secret: str | None = None

    # --- Sprint 4: email-канал и приём ответов ---
    # UniSender Go — провайдер исходящей массовой рассылки.
    # Base URL: у каждого аккаунта свой сервер (go1/go2/go3). У нас go2 —
    # проверено при первой отправке (см. session 2026-05-12).
    unisender_go_api_key: str | None = None
    # ⚠ Адрес API сменился: `go2.unisender.ru` больше не отвечает
    # (с прода — соединение не устанавливается вовсе), актуальный узел —
    # `goapi.unisender.ru`. Симптом старого адреса: ошибка 102
    # «Api key mismatch» на ЛЮБОЙ ключ — он сверяется не с той базой, и
    # выглядит это как проблема с ключом, а не с адресом (24.09.2026).
    unisender_go_base_url: str = "https://goapi.unisender.ru/ru/transactional/api/v1"
    unisender_webhook_secret: str | None = None
    # Прогрев домена: суточная квота на отправку через email-канал.
    # Стартовый объём 10 → план: 10 (нед.1) → 30 (нед.2) → 80 (нед.3) → 200 (стабильно).
    # Превышение квоты блокирует send_one и warmup-CLI до следующего UTC-дня.
    # Защита от ручного «нажать кнопку сто раз подряд» и от случайного flood'а.
    daily_send_quota: int = 10
    # От кого/куда отвечать — From: и Reply-To: в каждом email.
    email_from: str = "noreply@example.com"
    email_from_name: str = "AI Digital Service"
    # Письма заказчикам — от человека, не от студии (18.11: открывают 2 из 15 писем).
    prospect_from_name: str = "Михаил Горбунов"
    email_reply_to: str | None = None
    # 03.11.2026 решение Михаила: холодные письма по разборам — с основного домена,
    # не больше 10 в день (репутация домена), каждое — по кнопке.
    # 18.11 решение Михаила: 20 в день (домен с SPF/DKIM/DMARC, письма доходят — есть открытия).
    prospect_daily_send_limit: int = 20
    # Копия каждого письма по разбору — себе, доказательство отправки (05.11).
    prospect_copy_to: str = "m.gorbunov@aidigitalservice.ru"
    # IMAP для Replies-агента — ящик a.inbox@, куда падают ответы клиентов.
    imap_host: str = "imap.mail.ru"
    imap_port: int = 993
    imap_use_ssl: bool = True
    imap_user: str | None = None
    imap_password: str | None = None

    # --- Продамус ---
    # Секретный ключ из кабинета Продамуса: «Настройки» → «Интеграция».
    # Им подписываются уведомления об оплате, и он же — единственная
    # преграда между «оплатил» и «получил доступ даром». В код не
    # попадает никогда, только через .env.
    prodamus_secret_key: str | None = None
    # Адрес платёжной формы, например https://studiodigital.payform.ru
    prodamus_form_url: str | None = None

    # Куда отправлять человека после входа по ссылке из письма.
    # ⚠ Полный адрес, а не путь: письмо ведёт на api-домен, а Studio
    # живёт на studio-домене, и относительный `/app/` браузер достроил
    # бы к api — человек получил бы «Not Found» (прод 22.09.2026).
    studio_base_url: str = "https://studio.aidigitalservice.ru/app/"
    # Домен cookie сессии. Точка в начале = cookie видна ВСЕМ
    # поддоменам: вход происходит на api-домене, а Studio живёт на
    # studio-домене, и без этого браузер привязал бы сессию только к
    # api — человек попал бы в студию без сессии и получил 401.
    # На dev пусто: localhost поддоменов не имеет и такую cookie
    # браузер отбросит.
    session_cookie_domain: str = ".aidigitalservice.ru"
    # Вход через VK ID — одна бесплатная песня на аккаунт ВК (06.10.2026).
    # Приложение 54807084, конфиденциальное: код обменивается на нашем
    # сервере сервисным ключом. Пусто — бесплатный вход закрыт.
    vkid_client_id: str = ""
    vkid_service_token: str = ""


    @property
    def has_prodamus(self) -> bool:
        """True, если приём оплаты настроен."""
        return bool(self.prodamus_secret_key)

    # --- SMTP своего ящика (второй канал отправки) ---
    # Домен обслуживается Mail.ru для бизнеса, его SPF уже разрешает
    # отправку. Порт 465 — шифрование сразу, 587 — через STARTTLS;
    # перепутать нельзя, на 587 SMTP_SSL виснет до таймаута.
    smtp_host: str = "smtp.mail.ru"
    smtp_port: int = 465
    smtp_user: str | None = None
    # ⚠ Пароль ПРИЛОЖЕНИЯ, не основной пароль от почты: основной обычно
    # не принимается для внешних программ, и его утечка дороже.
    smtp_password: str | None = None

    # Чем слать письма: "unisender" — UniSender Go, "smtp" — свой ящик.
    #
    # По умолчанию UniSender: у него 1000 писем в месяц бесплатно, есть
    # уведомления о недоставке, и доставляемость выше — репутация
    # провайдерская, а не своя.
    #
    # ⚠ SMTP Mail.ru с 12.06.2026 платный (от 199 ₽/мес): бесплатный
    # доступ по SMTP/IMAP/POP3 закрыт. Канал оставлен рабочим на случай,
    # если упрёмся в лимит UniSender или письма начнут падать в спам.
    email_channel: str = "unisender"

    @property
    def has_smtp(self) -> bool:
        """True, если ящик для отправки настроен."""
        return bool(self.smtp_host and self.smtp_user and self.smtp_password
                    and self.email_from)

    @property
    def has_email_channel(self) -> bool:
        """True, если можно слать через UniSender Go."""
        return bool(self.unisender_go_api_key and self.email_from)

    @property
    def has_imap(self) -> bool:
        """True, если можно читать ответы через IMAP."""
        return bool(self.imap_user and self.imap_password)

    # --- Pain-Mapper / pitch ---
    # Цель письма — переход по ссылке на ROI-калькулятор (Tilda).
    # Не «обсудить на звонке» — call-to-action всегда этот URL.
    roi_calculator_url: str = "https://your-landing.tilda.ws/roi"

    # URL публичной оферты — выводится в разделе «Стоимость» PDF-ТЗ,
    # если задан. None → строка про оферту в шаблоне скрывается.
    # Когда оферта будет опубликована — пропиши URL в .env, никаких
    # правок кода не нужно.
    public_offer_url: str | None = None

    # Score, начиная с которого лид считается qualified (override в коде).
    qualify_score_threshold: int = 30
    # Голос отправителя в pitch.
    # С v9 (2026-05-19) sender_role в письмо НЕ попадает — представление
    # вынесено в подпись (sender_name + sender_company). Поле осталось
    # для обратной совместимости (старые шаблоны/SoW могут на него ссылаться).
    sender_name: str = "Михаил Горбунов"
    sender_role: str = "основатель AI Digital Service"
    sender_company: str = "AI Digital Service"
    # ⚠️ С v9 (2026-05-19) эти две вставки больше НЕ лепятся в pitch
    # (см. memory/feedback_pitch_v9_living_voice.md). Оставлены в .env
    # на случай быстрого отката — но в новых письмах их быть не должно.
    pitch_security_note: str = (
        "Наш расчётный модуль работает на собственном защищённом сервере, "
        "поэтому ссылка прямая и безопасная."
    )
    pitch_signature: str = "AI Digital Service — с заботой о вашем бизнесе!"

    # --- Фильтр Hunter (значения по умолчанию из ICP "Авто-Сейлз") ---
    hunter_min_revenue_rub: int = 12_000_000
    hunter_max_revenue_rub: int = 500_000_000
    hunter_min_employees: int = 5
    hunter_max_employees: int = 100
    hunter_min_company_age_years: int = 2
    hunter_min_lead_score: int = 50

    # Старт Авто-Сейлз: только эти два ОКВЭДа в Москве.
    # См. .claude/icp/auto-sales.md §1, §10.
    hunter_target_okveds: list[str] = Field(default_factory=lambda: ["73.11", "70.22"])
    # КЛАДР субъекта (Москва = 7700000000000). DaData принимает только полный код.
    hunter_target_regions: list[str] = Field(default_factory=lambda: ["7700000000000"])

    # Реселлерская модель: 73.11 — потенциальные реселлеры, под них отдельный pitch.
    hunter_reseller_okveds: list[str] = Field(default_factory=lambda: ["73.11"])

    @property
    def has_yandex(self) -> bool:
        return bool(self.yandex_api_key and self.yandex_folder_id)

    @property
    def has_anthropic_direct(self) -> bool:
        return bool(self.anthropic_api_key)

    @property
    def has_dadata(self) -> bool:
        return bool(self.dadata_api_key and self.dadata_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
