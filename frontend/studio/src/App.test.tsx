import { render, screen } from "@testing-library/react";
import App from "./App";
test("рендерит первый шаг wizard", () => {
  render(<App />);
  expect(screen.getByText(/Какое событие/)).toBeInTheDocument();
});
