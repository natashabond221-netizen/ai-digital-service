/**
 * Состав лиц клипа: те же инварианты, но собираются они теперь в карточках.
 *
 * Фото людей ушли из формы клипа в карточки героя и гостей мастера песни —
 * человек грузит снимок один раз, там же, где вписывает имя. Проверки,
 * которые раньше стояли на полях формы (потолок гостей, отсев пустых,
 * галерея вместо камеры), переехали вместе с полями: часть в карточки,
 * часть в контекст мастера. Здесь остаётся то, что по-прежнему живёт на
 * экране клипа: совместное фото, согласие и обязательный герой.
 */
import { render, screen, waitFor, act, fireEvent } from "@testing-library/react";
import { renderHook, act as hookAct } from "@testing-library/react";
import ClipScreen from "./ClipScreen";
import GuestsScreen from "./GuestsScreen";
import { SongWizardProvider, useSongWizard, MAX_CLIP_FACES } from "@/state/SongWizardContext";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";
import type { ReactNode } from "react";

const wrapper = ({ children }: { children: ReactNode }) => (
  <SongWizardProvider>{children}</SongWizardProvider>
);

const HERO: api.ClipPerson = {
  card_id: "h-1", name: "Дед", role: "hero", ord: 0,
  photo_path: "/m/song_photo/hero.jpg", photo_sig: "sig-h",
};

function photo(name: string) {
  return new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], name,
                  { type: "image/jpeg" });
}

function fillRest() {
  fireEvent.click(screen.getByLabelText("Подтверждаю право на фото"));
  fireEvent.change(screen.getByLabelText("Куда прислать ссылку"),
                   { target: { value: "@mihail" } });
}

beforeEach(() => { vi.restoreAllMocks(); });

test("без героя кнопка неактивна даже с гостями", () => {
  const guest: api.ClipPerson = {
    card_id: "g-1", name: "Аня", role: "guest", ord: 0,
    photo_path: "/m/song_photo/g.jpg", photo_sig: "sig-g",
  };
  render(<ClipScreen draftId="d1" people={[guest]} />);
  fillRest();
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});

test("больше четырёх лиц в клип не берётся — потолок фото на бэке тот же", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  hookAct(() => result.current.addHero());
  hookAct(() => { for (let i = 0; i < MAX_CLIP_FACES; i++) result.current.addGuest(); });
  hookAct(() => result.current.updateHero(0, { in_clip: true }));
  hookAct(() => {
    for (let i = 0; i < MAX_CLIP_FACES; i++) result.current.updateGuest(i, { in_clip: true });
  });
  const taken = result.current.data.heroes.filter((h) => h.in_clip).length
    + result.current.data.guests.filter((g) => g.in_clip).length;
  expect(taken).toBe(MAX_CLIP_FACES);
});

test("гость без фото отметку «в клип» получить не может", () => {
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));
  expect(screen.getByLabelText(/в клип/i)).toBeDisabled();
});

test("люди уходят путями, роли и порядок сохраняются", async () => {
  const guest: api.ClipPerson = {
    card_id: "g-1", name: "Аня", role: "guest", ord: 0,
    photo_path: "/m/song_photo/g0.jpg", photo_sig: "sig-g",
  };
  const guest2: api.ClipPerson = {
    card_id: "g-2", name: "Борис", role: "guest", ord: 1,
    photo_path: "/m/song_photo/g1.jpg", photo_sig: "sig-g2",
  };
  const startSpy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" people={[HERO, guest, guest2]} />);
  fillRest();

  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(startSpy).toHaveBeenCalled());

  const [, opts] = startSpy.mock.calls[0];
  expect(opts.photoPaths?.map((p) => p.role)).toEqual(["hero", "guest", "guest"]);
  expect(opts.photoPaths?.map((p) => p.ord)).toEqual([0, 0, 1]);
  expect(opts.photoPaths?.map((p) => p.card_id)).toEqual(["h-1", "g-1", "g-2"]);
});

test("совместное фото уходит с ролью together", async () => {
  const startSpy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fireEvent.change(screen.getByLabelText(/Совместное фото/), {
    target: { files: [photo("all.jpg")] } });
  fillRest();

  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(startSpy).toHaveBeenCalled());

  const [, opts] = startSpy.mock.calls[0];
  expect(opts.photos.find((p) => p.role === "together")?.file.name).toBe("all.jpg");
});

test("галка согласия по-прежнему обязательна", () => {
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fireEvent.change(screen.getByLabelText("Куда прислать ссылку"),
                   { target: { value: "@mihail" } });
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();

  fireEvent.click(screen.getByLabelText("Подтверждаю право на фото"));
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeEnabled();
});

test("поля фото дают выбрать снимок из галереи", () => {
  // Раньше здесь стоял `capture` — он заставлял телефон открывать
  // ФРОНТАЛЬНУЮ камеру сразу и не давал дойти до галереи (жалоба Михаила
  // 23.08). Готовое фото — основной сценарий: клип делают дома по снимкам
  // из отпуска, а не снимая гостей на месте. Селфи-камерой к тому же
  // нельзя снять человека напротив. Поля людей уехали в карточки — их
  // сторожит PhotoField.test.tsx, здесь остались поля формы клипа.
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  for (const field of [screen.getByLabelText("Совместное фото")]) {
    expect(field).toHaveAttribute("accept", "image/*");
    expect(field).not.toHaveAttribute("capture");
  }
});

test("все отмеченные лица едут в клип: лишние герои — ролью guest", () => {
  // Прод-ревью 2026-09-11: Михаил отметил четверых героев, в клип поехал
  // один — `find` брал первого, остальных молча выбрасывал.
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  hookAct(() => { for (let i = 0; i < 4; i++) result.current.addHero(); });
  hookAct(() => { for (let i = 0; i < 2; i++) result.current.addGuest(); });
  hookAct(() => {
    for (let i = 0; i < 4; i++)
      result.current.updateHero(i, {
        name: `Г${i}`, in_clip: true,
        photo_path: `/m/h${i}.jpg`, photo_sig: `sh${i}`,
      });
    for (let i = 0; i < 2; i++)
      result.current.updateGuest(i, {
        name: `Гость${i}`, in_clip: true,
        photo_path: `/m/g${i}.jpg`, photo_sig: `sg${i}`,
      });
  });

  const people = result.current.clipPeople();
  expect(people).toHaveLength(6);
  // Первый отмеченный герой — hero; остальные герои уходят гостями со
  // сквозной нумерацией ПОСЛЕ настоящих гостей.
  expect(people.map((p) => `${p.role}:${p.ord}`)).toEqual([
    "hero:0", "guest:0", "guest:1", "guest:2", "guest:3", "guest:4",
  ]);
  expect(people.map((p) => p.name)).toEqual(
    ["Г0", "Гость0", "Гость1", "Г1", "Г2", "Г3"]);
  // card_id едет за каждым: по нему бэк находит карточку и имя.
  expect(people.every((p) => !!p.card_id)).toBe(true);
});

test("потолок лиц клипа — девять", () => {
  // Герой + восемь гостей: CLIP_MAX_GUESTS на бэке = 8.
  expect(MAX_CLIP_FACES).toBe(9);
});
