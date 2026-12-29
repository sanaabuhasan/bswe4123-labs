import os
import json
import uuid
import pika

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "localhost")
EXCHANGE_NAME = "exam_events"


def publish_exam_scheduled(exam, result):
    connection = None

    try:
        connection = pika.BlockingConnection(
            pika.ConnectionParameters(
                host=RABBITMQ_HOST,
                credentials=pika.PlainCredentials(
                    os.getenv("RABBITMQ_USER", "student"),
                    os.getenv("RABBITMQ_PASS", "student123")
                ),
                heartbeat=30,
                blocked_connection_timeout=5
            )
        )

        channel = connection.channel()

        channel.exchange_declare(
            exchange=EXCHANGE_NAME,
            exchange_type="topic",
            durable=True
        )

        event = {
            "message_id": str(uuid.uuid4()),
            "event_type": "exam.scheduled",
            "exam_id": exam.id,
            "course_code": exam.course_code,
            "day": exam.day,
            "start_hour": exam.start_hour,
            "end_hour": exam.end_hour,
            "students": exam.students,
            "room_id": result["booked_room"]["id"],
            "booking_id": result["booking_id"]
        }

        channel.confirm_delivery()

        channel.basic_publish(
            exchange=EXCHANGE_NAME,
            routing_key="exam.scheduled",
            body=json.dumps(event),
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=event["message_id"],
                content_type="application/json"
            ),
            mandatory=True
        )

        print(f"Event published: {event['message_id']}")

        return event["message_id"]

    finally:
        if connection and connection.is_open:
            connection.close()



# Docker rebuild cache test
