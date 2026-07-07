"""Тест чистой функции source_badge (Task 6: UI-бейдж источника трафика).

frontend/streamlit_app.py исполняет весь UI (виджеты + реальные HTTP-запросы
к backend) на верхнем уровне модуля — там нет `if __name__ == "__main__"`
(см. ~1318: render_health_warning() и все render_* вызываются сразу при
`import`). Обычный `from frontend.streamlit_app import source_badge` поэтому
требует живого streamlit-рантайма и поднятого backend на AIDS_API_BASE —
никак не "чистый тест чистой функции".

Вместо мокания десятка streamlit-виджетов и HTTP-ответов (нежизнеспособно —
у каждого API-вызова своя ожидаемая форма JSON) вырезаем через ast только
объявления `_SOURCE_BADGES` и `source_badge` и исполняем их в изолированном
namespace. Функция не обращается к streamlit — модуль ей не нужен вообще.
"""
import ast
from pathlib import Path

_SOURCE = Path(__file__).resolve().parent.parent / "frontend" / "streamlit_app.py"

_tree = ast.parse(_SOURCE.read_text())
_wanted = {"_SOURCE_BADGES", "source_badge"}
_nodes = [
    node
    for node in _tree.body
    if (isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id in _wanted for t in node.targets
    ))
    or (isinstance(node, ast.FunctionDef) and node.name in _wanted)
]
assert len(_nodes) == 2, (
    f"Ожидались объявления _SOURCE_BADGES и source_badge в {_SOURCE}, "
    f"найдено {len(_nodes)} узлов"
)

_module = ast.Module(body=_nodes, type_ignores=[])
_namespace: dict = {"__future__": __import__("__future__")}
exec(compile(_module, filename=str(_SOURCE), mode="exec"), _namespace)  # noqa: S102

source_badge = _namespace["source_badge"]


def test_known_badges():
    assert "Витрина" in source_badge("site")
    assert "Рассылка" in source_badge("email")
    assert "TikTok" in source_badge("tiktok")
    assert "Instagram" in source_badge("instagram")
    assert "VK" in source_badge("vk")


def test_unknown_source_shown_raw():
    assert "telegram_ads" in source_badge("telegram_ads")


def test_empty_is_site():
    assert "Витрина" in source_badge("")
    assert "Витрина" in source_badge(None)
