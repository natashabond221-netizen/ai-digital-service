# План B: React-фронт дашборда песни Studio — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** React-SPA дашборда песни — 6-экранный wizard, который собирает данные события, генерирует чистый текст песни и трек через готовый API `/studio`, показывает прогресс (SSE) и плеер.

**Architecture:** Vite+React+TS+Tailwind+shadcn SPA в `frontend/studio/`. Состояние — React Context. Запросы — тонкая fetch-обёртка на относительных путях (`/studio/...`), dev через vite-прокси на `:8001` (снимает CORS). Тесты — Vitest + React Testing Library; e2e-смоук через Playwright MCP.

**Tech Stack:** Vite, React 18, TypeScript, Tailwind CSS, shadcn/ui, Vitest, React Testing Library.

## Global Constraints

- **Тонкий UI:** вся логика в бэкенде. Фронт только рендерит и собирает ввод. Никакого SQL/LLM/бизнес-логики.
- **Относительный baseURL (`""`)** — все запросы на `/studio/song/...`. Dev: vite-прокси `/studio` и `/media` → `http://localhost:8001`. Абсолютный `api.aidigitalservice.ru` НЕ используем.
- **Пути API (сверено с кодом, все с префиксом /studio):**
  - `POST /studio/song/lyrics` — тело `{event, heroes:[{name,surname,bio}], guests:[{name}], theme, theme_audio_path?, genre}` → `{draft_id, lyrics}`. 503 при LLM down, 422 при валидации.
  - `POST /studio/song/{draft_id}/generate` — тело `{lyrics?}` → `{job_id}`. 404 при плохом draft_id.
  - `GET /studio/song/{draft_id}` → `{draft_id, event, genre, theme, theme_audio_path, heroes, guests, lyrics, track_path, status}`. 404.
  - `GET /studio/song/{draft_id}/events` — SSE, каждое сообщение `data: {"stage","status"}\n\n`. Терминал: `status ∈ {done, failed}`.
- **SSE-стадии (полный набор):** `queued` → `tagging` → `suno` → `download` → `done`/`failed`. Надписи: queued=«В очереди…», tagging=«Расставляем акценты…», suno=«Генерируем трек…», download=«Скачиваем аудио…», done=плеер, failed=ошибка+«Повторить».
- **Бренд-токены** (из `frontend/site/assets/site.css`): `--violet:#7c3aed`, `--violet-2:#8b5cf6`, `--blue-accent:#60a5fa`, `--bg-0:#0b0518`, `--bg-1:#1a0b2e`, `--card:#15102a`, `--card-line:rgba(139,92,246,.22)`, `--ink:#f5f3ff`, `--muted:#b8add6`. Шрифты Manrope + Space Grotesk. Радиус карточки 22px.
- **API вызывается ТОЛЬКО через неймспейс-импорт `import * as studioApi from "@/api/studio"`** — чтобы `vi.spyOn` перехватывал моки в тестах (ESM-ограничение: статически связанный именованный импорт не перехватывается).
- **Раскладка wizard:** прогресс-полоска сверху (Вариант А), кнопки Назад/Далее снизу.
- **Валидация:** event/жанр обязательны; ≥1 герой с непустым именем. «Далее» неактивна пока не заполнено.
- **Вне области:** запись голоса (тема/гости), «Записать клип» (заглушка), push, аккаунты, деплой.
- Все пользовательские надписи — по-русски.

---

## File Structure

```
frontend/studio/
├── package.json          — зависимости + скрипты (dev/build/test)
├── vite.config.ts        — vite + прокси /studio,/media → :8001
├── tsconfig.json         — TS-конфиг
├── tailwind.config.ts    — Tailwind + бренд-цвета
├── postcss.config.js     — postcss для tailwind
├── components.json       — конфиг shadcn
├── index.html            — каркас (div#root)
└── src/
    ├── main.tsx          — монтирование React
    ├── App.tsx           — роутинг по шагу wizard + возврат по ссылке
    ├── index.css         — tailwind-директивы + бренд-токены
    ├── lib/utils.ts      — cn() (shadcn-хелпер)
    ├── api/studio.ts     — fetch-обёртка + типы
    ├── state/SongWizardContext.tsx — состояние 6 экранов
    ├── components/ui/     — shadcn (button, card, input, textarea, progress)
    ├── components/
    │   ├── WizardShell.tsx    — прогресс-полоска + Назад/Далее
    │   ├── GenreTiles.tsx
    │   ├── HeroCard.tsx
    │   └── GuestCard.tsx
    └── screens/
        ├── EventScreen.tsx
        ├── HeroesScreen.tsx
        ├── GuestsScreen.tsx
        ├── ThemeGenreScreen.tsx
        ├── LyricsScreen.tsx
        └── GenerateScreen.tsx
```

---

## Task 1: Каркас Vite+React+TS+Tailwind+shadcn

**Files:**
- Create: весь скелет `frontend/studio/` (package.json, vite.config.ts, tsconfig.json, tailwind.config.ts, postcss.config.js, index.html, src/main.tsx, src/App.tsx, src/index.css, src/lib/utils.ts, components.json)

**Interfaces:**
- Produces: запускаемый `npm run dev` (vite на :5173, прокси /studio→:8001), `npm run build`, `npm run test` (vitest). App.tsx рендерит заглушку «Studio — дашборд песни» в бренд-теме.

- [ ] **Step 1: Инициализация Vite-проекта**

```bash
cd frontend/studio 2>/dev/null || (mkdir -p /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/frontend/studio && cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/frontend/studio)
npm create vite@latest . -- --template react-ts
npm install
```

> Примечание: папка `frontend/studio` должна быть ПУСТОЙ перед `npm create vite` (иначе интерактивный запрос перезаписи зависнет в агенте). Если vite/npm задают вопросы — прогонять неинтерактивно / принимать дефолты. НЕ выбирать rolldown-vite, если предложат — брать обычный vite.

- [ ] **Step 2: Tailwind + shadcn-зависимости**

