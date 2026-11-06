"""Кто делает и где живёт сайт заказчика — чтобы снять возражение «у нас уже есть сайт/подрядчик».

    python3 -I site_owner.py <url> [<url> ...]

Печатает: конструктор/CMS, подпись разработчика в подвале, ссылки из подвала, виджеты заявок
(Envybox, Jivo, квизы, коллтрекинг — уже купленное «у конкурентов»), хостинг по IP (ASN через DNS
Team Cymru). Берёт только главную страницу, как обычный посетитель; сайты за защитой от ботов не
обходит — пишет «не открылся».
"""
import html, json, re, subprocess, sys, time
from urllib.parse import urlparse
CMS = {"Tilda": "tildacdn", "1С-Битрикс": "/bitrix/", "WordPress": "wp-content", "Wix": "wixstatic", "Nethouse": "nethouse",
       "uCoz": "ucoz", "Flexbe": "flexbe", "LPgenerator": "lpgenerator", "Taplink": "taplink", "Мегагрупп": "megagroup",
       "UMI.CMS": "umi-cms", "Joomla": "/media/jui/", "OpenCart": "catalog/view/theme", "MODX": "assets/components",
       "Яндекс Бизнес (clients.site)": "clients.site", "Craftum": "craftum", "Creatium": "creatium", "Readymag": "readymag",
       "Webflow": "webflow", "Next.js": "/_next/", "Nuxt": "/_nuxt/", "InSales": "insales", "Weblium": "weblium"}
WIDGETS = {"Envybox (виджеты/обратный звонок)": "envybox", "Jivo (чат)": "jivo", "Bitrix24 (CRM-виджет)": "bitrix24",
           "CallbackHunter": "callbackhunter", "Marquiz (квизы)": "marquiz", "Wazzup (мессенджеры→CRM)": "wazzup",
           "Roistat (сквозная аналитика)": "roistat", "Calltouch (коллтрекинг)": "calltouch", "CoMagic/UIS (коллтрекинг)": "comagic",
           "UpToCall": "uptocall", "RedConnect": "redconnect", "Pozvonim": "pozvonim", "Leadgenic": "leadgenic",
           "Яндекс Метрика": "mc.yandex.ru", "Битрикс24 открытые линии": "b24-", "Talk-Me": "talk-me", "Carrot quest": "carrotquest"}
CREDIT = re.compile(r"(разработ\w*|создани\w* сайт\w*|сайт созда\w*|сделано в|сделан в|дизайн и разработка|продвижение сайт\w*|"
                    r"web-студи\w*|веб-студи\w*|поддержка сайт\w*|developed by|made by|powered by)\s*[:—\-–]?\s*(.{0,60})", re.I)
SOC = re.compile(r"vk\.(com|ru)|t\.me|wa\.me|instagram|youtube|ok\.ru|yandex|google|2gis|drive2|dikidi|whatsapp|telegram|avito|rutube|dzen|max\.ru", re.I)

def asn(host):
    try:
        ip = subprocess.run(["dig", "+short", host, "A"], capture_output=True, text=True, timeout=10).stdout.split()
        ip = [x for x in ip if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", x)][0]
        rev = ".".join(reversed(ip.split(".")))
        o = subprocess.run(["dig", "+short", f"{rev}.origin.asn.cymru.com", "TXT"], capture_output=True, text=True, timeout=10).stdout
        n = o.split("|")[0].strip(' "\n').split()[0]
        nm = subprocess.run(["dig", "+short", f"AS{n}.asn.cymru.com", "TXT"], capture_output=True, text=True, timeout=10).stdout
        return ip, f"AS{n} " + nm.split("|")[-1].strip(' "\n')
    except Exception:  # noqa: BLE001
        return None, None



def check(url: str) -> dict:
    """Факты о сайте по главной странице и DNS."""
    host = urlparse(url if "://" in url else "http://" + url).hostname
    if re.search(r"dikidi|drive2|vk\.com|vk\.ru|taplink|clients\.site", host or ""):
        return {"site": url, "platform": f"страница на {host} (не свой сайт)"}
    raw = subprocess.run(["curl", "-sL", "--max-time", "20", "--max-redirs", "5", "-A", "Mozilla/5.0", url],
                         capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    low = raw.lower()
    stub = bool(re.search(r"домен не прилинкован|site is not configured|сайт не опубликован|parking|домен продается", low))
    gen = re.findall(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', raw, re.I)
    tail = raw[int(len(raw) * 0.6):]
    text_tail = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", tail, flags=re.S))))
    ext = sorted({urlparse(h).hostname for h in re.findall(r'href=["\'](https?://[^"\']+)', tail)
                  if urlparse(h).hostname and host.replace("www.", "") not in urlparse(h).hostname and not SOC.search(h)})[:6]
    ip, net = asn(host)
    return {"site": url, "opened": len(raw) > 1000, "stub": stub, "cms": [k for k, v in CMS.items() if v in low] + gen,
            "widgets": [k for k, v in WIDGETS.items() if v in low],
            "credits": [" ".join(m).strip() for m in CREDIT.findall(text_tail)][:3], "footer_links": ext,
            "ip": ip, "hosting": net}


if __name__ == "__main__":
    for u in sys.argv[1:]:
        print(json.dumps(check(u), ensure_ascii=False))
        time.sleep(2)
