import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from app import database
from app.services.document_saver import DocumentSaveScheduler


class DocumentSaveLifecycleTests(unittest.TestCase):
    def test_pending_save_is_drained_and_scheduler_is_scoped_to_each_loop(self):
        original_database_path = os.environ.get("DATABASE_PATH")
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                os.environ["DATABASE_PATH"] = str(Path(temp_dir) / "lifecycle.sqlite3")
                database.initialize()
                database.create_room("lifecycle-room")

                def run_lifespan(first_code: str, final_code: str) -> None:
                    async def lifespan_cycle() -> None:
                        saver = DocumentSaveScheduler(delay=0.01)
                        await saver.schedule("lifecycle-room", first_code, "python")
                        await saver.schedule("lifecycle-room", final_code, "python")
                        self.assertEqual(saver.pending_count, 1)
                        await saver.close()
                        self.assertEqual(saver.pending_count, 0)

                    # Separate asyncio.run calls use separate event loops, like
                    # sequential TestClient lifespans.
                    asyncio.run(lifespan_cycle())

                run_lifespan("superseded", "first loop")
                self.assertEqual(database.get_room("lifecycle-room")["code"], "first loop")
                run_lifespan("superseded again", "second loop")
                self.assertEqual(database.get_room("lifecycle-room")["code"], "second loop")
        finally:
            if original_database_path is None:
                os.environ.pop("DATABASE_PATH", None)
            else:
                os.environ["DATABASE_PATH"] = original_database_path


if __name__ == "__main__":
    unittest.main()
