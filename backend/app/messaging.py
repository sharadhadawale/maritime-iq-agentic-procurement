"""RabbitMQ topology and publishing.

erp.events --> sync.events --> worker --> done
                    ^             |-- temporary failure --> sync.retry.<ms> (waits)
                    |                                            |
                    +--------------------------------------------+
                                  |-- permanent failure --> sync.dead
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import aio_pika
from aio_pika.abc import AbstractRobustChannel, AbstractRobustConnection
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings


class Event(BaseModel):
    """The envelope for every message. Unknown fields are refused.

    Events say what changed, not the new values. The worker reads the values from
    the source database, so bank and price details never enter the broker.
    """

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: str = Field(pattern=r"^[a-z_]+(\.[a-z_]+)+$", max_length=100)
    version: Literal[1] = 1
    client_id: str = Field(max_length=31)
    source: Literal["registry", "jcds", "erp"] = "registry"
    aggregate_id: str = Field(default="", max_length=100)
    aggregate_version: int = Field(default=0, ge=0)
    occurred_at: datetime
    correlation_id: str = Field(max_length=64)
    payload: dict[str, Any] = {}


@dataclass(frozen=True)
class Topology:
    prefix: str = ""

    @property
    def exchange(self) -> str:
        return f"{self.prefix}erp.events"

    @property
    def queue(self) -> str:
        return f"{self.prefix}sync.events"

    @property
    def dead(self) -> str:
        return f"{self.prefix}sync.dead"

    def retry(self, delay_ms: int) -> str:
        # The delay is in the name because a queue's settings cannot be changed.
        return f"{self.prefix}sync.retry.{delay_ms}"


async def connect(settings: Settings, robust: bool = False) -> AbstractRobustConnection:
    return await (aio_pika.connect_robust if robust else aio_pika.connect)(
        host=settings.rabbitmq_host,
        port=settings.rabbitmq_port,
        login=settings.rabbitmq_user,
        password=settings.rabbitmq_password.get_secret_value(),
        timeout=settings.health_timeout_seconds,
    )


async def declare(channel: AbstractRobustChannel, topology: Topology, delays_ms: Iterable[int]):
    exchange = await channel.declare_exchange(
        topology.exchange, aio_pika.ExchangeType.TOPIC, durable=True
    )
    queue = await channel.declare_queue(topology.queue, durable=True)
    await queue.bind(exchange, routing_key="#")
    for delay in set(delays_ms):
        await channel.declare_queue(
            topology.retry(delay),
            durable=True,
            arguments={
                "x-message-ttl": delay,
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": topology.queue,
            },
        )
    await channel.declare_queue(topology.dead, durable=True)
    return exchange, queue


async def publish(exchange, event: Event) -> None:
    """Returns only after the broker confirms it has stored the message."""
    await exchange.publish(
        aio_pika.Message(
            event.model_dump_json().encode(),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(event.event_id),
        ),
        routing_key=event.event_type,
        mandatory=True,
    )
