import json
import logging

import pika
from django.conf import settings
from pika.adapters.blocking_connection import BlockingChannel

RABBIT_LOGIN = settings.RABBIT_LOGIN
RABBIT_PASSWORD = settings.RABBIT_PASSWORD
RABBIT_HOST = settings.RABBIT_HOST
RABBIT_PORT = settings.RABBIT_PORT

logger = logging.getLogger(__name__)


def send_to_rabbitmq(channel: BlockingChannel, message, routing_key="fromGRMS"):
    message = json.dumps(message).encode("utf-8")
    channel.basic_publish(exchange="", routing_key=routing_key, body=message)
    return channel


def connect_to_rabbitmq() -> BlockingChannel:
    credentials = pika.PlainCredentials(RABBIT_LOGIN, RABBIT_PASSWORD)
    parameters = pika.ConnectionParameters(RABBIT_HOST, RABBIT_PORT, "/", credentials)
    connection = pika.BlockingConnection(parameters)
    channel = connection.channel()
    return channel


def close_rabbitmq(channel: BlockingChannel) -> None:
    """Close the channel's connection without raising.

    Meant for ``finally`` blocks: pika raises on close() of an already closed connection
    (e.g. after the broker dropped it), which would mask the original error or turn a
    successful publish into a failure, and a Celery autoretry would then publish it twice.
    """
    try:
        if channel.connection.is_open:
            channel.connection.close()
    except Exception as err:
        logger.warning("Failed to close RabbitMQ connection: %s", err)
