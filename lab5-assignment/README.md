# Lab Assignment 5 - A Safe Client for the Exams Office

## Project Description
A command-line client for managing exams, scheduling rooms, and safely retrying requests using Idempotency-Key.

## Requirements
- List available rooms.
- Schedule exams and show exam details.
- Schedule exams in batches from a CSV file.
- Use an idempotency key for safe retries.
- Return validation errors and handle unknown responses.
- Log requests in JSON format with request IDs and durations.

## How to Run

### 1. Start Room Booking Service
powershell
$env:ROOM_SERVICE_FAIL_RATE="0"
uvicorn room_service:app --host 127.0.0.1 --port 8002


### 2. Start Exam Scheduler
powershell
$env:ROOM_SERVICE_URL="http://127.0.0.1:8002"
uvicorn scheduler:app --host 127.0.0.1 --port 8001


### 3. Client Commands
powershell
python exams.py rooms
python exams.py schedule --id EX101 --course-code CS101 --day 2027-01-10 --start-hour 8 --end-hour 10 --students 60
python exams.py show --id EX101
python exams.py schedule-batch --file exams.csv


## Batch Test Results

### First Half
- New: 15
- Replayed: 0
- Rejected: 0
- Unknown: 0

### Full CSV After First Half
- New: 15
- Replayed: 15
- Rejected: 0
- Unknown: 0

### Full CSV Rerun
- New: 0
- Replayed: 30
- Rejected: 0
- Unknown: 0

No duplicate bookings were created.

## Performance Results

| Component | Requests | p50 | p95 |
|---|---:|---:|---:|
| Client (full CSV rerun) | 30 | 25.1 ms | 37.2 ms |
| Exam Scheduler | 90 | 27.5 ms | 91.8 ms |
| Room Booking Service | 30 | 3.3 ms | 4.3 ms |

Scheduler measurements include all recorded exam requests. Room Booking measurements include recorded booking requests.

## Lost First Reply Test

Exam Scheduler was started with DROP_FIRST_REPLY=1.

Exam EX999 was scheduled. The first response was intentionally lost. The client retried using the same idempotency key.

The retry returned HTTP 200 with booking ID EXAM-EX999. A subsequent show command returned the same booking, confirming that no duplicate booking was created.

## Logging
Services write JSON logs containing timestamps, service names, request IDs, status codes, and request durations.

Log files are generated locally and should not be committed.
