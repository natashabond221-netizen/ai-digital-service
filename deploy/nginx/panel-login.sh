#!/usr/bin/env bash
# Панель app.aidigitalservice.ru: вход СТРАНИЦЕЙ вместо окна basic auth (14.11).
# iPhone Михаила с VPN окно пароля не проходит (журнал nginx: только 401 на «/»), а Studio с
# тем же VPN работает — там вход в коде и cookie. Здесь так же: /panel/login (бэкенд) ставит
# cookie aisdr_panel = PANEL_COOKIE_SECRET, nginx пускает к панели и её websocket по cookie,
# без cookie — на страницу входа. Окно пароля (auth_basic) из панели убирается.
#
# Запуск на проде под root ПОСЛЕ выката бэкенда с /panel/login:
#   bash /home/aisdr/app/deploy/nginx/panel-login.sh
# Спросит логин и пароль для страницы входа (пароль не печатается), допишет их и секрет в
# /etc/ai-sdr/.env, правит АКТИВНЫЙ конфиг (sites-enabled — на проде это отдельный файл,
# не ссылка) на месте: копия в /root, nginx -t, ошибка — откат. Потом перезапуск backend,
# чтобы он прочитал .env. Повторный запуск ничего не меняет.
set -euo pipefail

CONF=${1:-/etc/nginx/sites-enabled/app.aidigitalservice.ru.conf}
ENV=/etc/ai-sdr/.env
APP=/home/aisdr/app
[ "$(id -u)" = 0 ] || { echo "нужен root (sudo)"; exit 1; }
[ -f "$CONF" ] || { echo "нет файла $CONF"; exit 1; }
if grep -q "panel/login" "$CONF"; then echo "уже настроено — ничего не меняю"; exit 0; fi

# 1. Логин, пароль и секрет cookie — в .env бэкенда (один раз).
if ! grep -q "^PANEL_COOKIE_SECRET=" "$ENV"; then
    read -r -p "Логин для входа в панель (например, mikhail): " PUSER
    read -r -s -p "Пароль для входа в панель: " PPASS; echo
    [ -n "$PUSER" ] && [ -n "$PPASS" ] || { echo "пустой логин или пароль — ничего не меняю"; exit 1; }
    cp "$ENV" "/root/ai-sdr.env.bak-$(date +%Y%m%d-%H%M%S)"
    printf '\nPANEL_LOGIN_USER=%s\nPANEL_LOGIN_PASSWORD=%s\nPANEL_COOKIE_SECRET=%s\n' \
        "$PUSER" "$PPASS" "$(openssl rand -hex 32)" >> "$ENV"
    echo "логин, пароль и секрет записаны в $ENV"
fi
SECRET=$(grep "^PANEL_COOKIE_SECRET=" "$ENV" | tail -1 | cut -d= -f2-)

# 2. nginx: панель и websocket — по cookie, без cookie — на страницу входа.
BAK=/root/app.aidigitalservice.ru.conf.bak-$(date +%Y%m%d-%H%M%S)
cp "$CONF" "$BAK"
python3 - "$CONF" "$SECRET" <<'PY'
import re
import sys

path, secret = sys.argv[1], sys.argv[2]
s = open(path, encoding="utf-8").read()
# Окно пароля и выдача cookie прошлой правкой (panel-ws-cookie.sh) — убрать.
s = re.sub(r'\n[ \t]*auth_basic "AI-SDR Inbox";', "", s)
s = re.sub(r"\n[ \t]*auth_basic_user_file /etc/ai-sdr/\.htpasswd-app;", "", s)
s = re.sub(r'\n[ \t]*add_header Set-Cookie "aisdr_panel=[^"]*"[^\n]*;', "", s)
# Websocket — по новому секрету.
s = re.sub(r'\$cookie_aisdr_panel != "[0-9a-f]+"', f'$cookie_aisdr_panel != "{secret}"', s)
login = """    # Страница входа в панель — бэкенд, без пароля (14.11: iPhone с VPN не проходит basic auth).
    location /panel/login {
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
"""
gate = f'        if ($cookie_aisdr_panel != "{secret}") {{ return 302 /panel/login; }}\n'
n = 0

def repl(m: re.Match) -> str:
    global n
    n += 1
    return "\n" + login.rstrip("\n") + "\n" + m.group(1) + "location / {\n" + gate

s = re.sub(r"\n([ \t]*)location / \{\n", repl, s)
if n == 0:
    sys.exit("не нашёл «location / {» — правка вручную")
open(path, "w", encoding="utf-8").write(s)
print(f"вставлено в блоков: {n}")
PY

if nginx -t; then
    systemctl reload nginx
else
    cp "$BAK" "$CONF"
    nginx -t && echo "ОШИБКА в правке — вернул как было, nginx не перезагружал"
    exit 1
fi

# 3. Бэкенд перечитывает .env только при пересоздании контейнера.
cd "$APP" && docker compose -f docker-compose.prod.yml up -d --force-recreate backend
echo "ГОТОВО. Копия конфига: $BAK. На iPhone откройте https://app.aidigitalservice.ru — будет страница входа."
