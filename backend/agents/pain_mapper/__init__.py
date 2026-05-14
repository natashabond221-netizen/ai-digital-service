"""Pain-Mapper agent — Sprint 2.

LLM-узел: на основе digital-следов от Researcher квалифицирует лида под
один из 4 пакетов MAS (Авто-Сейлз / Авто-Юрист / Авто-Сервис / Авто-Пилорама)
и пишет персонализированный pitch-черновик для холодного outreach.

Кэш вердиктов в `lead.enrichment.pain_verdict` — invalidation по
`digital_fingerprint_hash` (если Researcher не нашёл новых сигналов —
LLM не вызывается) + TTL 7 дней.
"""
