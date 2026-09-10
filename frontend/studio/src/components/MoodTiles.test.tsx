import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { MoodTiles } from "./MoodTiles";
import { test, expect } from "vitest";

function Probe() {
  const { data } = useSongWizard();
  return (
    <>
      <span data-testid="mood">{data.mood}</span>
      <span data-testid="moodId">{data.moodId}</span>
    </>
  );
}

test("клик по плитке пишет в data.mood СЛОВО, а не id", () => {
  // Регресс на ошибку «скопировали GenreTiles»: там onSelect(g.id) кладёт
  // в стейт "club"/"pop", и в промпт песни уехал бы английский токен.
  render(<SongWizardProvider><MoodTiles /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/весёлая/));
  expect(screen.getByTestId("mood").textContent).toBe("весёлая");
  expect(screen.getByTestId("moodId").textContent).toBe("funny");
});

test("выбранная плитка подсвечена", () => {
  render(<SongWizardProvider><MoodTiles /></SongWizardProvider>);
  const btn = screen.getByText(/трогательная/).closest("button")!;
  expect(btn.getAttribute("data-selected")).toBe("false");
  fireEvent.click(btn);
  expect(btn.getAttribute("data-selected")).toBe("true");
});

test("все пять настроений на месте", () => {
  render(<SongWizardProvider><MoodTiles /></SongWizardProvider>);
  for (const m of ["весёлая", "душевная", "юмористическая", "трогательная", "грустная"])
    expect(screen.getByText(new RegExp(m))).toBeTruthy();
});
