# Syncraft


Syncraft is a browser-based collaborative code editor for small group programming sessions. Participants create or join a room, work in a shared multi-file workspace, see one another's presence and cursors, chat, save file versions, and run Python or C++ projects in Docker.

## Features

- Create rooms with generated IDs or join an existing room by ID.
- Edit shared files in Monaco, with color-coded remote cursor decorations and a live participant list.
- Create, rename, delete, and switch between room files. File selection and open tabs are local to each participant.
- Synchronize file operations and document content with room participants over WebSockets.
- Chat in a room; recent messages are stored and restored when the room is reopened.
- Save, preview, and restore snapshots for the selected file.
- Run Python and C++ projects in Docker, including Python sibling imports and multi-translation-unit C++ projects.
- Download the room's persisted files as a ZIP archive.
- Use the responsive Carbon & Amber interface, with a collapsible chat panel and execution output area.

The editor accepts common source and text file extensions, including `.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.html`, `.css`, `.json`, `.md`, `.txt`, `.cpp`, `.c`, `.h`, and `.java`. **Code execution is currently limited to Python and C++.** Files are flat within a room; nested directories are not supported.

## Tech stack

| Area | Technology |
| --- | --- |
| Frontend | React 19, Create React App, Monaco Editor, browser-native WebSocket API, CSS |
| Backend | Python, FastAPI, Uvicorn, Pydantic |
| Database | SQLite using Python's standard-library `sqlite3` module |
| Collaboration | FastAPI WebSockets and an in-memory room connection manager |
| Execution | Docker CLI with `python:3.12-alpine` and `gcc:14` images |
| Tests | pytest, FastAPI TestClient/httpx, Jest via Create React App |

## Architecture

The React client uses HTTP for room, file, version, and execution APIs. Each editor session opens a WebSocket for room presence and collaboration messages. FastAPI persists rooms, files, chat messages, and versions in SQLite. Code execution is sent to Docker separately from the API process.

```mermaid
flowchart LR
    Browser[React + Monaco browser client]
    API[FastAPI application]
    WS[In-memory room connection manager]
    Saver[Debounced save scheduler]
    DB[(SQLite database)]
    Runner[Docker CLI]
    Py[Python container]
    Cpp[C++ container]

    Browser -->|HTTP: rooms, files, versions, ZIP, run| API
    Browser <-->|WebSocket: presence, cursors, content, chat| API
    API <--> WS
    API --> Saver
    Saver --> DB
    API <--> DB
    API -->|validated project archive via stdin| Runner
    Runner --> Py
    Runner --> Cpp
```

### Collaboration model

The client sends full contents for the file being edited. The backend broadcasts document updates to the other connected participants and schedules a debounced SQLite write. Cursor and chat events are separate message types. New connections receive the room document, current participant list, and persisted file list. File create, rename, and delete actions use HTTP endpoints and are broadcast to connected room participants.

This is basic last-write-wins document synchronization. If participants edit the same file at the same time, one update may overwrite the other. Syncraft does **not** implement operational transformation (OT) or a conflict-free replicated data type (CRDT). The connection manager is process-local, so the current design is for one backend process rather than horizontally scaled instances.

### Persistence

SQLite stores room metadata and the legacy room document, room files, chat messages, and saved versions. File rows have stable IDs, names, language identifiers, contents, and timestamps. A file-aware schema migration preserves the previous room and version data and exposes an existing room document as its initial `main` file. File and legacy document saves are debounced (800 ms) and pending saves are drained during application shutdown. Chat history and versions are also persisted.

The default database path is `backend/data/collab.sqlite3` when the backend is started from the `backend` directory. SQLite and the in-memory WebSocket manager are intended for local or single-process use.

## Project structure

```text
.
├── backend/
│   ├── .env.example
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py                 # HTTP and WebSocket routes, application lifespan
│   │   ├── database.py             # SQLite schema, migration, and persistence operations
│   │   ├── execution.py            # Docker-based project runner
│   │   ├── services/
│   │   │   └── document_saver.py   # Debounced writes and shutdown flushing
│   │   └── websocket/
│   │       └── manager.py          # Room membership and WebSocket fan-out
│   └── tests/                      # API, persistence, collaboration, and runner tests
├── frontend/
│   ├── package.json
│   ├── public/                     # HTML metadata and Syncraft brand assets
│   └── src/
│       ├── App.js                  # Home/editor session routing
│       ├── App.css                 # Workspace and Carbon & Amber styles
│       ├── config.js               # API/WebSocket URLs and Monaco options
│       ├── components/Brand.js
│       ├── pages/
│       │   ├── HomePage.js         # Create/join room screen
│       │   ├── EditorPage.js       # Editor, files, chat, history, and runner UI
│       │   └── identity.css        # Participant identity styling
│       └── *.test.js               # Frontend interaction tests
└── README.md
```

