import time

from fastapi.testclient import TestClient

from app.main import app


def test_room_api_and_duplicate_id(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    with TestClient(app) as client:
        assert client.get("/").json()["status"] == "ok"
        created = client.post("/api/rooms", json={"roomId": "test-room"})
        assert created.status_code == 201
        assert client.get("/api/rooms/test-room").json()["id"] == "test-room"
        assert client.post("/api/rooms", json={"roomId": "test-room"}).status_code == 409
        assert client.get("/api/rooms/missing-room").status_code == 404


def test_websocket_collaboration_and_malformed_message(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    with TestClient(app) as client:
        client.post("/api/rooms", json={"roomId": "live-room"})
        with client.websocket_connect("/ws/live-room?clientId=client-a&username=Alex",
                                     headers={"origin": "http://localhost:3000"}) as first:
            assert first.receive_json()["type"] == "document"
            assert first.receive_json()["type"] == "users"
            assert first.receive_json()["type"] == "files"
            with client.websocket_connect("/ws/live-room?clientId=client-b&username=Blair",
                                         headers={"origin": "http://localhost:3000"}) as second:
                assert second.receive_json()["type"] == "document"
                joined_a = first.receive_json()
                joined_b = second.receive_json()
                assert joined_a["type"] == joined_b["type"] == "users"
                initial_files = second.receive_json()
                assert initial_files["type"] == "files"
                assert [file["filename"] for file in initial_files["files"]] == ["main.py"]
                assert {user["clientId"] for user in joined_a["users"]} == {"client-a", "client-b"}

                first.send_json({"type": "code", "code": "print(1)", "language": "python"})
                assert second.receive_json() == {"type": "code", "sender": "client-a", "code": "print(1)", "language": "python"}
                first.send_json({"type": "cursor", "position": {"line": 1, "column": 4}})
                assert second.receive_json()["type"] == "cursor"
                first.send_json({"type": "chat", "text": "hello"})
                assert first.receive_json()["type"] == "chat"
                assert second.receive_json()["message"]["text"] == "hello"

                first.send_text("not-json")
                assert first.receive_json()["type"] == "error"

            disconnected = first.receive_json()
            assert disconnected["type"] == "users"
            assert [user["clientId"] for user in disconnected["users"]] == ["client-a"]
        time.sleep(0.9)
        assert client.get("/api/rooms/live-room").json()["code"] == "print(1)"
        assert client.get("/api/rooms/live-room/messages").json()[0]["text"] == "hello"


def test_versions_and_document_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    with TestClient(app) as client:
        client.post("/api/rooms", json={"roomId": "save-room"})
        snapshot = client.post("/api/rooms/save-room/versions", json={
            "clientId": "client-a", "username": "Alex", "code": "print('saved')", "language": "python"
        })
        assert snapshot.status_code == 201
        assert client.get("/api/rooms/save-room").json()["code"] == "print('saved')"
        assert client.get("/api/rooms/save-room/versions").json()[0]["id"] == snapshot.json()["id"]
        assert client.get(f"/api/rooms/save-room/versions/{snapshot.json()['id']}").json()["code"] == "print('saved')"


def test_lifespan_flushes_pending_document_save_and_restarts_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    with TestClient(app) as client:
        client.post("/api/rooms", json={"roomId": "shutdown-room"})
        with client.websocket_connect("/ws/shutdown-room?clientId=client-a&username=Alex",
                                     headers={"origin": "http://localhost:3000"}) as websocket:
            assert websocket.receive_json()["type"] == "document"
            assert websocket.receive_json()["type"] == "users"
            assert websocket.receive_json()["type"] == "files"
            websocket.send_json({"type": "code", "code": "print('shutdown save')", "language": "python"})
            websocket.send_text("invalid json")
            assert websocket.receive_json()["type"] == "error"

    # Shutdown drains the debounce task, clears its loop-owned registry, and a
    # second TestClient can start on a new event loop and read the durable value.
    assert app.state.document_saver is None
    with TestClient(app) as restarted_client:
        assert restarted_client.get("/api/rooms/shutdown-room").json()["code"] == "print('shutdown save')"
    assert app.state.document_saver is None
