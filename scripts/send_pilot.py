"""
Эталонный send-скрипт, использующий safe_send_email.

Использование:
    docker exec ai-sdr-backend python /app/scripts/send_pilot.py <ИНН> [--batch-id <id>]

Значения по умолчанию:
    --batch-id: 'pilot'
    template_version: значение из pain_verdict.pain_mapper_version

Берёт pitch_subject и pitch_body из enrichment.pain_verdict, шлёт
через safe_send_email (idempotent), при status='sent' обновляет
lead.stage='sent' и lead.last_outreach_at=NOW().

Пример из инцидента 2026-05-20:
    tx_id = '5904370029:v9.4:pilot' — при повторном запуске увидит,
    что запись со status='sent' уже есть в outreach_attempts, и выйдет
    без вызова UniSender API.

ВАЖНО: НЕ ОБЁРТЫВАТЬ ЭТОТ СКРИПТ В SSH RETRY-LOOP. Один проход.
Если упадёт — смотреть логи и читать enrichment.outreach_log + БД
outreach_attempts. См. memory/feedback_idempotent_send_pattern.md.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from loguru import logger

from backend.db.models import Lead, LeadStage
from backend.db.session import get_session
from backend.services.outreach_sender import safe_send_email


def main() -> int:
    parser = argparse.ArgumentParser(description="Idempotent pilot send")
    parser.add_argument("inn", help="ИНН лида в БД")
    parser.add_argument(
        "--batch-id",
        default="pilot",
        help="Идентификатор батча в tx_id (default: pilot)",
    )
    args = parser.parse_args()

    with get_session() as db:
        lead = db.get(Lead, args.inn)
        if lead is None:
            logger.error(f"Лид {args.inn} не найден в БД")
            return 1
        if not lead.email:
            logger.error(f"У лида {args.inn} нет email")
            return 1

        enr = lead.enrichment or {}
        pv = enr.get("pain_verdict") or {}
        subject = pv.get("pitch_subject")
        body = pv.get("pitch_body")
        template_version = pv.get("pain_mapper_version") or "unknown"
        if not subject or not body:
            logger.error(
                f"У лида {args.inn} нет pain_verdict.pitch_subject/pitch_body — "
                f"сначала запустите pain-mapper"
            )
            return 1

        tx_id = f"{args.inn}:{template_version}:{args.batch_id}"

        attempt = safe_send_email(
            db=db,
            lead_inn=args.inn,
            tx_id=tx_id,
            subject=subject,
            body=body,
            recipient_email=lead.email,
            recipient_name=lead.name,
            fio_director=lead.fio_director,
            template_version=template_version,
        )

        logger.info(
            f"send result: tx_id={tx_id} status={attempt.status} "
            f"job_id={attempt.provider_job_id}"
        )

        if attempt.status == "sent" and lead.stage != LeadStage.SENT.value:
            lead.stage = LeadStage.SENT.value
            lead.last_outreach_at = datetime.now(timezone.utc)
            db.commit()
            logger.info(f"Лид {args.inn} stage → sent")

        return 0 if attempt.status == "sent" else 2


if __name__ == "__main__":
    sys.exit(main())