## Getting started

### Prerequisites

- Git.
- Node.js and npm (Node.js 18 or newer is suitable for the current frontend toolchain).
- Python 3.10 or newer.
- Docker Desktop on Windows/macOS or Docker Engine on Linux, running locally, for code execution and runner tests.

The backend does not require a separate database server. SQLite is created locally. There is no Docker Compose file or deployment manifest in the repository; Docker is used for untrusted code execution.

### Clone the repository

```powershell
git clone https://github.com/Shlok107/collaborative-code-editor.git
Set-Location collaborative-code-editor
```

### Prepare Docker images

The runner checks that its images are available locally; it does not pull them on demand.

```powershell
docker pull python:3.12-alpine
docker pull gcc:14
```

Confirm Docker is running before starting the backend if you want to execute code.

### Set up and run the backend

From the repository root in PowerShell:

```powershell
Set-Location backend
Copy-Item .env.example .env
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

The API health endpoint is available at `http://127.0.0.1:8001/`. The SQLite database is created at `backend/data/collab.sqlite3` by default. To activate the virtual environment on macOS/Linux, use `source .venv/bin/activate`.

### Set up and run the frontend

Open a second terminal at the repository root:

```powershell
Set-Location frontend
npm ci
npm start
```

Open `http://localhost:3000`. By default, the client connects to `http://localhost:8001` and derives the WebSocket URL as `ws://localhost:8001`.

If the backend uses another address, set the frontend environment variables before starting it. Create React App reads these values when starting/building the frontend; values prefixed with `REACT_APP_` are exposed in the browser bundle and must not contain secrets.

```powershell
$env:REACT_APP_API_URL = "http://localhost:8001"
$env:REACT_APP_WS_URL = "ws://localhost:8001"
npm start
```

The backend's `CORS_ORIGINS` setting must allow the frontend origin.

## Environment variables

Copy `backend/.env.example` to `backend/.env`. These backend variables are read by the application:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_PATH` | `./data/collab.sqlite3` | SQLite path, resolved relative to the backend process working directory. |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated allowed browser origins for HTTP CORS and WebSocket origin checks. |
| `LOG_LEVEL` | `INFO` | Python logging level. |

The frontend optionally reads `REACT_APP_API_URL` and `REACT_APP_WS_URL`; their defaults are described above. No credentials are required for local operation. Keep `.env` files private and do not put secrets in frontend variables.

## How to use Syncraft

1. Enter a display name and create a room, or enter the ID of an existing room.
2. Share the room ID with collaborators. Room IDs are not passwords: anyone who knows one can join.
3. Use the Files area to add, open, rename, or delete files. Open files appear as tabs; each participant controls their own selected file.
4. Edit together. Participants and remote cursors are shown in the workspace. Use Chat to exchange messages; collapse or expand the chat panel as needed.
5. Choose a Python or C++ file and select **Run code**. Output, compiler diagnostics, runtime errors, and timeout results appear in the output panel.
6. Select **Save version** to snapshot the active file. Use History to preview a saved snapshot or restore it to the shared file.
7. Select **Download ZIP** to download the current persisted files for the room.

## Code execution and security

The runner executes submitted projects in Docker containers and does not evaluate user code inside the FastAPI process. It transfers the selected room's files to the container over stdin. Python executes the selected file and can import sibling Python files. For C++, the runner compiles the room's `.cpp`, `.cc`, `.cxx`, and `.c` source files together, then runs the resulting program.

The configured container invocation includes:

- Disabled container networking (`--network=none`).
- Memory (256 MiB), CPU (0.5 CPU), and process (64) limits.
- A read-only container root filesystem with temporary writable `/workspace` and `/tmp` mounts.
- A non-root UID, dropped Linux capabilities, and `no-new-privileges`.
- A 10-second execution timeout and 20 KB output limit per stream.
- Automatic container removal on normal exit and explicit cleanup on timeout/error paths.

Execution requires the Docker CLI, a working Docker daemon, and the two images listed above. Missing Docker or images result in a runner error; there is no host-process fallback. These controls provide isolation for local development, but they are not a claim of a production-grade sandbox. Review Docker's platform-specific isolation behavior before running untrusted code on a shared or public service.

Rooms do not have authentication or authorization. Anyone with a room ID may join, and the backend currently has no rate limiting. Do not expose this development application to an untrusted public network without adding access controls and additional operational safeguards.

## API and WebSocket overview

The main HTTP routes are:

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/` | Health response. |
| `POST` | `/api/rooms` | Create a room. |
| `GET` | `/api/rooms/{room_id}` | Read room metadata and the legacy document fields. |
| `GET`, `POST` | `/api/rooms/{room_id}/files` | List or create files. |
| `PATCH`, `DELETE` | `/api/rooms/{room_id}/files/{file_id}` | Rename or delete a file. |
| `POST` | `/api/rooms/{room_id}/files/{file_id}/run` | Run the selected persisted project file. |
| `GET`, `POST` | `/api/rooms/{room_id}/files/{file_id}/versions` | List or save snapshots for a file. |
| `POST` | `/api/rooms/{room_id}/files/{file_id}/versions/{version_id}/restore` | Restore a file snapshot. |
| `GET` | `/api/rooms/{room_id}/download.zip` | Download persisted room files as a ZIP. |
| `GET` | `/api/rooms/{room_id}/messages` | Read recent persisted chat messages. |
| `POST` | `/api/run` | Run standalone Python or C++ source. |

