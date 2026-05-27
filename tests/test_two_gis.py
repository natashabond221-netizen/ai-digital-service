from backend.sources.two_gis import parse_items, TwoGisResult

FIXTURE = {
    "result": {
        "items": [
            {
                "org": {"name": "ООО Ромашка", "inn": "6600000001"},
                "contact_groups": [
                    {"contacts": [
                        {"type": "phone", "value": "+7 343 200-00-00"},
                        {"type": "email", "value": "s.ivanov@romashka.ru"},
                        {"type": "email", "value": "info@romashka.ru"},
                        {"type": "website", "url": "https://romashka.ru"},
                        {"type": "vkontakte", "url": "https://vk.com/romashka"},
                    ]}
                ],
                "rubrics": [{"name": "Мебель"}],
            }
        ]
    }
}


def test_parse_items_matches_inn():
    res = parse_items(FIXTURE, target_inn="6600000001")
    assert res.found is True
    assert res.inn_verified is True
    assert res.website == "https://romashka.ru"
    assert "s.ivanov@romashka.ru" in res.emails
    assert "info@romashka.ru" in res.emails
    assert res.phones == ["+7 343 200-00-00"]
    assert res.socials.get("vkontakte") == "https://vk.com/romashka"
    assert res.rubrics == ["Мебель"]


def test_parse_items_inn_mismatch_not_verified():
    res = parse_items(FIXTURE, target_inn="9999999999")
    assert res.inn_verified is False
    assert res.emails == []


def test_parse_items_empty():
    res = parse_items({"result": {"items": []}}, target_inn="6600000001")
    assert res.found is False


def test_parse_items_website_via_value_key():
    payload = {
        "result": {
            "items": [
                {
                    "org": {"name": "ООО Ромашка", "inn": "6600000001"},
                    "contact_groups": [
                        {"contacts": [{"type": "website", "value": "https://romashka.ru"}]}
                    ],
                }
            ]
        }
    }
    res = parse_items(payload, target_inn="6600000001")
    assert res.website == "https://romashka.ru"


def test_parse_items_email_lowercased():
    payload = {
        "result": {
            "items": [
                {
                    "org": {"name": "ООО Ромашка", "inn": "6600000001"},
                    "contact_groups": [
                        {"contacts": [{"type": "email", "value": "INFO@ROMASHKA.RU"}]}
                    ],
                }
            ]
        }
    }
    res = parse_items(payload, target_inn="6600000001")
    assert res.emails == ["info@romashka.ru"]


def test_parse_items_duplicate_social_keeps_first():
    payload = {
        "result": {
            "items": [
                {
                    "org": {"name": "ООО Ромашка", "inn": "6600000001"},
                    "contact_groups": [
                        {"contacts": [
                            {"type": "vkontakte", "url": "https://vk.com/first"},
                            {"type": "vkontakte", "url": "https://vk.com/second"},
                        ]}
                    ],
                }
            ]
        }
    }
    res = parse_items(payload, target_inn="6600000001")
    assert res.socials["vkontakte"] == "https://vk.com/first"
