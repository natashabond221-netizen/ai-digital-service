import { renderHook, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "./SongWizardContext";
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
  expect(result.current.route).toEqual(["event", "heroes", "guests", "theme", "lyrics", "generate"]);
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
