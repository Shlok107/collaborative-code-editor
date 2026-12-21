import io
import sqlite3
import time
import zipfile

from fastapi.testclient import TestClient

from app import database
from app.main import app


def create_room(client, room_id):
    assert client.post("/api/rooms", json={"roomId": room_id}).status_code == 201


def test_legacy_sqlite_schema_migrates_without_losing_rooms_or_versions(tmp_path, monkeypatch):
    database_path = tmp_path / "legacy.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    with sqlite3.connect(database_path) as connection:
        connection.executescript("""
            CREATE TABLE rooms (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, code TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT 'python');
            CREATE TABLE messages (id TEXT PRIMARY KEY, room_id TEXT NOT NULL, client_id TEXT NOT NULL, username TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE versions (id TEXT PRIMARY KEY, room_id TEXT NOT NULL, client_id TEXT NOT NULL, username TEXT NOT NULL, code TEXT NOT NULL, language TEXT NOT NULL, created_at TEXT NOT NULL);
            INSERT INTO rooms VALUES ('legacy-room', 'now', 'print(7)', 'python');
            INSERT INTO versions VALUES ('legacy-version', 'legacy-room', 'client-a', 'Alex', 'print(7)', 'python', 'now');
        """)
    with TestClient(app) as client:
        room = client.get("/api/rooms/legacy-room")
        assert room.status_code == 200 and room.json()["code"] == "print(7)"
        assert client.get("/api/rooms/legacy-room/versions/legacy-version").json()["code"] == "print(7)"
        files = client.get("/api/rooms/legacy-room/files").json()
        assert len(files) == 1
        assert files[0]["filename"] == "main.py"
        assert files[0]["contents"] == "print(7)"


def test_file_crud_unique_names_and_restart_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "files.sqlite3"))
    with TestClient(app) as client:
        create_room(client, "file-room")
        main = client.get("/api/rooms/file-room/files").json()[0]
        assert main["filename"] == "main.py"
        created = client.post("/api/rooms/file-room/files", json={"filename": "utils.js"})
        assert created.status_code == 201
        file_id = created.json()["id"]
        assert client.post("/api/rooms/file-room/files", json={"filename": "utils.js"}).status_code == 409
        assert client.post("/api/rooms/file-room/files", json={"filename": "UTILS.js"}).status_code == 409
        assert client.post("/api/rooms/file-room/files", json={"filename": "../secret.py"}).status_code == 400
        assert client.patch(f"/api/rooms/file-room/files/{file_id}", json={"filename": "helpers.ts"}).status_code == 200
        assert client.patch(f"/api/rooms/file-room/files/{file_id}", json={"filename": "main.py"}).status_code == 409
    with TestClient(app) as restarted:
        saved = restarted.get("/api/rooms/file-room/files").json()
        assert {file["filename"] for file in saved} == {"main.py", "helpers.ts"}
        assert restarted.delete(f"/api/rooms/file-room/files/{file_id}").status_code == 204
        assert [file["filename"] for file in restarted.get("/api/rooms/file-room/files").json()] == ["main.py"]


def test_file_events_reconnect_and_content_sync(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "events.sqlite3"))
    with TestClient(app) as client:
        create_room(client, "event-room")
        first_path = "/ws/event-room?clientId=client-a&username=Alex"
        second_path = "/ws/event-room?clientId=client-b&username=Blair"
        with client.websocket_connect(first_path, headers={"origin": "http://localhost:3000"}) as first:
            first.receive_json()
            first.receive_json()
            assert first.receive_json()["type"] == "files"
            with client.websocket_connect(second_path, headers={"origin": "http://localhost:3000"}) as second:
                second.receive_json()
                first.receive_json()
                second.receive_json()
                assert second.receive_json()["type"] == "files"
                created = client.post("/api/rooms/event-room/files", json={"filename": "helpers.py"}).json()
                assert first.receive_json()["type"] == "file_create"
                assert second.receive_json()["type"] == "file_create"
                first.send_json({"type": "file_content", "fileId": created["id"], "contents": "VALUE = 42"})
                update = second.receive_json()
                assert update["type"] == "file_content"
                assert update["contents"] == "VALUE = 42"
                renamed = client.patch(f"/api/rooms/event-room/files/{created['id']}",
                                       json={"filename": "shared.py"}).json()
                assert first.receive_json()["type"] == "file_rename"
                assert second.receive_json()["file"]["filename"] == renamed["filename"]
            first.close()
            time.sleep(0.9)
            with client.websocket_connect(first_path, headers={"origin": "http://localhost:3000"}) as rejoined:
                rejoined.receive_json()
                rejoined.receive_json()
                state = rejoined.receive_json()
                restored = next(file for file in state["files"] if file["filename"] == "shared.py")
                assert restored["contents"] == "VALUE = 42"
                assert client.delete(f"/api/rooms/event-room/files/{created['id']}").status_code == 204
                assert rejoined.receive_json()["type"] == "file_delete"