```bash
npm install -D tailwindcss@3 postcss autoprefixer vitest @testing-library/react @testing-library/jest-dom jsdom
npm install clsx tailwind-merge class-variance-authority lucide-react
npx tailwindcss init -p
```

- [ ] **Step 3: vite.config.ts — прокси + vitest**

Замени `vite.config.ts`:
```typescript
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  server: {
    proxy: {
      "/studio": "http://localhost:8001",
      "/media": "http://localhost:8001",
    },
  },
  test: { environment: "jsdom", globals: true, setupFiles: "./src/test-setup.ts" },
});
```
Создай `src/test-setup.ts`:
```typescript
import "@testing-library/jest-dom";
// jsdom не имеет EventSource — заглушка, чтобы импорт api/studio не падал.
// В тестах SSE-путь всегда мокается через vi.spyOn(streamEvents).
if (!(globalThis as any).EventSource) {
  (globalThis as any).EventSource = class {
    onmessage: ((e: MessageEvent) => void) | null = null;
    close() {}
  };
}
```

- [ ] **Step 3b: Прописать path-алиас в tsconfig**

Алиаса в vite.config.ts недостаточно: `npx shadcn init` (Task 3) и `tsc` резолвят `@/*` через tsconfig, не через vite. В `tsconfig.json` (и в `tsconfig.app.json`, если vite-react-ts его создал) добавь в `compilerOptions`:
```json
    "baseUrl": ".",
    "paths": { "@/*": ["./src/*"] }
```
Без этого `npx shadcn init` и импорты `@/...` в тестах падают.

- [ ] **Step 4: Бренд-тема — tailwind.config.ts + index.css**

`tailwind.config.ts`:
```typescript
import type { Config } from "tailwindcss";
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        violet: { DEFAULT: "#7c3aed", 2: "#8b5cf6" },
        blueAccent: "#60a5fa",
        bg: { 0: "#0b0518", 1: "#1a0b2e", 2: "#2d1b4e" },
        card: "#15102a",
        ink: "#f5f3ff",
        muted: "#b8add6",
      },
      fontFamily: { sans: ["Manrope", "system-ui", "sans-serif"], display: ["Space Grotesk", "sans-serif"] },
      borderRadius: { card: "22px" },
    },
  },
  plugins: [],
} satisfies Config;
```
`src/index.css`:
```css
@import url("https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&family=Space+Grotesk:wght@500;600;700&display=swap");
@tailwind base;
@tailwind components;
@tailwind utilities;
:root { color-scheme: dark; }
body { background: linear-gradient(160deg, #0b0518, #1a0b2e); color: #f5f3ff; min-height: 100vh; margin: 0; font-family: Manrope, system-ui, sans-serif; }
```

- [ ] **Step 5: lib/utils.ts + App.tsx заглушка**

`src/lib/utils.ts`:
```typescript
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
export function cn(...inputs: ClassValue[]) { return twMerge(clsx(inputs)); }
```
`src/App.tsx`:
```typescript
export default function App() {
  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <h1 className="font-display text-2xl text-ink">🎵 Studio — дашборд песни</h1>
    </div>
  );
}
```
Убедись, что `src/main.tsx` импортирует `./index.css` и рендерит `<App/>`.

- [ ] **Step 6: Smoke-тест App**

`src/App.test.tsx`:
```typescript
import { render, screen } from "@testing-library/react";
import App from "./App";
test("рендерит заголовок Studio", () => {
  render(<App />);
  expect(screen.getByText(/Studio — дашборд песни/)).toBeInTheDocument();
});
```

- [ ] **Step 7: Запустить сборку и тест**

Run: `cd frontend/studio && npm run build && npx vitest run`
Expected: build успешен, тест PASS.

- [ ] **Step 8: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio
git commit -m "feat(studio-fe): каркас Vite+React+TS+Tailwind (бренд-тема, vite-прокси, vitest)"
```

---

## Task 2: API-обёртка studio.ts + типы

**Files:**
- Create: `frontend/studio/src/api/studio.ts`
- Test: `frontend/studio/src/api/studio.test.ts`

**Interfaces:**
- Produces:
  - Типы: `Hero {name; surname?; bio?}`, `Guest {name; audio_path?; transcript?}`, `LyricsPayload {event; heroes; guests; theme; theme_audio_path?; genre}`, `Draft {draft_id; event; genre; theme; heroes; guests; lyrics; track_path; status}`, `SseEvent {stage; status}`.
  - `createLyrics(payload: LyricsPayload): Promise<{draft_id: string; lyrics: string}>`
  - `generateTrack(draftId: string, lyrics?: string): Promise<{job_id: string}>`
  - `getDraft(draftId: string): Promise<Draft>`
  - `streamEvents(draftId: string, onEvent: (e: SseEvent) => void): () => void` — открывает EventSource, возвращает функцию закрытия.
  - `ApiError` с полем `status` (для различения 503/422/404 в UI).

- [ ] **Step 1: Написать падающий тест (мок fetch)**

```typescript
// src/api/studio.test.ts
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
  await expect(createLyrics({ event: "ДР", heroes: [{ name: "Анна" }], guests: [], theme: "", genre: "pop" }))
    .rejects.toMatchObject({ status: 503 });
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/api/studio.test.ts`
Expected: FAIL — модуль не найден.

- [ ] **Step 3: Реализовать studio.ts**

```typescript
// src/api/studio.ts
export interface Hero { name: string; surname?: string; bio?: string; }
export interface Guest { name: string; audio_path?: string | null; transcript?: string | null; }
export interface LyricsPayload {
  event: string; heroes: Hero[]; guests: Guest[];
  theme: string; theme_audio_path?: string | null; genre: string;
}
export interface Draft {
  draft_id: string; event: string; genre: string; theme: string | null;
  theme_audio_path?: string | null; heroes: Hero[]; guests: Guest[];
  lyrics: string | null; track_path: string | null; status: string;
}
export interface SseEvent { stage: string; status: string; }

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) { super(message); this.status = status; }
}

async function post<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status, (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<T>;
}

export function createLyrics(payload: LyricsPayload) {
  return post<{ draft_id: string; lyrics: string }>("/studio/song/lyrics", payload);
}

