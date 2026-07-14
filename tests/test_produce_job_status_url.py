"""Тест _final_video_url: локальный путь ролика → относительный /media/-URL."""
from backend.api.screenwriter import _final_video_url


def test_media_path_maps_to_url():
    """Путь под media/factory/<niche>/... → /media/factory/<niche>/..."""
    p = "/app/media/factory/sales_reels/final_x.mp4"
    assert _final_video_url(p) == "/media/factory/sales_reels/final_x.mp4"


def test_none_path_maps_to_none():
    """None → None (job ещё без файла)."""
    assert _final_video_url(None) is None
