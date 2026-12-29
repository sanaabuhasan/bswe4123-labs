import time
import os
import json
import random
import pika
from pathlib import Path
from functools import partial

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "localhost")

EXCHANGE_NAME = "exam_events"
QUEUE_NAME = "notifier_queue"

DLX_EXCHANGE = "exam_events_dlx"
DLQ_NAME = "notifier_dlq"

RETRY_QUEUE = "notifier_retry_queue"

OUTBOX_FILE = Path("notifier_outbox.txt")


def setup_queues(channel):
    channel.exchange_declare(
        exchange=EXCHANGE_NAME,
        exchange_type="topic",
        durable=True
    )

    channel.exchange_declare(
        exchange=DLX_EXCHANGE,
        exchange_type="direct",
        durable=True
    )

    channel.queue_declare(
        queue=DLQ_NAME,
        durable=True
    )

    channel.queue_bind(
        exchange=DLX_EXCHANGE,
        queue=DLQ_NAME,
        routing_key="notifier.dlq"
    )

    channel.queue_declare(
        queue=QUEUE_NAME,
        durable=True,
        arguments={
            "x-dead-letter-exchange": DLX_EXCHANGE,
            "x-dead-letter-routing-key": "notifier.dlq"
        }
    )

    channel.queue_bind(
        exchange=EXCHANGE_NAME,
        queue=QUEUE_NAME,
        routing_key="exam.scheduled"
    )

    channel.queue_bind(
        exchange=EXCHANGE_NAME,
        queue=QUEUE_NAME,
        routing_key="notifier.retry"
    )

    channel.queue_declare(
        queue=RETRY_QUEUE,
        durable=True,
        arguments={
            "x-dead-letter-exchange": EXCHANGE_NAME,
            "x-dead-letter-routing-key": "notifier.retry"
        }
    )


def already_processed(message_id):
    if not OUTBOX_FILE.exists():
        return False

    with OUTBOX_FILE.open("r", encoding="utf-8") as file:
        for line in file:
            try:
                email = json.loads(line)

                if email.get("message_id") == message_id:
                    return True

            except json.JSONDecodeError:
                continue

    return False


def save_emails(event, worker_id):
    message_id = event["message_id"]

    if already_processed(message_id):
        print(f"{worker_id}: Duplicate event skipped: {message_id}")
        return

    students_count = event["students"]

    if type(students_count) is not int or students_count <= 0:
        raise ValueError("Students must be a positive number")

    students = [
        f"Student-{i}"
        for i in range(1, students_count + 1)
    ]

    emails = []

    for student in students:
        emails.append({
            "message_id": message_id,
            "worker_id": worker_id,
            "student": student,
            "subject": "Exam Scheduled",
            "message": (
                f"Your exam for {event['course_code']} "
                f"is scheduled on {event['day']} "
                f"from {event['start_hour']} "
                f"to {event['end_hour']}."
            )
        })

    with OUTBOX_FILE.open("a", encoding="utf-8") as file:
        for email in emails:
            file.write(json.dumps(email) + "\n")

    print(f"{worker_id} saved emails for event: {message_id}")


def send_to_dlq(channel, method, properties, body):
    channel.basic_publish(
        exchange=DLX_EXCHANGE,
        routing_key="notifier.dlq",
        body=body,
        properties=pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json"
        )
    )

    channel.basic_ack(delivery_tag=method.delivery_tag)

    print("Message moved to Dead Letter Queue")


def process_message(channel, method, properties, body, worker_id):
    try:
        event = json.loads(body)

        required_fields = [
            "message_id",
            "course_code",
            "day",
            "start_hour",
            "end_hour",
            "students"
        ]

        if not isinstance(event, dict):
            raise ValueError("Event must be a JSON object")

        if not all(field in event for field in required_fields):
            raise ValueError("Missing required event fields")

        if (
            type(event["students"]) is not int
            or event["students"] <= 0
        ):
            raise ValueError("Students must be a positive number")

    except (json.JSONDecodeError, ValueError, TypeError) as error:
        print(f"{worker_id}: Invalid message: {error}")
        send_to_dlq(channel, method, properties, body)
        return

    headers = properties.headers or {}
    retry_count = int(headers.get("x-retry-count", 0))

    try:
        # Simulate temporary failures (30%)
        if random.random() < 0.30:
            raise RuntimeError("Simulated temporary email failure")

        save_emails(event, worker_id)

        channel.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as error:
        print(f"{worker_id}: Processing failed: {error}")

        if retry_count >= 2:
            send_to_dlq(channel, method, properties, body)
            return

        new_headers = dict(headers)
        new_headers["x-retry-count"] = retry_count + 1

        delay = 1000 * (2 ** retry_count)

        channel.basic_publish(
            exchange="",
            routing_key=RETRY_QUEUE,
            body=body,
            properties=pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
                headers=new_headers,
                expiration=str(delay)
            )
        )

        channel.basic_ack(delivery_tag=method.delivery_tag)

        print(
            f"{worker_id}: Retry {retry_count + 1} scheduled "
            f"after {delay} ms"
        )


def main():
    worker_id = os.getenv("WORKER_ID", "Worker-Unknown").strip()
    if not worker_id:
        worker_id = "Worker-Unknown"

    delay = 1
    while True:
        try:
            connection = pika.BlockingConnection(
                pika.ConnectionParameters(
                host=RABBITMQ_HOST,
                credentials=pika.PlainCredentials(
                    os.getenv("RABBITMQ_USER", "student"),
                    os.getenv("RABBITMQ_PASS", "student123")
                ),
                    heartbeat=30
                )
            )
            break
        except pika.exceptions.AMQPConnectionError:
            print(f"RabbitMQ unavailable. Retrying in {delay} seconds...")
            time.sleep(delay)
            delay = min(delay * 2, 30)

    channel = connection.channel()

    setup_queues(channel)

    channel.basic_qos(prefetch_count=1)

    print(f"{worker_id} is waiting for exam events...")

    callback = partial(
        process_message,
        worker_id=worker_id
    )

    channel.basic_consume(
        queue=QUEUE_NAME,
        on_message_callback=callback,
        auto_ack=False
    )

    try:
        channel.start_consuming()

    except KeyboardInterrupt:
        print(f"{worker_id} stopped.")
        channel.stop_consuming()

    finally:
        if connection.is_open:
            connection.close()


if __name__ == "__main__":
    main()