def test_file_contents_are_flushed_on_backend_shutdown_and_restored(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "file-restart.sqlite3"))
    with TestClient(app) as client:
        create_room(client, "file-restart")
        file = client.post("/api/rooms/file-restart/files", json={"filename": "module.py"}).json()
        with client.websocket_connect("/ws/file-restart?clientId=client-a&username=Alex",
                                     headers={"origin": "http://localhost:3000"}) as websocket:
            websocket.receive_json()
            websocket.receive_json()
            websocket.receive_json()
            websocket.send_json({"type": "file_content", "fileId": file["id"], "contents": "persisted = True"})
            websocket.send_text("invalid json")
            assert websocket.receive_json()["type"] == "error"
    with TestClient(app) as restarted:
        files = restarted.get("/api/rooms/file-restart/files").json()
        saved = next(item for item in files if item["id"] == file["id"])
        assert saved["contents"] == "persisted = True"


def test_file_versions_restore_and_zip_export(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "history.sqlite3"))
    with TestClient(app) as client:
        create_room(client, "zip-room")
        created = client.post("/api/rooms/zip-room/files", json={"filename": "main.cpp"}).json()
        file_id = created["id"]
        with client.websocket_connect("/ws/zip-room?clientId=client-a&username=Alex",
                                     headers={"origin": "http://localhost:3000"}) as websocket:
            websocket.receive_json()
            websocket.receive_json()
            websocket.receive_json()
            websocket.send_json({"type": "file_content", "fileId": file_id,
                                 "contents": "#include <iostream>\nint main(){std::cout << 7;}"})
        time.sleep(0.9)
        snapshot = client.post(f"/api/rooms/zip-room/files/{file_id}/versions",
                               json={"clientId": "client-a", "username": "Alex",
                                     "contents": "#include <iostream>\nint main(){std::cout << 7;}"})
        assert snapshot.status_code == 201
        assert client.get(f"/api/rooms/zip-room/files/{file_id}/versions").json()[0]["file_id"] == file_id
        assert client.get(f"/api/rooms/zip-room/files/{file_id}/versions/{snapshot.json()['id']}").json()["code"].startswith("#include")

        with client.websocket_connect("/ws/zip-room?clientId=client-a&username=Alex",
                                     headers={"origin": "http://localhost:3000"}) as websocket:
            websocket.receive_json()
            websocket.receive_json()
            websocket.receive_json()
            websocket.send_json({"type": "file_content", "fileId": file_id, "contents": "changed"})
        time.sleep(0.9)
        restored = client.post(f"/api/rooms/zip-room/files/{file_id}/versions/{snapshot.json()['id']}/restore",
                              json={"clientId": "client-b", "username": "Blair"})
        assert restored.status_code == 200
        content_by_name = {file["filename"]: file["contents"] for file in client.get("/api/rooms/zip-room/files").json()}
        assert content_by_name["main.cpp"].startswith("#include")

        archive_response = client.get("/api/rooms/zip-room/download.zip")
        assert archive_response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(archive_response.content)) as archive:
            assert set(archive.namelist()) == {"main.py", "main.cpp"}
            assert archive.read("main.cpp").startswith(b"#include")
        database.create_file("zip-room", "../outside.py", "python")
        assert client.get("/api/rooms/zip-room/download.zip").status_code == 400


def test_file_edits_follow_creates_and_deletes_after_the_file_list_is_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "cache.sqlite3"))
    with TestClient(app) as client:
        create_room(client, "cache-room")
        main_id = client.get("/api/rooms/cache-room/files").json()[0]["id"]
        with client.websocket_connect("/ws/cache-room?clientId=client-a&username=Alex",
                                      headers={"origin": "http://localhost:3000"}) as websocket:
            for _ in range(3):
                websocket.receive_json()

            def next_error_after(message):
                # An unsupported message always gets a reply, so the first error shows
                # whether the edit before it was rejected.
                websocket.send_json(message)
                websocket.send_json({"type": "probe"})
                return websocket.receive_json()["message"]

            assert next_error_after({"type": "file_content", "fileId": main_id, "contents": "a = 1"}) \
                == "Unsupported message type"  # loads the room's file list
            created = client.post("/api/rooms/cache-room/files", json={"filename": "new.py"}).json()
            websocket.receive_json()  # file_create
            assert next_error_after({"type": "file_content", "fileId": created["id"], "contents": "b = 2"}) \
                == "Unsupported message type"
            assert client.delete(f"/api/rooms/cache-room/files/{created['id']}").status_code == 204
            websocket.receive_json()  # file_delete
            assert next_error_after({"type": "file_content", "fileId": created["id"], "contents": "c = 3"}) \
                == "File no longer exists"
