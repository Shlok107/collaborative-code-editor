"""Lifespan-owned debounced document persistence tasks."""

from __future__ import annotations

import asyncio
import logging

from app import database

logger = logging.getLogger(__name__)


async def _run_thread_to_completion(function, *args) -> None:
    worker = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Cancellation cannot stop a running worker thread. Keep ownership until
        # its database operation finishes, then propagate cancellation.
        await worker
        raise


class DocumentSaveScheduler:
    """Coalesce writes per room and drain all owned tasks during shutdown."""

    def __init__(self, delay: float = 0.8) -> None:
        self._delay = delay
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()
        self._closed = False
        self._file_tasks: dict[str, asyncio.Task[None]] = {}

    @property
    def pending_count(self) -> int:
        return sum(not task.done() for task in (*self._tasks.values(), *self._file_tasks.values()))

    async def schedule(self, room_id: str, code: str, language: str | None = None) -> None:
        async with self._lock:
            if self._closed:
                raise RuntimeError("Document save scheduler is closed")
            await self._cancel_room_task(room_id)
            self._tasks[room_id] = asyncio.create_task(self._save_after_delay(room_id, code, language))

    async def save_now(self, room_id: str, code: str, language: str) -> None:
        async with self._lock:
            if self._closed:
                raise RuntimeError("Document save scheduler is closed")
            await self._cancel_room_task(room_id)
            await _run_thread_to_completion(database.save_document, room_id, code, language)

    async def schedule_file(self, room_id: str, file_id: str, contents: str, language: str | None = None) -> None:
        async with self._lock:
            if self._closed:
                raise RuntimeError("Document save scheduler is closed")
            await self._cancel_file_task(file_id)
            self._file_tasks[file_id] = asyncio.create_task(
                self._save_file_after_delay(room_id, file_id, contents, language)
            )

    async def save_file_now(self, room_id: str, file_id: str, contents: str, language: str | None = None) -> None:
        async with self._lock:
            if self._closed:
                raise RuntimeError("Document save scheduler is closed")
            await self._cancel_file_task(file_id)
            await _run_thread_to_completion(database.update_file, room_id, file_id, contents, language)

    async def close(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            owned_tasks = tuple((*self._tasks.values(), *self._file_tasks.values()))
            try:
                if owned_tasks:
                    # A pending debounce represents the latest document. Drain it
                    # so shutdown preserves durability instead of dropping edits.
                    await asyncio.gather(*owned_tasks)
            finally:
                # If shutdown itself is cancelled, cancel timers and still wait
                # for any already-started database worker to finish.
                unfinished = [task for task in owned_tasks if not task.done()]
                for task in unfinished:
                    task.cancel()
                if unfinished:
                    await asyncio.gather(*unfinished, return_exceptions=True)
                self._tasks.clear()
                self._file_tasks.clear()

    async def _cancel_room_task(self, room_id: str) -> None:
        previous = self._tasks.pop(room_id, None)
        if previous is not None and not previous.done():
            previous.cancel()
            await asyncio.gather(previous, return_exceptions=True)

    async def _cancel_file_task(self, file_id: str) -> None:
        previous = self._file_tasks.pop(file_id, None)
        if previous is not None and not previous.done():
            previous.cancel()
            await asyncio.gather(previous, return_exceptions=True)

    async def _save_after_delay(self, room_id: str, code: str, language: str | None) -> None:
        try:
            await asyncio.sleep(self._delay)
        except asyncio.CancelledError:
            return

        try:
            # Shield the worker thread; cancellation waits for it before allowing
            # a newer save to run, avoiding an older write winning a race.
            await _run_thread_to_completion(database.save_document, room_id, code, language)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unable to save room document")
            raise

    async def _save_file_after_delay(self, room_id: str, file_id: str, contents: str, language: str | None) -> None:
        try:
            await asyncio.sleep(self._delay)
            await _run_thread_to_completion(database.update_file, room_id, file_id, contents, language)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unable to save room file")
            raise
