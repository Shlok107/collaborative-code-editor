import time

from fastapi.testclient import TestClient

from app.main import app


def test_run_code_api_executes_python_and_cpp(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "run-api.sqlite3"))
    with TestClient(app) as client:
        python = client.post("/api/run", json={"code": "print('python-api')", "language": "python"})
        assert python.status_code == 200
        assert python.json()["status"] == "success"
        assert python.json()["stdout"].strip() == "python-api"

        cpp = client.post("/api/run", json={
            "code": "#include <iostream>\nint main(){std::cout << \"cpp-api\";}",
            "language": "cpp",
        })
        assert cpp.status_code == 200
        assert cpp.json()["status"] == "success"
        assert cpp.json()["stdout"].strip() == "cpp-api"


def test_file_run_api_uses_the_persisted_room_project(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "run-project.sqlite3"))
    with TestClient(app) as client:
        client.post("/api/rooms", json={"roomId": "run-project"})
        files = client.get("/api/rooms/run-project/files").json()
        entry = files[0]
        helper_response = client.post("/api/rooms/run-project/files", json={"filename": "helpers.py"})
        assert helper_response.status_code == 201
        helper = helper_response.json()
        with client.websocket_connect("/ws/run-project?clientId=client-a&username=Alex",
                                     headers={"origin": "http://localhost:3000"}) as first:
            first.receive_json(); first.receive_json(); first.receive_json()
            with client.websocket_connect("/ws/run-project?clientId=client-b&username=Blair",
                                         headers={"origin": "http://localhost:3000"}) as second:
                second.receive_json(); second.receive_json(); second.receive_json()
                first.receive_json()
                first.send_json({"type": "file_content", "fileId": entry["id"],
                                 "contents": "from helpers import answer\nprint(answer)"})
                assert second.receive_json()["contents"] == "from helpers import answer\nprint(answer)"
                first.send_json({"type": "file_content", "fileId": helper["id"], "contents": "answer = 19"})
                assert second.receive_json()["contents"] == "answer = 19"
        time.sleep(0.9)
        persisted = {file["filename"]: file["contents"] for file in client.get("/api/rooms/run-project/files").json()}
        assert persisted["main.py"] == "from helpers import answer\nprint(answer)"
        assert persisted["helpers.py"] == "answer = 19"
        result = client.post(f"/api/rooms/run-project/files/{entry['id']}/run")
        assert result.status_code == 200
        assert result.json()["status"] == "success"
        assert result.json()["stdout"].strip() == "19"
