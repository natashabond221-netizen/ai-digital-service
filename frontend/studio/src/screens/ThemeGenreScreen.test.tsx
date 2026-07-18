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

test("новый жанр Техно пишет id techno", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Техно/));
  expect(screen.getByTestId("g").textContent).toBe("techno");
});

test("выбор вокала: пол и тембр", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Женский/));
  expect(screen.getByTestId("vg").textContent).toBe("f");
  fireEvent.click(screen.getByText(/Хриплый/));
  expect(screen.getByTestId("vt").textContent).toBe("raspy");
});
