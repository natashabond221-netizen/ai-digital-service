import { test, expect, vi, beforeEach, afterEach } from "vitest";
import { reportFirstLogin } from "./firstLogin";

// Метку `first_login=<тариф>` ставит бэкенд в переброс из письма
// (/auth/enter). Studio отдаёт её в Метрику целью first_login — страховка
// сигнала покупки — и стирает из адреса, чтобы F5 не посчитал вход дважды.

const track = vi.fn();
beforeEach(() => { track.mockReset(); (window as any).track = track; });
afterEach(() => { delete (window as any).track; });

test("метка из письма → цель first_login с тарифом", () => {
  window.history.pushState({}, "", "/app/?first_login=bundle");
  reportFirstLogin();
  expect(track).toHaveBeenCalledWith("first_login", { plan: "bundle" });
});

test("метка стирается из адреса, остальное остаётся", () => {
  window.history.pushState({}, "", "/app/?first_login=song&utm_source=vk#x");
  reportFirstLogin();
  expect(window.location.pathname + window.location.search + window.location.hash)
    .toBe("/app/?utm_source=vk#x");
});

test("повторный вызов (F5) не шлёт цель второй раз", () => {
  window.history.pushState({}, "", "/app/?first_login=song");
  reportFirstLogin();
  reportFirstLogin();
  expect(track).toHaveBeenCalledTimes(1);
});

test("без метки — тишина", () => {
  window.history.pushState({}, "", "/app/song/d1");
  reportFirstLogin();
  expect(track).not.toHaveBeenCalled();
});

test("слой аналитики не загрузился — страница не падает", () => {
  delete (window as any).track;
  window.history.pushState({}, "", "/app/?first_login=song");
  expect(() => reportFirstLogin()).not.toThrow();
  expect(window.location.search).toBe("");
});
