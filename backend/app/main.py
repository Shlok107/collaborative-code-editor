from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from dotenv import load_dotenv

from app import database
from app.execution import run_in_docker, run_project_in_docker
from app.services.document_saver import DocumentSaveScheduler
from app.websocket.manager import ConnectionManager

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)
manager = ConnectionManager()
ROOM_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")


@asynccontextmanager
async def lifespan(application: FastAPI):
    await asyncio.to_thread(database.initialize)
    saver = DocumentSaveScheduler()
    application.state.document_saver = saver
    try:
        yield
    finally:
        try:
            await saver.close()
        finally:
            application.state.document_saver = None


app = FastAPI(title="Syncraft API", version="1.0.0", lifespan=lifespan)
ALLOWED_ORIGINS = {origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
                   if origin.strip()}
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(ALLOWED_ORIGINS),
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


class CreateRoom(BaseModel):
    roomId: str | None = Field(default=None, min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")


class VersionRequest(BaseModel):
    clientId: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=40)
    code: str = Field(max_length=200_000)
    language: str = Field(pattern=r"^(python|cpp)$")


class RestoreRequest(BaseModel):
    clientId: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=40)


class RunRequest(BaseModel):
    code: str = Field(max_length=100_000)
    language: str = Field(pattern=r"^(python|cpp)$")


class FileRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=100)


class FileContentRequest(BaseModel):
    contents: str = Field(max_length=200_000)


class FileVersionRequest(BaseModel):
    clientId: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=40)
    contents: str | None = Field(default=None, max_length=200_000)
    language: str | None = Field(default=None, pattern=r"^(python|cpp|javascript|typescript|html|css|json|markdown|plaintext|java)$")


FILE_EXTENSIONS = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".ts": "typescript",
    ".tsx": "typescript", ".html": "html", ".css": "css", ".json": "json",
    ".md": "markdown", ".txt": "plaintext", ".cpp": "cpp", ".c": "cpp",
    ".h": "cpp", ".java": "java",
}


def validate_filename(filename: str) -> str:
    if (filename in {".", ".."} or "/" in filename or "\\" in filename
            or not re.fullmatch(r"[A-Za-z0-9_. -]{1,100}", filename)
            or Path(filename).suffix.lower() not in FILE_EXTENSIONS):
        raise HTTPException(status_code=400, detail="Use a safe filename with a supported extension.")
    return Path(filename).suffix.lower()


def require_room_id(room_id: str) -> None:
    if not ROOM_RE.fullmatch(room_id):
        raise HTTPException(status_code=400, detail="Invalid room ID")


def document_saver(scope: Request | WebSocket) -> DocumentSaveScheduler:
    saver = getattr(scope.app.state, "document_saver", None)
    if saver is None:
        raise RuntimeError("Application document saver is not active")
    return saver


@app.get("/")
async def health() -> dict[str, str]:
    return {"message": "Syncraft API is running", "status": "ok"}


@app.post("/api/rooms", status_code=201)
async def create_room(payload: CreateRoom | None = None) -> dict[str, Any]:
    room_id = payload.roomId if payload else None
    try:
        return await asyncio.to_thread(database.create_room, room_id)
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="That room ID is already in use") from exc
        logger.exception("Room creation failed")
        raise HTTPException(status_code=500, detail="Room could not be created") from exc


@app.get("/api/rooms/{room_id}")
async def get_room(room_id: str) -> dict[str, Any]:
    require_room_id(room_id)
    room = await asyncio.to_thread(database.get_room, room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")
    return room


@app.get("/api/rooms/{room_id}/files")
async def get_files(room_id: str) -> list[dict[str, str]]:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.get_room, room_id):
        raise HTTPException(status_code=404, detail="Room not found")
    return await asyncio.to_thread(database.list_files, room_id)


# File ids per room, so a keystroke does not open a SQLite connection just to check that
# its file still exists. Loaded on first use and dropped whenever a file is created or
# deleted (the only operations that change the set). Single-process, like room membership.
_room_file_ids: dict[str, set[str]] = {}


async def file_in_room(room_id: str, file_id: str) -> bool:
    ids = _room_file_ids.get(room_id)
    if ids is None:
        ids = {item["id"] for item in await asyncio.to_thread(database.list_files, room_id)}
        _room_file_ids[room_id] = ids
    return file_id in ids


@app.post("/api/rooms/{room_id}/files", status_code=201)
async def create_file(room_id: str, payload: FileRequest) -> dict[str, str]:
    require_room_id(room_id)
    extension = validate_filename(payload.filename)
    if not await asyncio.to_thread(database.get_room, room_id):
        raise HTTPException(status_code=404, detail="Room not found")
    try:
        item = await asyncio.to_thread(database.create_file, room_id, payload.filename, FILE_EXTENSIONS[extension])
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="A file with that name already exists.") from exc
        raise
    _room_file_ids.pop(room_id, None)
    await manager.broadcast({"type": "file_create", "file": item}, room_id)
    return item


