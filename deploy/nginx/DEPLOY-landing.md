# Выкат лендинга на studio.aidigitalservice.ru — чек-лист

Цель: открыть публичный сайт с описанием продукта и тарифами, чтобы подать
анкету в Продамус. Сейчас весь поддомен под паролем — модератор упрётся в окно
входа и завернёт заявку.

**Что меняется:**

```
ДО                                  ПОСЛЕ
studio.../        → Studio (пароль)  studio.../        → лендинг, ОТКРЫТ
                                     studio.../app/    → Studio, пароль
                                     studio.../auth/   → заявка, ОТКРЫТ
                                     studio.../studio/ → API, пароль
```

Метки: **🖥 НА СЕРВЕРЕ** (веб-консоль Timeweb, пользователь `aisdr`) и
**💻 НА МАКЕ**. SSH с мака не работает — только веб-консоль.

---

## Предусловия

- Две ветки смержены в main **в этом порядке**: сначала `feat/studio-base-path`,
  потом `design/landing-system`. Порядок важен: у ветки лендинга лежит старая
  сборка Studio, и слитая второй она не должна затереть новую (git разбирается
  сам, но шаг 4 это проверяет).
- Миграций в выкате **нет** — таблица `inbound_leads` уже на проде.
- HTTPS уже настоящий (Let's Encrypt), выпускать ничего не надо.

---

## Шаги

### 1. 💻 НА МАКЕ — проверить, что в main правильная сборка

```
git show main:deploy/studio-dist/index.html | grep -o 'src="[^"]*"'
```

Должно быть `src="/app/assets/..."`. Если `/assets/` без `/app` — сборка
затёрлась при merge, дальше идти нельзя: Studio на проде попросит ассеты
у лендинга и покажет белый экран.

### 2. 🖥 НА СЕРВЕРЕ — бэкап базы

```
sudo -u postgres pg_dump ai_digital_service | gzip > /var/backups/ai-sdr/before-landing-$(date +%Y%m%d-%H%M%S).sql.gz
ls -lh /var/backups/ai-sdr/ | tail -2
```

Размер рабочего бэкапа ~184K. Если 20 байт — `pg_dump` упал, не продолжать.

### 3. 🖥 НА СЕРВЕРЕ — забрать код

```
cd /home/aisdr/app
git pull
git log --oneline -1
```

⚠ Только под `aisdr`. Под `root` `git pull` падает по DNS, **но рапортует
об успехе** — сверить SHA с тем, что ожидается.

### 4. 🖥 НА СЕРВЕРЕ — разложить статику

```
sudo mkdir -p /var/www/landing
sudo cp -r /home/aisdr/app/frontend/landing/. /var/www/landing/
sudo cp -r /home/aisdr/app/deploy/studio-dist/. /var/www/studio/
sudo chown -R www-data:www-data /var/www/landing /var/www/studio
```

Проверить, что Studio просит новые пути, и убрать старый бандл:

```
grep -o 'src="[^"]*"' /var/www/studio/index.html
sudo rm -f /var/www/studio/assets/index-AD24eQib.js /var/www/studio/assets/index-UcpQAgZD.js
```

Должно быть `/app/assets/index-Cml_O9ZM.js`.

### 5. 🖥 НА СЕРВЕРЕ — поднять backend с новым эндпоинтом

Форма заявки ходит в `/auth/request` — его в текущем контейнере нет.

```
cd /home/aisdr/app
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps
```

Все контейнеры должны быть `Healthy`.

### 6. 🖥 НА СЕРВЕРЕ — конфиг nginx

```
sudo cp /home/aisdr/app/deploy/nginx/studio.aidigitalservice.ru.conf /etc/nginx/sites-available/
sudo nginx -t
```

⚠ `nginx -t` обязателен. Только если «syntax is ok» и «test is successful»:

```
sudo systemctl reload nginx
```

Если `nginx -t` ругается — **не перезагружать**, вернуть прежний конфиг
(`git checkout` файла и повторить `cp`) и показать вывод.

---

## Проверка после выката

### 🖥 НА СЕРВЕРЕ или 💻 НА МАКЕ

```
curl -s -o /dev/null -w "лендинг: %{http_code}\n" https://studio.aidigitalservice.ru/
curl -s -o /dev/null -w "оферта:  %{http_code}\n" https://studio.aidigitalservice.ru/oferta.html
curl -s -o /dev/null -w "политика:%{http_code}\n" https://studio.aidigitalservice.ru/politika.html
curl -s -o /dev/null -w "Studio:  %{http_code}\n" https://studio.aidigitalservice.ru/app/
```

Ожидается: первые три — **200**, Studio — **401** (пароль на месте).

**Заявка доходит до базы:**

```
curl -s -X POST https://studio.aidigitalservice.ru/auth/request \
  -H 'Content-Type: application/json' \
  -d '{"name":"Проверка выката","email":"deploy-check@example.ru"}'
```

Ожидается `{"status":"ok"}`. Затем убедиться, что строка легла:

```
docker compose -f docker-compose.prod.yml exec -T backend \
  python -c "from backend.db.session import SessionLocal; from backend.db.models import InboundLead; from sqlalchemy import select; s=SessionLocal(); print(s.scalars(select(InboundLead).where(InboundLead.email=='deploy-check@example.ru')).all())"
```

**Перемотка в плеере** (без неё песня-пример выглядит сломанной):

```
curl -s -D- -o /dev/null -r 1000-2000 https://studio.aidigitalservice.ru/assets/song-anya-maxim.m4a | head -1
```

Ожидается `HTTP/2 206`. Если `200` — Range не работает, перемотка мертва.

**Studio жив под паролем:** открыть в браузере
`https://studio.aidigitalservice.ru/app/`, ввести логин-пароль, проверить,
что мастер песни открывается и кнопка обложки на месте.

---

## Если что-то пошло не так

Откат конфига (лендинг исчезнет, Studio вернётся на корень):

```
cd /home/aisdr/app && git checkout HEAD~1 -- deploy/nginx/studio.aidigitalservice.ru.conf
sudo cp deploy/nginx/studio.aidigitalservice.ru.conf /etc/nginx/sites-available/
sudo nginx -t && sudo systemctl reload nginx
sudo cp -r /home/aisdr/app/deploy/studio-dist/. /var/www/studio/
```

⚠ Откат конфига требует и отката сборки Studio на пути от корня — иначе
Studio останется с путями `/app/`, которых больше нет.

---

## После выката — в анкету Продамуса

Адрес ресурса: **https://studio.aidigitalservice.ru**

На сайте модератор найдёт: описание продукта, три тарифа с ценами, публичную
оферту, политику обработки персональных данных, реквизиты самозанятого и
рабочую форму обратной связи.
