# Lab 4 - Making the Exam Scheduler Observable

## Project Overview
This lab improves the Exam Scheduler by adding input validation, structured JSON logging, request IDs, and retry handling.

## How to Run

Install dependencies:

pip install fastapi uvicorn httpx pydantic

Start Room Booking Service in the first terminal:

$env:ROOM_SERVICE_FAIL_RATE="0.3"
python -m uvicorn room_service:app --port 8002

Start Scheduler in a second terminal:

python -m uvicorn scheduler:app --port 8001

Run the load test:

python load_test.py

## HTTP Status Codes

| Status | Meaning | Office Action |
|---|---|---|
| 201 | Exam scheduled | Confirm booking |
| 409 | Booking conflict | Choose another room or time |
| 422 | Invalid input | Correct the submitted data |
| 502 | Upstream service failed after retries | Contact technical support |
| 503 | Service unavailable | Retry later |
| 504 | Service timeout | Retry later |

## Load Test Results

- Total requests: 50
- Successful (201): 49
- Conflict (409): 1
- P50: 76.62 ms
- P95: 107.4 ms
- Failure rate configured: 0.3

## Retry Analysis

The saved results do not contain retry history, so the exact number of requests that succeeded after a retry and a complete retry trail could not be verified.

## Request ID and Traceability

Each request receives a unique request ID. The Scheduler forwards the same ID to the Room Booking Service, including during retries.

Both services include the request ID in JSON logs. This helps trace requests across services and investigate errors.

## Project Files

- scheduler.py
- room_service.py
- observability.py
- load_test.py
- load_test_results.json
- README.md
