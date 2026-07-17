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

test("canProceed(2) требует героя с непустым именем", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  expect(result.current.canProceed(2)).toBe(false);
  act(() => result.current.updateHero(0, { name: "Анна" }));
  expect(result.current.canProceed(2)).toBe(true);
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
