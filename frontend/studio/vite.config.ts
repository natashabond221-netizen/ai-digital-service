/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

export default defineConfig({
  // Studio отдаётся не с корня домена, а с /app/ — корень занял публичный
  // лендинг. Без base сборка просила бы /assets/... и получала ассеты
  // лендинга вместо своих (имена каталогов совпадают).
  base: "/app/",
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  server: {
    proxy: {
      "/studio": "http://localhost:8001",
      "/media": "http://localhost:8001",
    },
  },
  // base применяется только к сборке, а тестам BASE_URL приходит как "/" —
  // задаём его явно, чтобы тесты путей проверяли ту же базу, что и прод.
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test-setup.ts",
    env: { BASE_URL: "/app/" },
  },
});
