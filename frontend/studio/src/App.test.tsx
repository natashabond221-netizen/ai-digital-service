import { render, screen } from "@testing-library/react";
import App from "./App";
test("рендерит заголовок Studio", () => {
  render(<App />);
  expect(screen.getByText(/Studio — дашборд песни/)).toBeInTheDocument();
});
