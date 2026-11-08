"""In-memory room membership and safe WebSocket fan-out."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket
from starlette.websockets import WebSocketState

logger = logging.getLogger(__name__)


@dataclass
class Participant:
    client_id: str
    username: str
    websocket: WebSocket

    def public(self) -> dict[str, str]:
        return {"clientId": self.client_id, "username": self.username}


class ConnectionManager:
    def __init__(self) -> None:
        self.rooms: dict[str, dict[str, Participant]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, room_id: str, client_id: str, username: str) -> None:
        await websocket.accept()
        async with self._lock:
            self.rooms.setdefault(room_id, {})[client_id] = Participant(client_id, username, websocket)

    async def disconnect(self, websocket: WebSocket, room_id: str, client_id: str) -> list[dict[str, str]]:
        async with self._lock:
            room = self.rooms.get(room_id, {})
            participant = room.get(client_id)
            if participant and participant.websocket is websocket:
                room.pop(client_id, None)
            if not room:
                self.rooms.pop(room_id, None)
            return [user.public() for user in room.values()]

    def get_users(self, room_id: str) -> list[dict[str, str]]:
        return [user.public() for user in self.rooms.get(room_id, {}).values()]

    async def broadcast(self, message: dict[str, Any], room_id: str, *, exclude: str | None = None) -> None:
        payload = json.dumps(message, separators=(",", ":"))
        participants = list(self.rooms.get(room_id, {}).values())
        failed: list[Participant] = []
        for participant in participants:
            if participant.client_id == exclude:
                continue
            if participant.websocket.client_state != WebSocketState.CONNECTED:
                failed.append(participant)
                continue
            try:
                await participant.websocket.send_text(payload)
            except Exception:
                logger.debug("WebSocket send failed for client %s", participant.client_id)
                failed.append(participant)
        for participant in failed:
            remaining = await self.disconnect(participant.websocket, room_id, participant.client_id)
            await self.broadcast({"type": "users", "users": remaining}, room_id)
