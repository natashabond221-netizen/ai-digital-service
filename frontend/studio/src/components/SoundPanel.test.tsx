import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { SoundPanel } from "./SoundPanel";
import { test, expect } from "vitest";

function Probe() {
  const { data } = useSongWizard();
  return (
    <>
      <span data-testid="g">{data.genre}</span>
      <span data-testid="s">{JSON.stringify(data.sound)}</span>
    </>
  );
}
const sound = () => JSON.parse(screen.getByTestId("s").textContent!);
const ui = () => render(<SongWizardProvider><SoundPanel /><Probe /></SongWizardProvider>);

test("панель свёрнута, по умолчанию «как обычно»", () => {
  ui();
  expect(screen.queryByRole("group", { name: "Темп" })).toBeNull();
  fireEvent.click(screen.getByText(/Настроить звучание/));
  expect(screen.getAllByRole("button", { name: "Как обычно", pressed: true })).toHaveLength(3);
  expect(screen.getByRole("button", { name: "Без зала", pressed: true })).toBeTruthy();
  expect(sound()).toEqual({ tempo: "normal", bass: "normal", energy: "normal", festive: "none", instruments: [] });
});

test("ручки и галочки пишут звучание", () => {
  ui();
  fireEvent.click(screen.getByText(/Настроить звучание/));
  fireEvent.click(screen.getByRole("button", { name: "Медленно" }));
  fireEvent.click(screen.getByRole("button", { name: "Мощно" }));
  fireEvent.click(screen.getByRole("button", { name: "Тихо" }));
  fireEvent.click(screen.getByRole("button", { name: "На полную" }));
  fireEvent.click(screen.getByLabelText("Пианино"));
  fireEvent.click(screen.getByLabelText("Скрипки"));
  fireEvent.click(screen.getByLabelText("Пианино"));   // снять
  expect(sound()).toEqual({ tempo: "slow", bass: "strong", energy: "soft", festive: "full", instruments: ["strings"] });
});

test("подсказка: наведение мышью и нажатие на «?»", () => {
  ui();
  fireEvent.click(screen.getByText(/Настроить звучание/));
  const q = screen.getAllByRole("button", { name: "Что даёт" })[0];
  fireEvent.click(q);                                   // телефон: по нажатию
  expect(screen.getByRole("tooltip").textContent).toMatch(/танцевальнее/);
  fireEvent.click(q);
  expect(screen.queryByRole("tooltip")).toBeNull();
  fireEvent.pointerEnter(q.parentElement!, { pointerType: "mouse" });
  expect(screen.getByRole("tooltip")).toBeTruthy();
  fireEvent.pointerLeave(q.parentElement!, { pointerType: "mouse" });
  expect(screen.queryByRole("tooltip")).toBeNull();
});

test("подсказка «Праздник» не обещает аплодисменты", () => {
  ui();
  fireEvent.click(screen.getByText(/Настроить звучание/));
  fireEvent.click(screen.getAllByRole("button", { name: "Что даёт" })[3]);
  expect(screen.getByRole("tooltip").textContent).toMatch(/звон бокалов/);
  expect(screen.getByRole("tooltip").textContent).not.toMatch(/аплодисмент/i);
});

test("«Выберите за меня» → набор ставит жанр и звучание, панель открыта", () => {
  ui();
  fireEvent.click(screen.getByText(/выберите за меня/));
  fireEvent.click(screen.getByRole("button", { name: "Маме" }));
  expect(screen.getByTestId("g").textContent).toBe("ballad");
  expect(sound()).toEqual({ tempo: "normal", bass: "normal", energy: "soft", festive: "none", instruments: ["piano", "strings"] });
  expect(screen.getByRole("button", { name: "Тихо", pressed: true })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Другу" }));   // прошлый набор не тянется
  expect(screen.getByTestId("g").textContent).toBe("rock");
  expect(sound()).toEqual({ tempo: "fast", bass: "normal", energy: "strong", festive: "none", instruments: [] });
});
