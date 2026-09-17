import { render, screen, waitFor } from "@testing-library/react";
import HistoryScreen from "./HistoryScreen";
import * as api from "@/api/studio";
import { rememberSong } from "@/lib/history";
import { vi, test, expect, beforeEach } from "vitest";

beforeEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

test("пустая история — сообщение", async () => {
  render(<HistoryScreen />);
  await waitFor(() => expect(screen.getByText(/Пока нет песен/)).toBeInTheDocument());
});

test("ID в localStorage → listSongs вызван, карточки отрисованы", async () => {
  rememberSong("d1");
  const spy = vi.spyOn(api, "listSongs").mockResolvedValue([{
    draft_id: "d1", title: "Мой город", event: "Своя песня", genre: "pop",
    created_at: "2026-07-18T00:00:00Z", track_path: "/data/app/media/factory/song/a.mp3",
    track_path_2: null, status: "draft",
  }]);
  render(<HistoryScreen />);
  await waitFor(() => expect(screen.getByText(/Мой город/)).toBeInTheDocument());
  expect(spy).toHaveBeenCalledWith(["d1"]);
});

test("карточка с треком ведёт на клип: ссылка с ?clip=1", async () => {
  // Тест клипа гоняется по многу раз на ОДНОЙ песне: платить за новую
  // каждый раз незачем, поэтому вход в клип обязан быть прямо из истории.
  rememberSong("d1");
  vi.spyOn(api, "listSongs").mockResolvedValue([{
    draft_id: "d1", title: "Дорога к морю", event: "💜 Что у тебя на душе?",
    genre: "pop", created_at: "2026-08-23T00:00:00Z",
    track_path: "/data/app/media/factory/song/a.mp3",
    track_path_2: null, status: "done",
  }]);
  render(<HistoryScreen />);
  await waitFor(() => expect(screen.getByText(/Дорога к морю/)).toBeInTheDocument());
  const link = screen.getByRole("link", { name: /Сделать клип/ });
  expect(link).toHaveAttribute("href", "/app/song/d1?clip=1");
});

test("песня без трека кнопку клипа НЕ показывает", async () => {
  // Клип собирается из аудио: без track_path показывать кнопку — обещать
  // то, что упадёт.
  rememberSong("d2");
  vi.spyOn(api, "listSongs").mockResolvedValue([{
    draft_id: "d2", title: "Черновик", event: "🎂 День рождения", genre: "pop",
    created_at: "2026-08-23T00:00:00Z", track_path: null,
    track_path_2: null, status: "draft",
  }]);
  render(<HistoryScreen />);
  await waitFor(() => expect(screen.getByText(/Черновик/)).toBeInTheDocument());
  expect(screen.queryByRole("link", { name: /Сделать клип/ })).toBeNull();
});

test("вкладка «Клипы» показывает готовый клип со ссылкой", async () => {
  // Прод 03.09: клип собрался, 791 кр. списан, а найти его было негде —
  // история существовала только для песен, ссылка живёт 72 часа.
  rememberSong("d1");
  vi.spyOn(api, "listSongs").mockResolvedValue([]);
  const spy = vi.spyOn(api, "listClips").mockResolvedValue([{
    job_id: "j1", draft_id: "d1", finished_at: "2026-09-03T05:43:13Z",
    url: "/clip/j1/file?exp=1&sig=Z",
  }]);

  render(<HistoryScreen />);
  screen.getByText(/🎬 Клипы/).click();

  await waitFor(() => expect(spy).toHaveBeenCalledWith(["d1"]));
  await waitFor(() =>
    expect(screen.getByText(/Открыть клип/).closest("a"))
      .toHaveAttribute("href", "/clip/j1/file?exp=1&sig=Z"));
});

test("клипов нет — вкладка не пустая молча, а объясняет", async () => {
  vi.spyOn(api, "listSongs").mockResolvedValue([]);
  vi.spyOn(api, "listClips").mockResolvedValue([]);

  render(<HistoryScreen />);
  screen.getByText(/🎬 Клипы/).click();

  await waitFor(() =>
    expect(screen.getByText(/Клипов пока нет/)).toBeInTheDocument());
});

test("клипы не грузятся, пока вкладка не открыта", async () => {
  // У большинства песен клипа нет — лишний запрос на каждый вход в
  // историю не нужен.
  rememberSong("d1");
  vi.spyOn(api, "listSongs").mockResolvedValue([]);
  const spy = vi.spyOn(api, "listClips").mockResolvedValue([]);

  render(<HistoryScreen />);
  await waitFor(() => expect(screen.getByText(/Пока нет песен/)).toBeInTheDocument());
  expect(spy).not.toHaveBeenCalled();
});
