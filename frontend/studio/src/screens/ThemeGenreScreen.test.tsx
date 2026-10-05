import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import ThemeGenreScreen from "./ThemeGenreScreen";
import { test, expect } from "vitest";

function Probe() {
  const { data } = useSongWizard();
  return (
    <>
      <span data-testid="g">{data.genre}</span>
      <span data-testid="vg">{data.vocalGender}</span>
      <span data-testid="vt">{data.vocalTimbre}</span>
      <span data-testid="mood">{data.mood}</span>
    </>
  );
}

test("выбор жанра пишет ключ, ввод темы сохраняется", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Поп/));
  expect(screen.getByTestId("g").textContent).toBe("pop");
  const theme = screen.getByPlaceholderText(/пожелание/i);
  fireEvent.change(theme, { target: { value: "счастья" } });
  expect((theme as HTMLTextAreaElement).value).toBe("счастья");
});

test("новый жанр «Душевная баллада» пишет id ballad, у плитки подсказка", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Душевная баллада/));
  expect(screen.getByTestId("g").textContent).toBe("ballad");
  expect(screen.getByText(/Маме, бабушке, на годовщину/)).toBeTruthy();
});

test("клубные жанры для молодёжи на месте: Техно, Хаус, Транс, Клубная", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Техно/));
  expect(screen.getByTestId("g").textContent).toBe("techno");
  fireEvent.click(screen.getByText(/Хаус/));
  expect(screen.getByTestId("g").textContent).toBe("house");
  expect(screen.getByText(/Транс/)).toBeTruthy();
  expect(screen.getByText(/Клубная/)).toBeTruthy();
  for (const g of ["Тёплые", "Весёлые", "Молодёжные"]) expect(screen.getByText(g)).toBeTruthy();
});

test("выбор вокала: пол и тембр", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Женский/));
  expect(screen.getByTestId("vg").textContent).toBe("f");
  fireEvent.click(screen.getByText(/Хриплый/));
  expect(screen.getByTestId("vt").textContent).toBe("raspy");
});


test("настроения на экране жанра НЕТ — оно уехало перед героев", () => {
  // Настроение спрашивается отдельным шагом до карточек героев: иначе в
  // момент «Описать по фото» data.mood пуст и тон портрета не работает.
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  expect(screen.queryByText(/весёлая/)).toBeNull();
});

test("на экране жанра остаются тема, жанр, вокал и факты", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  expect(screen.getByPlaceholderText(/пожелание/i)).toBeTruthy();  // тема
  expect(screen.getByText(/Поп/)).toBeTruthy();                    // жанр
  expect(screen.getByText(/Женский/)).toBeTruthy();                // вокал
  expect(screen.getByText(/Факты/i)).toBeTruthy();                 // факты
});
