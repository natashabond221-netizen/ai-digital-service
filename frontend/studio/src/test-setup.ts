import "@testing-library/jest-dom";
// jsdom не имеет EventSource — заглушка, чтобы импорт api/studio не падал.
// В тестах SSE-путь всегда мокается через vi.spyOn(streamEvents).
if (!(globalThis as any).EventSource) {
  (globalThis as any).EventSource = class {
    onmessage: ((e: MessageEvent) => void) | null = null;
    close() {}
  };
}
