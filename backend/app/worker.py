"""Synchronisation worker: python -m app.worker

Publishes outbox events, handles them, and delivers to the simulated vessels.
Delivery is at least once, so every handler is safe to repeat.
"""

import asyncio
import logging
import signal
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import aio_pika
from aio_pika.abc import AbstractIncomingMessage
from opentelemetry.trace import SpanKind
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app import documents, indexing, portal, projections, registration, vessels
from app.config import Settings, get_settings
from app.databases import Databases
from app.demo_data import CLIENTS
from app.messaging import Event, Topology, connect, declare, publish
from app.model_gateway import FieldFinder, build_gateway
from app.observability import (
    build_tracer_provider,
    configure_logging,
    correlation_id,
    error_category,
    span,
    use_tracer,
)
from app.outbox import mark, pending_events
from app.tenancy import TenantContext

logger = logging.getLogger(__name__)
Handler = Callable[[Event], Awaitable[None]]
PROBE_EVENT = "foundation.probe"


class PermanentError(Exception):
    """Trying again cannot help, so the message goes straight to the dead queue."""


async def record_probe(db: Databases, event: Event) -> None:
    registry = db.registry(TenantContext(event.client_id))
    try:
        await registry.processed_events.insert_one(
            {
                "_id": str(event.event_id),
                "event_type": event.event_type,
                "processed_at": datetime.now(UTC),
            }
        )
    except DuplicateKeyError:
        logger.info("event already processed")


# Each event type may come from one source only.
HANDLERS: dict[tuple[str, str], Callable[[Databases, Event], Awaitable[None]]] = {
    ("registry", PROBE_EVENT): record_probe,
    ("registry", "registration.submitted"): registration.receive_submission,
    ("jcds", "registration.decided"): projections.receive_decision,
    ("jcds", "supplier.profile_changed"): projections.receive_profile,
    ("registry", "contact_card.saved"): projections.sync_contact_card,
    ("registry", "vessel.sync_requested"): vessels.plan_deliveries,
    ("registry", "document.evidence_changed"): indexing.document_changed,
    ("erp", "rfq.published"): portal.publish_rfq,
    ("erp", "order.issued"): portal.publish_order,
    ("jcds", "quotation.submitted"): portal.receive_quotation,
    ("jcds", "order.acknowledged"): portal.receive_acknowledgement,
}


def business_handler(databases: Databases, model: FieldFinder | None = None) -> Handler:
    model = model or build_gateway(databases.settings, databases)

    async def handle(event: Event) -> None:
        if event.client_id not in CLIENTS:
            raise PermanentError("unknown client")
        if (event.source, event.event_type) == ("registry", "document.received"):
            await documents.process_document(databases, event, model)
            return
        handler = HANDLERS.get((event.source, event.event_type))
        if not handler:
            raise PermanentError("unsupported event type")
        try:
            await handler(databases, event)
        except portal.LateQuotation as exc:
            raise PermanentError("RFQ already closed") from exc

    return handle


class SyncWorker:
    def __init__(
        self,
        settings: Settings,
        handler: Handler,
        topology: Topology | None = None,
        databases: Databases | None = None,
    ):
        self._settings = settings
        self._handler = handler
        self._topology = topology or Topology()
        self._databases = databases  # Without it, the worker only consumes.
        self._channel = None

    async def run(self, stop: asyncio.Event) -> None:
        connection = await connect(self._settings, robust=True)
        async with connection:
            self._channel = await connection.channel(publisher_confirms=True)
            await self._channel.set_qos(prefetch_count=10)
            exchange, queue = await declare(
                self._channel, self._topology, self._settings.worker_retry_delays_ms
            )
            await queue.consume(self._on_message)
            logger.info("worker is consuming")
            loops = []
            if self._databases:
                poll = self._settings.worker_poll_seconds
                loops = [
                    self._repeat(stop, poll, lambda: self._publish_pending(exchange)),
                    self._repeat(stop, poll, self._deliver_to_vessels),
                    self._repeat(stop, 60, lambda: registration.notify_expired(self._databases)),
                    self._repeat(stop, self._settings.index_sweep_seconds, self._sweep_index),
                ]
            await asyncio.gather(self._repeat(stop, 2, lambda: self._beat(connection)), *loops)

    async def _repeat(
        self, stop: asyncio.Event, seconds: float, work: Callable[[], Awaitable[object]]
    ) -> None:
        """An outage makes one round fail; the next round tries again."""
        while not stop.is_set():
            try:
                await work()
            except Exception as exc:
                logger.warning("background round failed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), seconds)
            except TimeoutError:
                continue

    async def _beat(self, connection) -> None:
        file = self._settings.worker_heartbeat_file
        if file and not (connection.is_closed or connection.reconnecting):
            file.touch()

    async def _publish_pending(self, exchange) -> None:
        for event in await pending_events(self._databases):
            await publish(exchange, event)
            # If this fails the event is published twice, which handlers allow.
            await mark(self._databases, event, "PUBLISHED", only_from=("PENDING",))

    async def _deliver_to_vessels(self) -> None:
        for tenant in map(TenantContext, CLIENTS):
            await vessels.deliver_due(self._databases, tenant)

    async def _sweep_index(self) -> None:
        for tenant in map(TenantContext, CLIENTS):
            await indexing.sweep(self._databases, tenant)

    async def _track(self, event: Event, status: str, attempt: int, error: str | None) -> None:
        if self._databases and event.client_id in CLIENTS:
            active = ("PENDING", "PUBLISHED", "RETRYING")
            await mark(self._databases, event, status, active, attempt, error)

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        attempt = int(message.headers.get("x-attempt", 1))
        try:
            event = Event.model_validate_json(message.body)
        except ValidationError:
            await self._move(message, self._topology.dead, attempt, "invalid message")
            return
        token, started = correlation_id.set(event.correlation_id), time.perf_counter()
        about = {"event_type": event.event_type, "client_id": event.client_id, "attempt": attempt}

        def timed() -> dict:
            return about | {"duration_ms": round((time.perf_counter() - started) * 1000, 2)}

        try:
            with span(
                f"process {event.event_type}",
                SpanKind.CONSUMER,
                # The event waits in an outbox, so it is a trace of its own. This id joins them.
                **{
                    "app.correlation_id": event.correlation_id,
                    "app.client_id": event.client_id,
                    "app.attempt": attempt,
                },
            ):
                await self._handler(event)
            await self._track(event, "PROCESSED", attempt, None)
        except Exception as exc:
            permanent = isinstance(exc, PermanentError)
            reason = str(exc) if permanent else type(exc).__name__
            delays = self._settings.worker_retry_delays_ms
            if not permanent and attempt <= len(delays):
                status, queue = "RETRYING", self._topology.retry(delays[attempt - 1])
            else:
                status, queue = "FAILED", self._topology.dead
            try:
                await self._track(event, status, attempt, reason)
            except Exception as failure:
                logger.warning("could not record event status (%s)", type(failure).__name__)
            logger.warning("event failed", extra=timed() | {"error_category": error_category(exc)})
            await self._move(message, queue, attempt + (status == "RETRYING"), reason)
        else:
            await message.ack()
            logger.info("event processed", extra=timed())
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
    provider = build_tracer_provider(settings, "worker")
    use_tracer(provider)
    stop = asyncio.Event()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:
        pass  # Windows stops the process directly.
    try:
        await SyncWorker(settings, business_handler(databases), databases=databases).run(stop)
    finally:
        await databases.close()
        provider.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