export function generateTrack(draftId: string, lyrics?: string) {
  return post<{ job_id: string }>(`/studio/song/${draftId}/generate`, { lyrics });
}

export async function getDraft(draftId: string): Promise<Draft> {
  const r = await fetch(`/studio/song/${draftId}`);
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<Draft>;
}

export function streamEvents(draftId: string, onEvent: (e: SseEvent) => void): () => void {
  const es = new EventSource(`/studio/song/${draftId}/events`);
  es.onmessage = (ev) => {
    try { onEvent(JSON.parse(ev.data) as SseEvent); } catch { /* игнор битого кадра */ }
  };
  return () => es.close();
}

// track_path из БД — абсолютный путь на диске; в URL берём суффикс от /media/
export function mediaUrl(trackPath: string): string {
  const i = trackPath.indexOf("/media/");
  return i >= 0 ? trackPath.slice(i) : trackPath;
}
```

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run src/api/studio.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src/api
git commit -m "feat(studio-fe): api-обёртка studio.ts (createLyrics/generateTrack/getDraft/streamEvents + ApiError)"
```

---

## Task 3: Wizard-состояние (Context) + shadcn-компоненты

**Files:**
- Create: `frontend/studio/src/state/SongWizardContext.tsx`
- Test: `frontend/studio/src/state/SongWizardContext.test.tsx`
- Установить shadcn-компоненты: button, card, input, textarea, progress

**Interfaces:**
- Produces:
  - `WizardData {event; heroes: Hero[]; guests: Guest[]; theme; genre; draftId?; lyrics?}`
  - `useSongWizard()` → `{data, setField(key, value), addHero, updateHero(i, patch), removeHero(i), addGuest, updateGuest(i, patch), removeGuest(i), step, setStep, canProceed(step)}`
  - `<SongWizardProvider>` оборачивает приложение.
  - `canProceed(step)`: step1 → event непусто; step2 → ≥1 герой с непустым name; step4 → genre непусто.

- [ ] **Step 1: Установить shadcn-компоненты**

```bash
cd frontend/studio
npx shadcn@latest init -d
npx shadcn@latest add button card input textarea progress
```
(если init спросит — принять дефолты; компоненты появятся в src/components/ui/)

- [ ] **Step 2: Написать падающий тест состояния**

```typescript
// src/state/SongWizardContext.test.tsx
import { renderHook, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "./SongWizardContext";
import { test, expect } from "vitest";

const wrapper = ({ children }: { children: React.ReactNode }) => (
  <SongWizardProvider>{children}</SongWizardProvider>
);

test("addHero + updateHero меняют список героев", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  act(() => result.current.updateHero(0, { name: "Анна" }));
  expect(result.current.data.heroes[0].name).toBe("Анна");
});

test("canProceed(2) требует героя с непустым именем", () => {
  const { result } = renderHook(() => useSongWizard(), { wrapper });
  act(() => result.current.addHero());
  expect(result.current.canProceed(2)).toBe(false);
  act(() => result.current.updateHero(0, { name: "Анна" }));
  expect(result.current.canProceed(2)).toBe(true);
});
```

- [ ] **Step 3: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/state/SongWizardContext.test.tsx`
Expected: FAIL — модуль не найден.

- [ ] **Step 4: Реализовать SongWizardContext.tsx**

```typescript
// src/state/SongWizardContext.tsx
import { createContext, useContext, useState, type ReactNode } from "react";
import type { Hero, Guest } from "@/api/studio";

export interface WizardData {
  event: string; heroes: Hero[]; guests: Guest[];
  theme: string; genre: string; draftId?: string; lyrics?: string;
}

interface Ctx {
  data: WizardData;
  setField: <K extends keyof WizardData>(key: K, value: WizardData[K]) => void;
  addHero: () => void; updateHero: (i: number, patch: Partial<Hero>) => void; removeHero: (i: number) => void;
  addGuest: () => void; updateGuest: (i: number, patch: Partial<Guest>) => void; removeGuest: (i: number) => void;
  step: number; setStep: (s: number) => void;
  canProceed: (step: number) => boolean;
}

const SongWizardContext = createContext<Ctx | null>(null);

export function SongWizardProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<WizardData>({ event: "", heroes: [], guests: [], theme: "", genre: "" });
  const [step, setStep] = useState(1);

  const setField: Ctx["setField"] = (key, value) => setData((d) => ({ ...d, [key]: value }));
  const addHero = () => setData((d) => ({ ...d, heroes: [...d.heroes, { name: "", surname: "", bio: "" }] }));
  const updateHero: Ctx["updateHero"] = (i, patch) => setData((d) => ({ ...d, heroes: d.heroes.map((h, j) => (j === i ? { ...h, ...patch } : h)) }));
  const removeHero = (i: number) => setData((d) => ({ ...d, heroes: d.heroes.filter((_, j) => j !== i) }));
  const addGuest = () => setData((d) => ({ ...d, guests: [...d.guests, { name: "" }] }));
  const updateGuest: Ctx["updateGuest"] = (i, patch) => setData((d) => ({ ...d, guests: d.guests.map((g, j) => (j === i ? { ...g, ...patch } : g)) }));
  const removeGuest = (i: number) => setData((d) => ({ ...d, guests: d.guests.filter((_, j) => j !== i) }));

  const canProceed = (s: number): boolean => {
    if (s === 1) return data.event.trim().length > 0;
    if (s === 2) return data.heroes.some((h) => h.name.trim().length > 0);
    if (s === 4) return data.genre.trim().length > 0;
    return true;
  };

  return (
    <SongWizardContext.Provider value={{ data, setField, addHero, updateHero, removeHero, addGuest, updateGuest, removeGuest, step, setStep, canProceed }}>
      {children}
    </SongWizardContext.Provider>
  );
}

export function useSongWizard(): Ctx {
  const ctx = useContext(SongWizardContext);
  if (!ctx) throw new Error("useSongWizard вне SongWizardProvider");
  return ctx;
}
```

- [ ] **Step 5: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run src/state/SongWizardContext.test.tsx`
Expected: PASS (оба теста).

