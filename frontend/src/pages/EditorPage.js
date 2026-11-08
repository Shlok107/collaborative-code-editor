import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import MonacoEditor from "@monaco-editor/react";
import { API_URL, WS_URL, STARTER_CODE, EDITOR_OPTIONS, colorClass } from "../config";
import Brand from "../components/Brand";
import "./identity.css";

const MONACO_LANGUAGE = { python: "python", cpp: "cpp", javascript: "javascript", typescript: "typescript",
  html: "html", css: "css", json: "json", markdown: "markdown", plaintext: "plaintext", java: "java" };

function EditorPage({ roomId, username, clientId, onLeave }) {
  const [code, setCode] = useState("");
  const [language, setLanguage] = useState("python");
  const [users, setUsers] = useState([]);
  const [cursors, setCursors] = useState({});
  const [connection, setConnection] = useState("connecting");
  const [retryTick, setRetryTick] = useState(0);
  const [panel, setPanel] = useState("chat");
  const [chatCollapsed, setChatCollapsed] = useState(false);
  const [chat, setChat] = useState([]);
  const [message, setMessage] = useState("");
  const [output, setOutput] = useState(null);
  const [running, setRunning] = useState(false);
  const [versions, setVersions] = useState([]);
  const [preview, setPreview] = useState(null);
  const [files, setFiles] = useState([]);
  const [contentsById, setContentsById] = useState({});
  const [activeFileId, setActiveFileId] = useState(null);
  const [openFileIds, setOpenFileIds] = useState([]);
  const [dirtyFiles, setDirtyFiles] = useState({});
  const [newFilename, setNewFilename] = useState("");
  const [renameTarget, setRenameTarget] = useState(null);
  const [toast, setToast] = useState("");
  const socketRef = useRef(null);
  const editorRef = useRef(null);
  const monacoRef = useRef(null);
  const suppressRef = useRef(false);
  const decorationsRef = useRef([]);
  const chatEndRef = useRef(null);
  const toastTimerRef = useRef(null);
  const dirtyTimersRef = useRef({});
  const retryCountRef = useRef(0);
  const codeRef = useRef(code);
  const languageRef = useRef(language);
  const activeFileIdRef = useRef(activeFileId);
  codeRef.current = code;
  languageRef.current = language;
  activeFileIdRef.current = activeFileId;
  const filesRef = useRef(files);
  const contentsByIdRef = useRef(contentsById);
  filesRef.current = files;
  contentsByIdRef.current = contentsById;

  const notify = useCallback((text) => {
    setToast(text);
    clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(""), 2400);
  }, []);

  const activeFile = files.find((file) => file.id === activeFileId) || null;

  const loadVersions = useCallback(async () => {
    if (!activeFileId) { setVersions([]); return; }
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${activeFileId}/versions`);
      if (response.ok) setVersions(await response.json());
    } catch { /* Room remains usable when history is temporarily unavailable. */ }
  }, [roomId, activeFileId]);

  useEffect(() => {
    let active = true;
    let retryTimer;
    const socket = new WebSocket(`${WS_URL}/ws/${encodeURIComponent(roomId)}?clientId=${encodeURIComponent(clientId)}&username=${encodeURIComponent(username)}`);
    socketRef.current = socket;
    socket.onopen = () => { if (active) { retryCountRef.current = 0; setConnection("connected"); } };
    socket.onclose = () => {
      if (!active) return;
      setConnection("connecting");
      const delay = Math.min(1000 * (2 ** retryCountRef.current), 10000);
      retryCountRef.current += 1;
      retryTimer = setTimeout(() => { if (active) setRetryTick((tick) => tick + 1); }, delay);
    };
    socket.onerror = () => {};
    socket.onmessage = (event) => {
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      if (data.type === "document") {
        setLanguage(data.language || "python");
        if (data.code) {
          suppressRef.current = true;
          setCode(data.code);
          editorRef.current?.setValue(data.code);
          queueMicrotask(() => { suppressRef.current = false; });
        } else {
          setCode(STARTER_CODE);
          editorRef.current?.setValue(STARTER_CODE);
        }
      } else if (data.type === "users") {
        setUsers(data.users || []);
        const alive = new Set((data.users || []).map((user) => user.clientId));
        setCursors((previous) => Object.fromEntries(Object.entries(previous).filter(([id]) => alive.has(id))));
      } else if (data.type === "code" && data.sender !== clientId) {
        const mainFile = filesRef.current.find((file) => file.filename.startsWith("main."));
        if (mainFile && typeof data.code === "string") {
          const nextContents = { ...contentsByIdRef.current, [mainFile.id]: data.code };
          contentsByIdRef.current = nextContents;
          setContentsById(nextContents);
          if (activeFileIdRef.current === mainFile.id) {
            suppressRef.current = true;
            setCode(data.code);
            codeRef.current = data.code;
            editorRef.current?.setValue(data.code);
            queueMicrotask(() => { suppressRef.current = false; });
          }
        }
        if (data.language && activeFileIdRef.current === mainFile?.id) {
          setLanguage(data.language);
          languageRef.current = data.language;
        }
      } else if (data.type === "cursor" && data.sender !== clientId) {
        setCursors((previous) => ({ ...previous, [data.sender]: data }));
      } else if (data.type === "chat") {
        setChat((previous) => previous.some((item) => item.id === data.message.id) ? previous : [...previous, data.message]);
      } else if (data.type === "files") {
        const nextFiles = data.files || [];
        filesRef.current = nextFiles;
        setFiles(nextFiles);
        const nextContents = Object.fromEntries(nextFiles.map((file) => [file.id, file.contents || ""]));
        contentsByIdRef.current = nextContents;
        setContentsById(nextContents);
        setOpenFileIds((previous) => previous.length ? previous.filter((id) => nextFiles.some((file) => file.id === id)) : nextFiles.slice(0, 1).map((file) => file.id));
        const nextActive = nextFiles.some((file) => file.id === activeFileIdRef.current) ? activeFileIdRef.current : nextFiles[0]?.id || null;
        setActiveFileId(nextActive);
        activeFileIdRef.current = nextActive;
        const active = nextFiles.find((file) => file.id === nextActive);
        if (active) {
          suppressRef.current = true;
          setCode(active.contents || "");
          codeRef.current = active.contents || "";
          languageRef.current = active.language;
          setLanguage(active.language);
          editorRef.current?.setValue(active.contents || "");
          queueMicrotask(() => { suppressRef.current = false; });
        }
      } else if (data.type === "file_create") {
        const file = data.file;
        const nextFiles = filesRef.current.some((item) => item.id === file.id) ? filesRef.current : [...filesRef.current, file].sort((a, b) => a.filename.localeCompare(b.filename));
        filesRef.current = nextFiles;
        setFiles(nextFiles);
        const nextContents = { ...contentsByIdRef.current, [file.id]: file.contents || "" };
        contentsByIdRef.current = nextContents;
        setContentsById(nextContents);
      } else if (data.type === "file_rename") {
        const nextFiles = filesRef.current.map((file) => file.id === data.file.id ? data.file : file).sort((a, b) => a.filename.localeCompare(b.filename));
        filesRef.current = nextFiles;
        setFiles(nextFiles);
      } else if (data.type === "file_delete") {
        const nextFiles = filesRef.current.filter((file) => file.id !== data.fileId);
        filesRef.current = nextFiles;
        setFiles(nextFiles);
        const nextContents = { ...contentsByIdRef.current };
        delete nextContents[data.fileId];
        contentsByIdRef.current = nextContents;
        setContentsById(nextContents);
        setOpenFileIds((previous) => previous.filter((id) => id !== data.fileId));
        if (activeFileIdRef.current === data.fileId) {
          const nextActive = nextFiles[0] || null;
          setActiveFileId(nextActive?.id || null);
          activeFileIdRef.current = nextActive?.id || null;
          suppressRef.current = true;
          setCode(nextActive?.contents || "");
          codeRef.current = nextActive?.contents || "";
          languageRef.current = nextActive?.language || "python";
          setLanguage(nextActive?.language || "python");
          editorRef.current?.setValue(nextActive?.contents || "");
          if (nextActive) setOpenFileIds((previous) => previous.includes(nextActive.id) ? previous : [...previous, nextActive.id]);
          queueMicrotask(() => { suppressRef.current = false; });
        }
      } else if (data.type === "file_content") {
        const fileId = data.fileId || data.file?.id;
        const contents = data.contents ?? data.file?.contents;
        if (fileId && typeof contents === "string" && data.sender !== clientId) {
          const nextContents = { ...contentsByIdRef.current, [fileId]: contents };
          contentsByIdRef.current = nextContents;
          setContentsById(nextContents);
          if (data.file) {
            const nextFiles = filesRef.current.map((file) => file.id === fileId ? data.file : file);
            filesRef.current = nextFiles;
            setFiles(nextFiles);
          }
          if (fileId === activeFileIdRef.current) {
            suppressRef.current = true;
            editorRef.current?.setValue(contents);
            queueMicrotask(() => { suppressRef.current = false; });
          }
        }
      } else if (data.type === "error") notify(data.message || "A room message could not be processed.");
    };
    fetch(`${API_URL}/api/rooms/${roomId}/messages`).then((res) => res.ok ? res.json() : []).then((items) => {
      if (active) setChat((previous) => [...items, ...previous.filter((item) => !items.some((old) => old.id === item.id))]);
    }).catch(() => {});
    return () => {
      active = false;
      socketRef.current = null;
      clearTimeout(retryTimer);
      socket.close();
      clearTimeout(toastTimerRef.current);
    };
  }, [roomId, username, clientId, notify, retryTick]);

  useEffect(() => { if (panel === "history") loadVersions(); }, [panel, loadVersions]);
  useEffect(() => { chatEndRef.current?.scrollIntoView({ behavior: "smooth" }); }, [chat]);
  useEffect(() => {
    const frame = requestAnimationFrame(() => editorRef.current?.layout?.());
    const settle = setTimeout(() => editorRef.current?.layout?.(), 220);
    return () => { cancelAnimationFrame(frame); clearTimeout(settle); };
  }, [chatCollapsed, panel]);

  useEffect(() => {
    const editor = editorRef.current;
    const monaco = monacoRef.current;
    if (!editor || !monaco) return;
    const model = editor.getModel();
    const next = Object.entries(cursors).flatMap(([id, cursor]) => {
      const pos = cursor.position;
      if (!pos || !model || pos.line < 1 || pos.column < 1) return [];
      const line = Math.min(pos.line, model.getLineCount());
      const column = Math.min(pos.column, model.getLineMaxColumn(line));
      const identity = colorClass(id);
      return [{ range: new monaco.Range(line, column, line, column), options: {
        stickiness: monaco.editor.TrackedRangeStickiness.NeverGrowsWhenTypingAtEdges,
        className: `remote-cursor ${identity}`,
        before: { content: cursor.username, inlineClassName: `remote-cursor-label ${identity}` },
      } }];
    });
    decorationsRef.current = editor.deltaDecorations(decorationsRef.current, next);
  }, [cursors]);

  const send = (payload) => {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
  };

  const copyRoom = async () => {
    try { await navigator.clipboard.writeText(roomId); notify("Room ID copied"); }
    catch { notify("Copy failed. Select the room ID to copy it."); }
  };

  const sendChat = (event) => {
    event.preventDefault();
    const text = message.trim();
    if (!text || socketRef.current?.readyState !== WebSocket.OPEN) return;
    send({ type: "chat", text });
    setMessage("");
  };

  const openFile = (fileId) => {
    const file = files.find((item) => item.id === fileId);
    if (!file) return;
    setOpenFileIds((previous) => previous.includes(fileId) ? previous : [...previous, fileId]);
    setActiveFileId(fileId);
    activeFileIdRef.current = fileId;
    const nextCode = contentsById[fileId] ?? file.contents ?? "";
    suppressRef.current = true;
    setCode(nextCode);
    codeRef.current = nextCode;
    setLanguage(file.language);
    languageRef.current = file.language;
    editorRef.current?.setValue(nextCode);
    queueMicrotask(() => { suppressRef.current = false; });
  };

  const createFile = async (event) => {
    event.preventDefault();
    const filename = newFilename.trim();
    if (!filename) return;
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "File could not be created.");
      setFiles((previous) => previous.some((item) => item.id === result.id) ? previous : [...previous, result].sort((a, b) => a.filename.localeCompare(b.filename)));
      setContentsById((previous) => ({ ...previous, [result.id]: "" }));
      setNewFilename("");
      setOpenFileIds((previous) => previous.includes(result.id) ? previous : [...previous, result.id]);
      setActiveFileId(result.id);
      activeFileIdRef.current = result.id;
      setCode("");
      codeRef.current = "";
      setLanguage(result.language);
      languageRef.current = result.language;
      suppressRef.current = true;
      editorRef.current?.setValue("");
      queueMicrotask(() => { suppressRef.current = false; });
    } catch (error) { notify(error.message); }
  };

  const renameFile = async (event) => {
    event.preventDefault();
    if (!renameTarget) return;
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${renameTarget.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename: renameTarget.filename }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "File could not be renamed.");
      setFiles((previous) => previous.map((file) => file.id === result.id ? result : file).sort((a, b) => a.filename.localeCompare(b.filename)));
      setRenameTarget(null);
    } catch (error) { notify(error.message); }
  };

  const removeFile = async (file) => {
    if (!window.confirm(`Delete ${file.filename} from this room?`)) return;
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${file.id}`, { method: "DELETE" });
      if (!response.ok) throw new Error("File could not be deleted.");
      setFiles((previous) => previous.filter((item) => item.id !== file.id));
      setContentsById((previous) => { const next = { ...previous }; delete next[file.id]; return next; });
      setOpenFileIds((previous) => previous.filter((id) => id !== file.id));
      if (activeFileId === file.id) {
        const next = files.find((item) => item.id !== file.id);
        setActiveFileId(next?.id || null);
        activeFileIdRef.current = next?.id || null;
        if (next) openFile(next.id);
      }
    } catch (error) { notify(error.message); }
  };

  const saveSnapshot = async () => {
    if (!activeFile) return;
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${activeFile.id}/versions`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clientId, username, contents: codeRef.current, language: languageRef.current }) });
      if (!response.ok) throw new Error("Snapshot could not be saved");
      notify("Version saved");
      loadVersions();
    } catch (err) { notify(err.message); }
  };

  const openVersion = async (item) => {
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${activeFileId}/versions/${item.id}`);
      if (!response.ok) throw new Error("Version could not be opened");
      setPreview(await response.json());
    } catch (err) { notify(err.message); }
  };

  const restoreVersion = async () => {
    if (!preview) return;
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${activeFile.id}/versions/${preview.id}/restore`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clientId, username }) });
      if (!response.ok) throw new Error("Version could not be restored");
      setCode(preview.code);
      codeRef.current = preview.code;
      languageRef.current = preview.language;
      suppressRef.current = true;
      editorRef.current?.setValue(preview.code);
      setLanguage(preview.language);
      queueMicrotask(() => { suppressRef.current = false; });
      setPreview(null);
      setContentsById((previous) => ({ ...previous, [activeFile.id]: preview.code }));
      setDirtyFiles((previous) => ({ ...previous, [activeFile.id]: false }));
      notify("Version restored");
    } catch (err) { notify(err.message); }
  };

  const runCode = async () => {
    if (!activeFile) { notify("Create or open a file before running code."); return; }
    setRunning(true);
    setOutput({ status: "running", stdout: "", stderr: "Starting isolated container…" });
    try {
      const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${activeFile.id}/run`, { method: "POST" });
      const result = await response.json().catch(() => null);
      if (!response.ok) {
        const detail = Array.isArray(result?.detail) ? result.detail.map((item) => item.msg).join("; ") : result?.detail;
        setOutput({ status: response.status === 422 ? "invalid_request" : response.status >= 500 ? "execution_error" : "invalid_request",
          stdout: "", stderr: detail || `Execution service returned HTTP ${response.status}.` });
        return;
      }
      setOutput(result || { status: "error", stdout: "", stderr: "Execution service returned an invalid response." });
    } catch (error) {
      const reason = error.message || "network request failed";
      setOutput({ status: "unavailable", stdout: "", stderr: `Execution request to ${API_URL} failed (${reason}). Check the backend address and its CORS_ORIGINS setting.` });
    }
    finally { setRunning(false); }
  };

  const onMount = (editor, monaco) => {
    editorRef.current = editor;
    monacoRef.current = monaco;
    monaco.editor.defineTheme("syncraft-carbon", {
      base: "vs-dark", inherit: true,
      rules: [
        { token: "", foreground: "F2EEE7" },
        { token: "comment", foreground: "77736D", fontStyle: "italic" },
        { token: "keyword", foreground: "F0A44B" },
        { token: "string", foreground: "B8C796" },
        { token: "number", foreground: "D9B985" },
      ],
      colors: {
        "editor.background": "#181818",
        "editor.foreground": "#F2EEE7",
        "editorLineNumber.foreground": "#77736D",
        "editorLineNumber.activeForeground": "#F0A44B",
        "editor.lineHighlightBackground": "#202020",
        "editorCursor.foreground": "#F0A44B",
        "editor.selectionBackground": "#62472580",
        "editor.inactiveSelectionBackground": "#40332170",
        "editorIndentGuide.background1": "#303030",
        "editorWidget.background": "#262626",
        "editorWidget.border": "#393939",
      },
    });
    monaco.editor.setTheme("syncraft-carbon");
    if (codeRef.current) editor.setValue(codeRef.current);
    editor.onDidChangeCursorPosition((event) => {
      if (!suppressRef.current) send({ type: "cursor", position: { line: event.position.lineNumber, column: event.position.column } });
    });
    editor.onDidChangeModelContent(() => {
      if (!suppressRef.current) {
        const value = editor.getValue();
        setCode(value);
        const fileId = activeFileIdRef.current;
        if (fileId) {
          setContentsById((previous) => ({ ...previous, [fileId]: value }));
          setDirtyFiles((previous) => ({ ...previous, [fileId]: true }));
          clearTimeout(dirtyTimersRef.current[fileId]);
          dirtyTimersRef.current[fileId] = setTimeout(() => setDirtyFiles((previous) => ({ ...previous, [fileId]: false })), 1100);
          send({ type: "file_content", fileId, contents: value });
        }
      }
    });
  };

  const activeUsers = useMemo(() => users.map((user) => ({ ...user, color: colorClass(user.clientId) })), [users]);
  return (
    <main className="workspace">
      <header className="topbar"><Brand /><div className="room-crumb"><span className="crumb-slash">/</span> {roomId} <button className="copy-button" onClick={copyRoom}>Copy ID</button></div>
        <div className="topbar-spacer" /><div className={`connection-pill ${connection}`}><i />{connection === "connected" ? "Connected" : connection === "connecting" ? "Connecting" : "Reconnecting…"}</div>
          <div className="profile-chip"><span className="avatar avatar-self">{username.slice(0, 1).toUpperCase()}</span>{username}</div><button className="leave-button" onClick={onLeave}>Leave room</button></header>
      <div className={`workspace-body ${chatCollapsed && panel === "chat" ? "chat-collapsed" : ""}`}>
        <aside className="left-rail">
          <div className="rail-heading">ROOM <span>● LIVE</span></div>
          <div className="room-card"><div className="room-card-id">{roomId}</div><div className="room-card-caption">Shared workspace</div><button onClick={copyRoom}>Copy invite ID ↗</button></div>
          <div className="rail-heading participant-heading">PEOPLE <span>{activeUsers.length}</span></div>
          <div className="participant-list">{activeUsers.map((user) => <div className="participant" key={user.clientId}><span className={`avatar ${user.color}`}>{user.username.slice(0, 1).toUpperCase()}</span><span className="participant-name">{user.username}{user.clientId === clientId && <small>you</small>}</span><i className="online-dot" /></div>)}</div>
          <div className="rail-heading files-heading">FILES <span>{files.length}</span></div>
          <div className="explorer-list">{files.map((file) => <div className={`explorer-row ${activeFileId === file.id ? "selected" : ""}`} key={file.id}>
            {renameTarget?.id === file.id ? <form className="explorer-rename" onSubmit={renameFile}><input autoFocus aria-label="Rename file" value={renameTarget.filename} onChange={(event) => setRenameTarget({ ...renameTarget, filename: event.target.value })} /><button aria-label="Save filename">✓</button><button type="button" aria-label="Cancel rename" onClick={() => setRenameTarget(null)}>×</button></form> : <>
              <button className="explorer-open" onClick={() => openFile(file.id)}><span className="file-type-mark">{file.filename.split(".").pop()?.slice(0, 2).toUpperCase()}</span>{file.filename}{dirtyFiles[file.id] && <i className="explorer-dirty" />}</button>
              <button className="explorer-action" aria-label={`Rename ${file.filename}`} onClick={() => setRenameTarget({ id: file.id, filename: file.filename })}>···</button>
              <button className="explorer-action explorer-delete" aria-label={`Delete ${file.filename}`} onClick={() => removeFile(file)}>×</button>
            </>}
          </div>)}</div>
          <form className="new-file-form" onSubmit={createFile}><input aria-label="New filename" value={newFilename} onChange={(event) => setNewFilename(event.target.value)} placeholder="filename.py" maxLength={100} /><button disabled={!newFilename.trim()} aria-label="Create file">+</button></form>
          <div className="rail-bottom"><div className="connection-caption"><i /> Connection is private to this room</div><span>SYNCRAFT / 01</span></div>
        </aside>
        <section className="editor-column">
          <div className="editor-toolbar"><div className="editor-tabs">{openFileIds.map((id) => { const file = files.find((item) => item.id === id); return file ? <div className={`file-tab ${activeFileId === id ? "active" : ""}`} key={id}><button onClick={() => openFile(id)}><span className="file-dot">●</span> {file.filename}{dirtyFiles[id] && <span className="unsaved-mark">●</span>}</button><button className="tab-close" aria-label={`Close ${file.filename}`} onClick={() => { setOpenFileIds((previous) => previous.filter((item) => item !== id)); if (activeFileId === id) { const nextId = openFileIds.find((item) => item !== id); if (nextId) openFile(nextId); else { setActiveFileId(null); activeFileIdRef.current = null; setCode(""); codeRef.current = ""; suppressRef.current = true; editorRef.current?.setValue(""); queueMicrotask(() => { suppressRef.current = false; }); } } }}>×</button></div> : null; })}</div>
            <div className="toolbar-spacer" /><span className="saved-label"><i /> Auto-save on</span>
            <select aria-label="Programming language" className="language-select" value={language === "cpp" ? "cpp" : "python"} disabled={!activeFile || !["python", "cpp"].includes(activeFile.language)} onChange={async (event) => { const value = event.target.value; if (!activeFile) return; const extension = value === "cpp" ? ".cpp" : ".py"; const filename = activeFile.filename.replace(/\.[^.]+$/, extension); try { const response = await fetch(`${API_URL}/api/rooms/${roomId}/files/${activeFile.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename }) }); const item = await response.json(); if (!response.ok) throw new Error(item.detail || "Language could not be changed."); setFiles((previous) => previous.map((file) => file.id === item.id ? item : file)); setLanguage(item.language); languageRef.current = item.language; } catch (error) { notify(error.message); } }}><option value="python">Python</option><option value="cpp">C++</option></select>
            {chatCollapsed && panel === "chat" && <button className="panel-expand" onClick={() => setChatCollapsed(false)} title="Expand chat panel" aria-label="Expand chat panel"><span aria-hidden="true">‹</span> Chat</button>}
            <button className="snapshot-button" onClick={saveSnapshot} disabled={!activeFile}>Save version</button><a className="snapshot-button download-button" href={`${API_URL}/api/rooms/${roomId}/download.zip`}>Download ZIP</a><button className="run-button" onClick={runCode} disabled={running || !activeFile}><span>▶</span> {running ? "Running…" : "Run code"}</button>
          </div>
          <div className="editor-host"><MonacoEditor height="100%" language={MONACO_LANGUAGE[language] || "plaintext"} theme="syncraft-carbon" defaultValue={STARTER_CODE} onMount={onMount} options={EDITOR_OPTIONS} /></div>
          <div className="bottom-panel"><div className="bottom-header"><span>OUTPUT</span><div className="bottom-tabs"><button className="selected">Run</button><button onClick={() => setPanel("chat")}>Terminal</button></div><div className="toolbar-spacer" /><button className="clear-button" onClick={() => setOutput(null)}>Clear</button></div>
            <div className="output-content">{!output ? <div className="output-empty"><span>⌁</span> Run your code to see output here.</div> : <><div className={`run-status ${output.status}`}>{output.status === "success" ? "Process finished" : output.status === "running" ? "Running" : output.status === "unavailable" ? "Runner unavailable" : output.status === "timeout" ? "Execution timed out" : output.status === "compilation_error" ? "Compilation failed" : output.status === "execution_error" ? "Execution error" : output.status === "invalid_request" ? "Invalid request" : "Execution failed"}</div>{output.stdout && <pre>{output.stdout}</pre>}{output.stderr && <pre className="stderr">{output.stderr}</pre>}</>}</div>
          </div>
        </section>
        <aside className="right-panel"><div className="right-tabs"><button className={panel === "chat" ? "active" : ""} onClick={() => setPanel("chat")}>Chat</button><button className={panel === "history" ? "active" : ""} onClick={() => setPanel("history")}>History</button><span className="toolbar-spacer" />{panel === "chat" && <button className="panel-collapse" onClick={() => setChatCollapsed(true)} title="Collapse chat panel" aria-label="Collapse chat panel" aria-expanded={!chatCollapsed}><span aria-hidden="true">›</span></button>}<span className="panel-presence">{activeUsers.length} here</span></div>
          {panel === "chat" ? <><div className="chat-intro"><div className="chat-title">Room conversation</div><p>Messages are shared with everyone here.</p></div><div className="chat-list">{chat.length === 0 ? <div className="chat-empty"><span>↗</span><b>Start the conversation</b><p>Share a thought, ask a question, or say hello.</p></div> : chat.map((item) => <article className={`chat-message ${item.clientId === clientId ? "mine" : ""}`} key={item.id}><div className={`avatar ${colorClass(item.clientId)}`}>{item.username?.slice(0, 1).toUpperCase()}</div><div><div className="chat-meta"><b>{item.clientId === clientId ? "You" : item.username}</b><time>{new Date(item.createdAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time></div><p>{item.text}</p></div></article>)}<div ref={chatEndRef} /></div>
            <form className="chat-compose" onSubmit={sendChat}><textarea aria-label="Message" placeholder="Message the room…" value={message} maxLength={4000} onChange={(e) => setMessage(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(e); } }} /><div><span>↵ to send · shift ↵ for new line</span><button disabled={!message.trim() || connection !== "connected"} aria-label="Send message">↑</button></div></form></> : <><div className="history-header"><div className="chat-title">Saved versions</div><p>Snapshots created by people in this room.</p></div><div className="history-list">{versions.length === 0 ? <div className="chat-empty"><span>◷</span><b>No versions yet</b><p>Save a snapshot from the editor toolbar.</p></div> : versions.map((item) => <button className="version-item" key={item.id} onClick={() => openVersion(item)}><b>{new Date(item.created_at).toLocaleString()}</b><span>{item.username} · {item.language}</span></button>)}</div></>}
        </aside>
      </div>
      {preview && <div className="modal-backdrop" role="presentation"><section className="version-modal" role="dialog" aria-modal="true" aria-label="Version preview"><div className="modal-header"><div><span className="panel-kicker">VERSION PREVIEW</span><h2>{preview.username} · {new Date(preview.created_at).toLocaleString()}</h2></div><button onClick={() => setPreview(null)} aria-label="Close preview">×</button></div><pre>{preview.code}</pre><div className="modal-actions"><button className="snapshot-button" onClick={() => setPreview(null)}>Close</button><button className="run-button" onClick={restoreVersion}>Restore this version</button></div></section></div>}
      {toast && <div className="toast" role="status">{toast}</div>}
    </main>
  );
}


export default EditorPage;
