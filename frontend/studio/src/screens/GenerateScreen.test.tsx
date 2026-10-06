import { useEffect, type ReactNode } from "react";
import { render, screen, waitFor, act, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import GenerateScreen from "./GenerateScreen";
import * as api from "@/api/studio";
import { vi, test, expect } from "vitest";

function Seed({ children, draftId = "d1", lyrics = "текст" }: {
  children: ReactNode; draftId?: string; lyrics?: string;
}) {
  const { setField } = useSongWizard();
  useEffect(() => { if (draftId) setField("draftId", draftId); setField("lyrics", lyrics); }, []);
  return <>{children}</>;
}

function draftFixture(over: Partial<api.Draft> = {}): api.Draft {
  return {
    draft_id: "d1", event: "ДР", genre: "pop", theme: "", heroes: [], guests: [],
    lyrics: "текст", title: "Моя песня",
    track_path: "/data/app/media/factory/song/a.mp3", track_path_2: null,
    status: "draft", ...over,
  } as api.Draft;
}

test("на done появляется плеер (один трек)", async () => {
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue(draftFixture());
  let cb: ((e: api.SseEvent) => void) | null = null;
  const streamSpy = vi.spyOn(api, "streamEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  await waitFor(() => expect(streamSpy).toHaveBeenCalled());
  await act(async () => { cb!({ stage: "done", status: "done" }); });
  await waitFor(() => expect(screen.getByRole("heading", { name: /Моя песня/ })).toBeInTheDocument());
  expect(screen.getAllByText(/Скачать/).length).toBe(1);
});

test("два трека → два плеера", async () => {
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue(
    draftFixture({ track_path_2: "/data/app/media/factory/song/b.mp3" }));
  let cb: ((e: api.SseEvent) => void) | null = null;
  vi.spyOn(api, "streamEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  const { container } = render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  await waitFor(() => expect(api.streamEvents).toHaveBeenCalled());
  await act(async () => { cb!({ stage: "done", status: "done" }); });
  await waitFor(() => expect(screen.getByText(/Вариант 1/)).toBeInTheDocument());
  expect(screen.getByText(/Вариант 2/)).toBeInTheDocument();
  expect(container.querySelectorAll("audio").length).toBe(2);
  expect(screen.getByText(/Мы сделали два варианта — выберите любимый/)).toBeInTheDocument();
});

test("с готовой песни кнопка ведёт на экран клипа", async () => {
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue(draftFixture());
  let cb: ((e: api.SseEvent) => void) | null = null;
  vi.spyOn(api, "streamEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  await waitFor(() => expect(api.streamEvents).toHaveBeenCalled());
  await act(async () => { cb!({ stage: "done", status: "done" }); });
  await waitFor(() => expect(screen.getByText(/Сделать клип/)).toBeInTheDocument());
  await act(async () => { screen.getByText(/Сделать клип/).click(); });
  expect(screen.getByText(/Лицами клипа станут/)).toBeInTheDocument();
});

test("mediaUrl без /media → пустая строка (SEC-M1)", () => {
  expect(api.mediaUrl("/data/secret/x.mp3")).toBe("");
  expect(api.mediaUrl(null)).toBe("");
  expect(api.mediaUrl("/data/app/media/factory/song/a.mp3")).toBe("/media/factory/song/a.mp3");
});

test("«Новая песня» сбрасывает контекст", async () => {
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue(draftFixture());
  let cb: ((e: api.SseEvent) => void) | null = null;
  vi.spyOn(api, "streamEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });

  let eventId = "sentinel";
  function ReadEvent() { const { data } = useSongWizard(); eventId = data.eventId; return null; }

  render(<SongWizardProvider><Seed><GenerateScreen /></Seed><ReadEvent /></SongWizardProvider>);
  await waitFor(() => expect(api.streamEvents).toHaveBeenCalled());
  await act(async () => { cb!({ stage: "done", status: "done" }); });
  await waitFor(() => expect(screen.getByText(/Новая песня/)).toBeInTheDocument());
  await act(async () => { screen.getByText(/Новая песня/).click(); });
  expect(eventId).toBe("");   // INITIAL.eventId
});

test("свой текст без draftId → createLyrics(own_lyrics) перед генерацией", async () => {
  const createSpy = vi.spyOn(api, "createLyrics").mockResolvedValue({
    draft_id: "d-own", lyrics: "мой текст", title: "Мой текст" });
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue(draftFixture());
  vi.spyOn(api, "streamEvents").mockImplementation(() => () => {});
  render(
    <SongWizardProvider>
      <Seed draftId="" lyrics="мой текст"><GenerateScreen /></Seed>
    </SongWizardProvider>);
  await waitFor(() => expect(createSpy).toHaveBeenCalled());
  expect(createSpy.mock.calls[0][0].own_lyrics).toBe(true);
  expect(createSpy.mock.calls[0][0].lyrics).toBe("мой текст");
});

test("отказ запуска (403 — пакет истёк) показан, а не вечная очередь", async () => {
  vi.spyOn(api, "generateTrack").mockRejectedValue(
    new api.ApiError(403, "Срок пакета истёк — продлите его"));
  const streamSpy = vi.spyOn(api, "streamEvents");
  streamSpy.mockClear();   // шпион общий с прошлыми тестами файла
  render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  await waitFor(() => expect(screen.getByText(/Срок пакета истёк/)).toBeInTheDocument());
  expect(streamSpy).not.toHaveBeenCalled();
});

// --- Бесплатная песня (06.10.2026) ---------------------------------------

async function doneWith(tariff: string, email = "") {
  vi.spyOn(api, "getMe").mockResolvedValue({ tariff, email });
  vi.spyOn(api, "generateTrack").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getDraft").mockResolvedValue(draftFixture());
  let cb: ((e: api.SseEvent) => void) | null = null;
  vi.spyOn(api, "streamEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  const r = render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  await waitFor(() => expect(api.streamEvents).toHaveBeenCalled());
  await act(async () => { cb!({ stage: "done", status: "done" }); });
  await waitFor(() => expect(screen.getByText(/Вариант 1/)).toBeInTheDocument());
  return r;
}

test("плеер берёт звук через ручку с проверкой оплаты, а не из /media", async () => {
  const { container } = await doneWith("song", "a@b.ru");
  expect(container.querySelector("audio")!.getAttribute("src"))
    .toBe("/studio/song/d1/audio?variant=1");
  expect(screen.getByText(/Скачать вариант 1/).closest("a")!.getAttribute("href"))
    .toBe("/studio/song/d1/audio?variant=1&download=1");
});

test("бесплатная без почты: сначала почта, потом ссылка на оплату", async () => {
  const attach = vi.spyOn(api, "attachEmail").mockResolvedValue("attached");
  await doneWith("free");
  expect(screen.queryByText(/Скачать вариант/)).toBeNull();
  expect(screen.queryByText(/Сделать клип/)).toBeNull();
  expect(screen.queryByText(/Оплатить/)).toBeNull();

  const input = screen.getByPlaceholderText(/почта/i) as HTMLInputElement;
  fireEvent.change(input, { target: { value: "mama@ex.ru" } });
  await act(async () => { screen.getByText(/Скачать без метки/).click(); });

  expect(attach).toHaveBeenCalledWith("mama@ex.ru");
  await waitFor(() => expect(screen.getByText(/Оплатить/)).toBeInTheDocument());
  expect(screen.getByText(/Оплатить/).closest("a")!.getAttribute("href"))
    .toBe(api.PAY_SONG_URL);
  expect(screen.getByText(/mama@ex\.ru/)).toBeInTheDocument();
});

test("бесплатная с почтой: сразу оплата с подсказкой той же почты", async () => {
  await doneWith("free", "mama@ex.ru");
  expect(screen.getByText(/Оплатить/).closest("a")!.getAttribute("href"))
    .toBe(api.PAY_SONG_URL);
  expect(screen.getByText(/mama@ex\.ru/)).toBeInTheDocument();
});