- [ ] **Step 6: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src frontend/studio/components.json frontend/studio/package.json
git commit -m "feat(studio-fe): SongWizardContext (состояние 6 экранов + canProceed) + shadcn-компоненты"
```

---

## Task 4: WizardShell (прогресс-полоска + Назад/Далее) + EventScreen

**Files:**
- Create: `frontend/studio/src/components/WizardShell.tsx`, `frontend/studio/src/screens/EventScreen.tsx`
- Modify: `frontend/studio/src/App.tsx` (обернуть в Provider + рендер шага)
- Test: `frontend/studio/src/screens/EventScreen.test.tsx`

**Interfaces:**
- Consumes: `useSongWizard` (Task 3).
- Produces: `<WizardShell step totalSteps onBack onNext canNext>{children}</WizardShell>` — прогресс-полоска из 6 сегментов (активные подсвечены), кнопки Назад/Далее (Далее disabled если !canNext). `<EventScreen>` — плитки событий, выбор пишет `setField("event", ...)`.

- [ ] **Step 1: Написать падающий тест EventScreen**

```typescript
// src/screens/EventScreen.test.tsx
import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import EventScreen from "./EventScreen";
import { test, expect } from "vitest";

test("клик по событию выбирает его", () => {
  render(<SongWizardProvider><EventScreen /></SongWizardProvider>);
  const tile = screen.getByText(/День рождения/);
  fireEvent.click(tile);
  expect(tile.closest("[data-selected]")?.getAttribute("data-selected")).toBe("true");
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/screens/EventScreen.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать WizardShell + EventScreen**

`src/components/WizardShell.tsx`:
```typescript
import { Button } from "@/components/ui/button";
import type { ReactNode } from "react";

export function WizardShell({ step, totalSteps, onBack, onNext, canNext, children }: {
  step: number; totalSteps: number; onBack?: () => void; onNext?: () => void; canNext: boolean; children: ReactNode;
}) {
  return (
    <div className="max-w-2xl mx-auto p-4 sm:p-6">
      <div className="flex gap-1.5 mb-6">
        {Array.from({ length: totalSteps }).map((_, i) => (
          <div key={i} className={`h-1.5 flex-1 rounded-full ${i < step ? "bg-gradient-to-r from-violet to-violet-2 shadow-[0_0_10px_rgba(124,58,237,.55)]" : "bg-white/10"}`} />
        ))}
      </div>
      {children}
      <div className="flex justify-between mt-6">
        <Button variant="ghost" onClick={onBack} disabled={!onBack}>Назад</Button>
        <Button onClick={onNext} disabled={!canNext}>Далее →</Button>
      </div>
    </div>
  );
}
```

`src/screens/EventScreen.tsx`:
```typescript
import { useSongWizard } from "@/state/SongWizardContext";

const EVENTS = [
  { id: "birthday", label: "🎂 День рождения", hint: "юбилей, годовщина" },
  { id: "wedding", label: "💍 Свадьба", hint: "помолвка, годовщина" },
  { id: "corporate", label: "🎉 Корпоратив", hint: "встреча с друзьями" },
  { id: "friends", label: "🥂 Встреча друзей", hint: "" },
  { id: "custom", label: "✨ Своё событие", hint: "" },
];

export default function EventScreen() {
  const { data, setField } = useSongWizard();
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Какое событие?</h2>
      <p className="text-muted text-sm mb-4">Выберите повод для песни</p>
      <div className="grid gap-2">
        {EVENTS.map((e) => {
          const sel = data.event === e.label;
          return (
            <button key={e.id} data-selected={sel} onClick={() => setField("event", e.label)}
              className={`text-left rounded-card border p-4 transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
              <div className="font-semibold text-sm">{e.label}</div>
              {e.hint && <div className="text-xs text-muted mt-0.5">{e.hint}</div>}
            </button>
          );
        })}
      </div>
    </div>
  );
}
```

`src/App.tsx` — обернуть в Provider и рендерить шаг (пока только EventScreen):
```typescript
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { WizardShell } from "@/components/WizardShell";
import EventScreen from "@/screens/EventScreen";

function Wizard() {
  const { step, setStep, canProceed } = useSongWizard();
  return (
    <WizardShell step={step} totalSteps={6}
      onBack={step > 1 ? () => setStep(step - 1) : undefined}
      onNext={() => setStep(step + 1)} canNext={canProceed(step)}>
      {step === 1 && <EventScreen />}
    </WizardShell>
  );
}

export default function App() {
  return <SongWizardProvider><Wizard /></SongWizardProvider>;
}
```
Обнови `src/App.test.tsx` — теперь заголовок «Какое событие?» вместо «Studio — дашборд песни» (проверь `getByText(/Какое событие/)`).

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS (все тесты).

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): WizardShell (прогресс+навигация) + EventScreen (шаг 1)"
```

---

## Task 5: HeroesScreen (герои + био) + HeroCard

**Files:**
- Create: `frontend/studio/src/components/HeroCard.tsx`, `frontend/studio/src/screens/HeroesScreen.tsx`
- Modify: `frontend/studio/src/App.tsx` (добавить step 2)
- Test: `frontend/studio/src/screens/HeroesScreen.test.tsx`

**Interfaces:**
- Consumes: `useSongWizard` (addHero/updateHero/removeHero).
- Produces: `<HeroesScreen>` — список `<HeroCard>` (поля имя/фамилия/био) + кнопка «+ добавить героя». Пустой список при входе → авто-добавить одного героя.

- [ ] **Step 1: Написать падающий тест**

```typescript
// src/screens/HeroesScreen.test.tsx
import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import HeroesScreen from "./HeroesScreen";
import { test, expect } from "vitest";

test("ввод имени героя сохраняется + добавление второго", () => {
  render(<SongWizardProvider><HeroesScreen /></SongWizardProvider>);
  const nameInput = screen.getAllByPlaceholderText(/Имя/)[0];
  fireEvent.change(nameInput, { target: { value: "Анна" } });
  expect((nameInput as HTMLInputElement).value).toBe("Анна");
  fireEvent.click(screen.getByText(/добавить героя/));
  expect(screen.getAllByPlaceholderText(/Имя/).length).toBe(2);
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/screens/HeroesScreen.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать HeroCard + HeroesScreen**

`src/components/HeroCard.tsx`:
```typescript
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import type { Hero } from "@/api/studio";

