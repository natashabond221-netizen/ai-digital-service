import { renderHook, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard, MAX_CLIP_FACES } from "./SongWizardContext";
import { test, expect } from "vitest";
import type { ReactNode } from "react";

const wrapper = ({ children }: { children: ReactNode }) => (
  <SongWizardProvider>{children}</SongWizardProvider>
);

test("addHero + updateHero меняют список героев", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => result.current.updateHero(0, { name: "Анна" }));
  expect(result.current.data.heroes[0].name).toBe("Анна");
});

test("canProceed('heroes') требует героя с непустым именем", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  expect(result.current.canProceed("heroes")).toBe(false);
  act(() => result.current.updateHero(0, { name: "Анна" }));
  expect(result.current.canProceed("heroes")).toBe(true);
});

test("ветка custom пропускает heroes/guests, содержит feeling", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.setField("eventId", "custom"));
  expect(result.current.route).toEqual(["event", "feeling", "theme", "lyrics", "generate"]);
});

test("обычная ветка содержит heroes/guests", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.setField("eventId", "birthday"));
  expect(result.current.route).toEqual(["event", "mood", "heroes", "guests", "theme", "lyrics", "generate"]);
});

test("настроение идёт ПЕРЕД героями: портрет по фото читает data.mood", () => {
  // Кнопка «Описать по фото» в карточке героя шлёт настроение в vision-промпт.
  // Пока настроение выбиралось на экране theme (после героев), в момент
  // нажатия оно было пустым — тон портрета не работал вовсе.
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.setField("eventId", "birthday"));
  const r = result.current.route;
  expect(r.indexOf("mood")).toBeLessThan(r.indexOf("heroes"));
});

test("canProceed('mood') не блокирует шаг: настроение необязательно", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  expect(result.current.canProceed("mood")).toBe(true);
});

test("canProceed('feeling') требует mood или about", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  expect(result.current.canProceed("feeling")).toBe(false);
  act(() => result.current.setField("about", "про город"));
  expect(result.current.canProceed("feeling")).toBe(true);
});

test("reset возвращает контекст в INITIAL", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.setField("eventId", "birthday"));
  act(() => result.current.addHero());
  act(() => result.current.setField("title", "Старая песня"));
  act(() => result.current.reset());
  expect(result.current.data.eventId).toBe("");
  expect(result.current.data.heroes).toEqual([]);
  expect(result.current.data.title).toBeUndefined();
  expect(result.current.step).toBe(1);
});

test("addHero и addGuest создают объекты с новыми полями", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => result.current.addGuest());
  const h = result.current.data.heroes[0];
  const g = result.current.data.guests[0];
  expect(h).toHaveProperty("traits", "");
  expect(h).toHaveProperty("habits", "");
  expect(h).toHaveProperty("phrase", "");
  expect(g).toHaveProperty("role", "");
  expect(g).toHaveProperty("wish", "");
});

test("новая карточка героя получает свой card_id", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => result.current.addHero());
  const [a, b] = result.current.data.heroes;
  expect(a.card_id).toBeTruthy();
  expect(b.card_id).toBeTruthy();
  expect(a.card_id).not.toBe(b.card_id);
});

test("новая карточка гостя получает свой card_id", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addGuest());
  expect(result.current.data.guests[0].card_id).toBeTruthy();
});

test("card_id переживает удаление карточки из середины", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => { result.current.addGuest(); result.current.addGuest(); result.current.addGuest(); });
  const ids = result.current.data.guests.map((g) => g.card_id);
  act(() => result.current.removeGuest(0));
  expect(result.current.data.guests.map((g) => g.card_id)).toEqual([ids[1], ids[2]]);
});

test("в клип берётся не больше MAX_CLIP_FACES лиц: герой и гости", () => {
  // Потолок берётся из константы, а не числом: он рос уже дважды
  // (4 → 9), и тест не должен краснеть на каждом пересмотре состава.
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => { for (let i = 0; i < MAX_CLIP_FACES; i++) result.current.addGuest(); });
  act(() => result.current.updateHero(0, { in_clip: true }));
  act(() => {
    for (let i = 0; i < MAX_CLIP_FACES - 1; i++)
      result.current.updateGuest(i, { in_clip: true });
  });
  expect(result.current.clipFacesLeft()).toBe(0);
  // Лишнее лицо отбивается: потолок держит и бэк (CLIP_MAX_GUESTS).
  act(() => result.current.updateGuest(MAX_CLIP_FACES - 1, { in_clip: true }));
  expect(result.current.data.guests[MAX_CLIP_FACES - 1].in_clip).toBeFalsy();
});

test("clipPeople собирает только отмеченных «в клип» и с фото", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => { result.current.addGuest(); result.current.addGuest(); });
  act(() => result.current.updateHero(0, {
    name: "Сергей", photo_path: "/m/h.jpg", photo_sig: "sh", in_clip: true }));
  // Гость с фото, но без галочки — в клип не едет.
  act(() => result.current.updateGuest(0, {
    name: "Аня", photo_path: "/m/g0.jpg", photo_sig: "s0" }));
  act(() => result.current.updateGuest(1, {
    name: "Борис", photo_path: "/m/g1.jpg", photo_sig: "s1", in_clip: true }));

  expect(result.current.clipPeople()).toEqual([
    { card_id: result.current.data.heroes[0].card_id, name: "Сергей",
      role: "hero", ord: 0, photo_path: "/m/h.jpg", photo_sig: "sh" },
    { card_id: result.current.data.guests[1].card_id, name: "Борис",
      role: "guest", ord: 0, photo_path: "/m/g1.jpg", photo_sig: "s1" },
  ]);
});

test("ord гостей идёт подряд по отобранным, дырок от пропущенных нет", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => { for (let i = 0; i < 3; i++) result.current.addGuest(); });
  act(() => {
    result.current.updateGuest(0, { name: "A", photo_path: "/m/a.jpg", photo_sig: "a", in_clip: true });
    result.current.updateGuest(2, { name: "C", photo_path: "/m/c.jpg", photo_sig: "c", in_clip: true });
  });
  expect(result.current.clipPeople().map((p) => p.ord)).toEqual([0, 1]);
});

test("герой без галочки «в клип» в клип не едет — согласие явное", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => result.current.updateHero(0, {
    name: "Сергей", photo_path: "/m/h.jpg", photo_sig: "sh" }));
  expect(result.current.clipPeople()).toEqual([]);
});
