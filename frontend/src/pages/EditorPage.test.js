import React from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";
import EditorPage from "./EditorPage";

let mockMountedEditor;
let mockSockets = [];

jest.mock("@monaco-editor/react", () => {
  const ReactModule = require("react");
  return function MonacoMock({ onMount }) {
    ReactModule.useEffect(() => {
      let value = "";
      mockMountedEditor = {
        setValue: jest.fn((next) => { value = next; }),
        getValue: () => value,
        layout: jest.fn(),
        onDidChangeCursorPosition: jest.fn(),
        onDidChangeModelContent: jest.fn((listener) => { mockMountedEditor.changeListener = listener; }),
        getModel: () => null,
        deltaDecorations: jest.fn(() => []),
      };
      onMount(mockMountedEditor, {
        editor: { defineTheme: jest.fn(), setTheme: jest.fn(), TrackedRangeStickiness: { NeverGrowsWhenTypingAtEdges: 0 } },
        Range: class Range {},
      });
    }, []);
    return <div data-testid="monaco-mock" />;
  };
});

class SocketMock {
  static OPEN = 1;
  constructor(url) { this.url = url; this.readyState = SocketMock.OPEN; this.sent = []; mockSockets.push(this); }
  send(value) { this.sent.push(JSON.parse(value)); }
  close() { this.readyState = 3; }
  emit(payload) { this.onmessage({ data: JSON.stringify(payload) }); }
}

global.IS_REACT_ACT_ENVIRONMENT = true;

test("shows shared files, creates a tab, and sends selected file edits", async () => {
  mockSockets = [];
  mockMountedEditor = null;
  global.WebSocket = SocketMock;
  global.fetch = jest.fn(async (url, options = {}) => {
    if (String(url).endsWith("/messages")) return { ok: true, json: async () => [] };
    if (String(url).endsWith("/files") && options.method === "POST") {
      return { ok: true, json: async () => ({ id: "file-b", filename: "helpers.py", language: "python", contents: "" }) };
    }
    return { ok: true, json: async () => [] };
  });
  const originalScrollIntoView = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = jest.fn();
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<EditorPage roomId="room-a" username="Alex" clientId="client-a" onLeave={() => {}} />));

  await act(async () => mockSockets[0].emit({ type: "files", files: [
    { id: "file-a", filename: "main.py", language: "python", contents: "print(1)" },
  ] }));
  expect(container.textContent).toContain("main.py");
  expect(mockMountedEditor.setValue).toHaveBeenCalledWith("print(1)");

  const newName = container.querySelector('input[aria-label="New filename"]');
  await act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(newName, "helpers.py");
    newName.dispatchEvent(new Event("input", { bubbles: true }));
  });
  const create = container.querySelector('button[aria-label="Create file"]');
  await act(async () => create.dispatchEvent(new MouseEvent("click", { bubbles: true })));
  expect(container.textContent).toContain("helpers.py");
  expect(container.textContent).toContain("main.py");

  await act(async () => mockSockets[0].emit({ type: "file_content", fileId: "file-b", contents: "answer = 42", sender: "client-b" }));
  expect(container.textContent).toContain("helpers.py");
  expect(mockMountedEditor.setValue).toHaveBeenLastCalledWith("answer = 42");

  const collapse = container.querySelector('button[aria-label="Collapse chat panel"]');
  await act(async () => collapse.dispatchEvent(new MouseEvent("click", { bubbles: true })));
  expect(container.querySelector(".workspace-body").classList.contains("chat-collapsed")).toBe(true);
  const expand = container.querySelector('button[aria-label="Expand chat panel"]');
  expect(expand).toBeTruthy();
  await act(async () => expand.dispatchEvent(new MouseEvent("click", { bubbles: true })));
  expect(container.querySelector(".workspace-body").classList.contains("chat-collapsed")).toBe(false);
  await act(async () => new Promise((resolve) => setTimeout(resolve, 240)));
  expect(mockMountedEditor.layout).toHaveBeenCalled();

  await act(async () => root.unmount());
  container.remove();
  Element.prototype.scrollIntoView = originalScrollIntoView;
  delete global.WebSocket;
  delete global.fetch;
});
