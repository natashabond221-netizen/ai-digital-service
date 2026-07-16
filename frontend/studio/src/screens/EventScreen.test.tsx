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
