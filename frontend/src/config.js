export const API_URL = process.env.REACT_APP_API_URL || "http://localhost:8001";
export const WS_URL = process.env.REACT_APP_WS_URL || API_URL.replace(/^http/, "ws");
export const STARTER_CODE = "print('Hello, Syncraft')\n";
export const EDITOR_OPTIONS = { minimap: { enabled: false }, fontSize: 13, lineHeight: 23,
  fontFamily: "'JetBrains Mono', 'Cascadia Code', monospace", padding: { top: 22, bottom: 18 },
  scrollBeyondLastLine: false, automaticLayout: true, roundedSelection: false,
  renderLineHighlight: "gutter", cursorBlinking: "smooth", overviewRulerBorder: false };

export function colorClass(id = "") {
  let hash = 0;
  for (let i = 0; i < id.length; i += 1) hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
  const className = `identity-${hash.toString(36)}`;
  if (typeof document !== "undefined" && !document.getElementById(className)) {
    const hue = ((hash / 0xffffffff) * 360).toFixed(4);
    const style = document.createElement("style");
    style.id = className;
    style.textContent = `.${className}{--cursor-color:hsl(${hue} 72% 69%)}`;
    document.head.appendChild(style);
  }
  return className;
}

function newClientId() {
  return window.crypto?.randomUUID?.() || `client-${Math.random().toString(36).slice(2)}`;
}
export const TAB_CLIENT_ID = newClientId();
