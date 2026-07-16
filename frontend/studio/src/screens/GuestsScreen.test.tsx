import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import GuestsScreen from "./GuestsScreen";
import { test, expect } from "vitest";

test("добавление гостя и ввод имени", () => {
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/добавить гостя/));
  const input = screen.getByPlaceholderText(/Имя гостя/);
  fireEvent.change(input, { target: { value: "Пётр" } });
  expect((input as HTMLInputElement).value).toBe("Пётр");
});
