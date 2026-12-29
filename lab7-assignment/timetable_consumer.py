import time
import os
import json
import pika
from pathlib import Path

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "localhost")

EXCHANGE_NAME = "exam_events"
QUEUE_NAME = "timetable_queue"

DLX_EXCHANGE = "exam_events_dlx"
DLQ_NAME = "timetable_dlq"

RETRY_QUEUE = "timetable_retry_queue"

TIMETABLE_FILE = Path("timetable.json")


def setup_queues(channel):
    # Main event exchange
    channel.exchange_declare(
        exchange=EXCHANGE_NAME,
        exchange_type="topic",
        durable=True
    )

    # Dead Letter Exchange
    channel.exchange_declare(
        exchange=DLX_EXCHANGE,
        exchange_type="direct",
        durable=True
    )

    # Dead Letter Queue
    channel.queue_declare(
        queue=DLQ_NAME,
        durable=True
    )

    channel.queue_bind(
        exchange=DLX_EXCHANGE,
        queue=DLQ_NAME,
        routing_key="timetable.dlq"
    )

    # Main timetable queue
    channel.queue_declare(
        queue=QUEUE_NAME,
        durable=True,
        arguments={
            "x-dead-letter-exchange": DLX_EXCHANGE,
            "x-dead-letter-routing-key": "timetable.dlq"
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
    routing_key="timetable.retry"
)

    # Retry queue
    channel.queue_declare(
        queue=RETRY_QUEUE,
        durable=True,
        arguments={
            "x-dead-letter-exchange": EXCHANGE_NAME,
            "x-dead-letter-routing-key": "timetable.retry"
        }
    )


def load_timetable():
    if not TIMETABLE_FILE.exists():
        return {
            "processed_message_ids": [],
            "exams_by_day": {}
        }

    with TIMETABLE_FILE.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Timetable file must contain a JSON object")

    data.setdefault("processed_message_ids", [])
    data.setdefault("exams_by_day", {})

    return data


def save_timetable(data):
    temporary_file = TIMETABLE_FILE.with_suffix(".tmp")

    with temporary_file.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)

    temporary_file.replace(TIMETABLE_FILE)


def update_timetable(event):
    message_id = event["message_id"]

    data = load_timetable()

    # Prevent duplicate exam entries
    if message_id in data["processed_message_ids"]:
        print(f"Duplicate event skipped: {message_id}")
        return

    day = event["day"]

    exam = {
        "message_id": message_id,
        "exam_id": event.get("exam_id"),
        "course_code": event["course_code"],
        "start_hour": event["start_hour"],
        "end_hour": event["end_hour"],
        "room_id": event.get("room_id")
    }

    if day not in data["exams_by_day"]:
        data["exams_by_day"][day] = []

    data["exams_by_day"][day].append(exam)
    data["processed_message_ids"].append(message_id)

    save_timetable(data)

    print(f"Timetable updated for event: {message_id}")


def send_to_dlq(channel, method, body):
    channel.basic_publish(
        exchange=DLX_EXCHANGE,
        routing_key="timetable.dlq",
        body=body,
        properties=pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json"
        )
    )

    channel.basic_ack(delivery_tag=method.delivery_tag)

    print("Message moved to Timetable Dead Letter Queue")


def process_message(channel, method, properties, body):
    try:
        event = json.loads(body)

        required_fields = [
            "message_id",
            "course_code",
            "day",
            "start_hour",
            "end_hour"
        ]

        if not isinstance(event, dict):
            raise ValueError("Event must be a JSON object")

        if not all(field in event for field in required_fields):
            raise ValueError("Missing required event fields")

    except (json.JSONDecodeError, ValueError, TypeError) as error:
        print(f"Invalid message: {error}")
        send_to_dlq(channel, method, body)
        return

    headers = properties.headers or {}
    retry_count = int(headers.get("x-retry-count", 0))

    try:
        update_timetable(event)

        # Acknowledge after successful update
        channel.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as error:
        print(f"Timetable update failed: {error}")

        if retry_count >= 2:
            send_to_dlq(channel, method, body)
            return

        new_headers = dict(headers)
        new_headers["x-retry-count"] = retry_count + 1

        delay = 1000 * (2 ** retry_count)

        # Send message to retry queue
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
            f"Retry {retry_count + 1} scheduled "
            f"after {delay} ms"
        )


def main():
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

    print("Timetable Consumer is waiting for exam events...")

    channel.basic_consume(
        queue=QUEUE_NAME,
        on_message_callback=process_message,
        auto_ack=False
    )

    try:
        channel.start_consuming()
    except KeyboardInterrupt:
        print("Timetable Consumer stopped.")
        channel.stop_consuming()
    finally:
        if connection.is_open:
            connection.close()


if __name__ == "__main__":
    main()