@app.patch("/api/rooms/{room_id}/files/{file_id}")
async def rename_file(room_id: str, file_id: str, payload: FileRequest) -> dict[str, str]:
    require_room_id(room_id)
    extension = validate_filename(payload.filename)
    try:
        item = await asyncio.to_thread(database.rename_file, room_id, file_id, payload.filename, FILE_EXTENSIONS[extension])
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="A file with that name already exists.") from exc
        raise
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    await manager.broadcast({"type": "file_rename", "file": item}, room_id)
    return item


@app.delete("/api/rooms/{room_id}/files/{file_id}", status_code=204)
async def delete_file(room_id: str, file_id: str) -> None:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.delete_file, room_id, file_id):
        raise HTTPException(status_code=404, detail="File not found")
    _room_file_ids.pop(room_id, None)
    await manager.broadcast({"type": "file_delete", "fileId": file_id}, room_id)


@app.get("/api/rooms/{room_id}/download.zip")
async def download_project(room_id: str) -> StreamingResponse:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.get_room, room_id):
        raise HTTPException(status_code=404, detail="Room not found")
    files = await asyncio.to_thread(database.list_files, room_id)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for item in files:
            filename = item["filename"]
            validate_filename(filename)
            bundle.writestr(filename, item["contents"])
    archive.seek(0)
    return StreamingResponse(archive, media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="syncraft-{room_id}.zip"'})


@app.get("/api/rooms/{room_id}/files/{file_id}/versions")
async def get_file_versions(room_id: str, file_id: str) -> list[dict[str, str]]:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.get_file, room_id, file_id):
        raise HTTPException(status_code=404, detail="File not found")
    return await asyncio.to_thread(database.list_file_versions, room_id, file_id)


@app.get("/api/rooms/{room_id}/files/{file_id}/versions/{version_id}")
async def get_file_version(room_id: str, file_id: str, version_id: str) -> dict[str, Any]:
    require_room_id(room_id)
    version = await asyncio.to_thread(database.get_version, room_id, version_id)
    if not version or version.get("file_id") != file_id:
        raise HTTPException(status_code=404, detail="Version not found")
    return version


@app.post("/api/rooms/{room_id}/files/{file_id}/versions", status_code=201)
async def save_file_version(room_id: str, file_id: str, payload: FileVersionRequest,
                            request: Request) -> dict[str, str]:
    require_room_id(room_id)
    file = await asyncio.to_thread(database.get_file, room_id, file_id)
    if not file:
        raise HTTPException(status_code=404, detail="File not found")
    saver = document_saver(request)
    await saver.save_file_now(room_id, file_id, payload.contents if payload.contents is not None else file["contents"],
                              payload.language or file["language"])
    item = await asyncio.to_thread(database.create_file_version, room_id, file_id, payload.clientId, payload.username)
    assert item is not None
    return item


@app.post("/api/rooms/{room_id}/files/{file_id}/versions/{version_id}/restore")
async def restore_file_version(room_id: str, file_id: str, version_id: str,
                               payload: FileVersionRequest) -> dict[str, str]:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.get_file, room_id, file_id):
        raise HTTPException(status_code=404, detail="File not found")
    restored = await asyncio.to_thread(database.restore_file_version, room_id, file_id, version_id)
    if not restored:
        raise HTTPException(status_code=404, detail="Version not found")
    item = await asyncio.to_thread(database.get_file, room_id, file_id)
    await manager.broadcast({"type": "file_content", "file": item, "sender": payload.clientId}, room_id)
    return {"status": "restoring", **restored}


@app.post("/api/rooms/{room_id}/files/{file_id}/run")
async def run_file(room_id: str, file_id: str) -> dict[str, Any]:
    require_room_id(room_id)
    selected = await asyncio.to_thread(database.get_file, room_id, file_id)
    if not selected:
        raise HTTPException(status_code=404, detail="File not found")
    if selected["language"] not in {"python", "cpp"}:
        return {"status": "invalid_request", "stdout": "", "stderr": "Run supports Python and C++ files."}
    project = await asyncio.to_thread(database.list_files, room_id)
    files = [{"filename": item["filename"], "contents": item["contents"]} for item in project]
    return await run_project_in_docker(files, selected["filename"], selected["language"])


@app.get("/api/rooms/{room_id}/messages")
async def get_messages(room_id: str) -> list[dict[str, str]]:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.get_room, room_id):
        raise HTTPException(status_code=404, detail="Room not found")
    return await asyncio.to_thread(database.list_messages, room_id)


@app.get("/api/rooms/{room_id}/versions")
async def get_versions(room_id: str) -> list[dict[str, str]]:
    require_room_id(room_id)
    return await asyncio.to_thread(database.list_versions, room_id)


@app.get("/api/rooms/{room_id}/versions/{version_id}")
async def get_version(room_id: str, version_id: str) -> dict[str, str]:
    require_room_id(room_id)
    version = await asyncio.to_thread(database.get_version, room_id, version_id)
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    return version


