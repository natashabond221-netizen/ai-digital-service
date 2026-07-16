import { createLyrics, getDraft, ApiError, mediaUrl } from "./studio";
import { vi, test, expect, beforeEach } from "vitest";

beforeEach(() => { vi.restoreAllMocks(); });

test("mediaUrl вырезает суффикс от /media/", () => {
  expect(mediaUrl("/data/app/media/factory/song/a.mp3")).toBe("/media/factory/song/a.mp3");
});

test("createLyrics шлёт POST /studio/song/lyrics и возвращает draft", async () => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true, status: 200,
    json: async () => ({ draft_id: "d1", lyrics: "текст" }),
  });
  vi.stubGlobal("fetch", fetchMock);
  const out = await createLyrics({ event: "ДР", heroes: [{ name: "Анна" }], guests: [], theme: "", genre: "pop" });
  expect(out.draft_id).toBe("d1");
  expect(fetchMock).toHaveBeenCalledWith("/studio/song/lyrics", expect.objectContaining({ method: "POST" }));
});

test("createLyrics бросает ApiError со status при 503", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 503, json: async () => ({ detail: "LLM down" }) }));
  const err = await createLyrics({ event: "ДР", heroes: [{ name: "Анна" }], guests: [], theme: "", genre: "pop" })
    .catch((e) => e);
  expect(err).toBeInstanceOf(ApiError);
  expect(err.status).toBe(503);
});

test("getDraft возвращает черновик", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
    ok: true, status: 200,
    json: async () => ({ draft_id: "d1", track_path: null, status: "draft" }),
  }));
  const d = await getDraft("d1");
  expect(d.draft_id).toBe("d1");
});
