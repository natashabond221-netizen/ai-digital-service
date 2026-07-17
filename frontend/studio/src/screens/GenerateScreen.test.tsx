import { useEffect, type ReactNode } from "react";
import { render, screen, waitFor, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import GenerateScreen from "./GenerateScreen";
import * as api from "@/api/studio";
import { vi, test, expect } from "vitest";

function Seed({ children }: { children: ReactNode }) {
  const { setField } = useSongWizard();
  // засев через useEffect, а не во время рендера (иначе setState-в-рендере + гонки)
  useEffect(() => { setField("draftId", "d1"); setField("lyrics", "текст"); }, []);
  return <>{children}</>;
}

test("стадия suno показывается, на done появляется плеер", async () => {
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue({
    draft_id: "d1", event: "ДР", genre: "pop", theme: "", heroes: [], guests: [],
    lyrics: "текст", track_path: "/data/app/media/factory/song/a.mp3", status: "draft",
  } as api.Draft);
  let cb: ((e: api.SseEvent) => void) | null = null;
  const streamSpy = vi.spyOn(api, "streamEvents").mockImplementation((_id, onEvent) => { cb = onEvent; return () => {}; });

  render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  // дождаться, пока effect дойдёт до streamEvents (после await generateTrack) и назначит cb
  await waitFor(() => expect(streamSpy).toHaveBeenCalled());
  await act(async () => { cb!({ stage: "suno", status: "running" }); });
  await waitFor(() => expect(screen.getByText(/Генерируем трек/)).toBeInTheDocument());
  await act(async () => { cb!({ stage: "done", status: "done" }); });
  await waitFor(() => expect(screen.getByText(/Скачать mp3/)).toBeInTheDocument());
});