The room WebSocket endpoint is `/ws/{room_id}` and expects `clientId` and `username` query parameters. Its structured messages cover the initial document/users/files state, user presence, code and file content, cursor positions, chat, and validation errors. File CRUD is performed over HTTP; the server broadcasts corresponding file create/rename/delete events to connected participants.

The API also retains room-level version endpoints for the legacy single-document model. The Docker runner can compile `.cpp`, `.cc`, `.cxx`, and `.c` translation units when present in a project's persisted files; the current file-name validator allows users to create `.cpp` and `.c` source files through the UI.

## Testing

Run backend tests from `backend/`:

```powershell
python -m pytest tests/ -v
```

The backend suite exercises room and file APIs, WebSocket collaboration and reconnect state, SQLite persistence/migration, save-task shutdown, file versions and ZIP path validation. Runner tests invoke the real Docker runner for Python and C++, including sibling imports, multi-source C++ compilation, syntax/compile and runtime errors, timeout handling, and unavailable-runner cases. Docker must be running with the required images for the real execution tests.

Run frontend tests and create a production build from `frontend/`:

```powershell
npm test -- --watchAll=false
npm run build
```

The current frontend tests cover the room entry screen and a mocked editor interaction flow, including file events and chat collapse/expand with Monaco layout calls. They are not browser-based end-to-end tests. Two-browser manual testing is still appropriate for real concurrent editing and cursor behavior.

## Performance

`backend/benchmarks/ws_load.py` opens real WebSocket connections to a running backend, puts them all in one room, and measures how long a file edit takes to reach every other participant. Each edit sends a 3 KB file, as the editor does on every keystroke. All clients run in one process, so send and receive times come from the same clock.

| Scenario | Before (p50 / p95) | After (p50 / p95) | Change in median |
|---|---|---|---|
| 2 users, one typing at 20 edits/s | 3.3 / 3.9 ms | 1.8 / 2.3 ms | 46% faster |
| 10 users, one typing | 3.7 / 4.5 ms | 2.5 / 3.1 ms | 32% faster |
| 50 users, one typing | 5.5 / 8.6 ms | 4.3 / 6.4 ms | 23% faster |
| 10 users, all typing at 5 edits/s | 11.4 / 15.1 ms | 5.1 / 8.1 ms | 2.2× faster |

No edit was lost or late in any run (18,100 deliveries per run). Each configuration was run twice and the repeat runs agreed within about 10%.

**What changed:** every incoming edit used to open a SQLite connection and read the whole file row just to check that the file still existed. The backend now keeps the set of file ids for each room in memory. The set is loaded once and dropped whenever a file is created or deleted, the only operations that change it. With everyone typing, those lookups queued behind each other in the thread pool, which is why that scenario improved most. `tests/test_files.py` checks that edits to newly created and deleted files are still accepted and rejected correctly.

**Tried and rejected:** sending each broadcast to all participants at once with `asyncio.gather` instead of one after another. Latency did not improve, including with a client that never reads its messages, because each send only copies the message into the operating system's socket buffer and does not wait for the other side to read it.

Run it from `backend/` while the backend is running:

```bash
python -m benchmarks.ws_load --users 10 --scenario one-typist   # also: all-typing, slow-client; --file-kb N
```

## Known limitations

- Overlapping edits to one file use full-document last-write-wins updates; OT/CRDT conflict resolution is not implemented.
- Room membership is in memory and SQLite is local, so multiple backend workers/replicas do not share live room state.
- Room IDs identify rooms but do not provide authentication or authorization.
- The runner supports only Python and C++, even though the editor accepts more file types.
- Room files are flat; directory operations and nested ZIP paths are not supported.
- The repository does not include a deployment or container orchestration configuration, monitoring, or automated browser E2E setup.

## Future improvements

Potential follow-up work, not currently implemented, includes a Yjs-based collaboration model, authenticated room membership, shared deployment storage/pub-sub, browser-level E2E tests, configurable project build/run commands, and deployment-specific execution hardening and monitoring.

## License

No `LICENSE` file is present in this repository. The project's license and redistribution terms are therefore unspecified; do not assume that it is released under an open-source license.
