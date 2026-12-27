Lab 6 – Exam Events for Everyone Who Needs Them

Project Overview

This project implements an event-driven exam scheduling system using FastAPI, RabbitMQ, and Python.

After an exam is successfully scheduled, the Scheduler publishes an "exam.scheduled" event to RabbitMQ. Two independent consumers process the event:

- Notifier Service: Generates email records and saves them in "notifier_outbox.txt".
- Timetable Service: Stores scheduled exams in "timetable.json".

The system supports durable queues, message acknowledgments, retries, Dead Letter Queues (DLQ), and duplicate detection.

Technologies Used

- Python
- FastAPI
- RabbitMQ
- Pika
- PostgreSQL (if used by the existing Lab 5 services)
- JSON

How to Run

Make sure Docker Desktop is running.

1. Start RabbitMQ

docker run -d --name rabbitmq-lab6 -p 5672:5672 -p 15672:15672 rabbitmq:3-management

RabbitMQ Management UI:

"http://localhost:15672"

Username: "guest"
Password: "guest"

2. Start Room Service

In Terminal 1:

cd lab6-assignment
$env:ROOM_SERVICE_FAIL_RATE="0"
python -m uvicorn room_service:app --host 127.0.0.1 --port 8001

3. Start Exam Scheduler

In Terminal 2:

cd lab6-assignment
$env:ROOM_SERVICE_URL="http://127.0.0.1:8001"
python -m uvicorn scheduler:app --host 127.0.0.1 --port 8000

4. Start Timetable Consumer

In Terminal 3:

cd lab6-assignment
python timetable_consumer.py

5. Start Two Notifier Workers

In Terminal 4:

cd lab6-assignment
python notifier.py

Enter "Worker-1" when prompted.

In Terminal 5, run the same command and enter "Worker-2".

Both workers consume messages from the same durable queue.

6. Schedule Exams

In Terminal 6:

cd lab6-assignment
$env:EXAM_SCHEDULER_URL="http://127.0.0.1:8000"
python exams.py schedule-batch --file exams.csv

Reliability Features

- Persistent RabbitMQ exchange and durable queues.
- Persistent published messages.
- Manual acknowledgment after successful processing.
- Retry mechanism with increasing delays.
- Dead Letter Queue for invalid messages and messages that exceed the retry limit.
- Duplicate detection using "message_id".
- Timetable data is saved in JSON format.

Testing Results

Test 1: Batch of 30 Exams (EX101–EX130)

- New exams: 30
- Replayed: 0
- Rejected: 0
- Unknown: 0
- Client p50 latency: 118.2 ms
- Client p95 latency: 144.2 ms
- All 30 exams were verified in the timetable.

Four events from this batch were found in the Notifier DLQ: EX102, EX105, EX106, and EX128.

Test 2: Batch of 30 Exams (EX201–EX230)

- New exams: 30
- Replayed: 0
- Rejected: 0
- Unknown: 0
- Client p50 latency: 131.4 ms
- Client p95 latency: 182.6 ms
- Worker-1 saved 1,655 email records.
- Worker-2 saved 1,315 email records.

Total email records: 2,970.

Test 3: Worker Failure and Recovery

Worker-2 was intentionally stopped while Worker-1 continued running.

First batch (EX401–EX415), while Worker-2 was stopped:

- New exams: 15
- Replayed: 0
- Rejected: 0
- Unknown: 0

Worker-1 continued processing events and handling retries.

Worker-2 was then restarted.

Second batch (EX416–EX430), after Worker-2 restarted:

- New exams: 10
- Replayed: 0
- Rejected: 5
- Unknown: 0

The accepted exams EX416–EX425 were verified in the timetable.

For these 10 exams:

- Worker-1 processed 480 email records.
- Worker-2 processed 795 email records.
- Total: 1,275 email records.
- Duplicate student-email records: 0.

Conclusion

The tests demonstrate asynchronous event publishing, independent consumer processing, retry handling, Dead Letter Queue usage, and continued processing when one notifier worker is stopped.

The timetable and notifier output files were used to verify the processed events and generated email records.