@app.post("/api/rooms/{room_id}/versions", status_code=201)
async def create_version(room_id: str, payload: VersionRequest, request: Request) -> dict[str, str]:
    require_room_id(room_id)
    if not await asyncio.to_thread(database.get_room, room_id):
        raise HTTPException(status_code=404, detail="Room not found")
    await document_saver(request).save_now(room_id, payload.code, payload.language)
    return await asyncio.to_thread(database.create_version, room_id, payload.clientId, payload.username,
                                   payload.code, payload.language)


@app.post("/api/rooms/{room_id}/versions/{version_id}/restore")
async def restore_version(room_id: str, version_id: str, payload: RestoreRequest,
                          request: Request) -> dict[str, str]:
    require_room_id(room_id)
    version = await asyncio.to_thread(database.get_version, room_id, version_id)
    if not version or version.get("file_id") is not None:
        raise HTTPException(status_code=404, detail="Version not found")
    await document_saver(request).save_now(room_id, version["code"], version["language"])
    await manager.broadcast({"type": "code", "sender": payload.clientId,
                             "code": version["code"], "language": version["language"]}, room_id)
    return {"status": "restoring"}


@app.post("/api/run")
async def run_code(payload: RunRequest) -> dict[str, Any]:
    logger.info("Code execution requested language=%s", payload.language)
    try:
        result = await run_in_docker(payload.code, payload.language)
    except Exception:
        logger.exception("Unexpected exception in /api/run")
        return {"status": "unavailable", "stdout": "",
                "stderr": "The runner encountered an unexpected backend error. Check backend logs for details."}
    logger.info("Code execution completed status=%s language=%s", result.get("status"), payload.language)
    return result


@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str) -> None:
    origin = websocket.headers.get("origin")
    if origin and origin not in ALLOWED_ORIGINS:
        await websocket.close(code=1008, reason="Origin is not allowed")
        return
    if not ROOM_RE.fullmatch(room_id):
        await websocket.close(code=1008, reason="Invalid room ID")
        return
    room = await asyncio.to_thread(database.get_room, room_id)
    if not room:
        await websocket.close(code=1008, reason="Room not found")
        return
    client_id = websocket.query_params.get("clientId", "")[:80]
    username = websocket.query_params.get("username", "")[:40].strip()
    if not client_id or not username:
        await websocket.close(code=1008, reason="Client ID and username are required")
        return

    await manager.connect(websocket, room_id, client_id, username)
    await websocket.send_json({"type": "document", "code": room["code"], "language": room["language"]})
    await manager.broadcast({"type": "users", "users": manager.get_users(room_id)}, room_id)
    await websocket.send_json({"type": "files", "files": await asyncio.to_thread(database.list_files, room_id)})
    try:
        while True:
            raw = await websocket.receive_text()
            if len(raw) > 220_000:
                await websocket.close(code=1009, reason="Message too large")
                break
            import json
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Message must be valid JSON"})
                continue
            if not isinstance(message, dict) or not isinstance(message.get("type"), str):
                await websocket.send_json({"type": "error", "message": "Message type is required"})
                continue
            kind = message["type"]
            if kind == "code":
                code, language = message.get("code"), message.get("language")
                if not isinstance(code, str) or len(code) > 200_000:
                    continue
                if language not in {"python", "cpp", "javascript", "typescript", "java", "go", "rust"}:
                    language = None
                if language:
                    room["language"] = language
                room["code"] = code
                await document_saver(websocket).schedule(room_id, code, language)
                await manager.broadcast({"type": "code", "sender": client_id, "code": code,
                                         "language": language or room["language"]}, room_id, exclude=client_id)
            elif kind == "cursor":
                position = message.get("position")
                if (isinstance(position, dict) and isinstance(position.get("line"), int)
                        and isinstance(position.get("column"), int)):
                    await manager.broadcast({"type": "cursor", "sender": client_id,
                                             "username": username, "position": position}, room_id,
                                            exclude=client_id)
            elif kind == "file_content":
                file_id, contents = message.get("fileId"), message.get("contents")
                if not isinstance(file_id, str) or not isinstance(contents, str) or len(contents) > 200_000:
                    await websocket.send_json({"type": "error", "message": "File update is invalid or too large"})
                    continue
                if not await file_in_room(room_id, file_id):
                    await websocket.send_json({"type": "error", "message": "File no longer exists"})
                    continue
                await document_saver(websocket).schedule_file(room_id, file_id, contents)
                await manager.broadcast({"type": "file_content", "fileId": file_id, "sender": client_id,
                                         "contents": contents}, room_id, exclude=client_id)
            elif kind == "chat":
                text = message.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
                if len(text) > 4000:
                    await websocket.send_json({"type": "error", "message": "Messages are limited to 4,000 characters"})
                    continue
                item = await asyncio.to_thread(database.add_message, room_id, client_id, username, text.strip())
                await manager.broadcast({"type": "chat", "message": item}, room_id)
            else:
                await websocket.send_json({"type": "error", "message": "Unsupported message type"})
    except WebSocketDisconnect:
        pass
    finally:
        users = await manager.disconnect(websocket, room_id, client_id)
        await manager.broadcast({"type": "users", "users": users}, room_id)
