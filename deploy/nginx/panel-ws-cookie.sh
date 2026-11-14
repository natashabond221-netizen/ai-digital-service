#!/usr/bin/env bash
# Панель app.aidigitalservice.ru висит на iPhone (14.11): все браузеры iOS — WebKit, а он не
# передаёт логин basic auth в websocket Streamlit (/_stcore/stream) → 401 → вечная загрузка.
# На Маке работает. Правка: после входа по паролю nginx ставит секретную cookie, websocket
# пускается по ней. Пароль остаётся: без него cookie не получить.
#
# Запускает Михаил на проде под root:   bash /home/aisdr/app/deploy/nginx/panel-ws-cookie.sh
# Правит прод-файл НА МЕСТЕ (конфиги в репо ≠ прод — копировать файл целиком нельзя), делает
# копию, проверяет nginx -t; ошибка — возвращает копию. Повторный запуск ничего не меняет.
set -euo pipefail

CONF=${1:-/etc/nginx/sites-available/app.aidigitalservice.ru.conf}
[ "$(id -u)" = 0 ] || { echo "нужен root (sudo)"; exit 1; }
[ -f "$CONF" ] || { echo "нет файла $CONF"; exit 1; }
if grep -q "aisdr_panel" "$CONF"; then echo "уже настроено — ничего не меняю"; exit 0; fi

BAK=/root/app.aidigitalservice.ru.conf.bak-$(date +%Y%m%d-%H%M%S)
cp "$CONF" "$BAK"
SECRET=$(openssl rand -hex 32)

python3 - "$CONF" "$SECRET" <<'PY'
import re
import sys

path, secret = sys.argv[1], sys.argv[2]
s = open(path, encoding="utf-8").read()
marker = "auth_basic_user_file /etc/ai-sdr/.htpasswd-app;\n"
if marker not in s:
    sys.exit("не нашёл строку auth_basic_user_file — правка вручную")
indent = re.search(r"\n([ \t]*)" + re.escape(marker), s).group(1)
cookie = (f'{indent}add_header Set-Cookie "aisdr_panel={secret}; Path=/; Secure; HttpOnly; '
          f'SameSite=Strict; Max-Age=2592000" always;\n')
ws = f"""    # Websocket панели по cookie (iPhone не шлёт basic auth в websocket), 14.11.
    location = /_stcore/stream {{
        if ($cookie_aisdr_panel != "{secret}") {{ return 401; }}
        proxy_pass http://127.0.0.1:8501;
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade           $http_upgrade;
        proxy_set_header Connection        "upgrade";
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
        proxy_buffering off;
    }}
"""
n = s.count(marker)
s = s.replace(marker, marker + cookie)
# Websocket-location — перед каждым «location / {», за которым стоит basic auth.
parts = re.split(r"(\n[ \t]*location / \{)", s)
out = parts[0]
for i in range(1, len(parts), 2):
    head, body = parts[i], parts[i + 1]
    out += ("\n" + ws.rstrip("\n") if "aisdr_panel" in body.split("location ", 1)[0] else "") + head + body
open(path, "w", encoding="utf-8").write(out)
print(f"вставлено в блоков: {n}")
PY

echo "--- add_header уровня server (если есть — сообщите: location-level add_header их перекрывает):"
grep -n "^[[:space:]]\{4\}add_header" "$CONF" || echo "нет"
if nginx -t; then
    systemctl reload nginx
    echo "ГОТОВО. Копия: $BAK. Откройте панель на iPhone заново (войти по паролю)."
else
    cp "$BAK" "$CONF"
    nginx -t && echo "ОШИБКА в правке — вернул как было, nginx не перезагружал"
    exit 1
fi
