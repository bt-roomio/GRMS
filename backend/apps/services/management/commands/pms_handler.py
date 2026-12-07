"""
Django Management Command: Handle PMS messages
Runs as a long-running process managed by supervisord
Get for real-time reservation events from RabbitMQ ( pmsMessages queue )
Process messages for checkin and checkout
"""

import json
import logging
import time

import pika
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.db.models import Prefetch
from pika.adapters.blocking_connection import BlockingChannel

from rest_framework.fields import ValidationError

from access_manager.utilits.move_guest_cards import move_guest_cards, revoke_guest_cards
from core.rabbitmq.config import close_rabbitmq, connect_to_rabbitmq, send_to_rabbitmq
from core.utils.date import datetime_to_unix
from main.models import Guest, Room, Tenant
from main.observables.guest import publish_guest_changes
from main.utils.access_context import get_guest_access_context
from services.models import Integration
from services.utils.const import MEWS

logger = logging.getLogger(__name__)

PMS_MESSAGES_QUEUE = "pmsMessages"
PMS_UNHANDLED_QUEUE = "pmsUnhandled"


class Command(BaseCommand):
    help = "Handle PMS messages from rabbitMQ"

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Starting PMS message handler for queue '{PMS_MESSAGES_QUEUE}'..."))

        try:
            credentials = pika.PlainCredentials(settings.RABBIT_LOGIN, settings.RABBIT_PASSWORD)
            parameters = pika.ConnectionParameters(settings.RABBIT_HOST, settings.RABBIT_PORT, "/", credentials)
            connection = pika.BlockingConnection(parameters)
            channel = connection.channel()

            # Declare the queue (create if doesn't exist)
            channel.queue_declare(queue=PMS_MESSAGES_QUEUE, durable=True)

            connection.close()
            self.stdout.write(self.style.SUCCESS(f"Queue '{PMS_MESSAGES_QUEUE}' setup completed"))
        except Exception as e:
            logger.exception("✗ Failed to setup queue '%s'", PMS_MESSAGES_QUEUE)
            self.stdout.write(self.style.ERROR(f"✗ Failed to setup queue '{PMS_MESSAGES_QUEUE}': {e}"))
            return

        # Start consuming messages
        self.stdout.write(self.style.SUCCESS(f"Starting to consume messages from '{PMS_MESSAGES_QUEUE}'..."))
        self.consume_messages(PMS_MESSAGES_QUEUE)

    def consume_messages(self, queue_name: str):
        """Main consumer loop with automatic reconnection"""
        while True:
            try:
                credentials = pika.PlainCredentials(settings.RABBIT_LOGIN, settings.RABBIT_PASSWORD)
                parameters = pika.ConnectionParameters(settings.RABBIT_HOST, settings.RABBIT_PORT, "/", credentials)
                connection = pika.BlockingConnection(parameters)
                channel = connection.channel()

                channel.queue_declare(queue=queue_name, durable=True, passive=True)

                def callback(
                    ch: BlockingChannel,
                    method: pika.spec.Basic.Deliver,
                    _: pika.BasicProperties,
                    body: bytes,
                ):
                    close_old_connections()
                    try:
                        self.process_pms_message(body)
                        if method.delivery_tag:
                            ch.basic_ack(delivery_tag=method.delivery_tag)
                    except ValidationError as e:
                        error_msg = e.detail[0] if isinstance(e.detail, list) else str(e.detail)
                        logger.error("[%s] ✗ Validation failed: %s", queue_name, error_msg)
                        self.stdout.write(self.style.ERROR(f"[{queue_name}] ✗ {error_msg}"))
                        # Acknowledge message - validation errors won't be fixed by retrying
                        if method.delivery_tag:
                            ch.basic_ack(delivery_tag=method.delivery_tag)
                    except Exception:
                        logger.exception("[%s] ✗ Unexpected error", queue_name)
                        # Acknowledge to prevent requeue loop
                        if method.delivery_tag:
                            ch.basic_ack(delivery_tag=method.delivery_tag)

                channel.basic_consume(queue=queue_name, on_message_callback=callback)
                self.stdout.write(self.style.SUCCESS(f"✓ Connected! Waiting for messages from '{queue_name}'..."))
                channel.start_consuming()

            except KeyboardInterrupt:
                logger.info("Received interrupt signal, shutting down...")
                self.stdout.write(self.style.WARNING("\nShutting down gracefully..."))
                break
            except Exception as err:
                logger.error("[%s] ✗ Connection error: %s. Retrying in 5 seconds...", queue_name, err)
                self.stdout.write(self.style.ERROR(f"[{queue_name}] Connection lost. Retrying in 5 seconds..."))
                time.sleep(5)

    def _republish_unhandled(self, message: dict, event_type: str):
        """Republish unhandled messages to pmsUnhandled queue with unhandled flag"""
        try:
            message["unhandled"] = True
            channel = connect_to_rabbitmq()
            try:
                channel.queue_declare(queue="pmsUnhandled", durable=True)
                send_to_rabbitmq(channel, message, routing_key="pmsUnhandled")
            finally:
                close_rabbitmq(channel)
            logger.info("✓ Republished unhandled event_type=%r to pmsUnhandled", event_type)
        except Exception:
            logger.exception("✗ Failed to republish unhandled message")

    def process_pms_message(self, body: bytes):
        """Process PMS message - implement business logic here"""
        try:
            message = json.loads(body.decode("utf-8"))
            event_type = message.get("topic")  # e.g., "checkin", "checkout"
            reservation_data = message.get("data")
            logger.info("✓ Received message: %s", message)

            if event_type not in ROUTES:
                logger.warning("⚠ Unhandled event type: %r", event_type)
                self._republish_unhandled(message, event_type)
                return

            validated_data = self._base_validate_data(reservation_data)
            ROUTES[event_type](validated_data)

        except json.JSONDecodeError as e:
            logger.error("✗ Failed to decode message: %s", e)
            raise ValidationError("Invalid JSON format")
        except (ValidationError, Exception):
            raise

    def _base_validate_data(self, data):
        integrations = Integration.objects.filter(
            integrator__name__iexact=MEWS,
            integrator__client_id__isnull=False,
            enable=True,
            is_active=True,
        )
        tenant: Tenant | None = (
            Tenant.objects.filter(id=data.get("tenant_id"), integration__in=integrations)
            .prefetch_related(Prefetch("integration", integrations))
            .distinct()
            .first()
        )

        if not tenant:
            logger.error("✗ Tenant not found for tenant_id: %s", data.get("tenant_id"))
            raise ValidationError("Tenant not found!")

        if data.get("event_type") != "canceled":
            # WARN: Only debug purpose - in production all rooms should exist beforehand
            # room, _ = Room.objects.get_or_create(
            #     tenant=tenant,
            #     number=data.get("room_number"),
            #     defaults={"floor": 1, "block": "A"},
            # )

            room = Room.objects.filter(tenant=tenant, number=data.get("room_number")).first()

            if not room:
                logger.error("✗ Room not found: %s for tenant: %s", data.get("room_number"), tenant.title)
                raise ValidationError("Room not found!")

            data["room"] = room

        data["tenant"] = tenant
        return data


