import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import EventScreen from "./EventScreen";
import { test, expect } from "vitest";

test("клик по событию выбирает его", () => {
  render(<SongWizardProvider><EventScreen /></SongWizardProvider>);
  const tile = screen.getByText(/День рождения/);
  fireEvent.click(tile);
  expect(tile.closest("[data-selected]")?.getAttribute("data-selected")).toBe("true");
});

test("ветка души переименована в «Что у тебя на душе?»", () => {
  render(<SongWizardProvider><EventScreen /></SongWizardProvider>);
  expect(screen.getByText(/Что у тебя на душе/)).toBeTruthy();
});

test("есть повод «Просто так» — песня про человека без праздника", () => {
  render(<SongWizardProvider><EventScreen /></SongWizardProvider>);
  const tile = screen.getByText(/Просто так/);
  fireEvent.click(tile);
  expect(tile.closest("[data-selected]")?.getAttribute("data-selected")).toBe("true");
});

test("«Свой повод» открывает поле, и повод пишется своими словами", () => {
  render(<SongWizardProvider><EventScreen /></SongWizardProvider>);
  expect(screen.queryByPlaceholderText(/повод/i)).toBeNull();
  fireEvent.click(screen.getByText(/Свой повод/));
  const input = screen.getByPlaceholderText(/повод/i) as HTMLInputElement;
  fireEvent.change(input, { target: { value: "День пожилого человека" } });
  expect(input.value).toBe("День пожилого человека");
});
