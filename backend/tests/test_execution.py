import asyncio

import pytest

from app import execution


def execute(files, entrypoint, language):
    return asyncio.run(execution.run_project_in_docker(files, entrypoint, language))


def test_python_executes_and_imports_sibling_project_file():
    result = execute([
        {"filename": "main.py", "contents": "from helpers import answer\nprint(answer)"},
        {"filename": "helpers.py", "contents": "answer = 42"},
    ], "main.py", "python")
    assert result["status"] == "success"
    assert result["stdout"].strip() == "42"


def test_cpp_executes_and_compiles_multiple_translation_units():
    result = execute([
        {"filename": "main.cpp", "contents": '#include <iostream>\nint value();\nint main(){std::cout << value();}'},
        {"filename": "helper.cpp", "contents": "int value(){return 23;}"},
        {"filename": "helper.hpp", "contents": "int value();"},
    ], "main.cpp", "cpp")
    assert result["status"] == "success"
    assert result["stdout"].strip() == "23"


def test_cpp_compilation_and_python_runtime_errors_are_reported():
    compile_result = execute([{"filename": "main.cpp", "contents": "int main( { return 0; }"}],
                             "main.cpp", "cpp")
    assert compile_result["status"] == "compilation_error"
    assert "error" in compile_result["stderr"].lower()

    runtime_result = execute([{"filename": "main.py", "contents": "raise ValueError('boom')"}],
                             "main.py", "python")
    assert runtime_result["status"] == "execution_error"
    assert "ValueError: boom" in runtime_result["stderr"]


def test_python_syntax_errors_are_classified_as_compilation_errors():
    result = execute([{"filename": "main.py", "contents": "def broken(:\n  pass"}], "main.py", "python")
    assert result["status"] == "compilation_error"
    assert "SyntaxError" in result["stderr"]


def test_execution_timeout_is_reported(monkeypatch):
    monkeypatch.setattr(execution, "TIME_LIMIT_SECONDS", 0.5)
    result = execute([{"filename": "main.py", "contents": "import time; time.sleep(3)"}],
                     "main.py", "python")
    assert result["status"] == "timeout"
    assert "0.5 seconds" in result["stderr"]


def test_missing_image_and_docker_cli_are_reported(monkeypatch):
    async def image_missing(_image):
        return False

    monkeypatch.setattr(execution, "_image_available", image_missing)
    result = execute([{"filename": "main.py", "contents": "print(1)"}], "main.py", "python")
    assert result["status"] == "unavailable"
    assert "python:3.12-alpine" in result["stderr"]

    async def daemon_stopped(_image):
        raise RuntimeError("Docker daemon is unavailable. Start Docker Desktop and retry.")

    monkeypatch.setattr(execution, "_image_available", daemon_stopped)
    result = execute([{"filename": "main.py", "contents": "print(1)"}], "main.py", "python")
    assert result["status"] == "unavailable"
    assert "Docker daemon is unavailable" in result["stderr"]

    monkeypatch.setattr(execution.shutil, "which", lambda _name: None)
    result = execute([{"filename": "main.py", "contents": "print(1)"}], "main.py", "python")
    assert result["status"] == "unavailable"
    assert "Docker CLI" in result["stderr"]


def test_project_path_traversal_is_rejected():
    result = execute([{"filename": "../escape.py", "contents": "print(1)"}], "../escape.py", "python")
    assert result["status"] == "invalid_request"
    assert "Unsafe project filename" in result["stderr"]


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows SelectorEventLoop regression test")
def test_windows_selector_loop_delegates_runner_to_proactor_thread():
    loop = asyncio.SelectorEventLoop()
    try:
        result = loop.run_until_complete(execution.run_project_in_docker(
            [{"filename": "main.py", "contents": "print('selector-loop-fixed')"}], "main.py", "python"
        ))
    finally:
        loop.close()
    assert result["status"] == "success"
    assert result["stdout"].strip() == "selector-loop-fixed"