def checkup_guest(data):
    room = data.get("room")
    try:
        guest: Guest = Guest.objects.get(pms_id=data.get("pms_id"))
        if guest and guest.room != room:
            logger.info("→ Guest needs to be moved from room %s to %s", guest.room.number, room.number)
            handle_guest_move(guest, data)
            return None
    except Guest.DoesNotExist:
        pass

    return data


def handle_reservation(data):
    logger.info("Processing handle_reservation")
    validated_data = data
    new_room: Room = validated_data.get("room")

    # Remember old room before update to recalculate its state if guest moves
    old_room: Room | None = None
    # A reservation for an inactive record opens a new stay: drop the marks of the previous one
    stay_marks: dict = {"check_in_by": None, "check_in_source": None, "check_out_by": None, "check_out_source": None}
    try:
        existing = Guest.objects.get(pms_id=data.get("pms_id"))
        if existing.room_id != new_room.id:
            old_room = existing.room
        if existing.is_active:
            stay_marks = {}
    except Guest.DoesNotExist:
        pass

    try:
        guest, _ = Guest.objects.update_or_create(
            pms_id=data.get("pms_id"),
            defaults={
                "is_active": True,
                "is_reservation": True,
                "lastname": validated_data.get("last_name"),
                "name": validated_data.get("first_name"),
                "check_in": datetime_to_unix(validated_data.get("check_in_date")),
                "check_out": datetime_to_unix(validated_data.get("check_out_date")),
                "auto_check_out": False,
                "room": new_room,
                "reservation_number": new_room.number,
                **stay_marks,
                "birthday": validated_data.get("birthday", None) or None,
                "gender": validated_data.get("gender"),
                "language": validated_data.get("language"),
                "nationality": validated_data.get("nationality"),
                "tenant": validated_data.get("tenant"),
                "pms_id": validated_data.get("pms_id"),
                "additional_info": validated_data.get("additional_info"),
            },
        )
        logger.info(
            "✓ Guest reserved successfully: %s %s, room: %s, pms_id: %s",
            guest.name,
            guest.lastname,
            guest.room,
            validated_data.get("pms_id"),
        )

        publish_guest_changes(guest, old_room_id=old_room.id if old_room else None)
        new_room.save(update_fields=["state"])

        if old_room:
            logger.info(
                "→ Guest moved from room %s to %s, recalculating old room state", old_room.number, new_room.number
            )
            old_room.refresh_from_db()
            old_room.save(update_fields=["state"])
    except Exception:
        raise


