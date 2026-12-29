"""Synchronisation worker: python -m app.worker

P0 proves delivery, retries, duplicates and dead-lettering. The supplier and
finance projections are added in P1.
"""

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import aio_pika
from aio_pika.abc import AbstractIncomingMessage
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app.config import Settings, get_settings
from app.databases import Databases
from app.demo_data import CLIENTS
from app.messaging import Event, Topology, connect, declare
from app.observability import configure_logging, correlation_id
from app.tenancy import TenantContext

logger = logging.getLogger(__name__)
Handler = Callable[[Event], Awaitable[None]]
PROBE_EVENT = "foundation.probe"


class PermanentError(Exception):
    """Trying again cannot help, so the message goes straight to the dead queue."""


def foundation_handler(databases: Databases) -> Handler:
    async def handle(event: Event) -> None:
        if event.client_id not in CLIENTS:
            raise PermanentError("unknown client")
        if event.event_type != PROBE_EVENT:
            raise PermanentError("unsupported event type")
        registry = databases.registry(TenantContext(event.client_id))
        try:
            # The event id is the key, so a repeated delivery has no second effect.
            await registry.processed_events.insert_one(
                {
                    "_id": str(event.event_id),
                    "event_type": event.event_type,
                    "processed_at": datetime.now(UTC),
                }
            )
        except DuplicateKeyError:
            logger.info("event already processed")

    return handle


class SyncWorker:
    def __init__(self, settings: Settings, handler: Handler, topology: Topology | None = None):
        self._settings = settings
        self._handler = handler
        self._topology = topology or Topology()
        self._channel = None
        self.ready = asyncio.Event()

    async def run(self, stop: asyncio.Event) -> None:
        connection = await connect(self._settings, robust=True)
        async with connection:
            self._channel = await connection.channel(publisher_confirms=True)
            await self._channel.set_qos(prefetch_count=10)
            _, queue = await declare(
                self._channel, self._topology, self._settings.worker_retry_delay_ms
            )
            await queue.consume(self._on_message)
            self.ready.set()
            logger.info("worker is consuming")
            while not stop.is_set():
                if self._settings.worker_heartbeat_file and not (
                    connection.is_closed or connection.reconnecting
                ):
                    self._settings.worker_heartbeat_file.touch()
                try:
                    await asyncio.wait_for(stop.wait(), 2)
                except TimeoutError:
                    continue

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        attempt = int(message.headers.get("x-attempt", 1))
        try:
            event = Event.model_validate_json(message.body)
        except ValidationError:
            await self._move(message, self._topology.dead, attempt, "invalid message")
            return
        token = correlation_id.set(event.correlation_id)
        try:
            await self._handler(event)
        except PermanentError as exc:
            await self._move(message, self._topology.dead, attempt, str(exc))
        except Exception as exc:
            if attempt < self._settings.worker_max_attempts:
                await self._move(message, self._topology.retry, attempt + 1, type(exc).__name__)
            else:
                await self._move(message, self._topology.dead, attempt, type(exc).__name__)
        else:
            await message.ack()
            logger.info("event processed")
        finally:
            correlation_id.reset(token)

    async def _move(
        self, message: AbstractIncomingMessage, queue: str, attempt: int, reason: str
    ) -> None:
        """Stores the copy before acknowledging the original, so nothing is lost."""
        logger.warning("moving message to %s: %s", queue, reason)
        copy = aio_pika.Message(
            message.body,
            headers={"x-attempt": attempt, "x-reason": reason},
            content_type=message.content_type,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message.message_id,
        )
        await self._channel.default_exchange.publish(copy, routing_key=queue, mandatory=True)
        await message.ack()


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    databases = Databases(settings)
    stop = asyncio.Event()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:
        pass  # Windows stops the process directly.
    try:
        await SyncWorker(settings, foundation_handler(databases)).run(stop)
    finally:
        await databases.close()


if __name__ == "__main__":
    asyncio.run(main())
