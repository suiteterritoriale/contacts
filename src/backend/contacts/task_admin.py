"""Task history of the Django admin, without the worker healthcheck.

The broker loads this module before the actors exist. It must not import
``contacts.health``: that module gets the broker when it loads.
"""

from typing import Any

from django_dramatiq.middleware import AdminMiddleware
from dramatiq import Broker, Message

PING_ACTOR = "ping"


class TaskAdminMiddleware(AdminMiddleware):
    """Write a ``Task`` row for each message, except a healthcheck ping.

    Each worker container sends a ping at each healthcheck. A row for each
    ping fills the table.
    """

    def after_enqueue(self, broker: Broker, message: Message, delay: Any) -> None:
        """Write the row of an enqueued message."""
        if message.actor_name == PING_ACTOR:
            return
        super().after_enqueue(broker, message, delay)

    def before_process_message(self, broker: Broker, message: Message) -> None:
        """Write the row of a running message."""
        if message.actor_name == PING_ACTOR:
            return
        super().before_process_message(broker, message)

    def after_skip_message(self, broker: Broker, message: Message) -> None:
        """Write the row of a skipped message."""
        if message.actor_name == PING_ACTOR:
            return
        super().after_skip_message(broker, message)

    def after_process_message(
        self, broker: Broker, message: Message, **kwargs: Any
    ) -> None:
        """Write the row of a finished message."""
        if message.actor_name == PING_ACTOR:
            return
        super().after_process_message(broker, message, **kwargs)
