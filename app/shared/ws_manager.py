from collections import defaultdict
from uuid import UUID

from fastapi import WebSocket


class OrgWebSocketManager:
    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)

    async def connect(self, organization_id: UUID, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections[str(organization_id)].add(websocket)

    def disconnect(self, organization_id: UUID, websocket: WebSocket) -> None:
        key = str(organization_id)
        self._connections[key].discard(websocket)

    async def broadcast_org(self, organization_id: UUID, payload: dict) -> None:
        key = str(organization_id)
        stale: list[WebSocket] = []
        for ws in list(self._connections[key]):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._connections[key].discard(ws)


ws_manager = OrgWebSocketManager()