export function HeroCard({ hero, index, onChange, onRemove }: {
  hero: Hero; index: number; onChange: (patch: Partial<Hero>) => void; onRemove?: () => void;
}) {
  return (
    <div className="rounded-card border border-white/10 bg-card p-4 space-y-2">
      <div className="flex gap-2">
        <Input placeholder={`Имя героя ${index + 1}`} value={hero.name} onChange={(e) => onChange({ name: e.target.value })} />
        <Input placeholder="Фамилия (опц.)" value={hero.surname ?? ""} onChange={(e) => onChange({ surname: e.target.value })} />
      </div>
      <Textarea placeholder="Что любит, любимые фразы (для душевной песни)" value={hero.bio ?? ""} onChange={(e) => onChange({ bio: e.target.value })} />
      {onRemove && <Button variant="ghost" size="sm" onClick={onRemove}>Убрать</Button>}
    </div>
  );
}
```

`src/screens/HeroesScreen.tsx`:
```typescript
import { useEffect } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import { HeroCard } from "@/components/HeroCard";
import { Button } from "@/components/ui/button";

export default function HeroesScreen() {
  const { data, addHero, updateHero, removeHero } = useSongWizard();
  useEffect(() => { if (data.heroes.length === 0) addHero(); }, [data.heroes.length, addHero]);
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Герои песни</h2>
      <p className="text-muted text-sm mb-4">О ком поём? Добавьте детали — песня станет личной</p>
      <div className="space-y-3">
        {data.heroes.map((h, i) => (
          <HeroCard key={i} hero={h} index={i} onChange={(p) => updateHero(i, p)}
            onRemove={data.heroes.length > 1 ? () => removeHero(i) : undefined} />
        ))}
      </div>
      <Button variant="ghost" className="mt-3" onClick={addHero}>+ добавить героя</Button>
    </div>
  );
}
```

`src/App.tsx` — добавь `{step === 2 && <HeroesScreen />}` (импорт сверху).

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): HeroesScreen + HeroCard (герои с био, шаг 2)"
```

---

## Task 6: GuestsScreen (гости) + GuestCard

**Files:**
- Create: `frontend/studio/src/components/GuestCard.tsx`, `frontend/studio/src/screens/GuestsScreen.tsx`
- Modify: `frontend/studio/src/App.tsx` (step 3)
- Test: `frontend/studio/src/screens/GuestsScreen.test.tsx`

**Interfaces:**
- Consumes: `useSongWizard` (addGuest/updateGuest/removeGuest).
- Produces: `<GuestsScreen>` — список `<GuestCard>` (поле имя) + «+ добавить гостя». Гости опциональны (список может быть пустым). БЕЗ записи голоса.

- [ ] **Step 1: Написать падающий тест**

```typescript
// src/screens/GuestsScreen.test.tsx
import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import GuestsScreen from "./GuestsScreen";
import { test, expect } from "vitest";

test("добавление гостя и ввод имени", () => {
  render(<SongWizardProvider><GuestsScreen /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/добавить гостя/));
  const input = screen.getByPlaceholderText(/Имя гостя/);
  fireEvent.change(input, { target: { value: "Пётр" } });
  expect((input as HTMLInputElement).value).toBe("Пётр");
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/screens/GuestsScreen.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать GuestCard + GuestsScreen**

`src/components/GuestCard.tsx`:
```typescript
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import type { Guest } from "@/api/studio";

export function GuestCard({ guest, index, onChange, onRemove }: {
  guest: Guest; index: number; onChange: (patch: Partial<Guest>) => void; onRemove: () => void;
}) {
  return (
    <div className="flex gap-2 items-center">
      <Input placeholder={`Имя гостя ${index + 1}`} value={guest.name} onChange={(e) => onChange({ name: e.target.value })} />
      <Button variant="ghost" size="sm" onClick={onRemove}>✕</Button>
    </div>
  );
}
```

`src/screens/GuestsScreen.tsx`:
```typescript
import { useSongWizard } from "@/state/SongWizardContext";
import { GuestCard } from "@/components/GuestCard";
import { Button } from "@/components/ui/button";

export default function GuestsScreen() {
  const { data, addGuest, updateGuest, removeGuest } = useSongWizard();
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Гости</h2>
      <p className="text-muted text-sm mb-4">Кого упомянуть в песне? (необязательно)</p>
      <div className="space-y-2">
        {data.guests.map((g, i) => (
          <GuestCard key={i} guest={g} index={i} onChange={(p) => updateGuest(i, p)} onRemove={() => removeGuest(i)} />
        ))}
      </div>
      <Button variant="ghost" className="mt-3" onClick={addGuest}>+ добавить гостя</Button>
    </div>
  );
}
```

`src/App.tsx` — добавь `{step === 3 && <GuestsScreen />}`.

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): GuestsScreen + GuestCard (гости без записи голоса, шаг 3)"
```

---

## Task 7: ThemeGenreScreen (тема + жанр) + GenreTiles

**Files:**
- Create: `frontend/studio/src/components/GenreTiles.tsx`, `frontend/studio/src/screens/ThemeGenreScreen.tsx`
- Modify: `frontend/studio/src/App.tsx` (step 4)
- Test: `frontend/studio/src/screens/ThemeGenreScreen.test.tsx`

**Interfaces:**
- Consumes: `useSongWizard` (setField theme/genre).
- Produces: `<ThemeGenreScreen>` — Textarea темы (без голосового ввода) + `<GenreTiles>` (плитки club/rap/rnb/rock/pop/chanson, значение = ключ жанра для API).

- [ ] **Step 1: Написать падающий тест**

