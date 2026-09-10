import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { HeroCard } from "./HeroCard";
import * as api from "@/api/studio";
import type { Hero } from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

const HERO: Hero = { card_id: "h-1", name: "Сергей" };

beforeEach(() => { vi.restoreAllMocks(); });

test("в карточке героя есть поле фото", () => {
  render(<HeroCard hero={HERO} index={0} onChange={() => {}} />);
  expect(screen.getByLabelText(/Фото героя 1/)).toBeInTheDocument();
});

test("отметка «в клип» уходит наверх", () => {
  const onChange = vi.fn();
  render(<HeroCard hero={{ ...HERO, photo_path: "/m/a.jpg", photo_sig: "s" }}
                   index={0} onChange={onChange} />);
  fireEvent.click(screen.getByLabelText(/в клип/i));
  expect(onChange).toHaveBeenCalledWith({ in_clip: true });
});

test("без фото отметку «в клип» поставить нельзя: в клип берётся снимок", () => {
  render(<HeroCard hero={HERO} index={0} onChange={() => {}} />);
  expect(screen.getByLabelText(/в клип/i)).toBeDisabled();
});

test("кнопка «Описать по фото» кладёт фразу в биографию", async () => {
  vi.spyOn(api, "describePhoto").mockResolvedValue("располагающий, с озорным взглядом");
  const onChange = vi.fn();
  render(<HeroCard hero={{ ...HERO, photo_path: "/m/a.jpg", photo_sig: "s" }}
                   index={0} mood="тёплое" onChange={onChange} />);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: /описать по фото/i }));
  });
  await waitFor(() => expect(onChange).toHaveBeenCalledWith(
    { bio: "располагающий, с озорным взглядом" }));
  expect(api.describePhoto).toHaveBeenCalledWith(
    { photo_path: "/m/a.jpg", photo_sig: "s" }, "тёплое");
});

test("без фото кнопки «Описать по фото» нет — описывать нечего", () => {
  render(<HeroCard hero={HERO} index={0} onChange={() => {}} />);
  expect(screen.queryByRole("button", { name: /описать по фото/i })).toBeNull();
});

test("пока портрет считается, видно ожидание", async () => {
  let release: (v: string) => void = () => {};
  vi.spyOn(api, "describePhoto").mockReturnValue(
    new Promise<string>((res) => { release = res; }));
  render(<HeroCard hero={{ ...HERO, photo_path: "/m/a.jpg", photo_sig: "s" }}
                   index={0} onChange={() => {}} />);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: /описать по фото/i }));
  });
  expect(screen.getByText(/смотрю на фото/i)).toBeInTheDocument();
  await act(async () => { release("фраза"); });
});

test("сбой портрета не роняет карточку и виден человеку", async () => {
  vi.spyOn(api, "describePhoto").mockRejectedValue(new api.ApiError(503, "нет связи"));
  render(<HeroCard hero={{ ...HERO, photo_path: "/m/a.jpg", photo_sig: "s" }}
                   index={0} onChange={() => {}} />);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: /описать по фото/i }));
  });
  expect(await screen.findByText(/не получилось/i)).toBeInTheDocument();
});
