"""Storyboard-схемы контент-фабрики (Pydantic v2).

Единый контракт данных между Режиссёром (заполняет), Промпт-инженером
(читает) и валидатором. Уровни: VideoBrief (весь ролик) → Scene (одна сцена).
См. спеку 2026-07-02-content-factory-design.md.
"""
from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class HeroProfile(BaseModel):
    """Сквозной герой ролика для консистентности между сценами.

    Attributes:
        name: имя героя.
        appearance: толстое описание внешности (50-80 слов), вставляется
            verbatim в промпт каждой сцены (паттерн KupkaProd).
        voice_desc: тембр/манера речи для TTS.
        role: роль в касте (мастер | приёмщик | клиент).
        gender: пол роли ("male" | "female" | "") — для подбора голоса.
        age: возраст роли ("young" | "adult" | "child") — для подбора голоса.
        voice_id: назначенный voice_id ElevenLabs (консистентен между сценами).
        ref_image_path: путь к reference-кадру («паспортное фото»), first-frame.
    """

    name: str
    appearance: str
    voice_desc: str
    role: str = ""
    gender: str = ""
    age: str = "adult"
    voice_id: str = ""
    ref_image_path: str | None = None


ASSISTANT_ROLE = "assistant"
"""Служебная роль закадрового AI-ассистента (voice-over бренд-голосом)."""

NARRATOR_ROLE = "narrator"
"""Служебная роль единого закадрового голоса-рассказчика (формат «закадр-нарратив»)."""


class Line(BaseModel):
    """Одна реплика сцены — кто, что и в кадре ли говорящий.

    Attributes:
        role: роль говорящего. Для on_screen обязана быть в cast_in_scene сцены;
            для закадрового AI-ассистента — служебная ASSISTANT_ROLE.
        text: текст реплики (RU) для TTS.
        on_screen: True — говорящий в кадре (Kling Avatar, липсинк, голос по его
            полу из каста); False — закадровый голос (voice-over поверх видео).
            DEPRECATED: липсинка нет (фабрика на закадре+субтитрах); поле
            сохранено только для graceful-чтения старых storyboard через
            _migrate_legacy_dialogue; на генерацию не влияет.
    """

    role: str
    text: str
    on_screen: bool = True


class Scene(BaseModel):
    """Одна сцена раскадровки (~2-3 сек).

    Attributes:
        index: порядковый номер сцены (с 0).
        visual_desc: что в кадре.
        motion: движение камеры/объекта.
        shot_type: масштаб плана (крупный | средний | общий).
        duration_sec: длительность для монтажёра.
        lines: реплики сцены (новый формат). See _migrate_legacy_dialogue для
            автоматического преобразования старого dialogue.
        subtitle_ru: русская подпись; рисуется только при subtitles_enabled.
        sfx: звук/эффект (None — тишина/только реплика).
        cast_in_scene: роли персонажей каста в кадре этой сцены.
        continuity_from_prev: флаг стыковки last-frame→first-frame (движение).
        last_frame_desc: чем кончается сцена — наследуется в промпт следующей.
        sung_on_screen: music_clip — персонаж поёт в кадре (→ Kling-липсинк под
            сегмент трека); dialogue тогда несёт фрагмент лирики этой сцены.
    """

    index: int
    visual_desc: str
    motion: str
    shot_type: str
    duration_sec: float = Field(gt=0)
    lines: list[Line] = Field(default_factory=list)
    subtitle_ru: str = ""
    sfx: str | None = None
    cast_in_scene: list[str] = Field(default_factory=list)
    continuity_from_prev: bool = False
    last_frame_desc: str = ""
    sung_on_screen: bool = False

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_dialogue(cls, data):
        """Graceful-чтение старого формата: dialogue → одна Line.

        Старые storyboard в БД (JSONB) несут dialogue. Если lines не заданы, а
        dialogue есть — конвертируем: непустой каст → человек в кадре (on_screen);
        пустой каст → закадровый ассистент (согласовано с валидатором).
        """
        if not isinstance(data, dict):
            return data
        if data.get("lines"):
            return data
        dialogue = data.get("dialogue")
        if not dialogue:
            return data
        cast = data.get("cast_in_scene") or []
        if cast:
            data["lines"] = [{"role": cast[0], "text": dialogue, "on_screen": True}]
        else:
            data["lines"] = [{"role": ASSISTANT_ROLE, "text": dialogue, "on_screen": False}]
        return data


class VideoBrief(BaseModel):
    """Бриф всего ролика — заполняет Режиссёр один раз.

    Attributes:
        niche: ниша/тема (адаптивность; параметр, не хардкод).
        topic: рутина/тема ролика.
        hero: сквозной герой.
        world: локация/свет/палитра — verbatim в каждую сцену.
        style_preset: стиль (cinematic | realistic | ...).
        cast: труппа ролика (2-4 персонажа); hero — главный/первый.
        subtitles_enabled: тумблер прожига русских субтитров.
        scenes: список сцен (4-6).
    """

    niche: str
    topic: str
    hero: HeroProfile
    world: str
    style_preset: str
    cast: list[HeroProfile] = Field(default_factory=list)
    subtitles_enabled: bool = False
    scenes: list[Scene] = Field(default_factory=list)