```typescript
// src/screens/ThemeGenreScreen.test.tsx
import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import ThemeGenreScreen from "./ThemeGenreScreen";
import { test, expect } from "vitest";

function Probe() { const { data } = useSongWizard(); return <span data-testid="g">{data.genre}</span>; }

test("выбор жанра пишет ключ, ввод темы сохраняется", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Поп/));
  expect(screen.getByTestId("g").textContent).toBe("pop");
  const theme = screen.getByPlaceholderText(/пожелание/i);
  fireEvent.change(theme, { target: { value: "счастья" } });
  expect((theme as HTMLTextAreaElement).value).toBe("счастья");
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/screens/ThemeGenreScreen.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать GenreTiles + ThemeGenreScreen**

`src/components/GenreTiles.tsx`:
```typescript
const GENRES = [
  { id: "club", label: "🔊 Клуб" }, { id: "rap", label: "🎤 Рэп" },
  { id: "rnb", label: "🎶 R&B" }, { id: "rock", label: "🎸 Рок" },
  { id: "pop", label: "⭐ Поп" }, { id: "chanson", label: "🎻 Шансон" },
];

export function GenreTiles({ value, onSelect }: { value: string; onSelect: (id: string) => void }) {
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      {GENRES.map((g) => {
        const sel = value === g.id;
        return (
          <button key={g.id} onClick={() => onSelect(g.id)} data-selected={sel}
            className={`rounded-card border p-3 text-sm transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
            {g.label}
          </button>
        );
      })}
    </div>
  );
}
```

`src/screens/ThemeGenreScreen.tsx`:
```typescript
import { useSongWizard } from "@/state/SongWizardContext";
import { GenreTiles } from "@/components/GenreTiles";
import { Textarea } from "@/components/ui/textarea";

export default function ThemeGenreScreen() {
  const { data, setField } = useSongWizard();
  return (
    <div className="space-y-5">
      <div>
        <h2 className="font-display text-xl mb-1">Тема и пожелание</h2>
        <p className="text-muted text-sm mb-3">Что хотите сказать в песне?</p>
        <Textarea placeholder="Ваше пожелание героям…" value={data.theme} onChange={(e) => setField("theme", e.target.value)} />
      </div>
      <div>
        <h3 className="font-display text-lg mb-2">Жанр</h3>
        <GenreTiles value={data.genre} onSelect={(id) => setField("genre", id)} />
      </div>
    </div>
  );
}
```

`src/App.tsx` — добавь `{step === 4 && <ThemeGenreScreen />}`.

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): ThemeGenreScreen + GenreTiles (тема + жанр, шаг 4)"
```

---

## Task 8: LyricsScreen (генерация текста + правка)

**Files:**
- Create: `frontend/studio/src/screens/LyricsScreen.tsx`
- Modify: `frontend/studio/src/App.tsx` (step 5)
- Test: `frontend/studio/src/screens/LyricsScreen.test.tsx`

**Interfaces:**
- Consumes: `useSongWizard`, `createLyrics` (api).
- Produces: `<LyricsScreen>` — при входе (если нет `data.lyrics`) вызывает `createLyrics(payload)`, показывает спиннер; результат в редактируемый `Textarea` (пишет `setField("lyrics", ...)` + сохраняет `draftId`). Кнопка «↻ Перегенерировать». При 503 → сообщение + «Повторить». Правка не теряется.

- [ ] **Step 1: Написать падающий тест (мок createLyrics)**

```typescript
// src/screens/LyricsScreen.test.tsx
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import LyricsScreen from "./LyricsScreen";
import * as api from "@/api/studio";
import { vi, test, expect } from "vitest";

test("генерит текст при входе и показывает его в редактируемом поле", async () => {
  vi.spyOn(api, "createLyrics").mockResolvedValue({ draft_id: "d1", lyrics: "Анна, с днём рождения" });
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  await waitFor(() => expect(screen.getByDisplayValue(/Анна, с днём рождения/)).toBeInTheDocument());
  const ta = screen.getByDisplayValue(/Анна/);
  fireEvent.change(ta, { target: { value: "правка" } });
  expect((ta as HTMLTextAreaElement).value).toBe("правка");
});

test("503 показывает ошибку и кнопку Повторить", async () => {
  vi.spyOn(api, "createLyrics").mockRejectedValue(new api.ApiError(503, "LLM down"));
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  await waitFor(() => expect(screen.getByText(/Повторить/)).toBeInTheDocument());
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/screens/LyricsScreen.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать LyricsScreen**

```typescript
import { useEffect, useState, useCallback, useRef } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import * as studioApi from "@/api/studio";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";

export default function LyricsScreen() {
  const { data, setField } = useSongWizard();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  const generate = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const out = await studioApi.createLyrics({
        event: data.event, heroes: data.heroes, guests: data.guests,
        theme: data.theme, genre: data.genre,
      });
      setField("draftId", out.draft_id);
      setField("lyrics", out.lyrics);
    } catch (e) {
      setError(e instanceof studioApi.ApiError && e.status === 503 ? "LLM занят, попробуйте ещё раз" : "Не удалось сгенерировать текст");
    } finally { setLoading(false); }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.event, data.heroes, data.guests, data.theme, data.genre]);

  // useRef-guard, а не флаги: data.heroes/guests — новые ссылки каждый рендер,
  // а StrictMode монтирует дважды → без гварда 2+ параллельных createLyrics.
  useEffect(() => {
    if (started.current || data.lyrics) return;
    started.current = true;
    void generate();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.lyrics]);

  return (
    <div>
      <h2 className="font-display text-xl mb-1">Текст песни</h2>
      <p className="text-muted text-sm mb-4">Проверьте и поправьте — текст можно менять как хотите</p>
      {loading && <p className="text-muted">Пишем текст песни…</p>}
      {error && (
        <div className="space-y-3">
          <p className="text-red-300">{error}</p>
          <Button onClick={() => void generate()}>Повторить</Button>
        </div>
      )}
      {data.lyrics && !loading && (
        <>
          <Textarea className="min-h-[240px] font-sans" value={data.lyrics} onChange={(e) => setField("lyrics", e.target.value)} />
          <Button variant="ghost" className="mt-3" onClick={() => { started.current = false; setField("lyrics", undefined); }}>↻ Перегенерировать</Button>
        </>
      )}
    </div>
  );
}
```

`src/App.tsx` — добавь `{step === 5 && <LyricsScreen />}`.

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): LyricsScreen (генерация текста + правка + 503-обработка, шаг 5)"
```

---

## Task 9: GenerateScreen (генерация трека + SSE + плеер + возврат)

**Files:**
- Create: `frontend/studio/src/screens/GenerateScreen.tsx`
- Modify: `frontend/studio/src/App.tsx` (step 6 + возврат по ссылке)
- Test: `frontend/studio/src/screens/GenerateScreen.test.tsx`

**Interfaces:**
- Consumes: `useSongWizard`, `generateTrack`, `streamEvents`, `getDraft` (api).
- Produces: `<GenerateScreen>` — при входе `generateTrack(draftId, lyrics)` + `streamEvents` показывает стадию (маппинг queued/tagging/suno/download/done/failed). На `done` → `getDraft` → `<audio>`-плеер + «⬇ Скачать mp3» (ссылка на `/media/...track_path`) + «🎬 Записать клип» (заглушка, `disabled` + подпись «скоро») + «↻ Перегенерировать» + замаскированная ссылка-возврат «🎵 Ваша песня готова» (на `/song/{draftId}`). На `failed` → «Не получилось» + «Повторить».

- [ ] **Step 1: Написать падающий тест (мок SSE + getDraft)**

```typescript
// src/screens/GenerateScreen.test.tsx
import { useEffect } from "react";
import { render, screen, waitFor, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import GenerateScreen from "./GenerateScreen";
import * as api from "@/api/studio";
import { vi, test, expect } from "vitest";

function Seed({ children }: { children: React.ReactNode }) {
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
  let cb: (e: api.SseEvent) => void = () => {};
  vi.spyOn(api, "streamEvents").mockImplementation((_id, onEvent) => { cb = onEvent; return () => {}; });

  render(<SongWizardProvider><Seed><GenerateScreen /></Seed></SongWizardProvider>);
  act(() => cb({ stage: "suno", status: "running" }));
  await waitFor(() => expect(screen.getByText(/Генерируем трек/)).toBeInTheDocument());
  act(() => cb({ stage: "done", status: "done" }));
  await waitFor(() => expect(screen.getByText(/Скачать mp3/)).toBeInTheDocument());
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/screens/GenerateScreen.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать GenerateScreen**

```typescript
import { useEffect, useState, useRef } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import * as studioApi from "@/api/studio";
import type { SseEvent } from "@/api/studio";
import { Button } from "@/components/ui/button";

const STAGE_LABEL: Record<string, string> = {
  queued: "В очереди…", tagging: "Расставляем акценты…",
  suno: "Генерируем трек…", download: "Скачиваем аудио…",
};

export default function GenerateScreen() {
  const { data } = useSongWizard();
  const [stage, setStage] = useState("queued");
  const [failed, setFailed] = useState(false);
  const [trackPath, setTrackPath] = useState<string | null>(null);
  const started = useRef(false);
  const closeRef = useRef<null | (() => void)>(null);

  useEffect(() => {
    if (started.current || !data.draftId) return;
    started.current = true;
    void (async () => {
      await studioApi.generateTrack(data.draftId!, data.lyrics);
      closeRef.current = studioApi.streamEvents(data.draftId!, async (e: SseEvent) => {
        setStage(e.stage);
        if (e.status === "done") { const d = await studioApi.getDraft(data.draftId!); setTrackPath(d.track_path); closeRef.current?.(); }
        else if (e.status === "failed") { setFailed(true); closeRef.current?.(); }
      });
    })();
    // cleanup: иначе EventSource течёт и setState летит на размонтированном компоненте
    return () => closeRef.current?.();
  }, [data.draftId, data.lyrics]);

  if (failed) return (
    <div className="text-center space-y-3">
      <p className="text-red-300">Не получилось сгенерировать трек</p>
      <Button onClick={() => { started.current = false; setFailed(false); setStage("queued"); }}>Повторить</Button>
    </div>
  );

  if (trackPath) return (
    <div className="space-y-4">
      <h2 className="font-display text-xl">Ваша песня готова 🎉</h2>
      <audio controls src={studioApi.mediaUrl(trackPath)} className="w-full" />
      <div className="flex flex-col sm:flex-row gap-2">
        <a href={studioApi.mediaUrl(trackPath)} download><Button variant="ghost" className="w-full">⬇ Скачать mp3</Button></a>
        <Button disabled className="opacity-60">🎬 Записать клип (скоро)</Button>
      </div>
      <a href={`/song/${data.draftId}`} className="block text-center text-violet-2 underline underline-offset-4">🎵 Ваша песня готова — вернуться по ссылке</a>
    </div>
  );

  return (
    <div className="text-center py-8">
      <p className="font-display text-lg mb-2">{STAGE_LABEL[stage] ?? "Создаём песню…"}</p>
      <p className="text-muted text-sm">Обычно 1–3 минуты. Можно закрыть — вернётесь по ссылке.</p>
    </div>
  );
}
```

`src/App.tsx` — добавь `{step === 6 && <GenerateScreen />}`.

> Примечание: `track_path` — путь на диске; в браузер отдаём через `mediaUrl()` (StaticFiles смонтирован на `/media`, файлы лежат в `media/factory/song/`).

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): GenerateScreen (SSE-прогресс + плеер + скачать + возврат, шаг 6)"
```

---

## Task 10: Возврат по ссылке + e2e-смоук

**Files:**
- Modify: `frontend/studio/src/App.tsx` (роут `/song/{draftId}` → восстановление состояния)
- Test: `frontend/studio/src/App.returnlink.test.tsx`

**Interfaces:**
- Consumes: `getDraft` (api).
- Produces: при загрузке App проверяет URL `location.pathname` на `/song/{id}`: если есть — `getDraft(id)`, `track_path` непусто → показать GenerateScreen в состоянии «готово» (плеер); пусто → показать GenerateScreen с переподключением SSE (шаг 6). Иначе — обычный wizard с шага 1.

- [ ] **Step 1: Написать падающий тест возврата**

```typescript
// src/App.returnlink.test.tsx
import { render, screen, waitFor } from "@testing-library/react";
import App from "./App";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

beforeEach(() => { window.history.pushState({}, "", "/song/d1"); });

test("возврат по ссылке с готовым track_path показывает плеер", async () => {
  vi.spyOn(api, "getDraft").mockResolvedValue({
    draft_id: "d1", event: "ДР", genre: "pop", theme: "", heroes: [], guests: [],
    lyrics: "текст", track_path: "/data/app/media/factory/song/a.mp3", status: "draft",
  } as api.Draft);
  render(<App />);
  // фраза «Ваша песня готова» есть и в заголовке, и в ссылке-возврате → матчим по роли heading
  await waitFor(() => expect(
    screen.getByRole("heading", { name: /Ваша песня готова/ })
  ).toBeInTheDocument());
});
```

- [ ] **Step 2: Запустить — упадёт**

Run: `cd frontend/studio && npx vitest run src/App.returnlink.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Реализовать возврат по ссылке в App.tsx**

Оберни `Wizard` логикой определения возврата. Полный `App.tsx`:
```typescript
import { useEffect, useState } from "react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { WizardShell } from "@/components/WizardShell";
import EventScreen from "@/screens/EventScreen";
import HeroesScreen from "@/screens/HeroesScreen";
import GuestsScreen from "@/screens/GuestsScreen";
import ThemeGenreScreen from "@/screens/ThemeGenreScreen";
import LyricsScreen from "@/screens/LyricsScreen";
import GenerateScreen from "@/screens/GenerateScreen";
import * as studioApi from "@/api/studio";

function Wizard() {
  const { step, setStep, canProceed, setField } = useSongWizard();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const m = window.location.pathname.match(/^\/song\/([^/]+)$/);
    if (!m) { setReady(true); return; }
    void (async () => {
      try {
        const d = await studioApi.getDraft(m[1]);
        setField("draftId", d.draft_id);
        setField("lyrics", d.lyrics ?? undefined);
        setStep(6); // GenerateScreen сам покажет плеер (track_path) или переподключит SSE
      } catch { /* невалидная ссылка → обычный wizard */ }
      finally { setReady(true); }
    })();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!ready) return <div className="text-center py-10 text-muted">Загрузка…</div>;

  return (
    <WizardShell step={step} totalSteps={6}
      onBack={step > 1 ? () => setStep(step - 1) : undefined}
      onNext={() => setStep(step + 1)} canNext={canProceed(step)}>
      {step === 1 && <EventScreen />}
      {step === 2 && <HeroesScreen />}
      {step === 3 && <GuestsScreen />}
      {step === 4 && <ThemeGenreScreen />}
      {step === 5 && <LyricsScreen />}
      {step === 6 && <GenerateScreen />}
    </WizardShell>
  );
}

export default function App() {
  return <SongWizardProvider><Wizard /></SongWizardProvider>;
}
```

> Примечание: GenerateScreen при возврате должен показать плеер сразу, если track_path готов. Он уже вызывает getDraft на `done`, но при возврате job может быть уже завершён и SSE сразу отдаст `done`/`failed`. Если draftId засеян и track готов — при переподключении SSE эндпоинт (job терминален) отдаст `done` первым же кадром → getDraft → плеер. Дополнительной правки GenerateScreen не требуется.

- [ ] **Step 4: Запустить — PASS**

Run: `cd frontend/studio && npx vitest run`
Expected: PASS (все тесты).

- [ ] **Step 5: e2e-смоук через Playwright MCP (ручной шаг оркестратора)**

Это НЕ юнит-тест. Оркестратор (не имплементер) после мержа: запустить бэкенд (`uvicorn` на :8001) + `npm run dev`, через Playwright MCP открыть localhost:5173, снять десктоп (1280) и мобильный (375) скриншот, проверить: нет горизонтального скролла, прогресс-полоска видна, шаги переключаются. Записать результат в отчёт.

- [ ] **Step 6: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add frontend/studio/src
git commit -m "feat(studio-fe): возврат по ссылке /song/{id} (getDraft → плеер или переподключение SSE)"
```

---

## Self-Review (выполнено при написании)

**Spec coverage:**
- §Технологии (Vite+React+TS+Tailwind+shadcn, относит. baseURL, прокси) → Task 1, 2.
- §Экран 1-6 → Task 4/5/6/7/8/9.
- §Поток данных (lyrics→generate→SSE→getDraft) → Task 8, 9.
- §Возврат по ссылке (track_path + SSE) → Task 10.
- §SSE-стадии (полный маппинг) → Task 9 (STAGE_LABEL) + failed-ветка.
- §Обработка ошибок (503/failed/валидация) → Task 2 (ApiError), 8 (503), 9 (failed), 3+4 (canProceed→Далее disabled).
- §Тестирование (компонентные+интеграционные+e2e) → тесты в каждой задаче + Task 10 Step 5 (Playwright).
- §Вне области (голос/клип-заглушка/push) → Task 6 (без записи), 9 (клип disabled).

**Placeholder scan:** shadcn-компоненты ставятся CLI (Task 3 Step 1) — не инлайню их код (это внешняя генерация, не placeholder). Остальной код показан полностью.

**Type consistency:** `Hero`/`Guest`/`Draft`/`SseEvent` из api/studio.ts (Task 2) — используются в Context (Task 3) и экранах. `useSongWizard()` API единообразен Task 3→9. `createLyrics`/`generateTrack`/`getDraft`/`streamEvents` сигнатуры Task 2 → потребители Task 8/9/10.

## Открытые пункты для реализатора
1. shadcn `init` может задать вопросы — принять дефолты (стиль new-york, базовый цвет — neutral; тему перекрываем своими токенами).
2. Если `npm create vite` создаёт вложенную структуру — выровнять в `frontend/studio/` (не вложенную папку).
3. e2e-смоук (Playwright MCP) — ручной шаг оркестратора после мержа, не юнит.
4. Возможен фиксапп eslint для `react-hooks/exhaustive-deps` (в плане отключено локально там, где осознанно).
