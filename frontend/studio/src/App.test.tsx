import { render, screen, fireEvent } from "@testing-library/react";
import App from "./App";
import { test, expect, beforeEach } from "vitest";

beforeEach(() => { window.history.pushState({}, "", "/"); });

test("рендерит первый шаг wizard", () => {
  render(<App />);
  expect(screen.getByText(/Какое событие/)).toBeInTheDocument();
});

test("ветка души: Далее ведёт на «О чём песня», прогресс-полос 5", () => {
  const { container } = render(<App />);
  fireEvent.click(screen.getByText(/Что у тебя на душе/));
  fireEvent.click(screen.getByText(/Далее/));
  // экран Feeling (h2 «О чём песня?»), а не Героев
  expect(screen.getByRole("heading", { name: /О чём песня/ })).toBeInTheDocument();
  // прогресс-бар ветки души — 5 сегментов (event/feeling/theme/lyrics/generate)
  const bars = container.querySelectorAll(".flex.gap-1\\.5 > div");
  expect(bars.length).toBe(5);
});

test("hero-ветка: событие → настроение → герои, mood доедает до карточки", () => {
  // Интеграция маршрута: к моменту рендера героев настроение уже в стейте,
  // и кнопка «Описать по фото» шлёт его в vision-промпт.
  const { container } = render(<App />);
  fireEvent.click(screen.getByText(/День рождения/));
  fireEvent.click(screen.getByText(/Далее/));
  expect(screen.getByRole("heading", { name: /Какое настроение/ })).toBeInTheDocument();
  fireEvent.click(screen.getByText(/юмористическая/));
  fireEvent.click(screen.getByText(/Далее/));
  expect(screen.getByRole("heading", { name: /Герои песни/ })).toBeInTheDocument();
  // прогресс-бар hero-ветки — 7 сегментов (event/mood/heroes/guests/theme/lyrics/generate)
  const bars = container.querySelectorAll(".flex.gap-1\\.5 > div");
  expect(bars.length).toBe(7);
});

test("шаг настроения можно пропустить: Далее активна без выбора", () => {
  render(<App />);
  fireEvent.click(screen.getByText(/День рождения/));
  fireEvent.click(screen.getByText(/Далее/));
  expect(screen.getByText(/Далее/).closest("button")).not.toBeDisabled();
});
