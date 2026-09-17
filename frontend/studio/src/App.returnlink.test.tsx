import { render, screen, waitFor } from "@testing-library/react";
import App from "./App";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

beforeEach(() => { window.history.pushState({}, "", "/app/song/d1"); });

test("возврат по ссылке с готовым track_path показывает плеер", async () => {
  vi.spyOn(api, "getDraft").mockResolvedValue({
    draft_id: "d1", event: "ДР", genre: "pop", theme: "", heroes: [], guests: [],
    lyrics: "текст", track_path: "/data/app/media/factory/song/a.mp3", status: "draft",
  } as api.Draft);
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  // job уже терминален → SSE сразу отдаёт done, GenerateScreen дёргает getDraft → плеер
  vi.spyOn(api, "streamEvents").mockImplementation((_id, onEvent) => {
    onEvent({ stage: "done", status: "done" });
    return () => {};
  });
  render(<App />);
  // фраза «Ваша песня готова» есть и в заголовке, и в ссылке-возврате → матчим по роли heading
  await waitFor(() => expect(
    screen.getByRole("heading", { name: /Ваша песня готова/ })
  ).toBeInTheDocument());
});
