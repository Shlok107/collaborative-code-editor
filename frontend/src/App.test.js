import { act } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";

global.IS_REACT_ACT_ENVIRONMENT = true;

test("renders the Syncraft room entry screen", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<App />));
  expect(container.textContent).toContain("Code together.");
  expect(container.textContent).toContain("Build better.");
  expect(container.querySelector("#username")).toBeTruthy();
  const createButton = Array.from(container.querySelectorAll("button")).find((button) => button.textContent.includes("Create a new room"));
  expect(createButton.disabled).toBe(true);
  await act(async () => root.unmount());
  container.remove();
});