def handle_checkin(validated_data):
    new_room: Room = validated_data.get("room")

    old_room: Room | None = None
    old_guest_context: dict | None = None
    # Stamped only when the stay actually starts, not on a repeated check-in event for a guest already in
    check_in_marks: dict = {
        "check_in_by": None,
        "check_in_source": Guest.SOURCE.MEWS,
        "check_out_by": None,
        "check_out_source": None,
    }
    try:
        existing = Guest.objects.get(pms_id=validated_data.get("pms_id"))
        if existing.room_id != new_room.id:
            old_room = existing.room
            old_guest_context = get_guest_access_context(existing)
        if existing.is_active and not existing.is_reservation:
            check_in_marks = {}
    except Guest.DoesNotExist:
        pass

    try:
        guest, _ = Guest.objects.update_or_create(
            pms_id=validated_data.get("pms_id"),
            defaults={
                "is_active": True,
                "is_reservation": False,
                "lastname": validated_data.get("last_name"),
                "name": validated_data.get("first_name"),
                "check_in": datetime_to_unix(validated_data.get("check_in_date")),
                "check_out": datetime_to_unix(validated_data.get("check_out_date")),
                "auto_check_out": False,
                "room": new_room,
                "birthday": validated_data.get("birthday", None) or None,
                "gender": validated_data.get("gender"),
                "language": validated_data.get("language"),
                "nationality": validated_data.get("nationality"),
                "tenant": validated_data.get("tenant"),
                "pms_id": validated_data.get("pms_id"),
                "additional_info": validated_data.get("additional_info"),
                **check_in_marks,
            },
        )
        logger.info(
            "✓ Guest checked in successfully: %s %s, room: %s, pms_id: %s",
            guest.name,
            guest.lastname,
            guest.room,
            validated_data.get("pms_id"),
        )

        publish_guest_changes(guest, old_room_id=old_room.id if old_room else None)
        new_room.save(update_fields=["state"])

        if old_guest_context is not None:
            move_guest_cards(guest, old_guest_context, get_guest_access_context(guest), source=Guest.SOURCE.MEWS)

        if old_room:
            logger.info(
                "→ Guest moved from room %s to %s, recalculating old room state", old_room.number, new_room.number
            )
            old_room.refresh_from_db()
            old_room.save(update_fields=["state"])
    except Exception:
        raise


