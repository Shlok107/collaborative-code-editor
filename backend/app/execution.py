"""Run untrusted source in short lived, resource limited Docker containers."""

from __future__ import annotations

import asyncio
import io
import logging
import re
import shutil
import sys
import tarfile
from typing import Any
from uuid import uuid4

MAX_OUTPUT = 20_000
TIME_LIMIT_SECONDS = 10
FILENAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
IMAGE_BY_LANGUAGE = {"python": "python:3.12-alpine", "cpp": "gcc:14"}
logger = logging.getLogger(__name__)


async def _read_limited(stream: asyncio.StreamReader, limit: int = MAX_OUTPUT) -> tuple[str, bool]:
    output = bytearray()
    truncated = False
    while chunk := await stream.read(8192):
        room = max(0, limit - len(output))
        output.extend(chunk[:room])
        truncated = truncated or len(chunk) > room
    return output.decode("utf-8", errors="replace"), truncated


def _project_archive(files: list[dict[str, str]]) -> bytes:
    """Build an in-memory archive from validated flat filenames only."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        for item in files:
            name = item.get("filename", "")
            content = item.get("contents", "")
            if not FILENAME_RE.fullmatch(name) or name in {".", ".."} or "/" in name or "\\" in name:
                raise ValueError("Unsafe project filename")
            if not isinstance(content, str):
                raise ValueError("Project file contents must be text")
            data = content.encode("utf-8")
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = 0o444
            info.uid = 65534
            info.gid = 65534
            bundle.addfile(info, io.BytesIO(data))
    return archive.getvalue()


async def _image_available(image: str) -> bool:
    """Fail clearly instead of spending the execution budget pulling images."""
    process = await asyncio.create_subprocess_exec(
        "docker", "image", "inspect", image,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise RuntimeError("Docker did not respond to an image availability check within 5 seconds")
    if process.returncode and any(term in stderr.decode("utf-8", errors="replace").lower()
                                  for term in ("cannot connect to the docker daemon", "failed to connect to the docker api")):
        raise RuntimeError("Docker daemon is unavailable. Start Docker Desktop and retry.")
    return process.returncode == 0


async def _cleanup_container(process: asyncio.subprocess.Process | None, container_name: str) -> None:
    if process and process.returncode is None:
        process.kill()
        await process.wait()
    try:
        cleanup = await asyncio.create_subprocess_exec("docker", "rm", "-f", container_name,
                                                       stdout=asyncio.subprocess.DEVNULL,
                                                       stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(cleanup.wait(), timeout=2)
        except asyncio.TimeoutError:
            cleanup.kill()
            await cleanup.wait()
    except (OSError, NotImplementedError):
        logger.exception("Failed to remove Docker container %s after runner error", container_name)


def _run_in_proactor_loop(files: list[dict[str, str]], entrypoint: str, language: str) -> dict[str, Any]:
    """Run asyncio subprocess work in a Windows loop that supports subprocesses."""
    loop = asyncio.ProactorEventLoop()
    try:
        return loop.run_until_complete(_run_project_in_docker(files, entrypoint, language))
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


async def run_project_in_docker(files: list[dict[str, str]], entrypoint: str,
                                language: str) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    if sys.platform == "win32" and isinstance(loop, asyncio.SelectorEventLoop):
        logger.info("Using a Proactor worker loop for Docker execution under Windows SelectorEventLoop")
        try:
            return await asyncio.to_thread(_run_in_proactor_loop, files, entrypoint, language)
        except Exception as exc:
            logger.exception("Docker execution failed in the Windows Proactor worker")
            return {"status": "unavailable", "stdout": "",
                    "stderr": f"Docker runner could not start from this server loop ({type(exc).__name__}): {exc or 'no error detail'}"}
    return await _run_project_in_docker(files, entrypoint, language)


async def _run_project_in_docker(files: list[dict[str, str]], entrypoint: str,
                                 language: str) -> dict[str, Any]:
    if language not in IMAGE_BY_LANGUAGE:
        return {"status": "invalid_request", "stdout": "", "stderr": "Unsupported language. Choose Python or C++."}
    if not files or len(files) > 100:
        return {"status": "invalid_request", "stdout": "", "stderr": "Project must contain between 1 and 100 files."}
    names = [item.get("filename", "") for item in files]
    if len(names) != len(set(names)) or entrypoint not in names:
        return {"status": "invalid_request", "stdout": "", "stderr": "The selected entry file is missing or duplicated."}
    try:
        archive = _project_archive(files)
    except (ValueError, UnicodeError) as exc:
        return {"status": "invalid_request", "stdout": "", "stderr": str(exc)}

    if not shutil.which("docker"):
        logger.warning("Docker runner unavailable: Docker CLI was not found on PATH")
        return {"status": "unavailable", "stdout": "", "stderr": "Docker CLI is not installed or not on PATH."}

    image = IMAGE_BY_LANGUAGE[language]
    try:
        if not await _image_available(image):
            logger.warning("Docker runner unavailable: required image %s is not present locally", image)
            return {"status": "unavailable", "stdout": "",
                    "stderr": f"Required Docker image {image} is not available locally. Pull it and retry."}
    except NotImplementedError:
        logger.exception("Docker availability check is unsupported by the active event loop")
        return {"status": "unavailable", "stdout": "",
                "stderr": "The active server event loop does not support Docker subprocesses. Restart the backend to apply the runner compatibility fix."}
    except RuntimeError as exc:
        logger.warning("Docker image availability check failed: %s", exc)
        return {"status": "unavailable", "stdout": "", "stderr": str(exc) or "Docker image availability check failed."}
    except OSError as exc:
        logger.exception("Could not start Docker image availability check")
        return {"status": "unavailable", "stdout": "", "stderr": f"Could not start Docker CLI: {exc}"}

    container_name = f"syncraft-run-{uuid4().hex[:16]}"
    common = ["docker", "run", "--rm", "--name", container_name, "-i", "--network=none",
              "--memory=256m", "--memory-swap=256m", "--cpus=0.5", "--pids-limit=64",
              "--read-only", "--tmpfs=/workspace:rw,exec,nosuid,size=32m,uid=65534,gid=65534",
              "--tmpfs=/tmp:rw,exec,nosuid,size=16m,uid=65534,gid=65534",
              "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534"]
    if language == "python":
        command = common + [image, "sh", "-c",
                            f"tar -xf - -C /workspace && cd /workspace && exec python -I -c \"import runpy,sys; sys.path.insert(0,'/workspace'); runpy.run_path('{entrypoint}', run_name='__main__')\""]
    else:
        sources = " ".join(name for name in names if name.lower().endswith((".cpp", ".cc", ".cxx", ".c")))
        if not sources:
            return {"status": "invalid_request", "stdout": "", "stderr": "C++ project has no .cpp, .cc, .cxx, or .c source file."}
        # Filenames are restricted to a safe, shell-independent character set.
        compile_marker = f"SYNCraft_COMPILE_ERROR_{uuid4().hex}"
        command = common + [image, "sh", "-c",
                            f"tar -xf - -C /workspace && cd /workspace && if ! g++ -std=c++20 -O0 -pipe {sources} -o /tmp/syncraft-program; then printf '\\n{compile_marker}\\n' >&2; exit 86; fi && exec /tmp/syncraft-program"]

    process: asyncio.subprocess.Process | None = None
    stdout_task: asyncio.Task[tuple[str, bool]] | None = None
    stderr_task: asyncio.Task[tuple[str, bool]] | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        stdout_task = asyncio.create_task(_read_limited(process.stdout))
        stderr_task = asyncio.create_task(_read_limited(process.stderr))
        process.stdin.write(archive)
        await process.stdin.drain()
        process.stdin.close()
        stdout_result, stderr_result, _ = await asyncio.wait_for(
            asyncio.gather(stdout_task, stderr_task, process.wait()), timeout=TIME_LIMIT_SECONDS
        )
        stdout_text, stdout_truncated = stdout_result
        stderr_text, stderr_truncated = stderr_result
        if stdout_truncated:
            stdout_text += "\n[output truncated at 20 KB]"
        if stderr_truncated:
            stderr_text += "\n[output truncated at 20 KB]"
        if process.returncode and ("cannot connect to the docker daemon" in stderr_text.lower()
                                   or "failed to connect to the docker api" in stderr_text.lower()):
            return {"status": "unavailable", "stdout": stdout_text,
                    "stderr": "Docker is installed but its daemon is unavailable. Start Docker and retry."}
        if language == "cpp" and compile_marker in stderr_text:
            stderr_text = stderr_text.replace(compile_marker, "").strip()
            status = "compilation_error"
        elif language == "python" and re.search(r"(?:SyntaxError|IndentationError|TabError):", stderr_text):
            status = "compilation_error"
        else:
            status = "success" if process.returncode == 0 else "execution_error"
        if status != "success":
            logger.warning("Docker execution finished with status=%s language=%s returncode=%s",
                           status, language, process.returncode)
        return {"status": status, "stdout": stdout_text, "stderr": stderr_text}
    except asyncio.TimeoutError:
        for task in (stdout_task, stderr_task):
            if task and not task.done():
                task.cancel()
        if stdout_task or stderr_task:
            await asyncio.gather(*(task for task in (stdout_task, stderr_task) if task), return_exceptions=True)
        await _cleanup_container(process, container_name)
        logger.warning("Docker execution timed out after %ss language=%s", TIME_LIMIT_SECONDS, language)
        return {"status": "timeout", "stdout": "", "stderr": f"Execution stopped after {TIME_LIMIT_SECONDS} seconds."}
    except NotImplementedError as exc:
        await _cleanup_container(process, container_name)
        logger.exception("Docker execution subprocess is unsupported by the active event loop")
        return {"status": "unavailable", "stdout": "",
                "stderr": f"The active server event loop cannot start Docker subprocesses: {exc or 'subprocess support is unavailable'}."}
    except (OSError, BrokenPipeError) as exc:
        await _cleanup_container(process, container_name)
        logger.exception("Docker execution could not be started")
        return {"status": "unavailable", "stdout": "", "stderr": f"Docker execution could not be started: {exc}"}
    except Exception as exc:
        await _cleanup_container(process, container_name)
        logger.exception("Unexpected Docker execution failure")
        return {"status": "execution_error", "stdout": "",
                "stderr": f"Unexpected runner error ({type(exc).__name__}): {exc or 'no error detail'}"}


async def run_in_docker(code: str, language: str) -> dict[str, Any]:
    extension = ".cpp" if language == "cpp" else ".py"
    return await run_project_in_docker([{"filename": "main" + extension, "contents": code}], "main" + extension, language)
