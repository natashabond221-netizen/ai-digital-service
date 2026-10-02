import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import LyricsScreen from "./LyricsScreen";
import ThemeGenreScreen from "./ThemeGenreScreen";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

beforeEach(() => vi.restoreAllMocks());

test("НЕ генерит текст при входе (без клика)", () => {
  const spy = vi.spyOn(api, "createLyrics");
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  expect(spy).not.toHaveBeenCalled();
});

test("своё поле текста — ввод сохраняется", () => {
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  const ta = screen.getByPlaceholderText(/свои стихи/i);
  fireEvent.change(ta, { target: { value: "мои строки" } });
  expect((ta as HTMLTextAreaElement).value).toBe("мои строки");
});

test("кнопка «Написать за меня» вызывает createLyrics и показывает текст", async () => {
  vi.spyOn(api, "createLyrics").mockResolvedValue({
    draft_id: "d1", lyrics: "Анна, с днём рождения", title: "Анна" });
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Написать за меня/));
  await waitFor(() => expect(
    screen.getByDisplayValue(/Анна, с днём рождения/)).toBeInTheDocument());
});

test("503 показывает ошибку", async () => {
  vi.spyOn(api, "createLyrics").mockRejectedValue(new api.ApiError(503, "LLM down"));
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Написать за меня/));
  await waitFor(() => expect(screen.getByText(/LLM занят/)).toBeInTheDocument());
});

test("факты уходят в payload createLyrics", async () => {
  const spy = vi.spyOn(api, "createLyrics").mockResolvedValue({
    draft_id: "d1", lyrics: "x", title: "T" });
  render(<SongWizardProvider><ThemeGenreScreen /><LyricsScreen /></SongWizardProvider>);
  fireEvent.change(screen.getByPlaceholderText(/познакомились на Алтае/i),
    { target: { value: "собака Байкал" } });
  fireEvent.click(screen.getByText(/Написать за меня/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][0].facts).toEqual(["собака Байкал"]);
});

test("403 (пакет истёк) показывает текст сервера", async () => {
  vi.spyOn(api, "createLyrics").mockRejectedValue(
    new api.ApiError(403, "Срок пакета истёк — продлите его"));
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Написать за меня/));
  await waitFor(() => expect(screen.getByText(/Срок пакета истёк/)).toBeInTheDocument());
});

test("звучание уходит в payload createLyrics", async () => {
  const spy = vi.spyOn(api, "createLyrics").mockResolvedValue({
    draft_id: "d1", lyrics: "x", title: "T" });
  render(<SongWizardProvider><ThemeGenreScreen /><LyricsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Настроить звучание/));
  fireEvent.click(screen.getByRole("button", { name: "Быстро" }));
  fireEvent.click(screen.getByLabelText("Баян"));
  fireEvent.click(screen.getByText(/Написать за меня/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][0].sound).toEqual({
    tempo: "fast", bass: "normal", energy: "normal", festive: "none", instruments: ["accordion"] });
});