def handle_checkout(validated_data):
    logger.info("Processing check-out")
    try:
        guest: Guest = Guest.objects.get(pms_id=validated_data.get("pms_id"), is_active=True)
        old_guest_context = get_guest_access_context(guest)

        guest.is_active = False
        guest.mark_checked_out(Guest.SOURCE.MEWS)
        guest.save()
        logger.info(
            "✓ Guest checked out successfully: %s %s, room: %s, pms_id: %s",
            guest.name,
            guest.lastname,
            guest.room.number if guest.room else "N/A",
            validated_data.get("pms_id"),
        )
        publish_guest_changes(guest)
        guest.room.save(update_fields=["state"])
        revoke_guest_cards(guest, old_guest_context, source=Guest.SOURCE.MEWS)
    except Guest.DoesNotExist:
        logger.warning("⚠ No active guests found with pms_id: %s", validated_data.get("pms_id"))
    return {"success": True}


def handle_canceled(data):
    logger.info("Processing handle_canceled")

    try:
        guest: Guest = Guest.objects.get(pms_id=data.get("pms_id"), is_active=True, is_reservation=True)
    except Guest.DoesNotExist:
        logger.warning("⚠ No active reservation found for pms_id: %s, skipping cancel", data.get("pms_id"))
        return

    room = guest.room
    guest.is_active = False
    guest.is_reservation = False
    guest.save()

    logger.info(
        "✓ Reservation canceled successfully: %s %s, room: %s, pms_id: %s",
        guest.name,
        guest.lastname,
        room,
        data.get("pms_id"),
    )

    publish_guest_changes(guest)
    room.refresh_from_db()
    room.save(update_fields=["state"])


def handle_guest_move(guest: Guest, data: dict):
    """Move guest from one room to another"""
    old_room: Room = guest.room
    new_room: Room = data.get("room")  # pyright: ignore

    try:
        old_guest_context = get_guest_access_context(guest)

        guest.room = new_room
        guest.name = data.get("first_name", guest.name)
        guest.lastname = data.get("last_name", guest.lastname)
        guest.check_in = datetime_to_unix(data.get("check_in_date")) if data.get("check_in_date") else guest.check_in
        guest.check_out = (
            datetime_to_unix(data.get("check_out_date")) if data.get("check_out_date") else guest.check_out
        )

        if data.get("gender"):
            guest.gender = data.get("gender")
        if data.get("language"):
            guest.language = data.get("language")
        if data.get("nationality"):
            guest.nationality = data.get("nationality")
        if data.get("additional_info"):
            guest.additional_info = data.get("additional_info")

        guest.save()

        logger.info(
            "✓ Guest moved successfully: %s %s from Room %s to Room %s, pms_id: %s",
            guest.name,
            guest.lastname,
            old_room.number if old_room else "N/A",
            new_room.number,
            guest.pms_id,  # pyright: ignore
        )

        # Room state first: publishing hits the channel layer and card dispatch enqueues
        # Celery tasks, so either can raise. Doing them before the state recompute would
        # leave the guest moved but both rooms stuck in their pre-move state.
        new_room.save(update_fields=["state"])
        old_room.refresh_from_db()
        old_room.save(update_fields=["state"])

        # old_room_id lets subscribers of the room being left refresh too
        publish_guest_changes(guest, old_room_id=old_room.id if old_room else None)
        move_guest_cards(guest, old_guest_context, get_guest_access_context(guest), source=Guest.SOURCE.MEWS)
    except Exception:
        logger.exception("✗ Failed to move guest")
        raise


ROUTES = {
    "checkin": handle_checkin,
    "checkout": handle_checkout,
    "reservation": handle_reservation,
    "canceled": handle_canceled,
}
