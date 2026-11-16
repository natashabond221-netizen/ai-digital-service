#!/usr/bin/env bash
# Отдельная «комната» исполнителя очереди разборов (спека 2026-11-13-assistant-design.md, §3а).
# Запускает Михаил на VPS vibe:   sudo bash deploy/kp-runner/setup.sh
# Повторный запуск безопасен: обновит копию скилла, скрипт и разрешения; ключ не трогает.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
BASE=/srv/kp-runner
WORK=$BASE/work
ENV_FILE=/etc/kp-runner.env

[ "$(id -u)" = 0 ] || { echo "нужен sudo"; exit 1; }

# 1. Пользователь без sudo, дом вне /home (systemd прячет /home целиком).
id kp-runner >/dev/null 2>&1 || useradd --system --create-home --home-dir $BASE/home \
    --shell /bin/bash kp-runner

# 2. Папки. Скилл, скрипт и разрешения — root (исполнитель не может их поменять);
#    писать он может только результаты разборов.
install -d -o root -g kp-runner -m 755 $BASE $WORK $WORK/.claude $WORK/.claude/skills
install -d -o kp-runner -g kp-runner -m 750 $WORK/docs $WORK/docs/sales $WORK/docs/sales/clients
rsync -a --delete --chown=root:root --exclude __pycache__ \
    "$REPO/.claude/skills/b2b-kp/" $WORK/.claude/skills/b2b-kp/
install -o root -g root -m 644 "$REPO/deploy/kp-runner/settings.json" $WORK/.claude/settings.json
# Анализ ниш (16.11): веб-поиск, читать — только справочник оффера, разборы клиентов закрыты.
install -o root -g root -m 644 "$REPO/deploy/kp-runner/settings-niches.json" $WORK/.claude/settings-niches.json
install -o root -g root -m 755 "$REPO/scripts/kp_runner.py" $BASE/kp_runner.py

# 3. Ключ исполнителя: создаётся один раз. Тот же ключ — в /etc/ai-sdr/.env прода.
if [ ! -f $ENV_FILE ]; then
    TOKEN="$(openssl rand -hex 32)"
    umask 027
    printf 'KP_RUNNER_TOKEN=%s\nPANEL_API_BASE=https://api.aidigitalservice.ru\n' "$TOKEN" > $ENV_FILE
    chown root:kp-runner $ENV_FILE
    chmod 640 $ENV_FILE
    echo "Новый ключ исполнителя. Добавьте на прод в /etc/ai-sdr/.env (через nano) строку:"
    echo "KP_RUNNER_TOKEN=$TOKEN"
fi

# 4. Служба. Не включаем, пока Михаил не вошёл в Claude Code под kp-runner.
install -o root -g root -m 644 "$REPO/deploy/kp-runner/kp-runner.service" /etc/systemd/system/
systemctl daemon-reload

cat <<'NEXT'
Готово. Дальше:
  1) sudo -iu kp-runner claude      → /login своей подпиской → /exit
  2) проверки из deploy/kp-runner/CHECK.md
  3) sudo systemctl enable --now kp-runner      (журнал: journalctl -u kp-runner -f)
Обновление (повторный запуск): sudo systemctl restart kp-runner — служба подхватит новый скрипт.
Остановить: sudo systemctl stop kp-runner — задачи подождут в очереди.
NEXT
