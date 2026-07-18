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
