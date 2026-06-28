"""WebSocket gateway that bridges transport events and MessageBus."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from loguru import logger
from pydantic import ValidationError
from websockets.asyncio.server import Server, serve
from websockets.exceptions import ConnectionClosed

from nanobot.bus.queue import MessageBus
from nanobot.transport.contracts import (
    PROTOCOL_VERSION,
    TransportInboundEvent,
    TransportOutboundEvent,
)


class WebSocketGateway:
    """Bidirectional WebSocket gateway for external clients."""

    def __init__(
        self,
        bus: MessageBus,
        host: str = "127.0.0.1",
        port: int = 18791,
        *,
        trace_source: Any | None = None,
    ):
        self.bus = bus
        self.host = host
        self.port = port
        self.trace_source = trace_source

        self._server: Server | None = None
        self._dispatch_task: asyncio.Task | None = None
        self._running = False

        self._clients: set[Any] = set()
        # source_id (channel:chat_id) -> the connection(s) that source is on.
        # Learned from each inbound message; replies route back by this key.
        self._connection_clients: dict[str, set[Any]] = {}

    async def start(self) -> None:
        """Start accepting client connections and dispatching outbound events."""
        if self._running:
            return

        self._running = True
        self._server = await serve(self._handle_client, self.host, self.port)
        self._dispatch_task = asyncio.create_task(self._dispatch_outbound())
        logger.info("WebSocket gateway listening on ws://{}:{}", self.host, self.port)

    async def stop(self) -> None:
        """Stop dispatcher, disconnect clients, and close server socket."""
        self._running = False

        if self._dispatch_task:
            self._dispatch_task.cancel()
            try:
                await self._dispatch_task
            except asyncio.CancelledError:
                pass
            self._dispatch_task = None

        for ws in list(self._clients):
            try:
                await ws.close()
            except Exception:
                pass

        self._clients.clear()
        self._connection_clients.clear()

        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(self, websocket) -> None:
        self._clients.add(websocket)
        await self._send_event(
            websocket,
            TransportOutboundEvent(
                event_type="session.ack",
                payload={"message": "connected", "protocol_version": PROTOCOL_VERSION},
            ),
        )

        try:
            async for raw in websocket:
                await self._handle_frame(websocket, raw)
        except ConnectionClosed:
            pass
        finally:
            self._remove_client(websocket)

    async def _handle_frame(self, websocket, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            await self._send_error(
                websocket, code="invalid_json", message="Invalid JSON payload"
            )
            return

        try:
            event = TransportInboundEvent.model_validate(payload)
        except ValidationError as e:
            await self._send_error(
                websocket,
                code="invalid_request",
                message="Invalid inbound event schema",
                details={"errors": e.errors()},
            )
            return

        if event.event_type == "ping":
            await self._send_event(
                websocket,
                TransportOutboundEvent(event_type="pong", session_id=event.session_id),
            )
            return

        if event.event_type == "session.start":
            if not event.session_id:
                await self._send_error(
                    websocket,
                    code="missing_session",
                    message="session_id is required for session.start",
                )
                return
            # Reply routing is keyed by source_id learned from inbound
            # messages, so session.start only needs to acknowledge.
            await self._send_event(
                websocket,
                TransportOutboundEvent(
                    event_type="session.ack",
                    session_id=event.session_id,
                    payload={"message": "session_bound"},
                ),
            )
            return

        if event.event_type == "debug.trace.get":
            if not event.session_id:
                await self._send_error(
                    websocket,
                    code="missing_session",
                    message="session_id is required for debug.trace.get",
                )
                return
            trace_id = event.payload.get("trace_id")
            request_id = event.payload.get("request_id")
            if not isinstance(trace_id, str) or not trace_id:
                await self._send_error(
                    websocket,
                    code="missing_trace_id",
                    message="payload.trace_id is required for debug.trace.get",
                )
                return

            trace = None
            if self.trace_source is not None:
                trace = self.trace_source.get_trace(event.session_id, trace_id)

            await self._send_event(
                websocket,
                TransportOutboundEvent(
                    event_type="debug.trace.detail",
                    session_id=event.session_id,
                    trace_id=trace_id,
                    payload={
                        "request_id": request_id
                        if isinstance(request_id, str)
                        else None,
                        "found": trace is not None,
                        "trace": trace.to_dict() if trace is not None else None,
                    },
                ),
            )
            return

        try:
            inbound = event.to_bus_message()
        except ValueError as e:
            await self._send_error(websocket, code="invalid_request", message=str(e))
            return

        logger.debug(
            "WS inbound: event.metadata={}, bus.metadata={}",
            event.metadata,
            inbound.metadata,
        )

        # Remember which connection this source is on so its replies route back
        # here (and only here), instead of broadcasting to every client.
        self._connection_clients.setdefault(inbound.source_id, set()).add(websocket)
        await self.bus.publish_inbound(inbound)
        await self._send_event(
            websocket,
            TransportOutboundEvent(
                event_type="message.accepted",
                session_id=event.session_id,
                turn_id=event.turn_id,
                trace_id=event.trace_id,
                seq=event.seq,
                payload={"status": "accepted"},
            ),
        )

    def _remove_client(self, websocket) -> None:
        self._clients.discard(websocket)
        for clients in self._connection_clients.values():
            clients.discard(websocket)
        stale_keys = [
            source_id
            for source_id, clients in self._connection_clients.items()
            if not clients
        ]
        for source_id in stale_keys:
            self._connection_clients.pop(source_id, None)

    async def _dispatch_outbound(self) -> None:
        while self._running:
            try:
                msg = await asyncio.wait_for(self.bus.consume_outbound(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            # Deliver only to the connection(s) the destination source is on.
            # No match means the source isn't connected right now — drop rather
            # than broadcast to unrelated clients.
            recipients = self._connection_clients.get(msg.destination_id)
            if not recipients:
                logger.debug(
                    "No connected client for destination {}, dropping outbound",
                    msg.destination_id,
                )
                continue

            event = TransportOutboundEvent.from_bus_message(msg)
            for ws in list(recipients):
                try:
                    await self._send_event(ws, event)
                except ConnectionClosed:
                    self._remove_client(ws)
                except Exception as e:
                    logger.warning("Failed to send WebSocket frame: {}", e)
                    self._remove_client(ws)

    async def _send_error(
        self,
        websocket,
        *,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        await self._send_event(
            websocket,
            TransportOutboundEvent(
                event_type="error",
                payload={"code": code, "message": message, "details": details or {}},
            ),
        )

    @staticmethod
    async def _send_event(websocket, event: TransportOutboundEvent) -> None:
        await websocket.send(event.model_dump_json(exclude_none=True))
