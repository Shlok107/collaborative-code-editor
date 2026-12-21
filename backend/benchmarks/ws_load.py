"""WebSocket load test: how long a file edit takes to reach the other people in a room.

Start the backend first, then run from backend/:
    python -m benchmarks.ws_load --base http://127.0.0.1:8000 --users 10

Scenarios (all in one room, editing a file of --file-kb KB (default 3)):
  one-typist   one user sends 20 edits/s, everyone else receives them
  all-typing   every user sends 5 edits/s at the same time
  slow-client  like one-typist, but one extra client never reads its messages
Latency is measured from send to receipt with one monotonic clock, since all clients
run in this process. Prints one JSON object with p50/p95/max in milliseconds.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import urllib.request
import uuid

import websockets

LINE = "def handler(event):\n    return event\n"  # 38 bytes


def http_json(method: str, url: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(url, method=method, data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def summary(latencies: list[float]) -> dict:
    ordered = sorted(latencies)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return {"p50_ms": round(statistics.median(ordered), 2), "p95_ms": round(p95, 2),
            "max_ms": round(ordered[-1], 2), "deliveries": len(ordered)}


async def run(base: str, users: int, scenario: str, edits: int, file_kb: int) -> dict:
    body = LINE * max(1, file_kb * 1024 // len(LINE))
    room_id = http_json("POST", f"{base}/api/rooms")["id"]
    file_id = http_json("POST", f"{base}/api/rooms/{room_id}/files", {"filename": "bench.py"})["id"]
    ws_base = base.replace("http", "ws", 1)
    sent: dict[str, float] = {}
    latencies: list[float] = []
    connections = []
    for i in range(users):
        url = f"{ws_base}/ws/{room_id}?clientId=c{i}-{uuid.uuid4().hex[:6]}&username=user{i}"
        connections.append(await websockets.connect(url, max_size=2**22))
    slow = None
    if scenario == "slow-client":
        # Connected but never reads: its buffers fill and sends to it stall.
        slow = await websockets.connect(f"{ws_base}/ws/{room_id}?clientId=slow&username=slow",
                                        max_size=2**22, max_queue=1)
    done = asyncio.Event()

    async def receive(connection) -> None:
        try:
            async for raw in connection:
                message = json.loads(raw)
                if message.get("type") == "file_content":
                    key = message["contents"].rsplit("#", 1)[-1]
                    if key in sent:
                        latencies.append((time.perf_counter() - sent[key]) * 1000)
        except websockets.ConnectionClosed:
            pass

    async def type_edits(connection, sender: int, count: int, interval: float) -> None:
        for seq in range(count):
            key = f"{sender}-{seq}"
            payload = json.dumps({"type": "file_content", "fileId": file_id, "contents": f"{body}#{key}"})
            sent[key] = time.perf_counter()
            await connection.send(payload)
            await asyncio.sleep(interval)

    readers = [asyncio.create_task(receive(c)) for c in connections]
    await asyncio.sleep(0.5)  # let joins and initial state messages settle
    if scenario == "all-typing":
        await asyncio.gather(*(type_edits(c, i, edits // 4, 0.2) for i, c in enumerate(connections)))
        expected = (edits // 4) * users * (users - 1)
    else:
        await type_edits(connections[0], 0, edits, 0.05)
        expected = edits * (users - 1)
    deadline = time.perf_counter() + 30
    while len(latencies) < expected and time.perf_counter() < deadline:
        await asyncio.sleep(0.05)
    for task in readers:
        task.cancel()
    for connection in connections + ([slow] if slow else []):
        await connection.close()
    result = summary(latencies) if latencies else {"deliveries": 0}
    result.update({"scenario": scenario, "users": users, "file_kb": file_kb, "expected": expected,
                   "lost_or_late": expected - len(latencies)})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument("--scenario", choices=("one-typist", "all-typing", "slow-client"), default="one-typist")
    parser.add_argument("--edits", type=int, default=200)
    parser.add_argument("--file-kb", type=int, default=3, help="size of the edited file")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.base, args.users, args.scenario, args.edits, args.file_kb))))
