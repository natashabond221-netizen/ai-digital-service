import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import GuestsScreen from "./GuestsScreen";
import * as studioApi from "@/api/studio";
import { test, expect, vi } from "vitest";

test("добавление гостя, ввод имени и роли", () => {
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/добавить гостя/));
  const name = screen.getByPlaceholderText(/Имя гостя/);
  fireEvent.change(name, { target: { value: "Пётр" } });
  expect((name as HTMLInputElement).value).toBe("Пётр");
  const role = screen.getByPlaceholderText(/кем приходится/i);
  fireEvent.change(role, { target: { value: "друг" } });
  expect((role as HTMLInputElement).value).toBe("друг");
});

test("запись голоса заполняет поле пожелания транскриптом", async () => {
  const spy = vi.spyOn(studioApi, "transcribeVoice").mockResolvedValue({
    audio_path: "/m/v.mp3", transcript: "счастья тебе" });
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/добавить гостя/));
  fireEvent.click(screen.getByText(/Записать/));
  fireEvent.click(await screen.findByText(/Стоп/));
  await waitFor(() =>
    expect((screen.getByPlaceholderText(/пожелание/i) as HTMLTextAreaElement).value)
      .toBe("счастья тебе"));
  expect(spy).toHaveBeenCalledOnce();
});
