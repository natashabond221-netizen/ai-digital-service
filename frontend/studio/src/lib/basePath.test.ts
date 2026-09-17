import { test, expect } from "vitest";
import { appPath, songIdFromPath } from "./basePath";

// Studio переехал с корня на /app/ — корень отдан лендингу (Продамус требует
// публично открытый сайт, а Studio остаётся за паролем). Базовый путь приходит
// из import.meta.env.BASE_URL, который vite подставляет из `base`.

test("appPath приклеивает базовый путь", () => {
  expect(appPath("/song/d1")).toBe("/app/song/d1");
  expect(appPath("/")).toBe("/app/");
});

test("songIdFromPath читает id под базовым путём", () => {
  expect(songIdFromPath("/app/song/d1")).toBe("d1");
  expect(songIdFromPath("/app/song/abc-123")).toBe("abc-123");
});

test("songIdFromPath не срабатывает на чужих путях", () => {
  expect(songIdFromPath("/app/")).toBeNull();
  expect(songIdFromPath("/app/song/d1/extra")).toBeNull();
  // корень занят лендингом: старый путь без /app больше не наш
  expect(songIdFromPath("/song/d1")).toBeNull();
});
