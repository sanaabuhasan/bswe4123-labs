import time
import httpx
import statistics
import json
from datetime import date, timedelta, datetime

SCHEDULER_URL = "http://127.0.0.1:8001"
TOTAL_REQUESTS = 50

results = []

# Generate a unique ID for each test run
run_id = datetime.now().strftime("%Y%m%d%H%M%S")

print("Starting load test...")

with httpx.Client(timeout=30) as client:

    for i in range(1, TOTAL_REQUESTS + 1):

        exam = {
            "id": f"EX{run_id}{i:03d}",
            "course_code": "BSWE4123",
            "day": (date.today() + timedelta(days=i)).isoformat(),
            "start_hour": 12,
            "end_hour": 14,
            "students": 18
        }

        start = time.perf_counter()

        try:
            response = client.post(
                f"{SCHEDULER_URL}/exams",
                json=exam
            )

            duration = (
                time.perf_counter() - start
            ) * 1000

            rid = response.headers.get(
                "X-Request-ID", "unknown"
            )

            result = {
                "request": i,
                "request_id": rid,
                "status": response.status_code,
                "duration_ms": round(duration, 2)
            }

            results.append(result)
            print(json.dumps(result))

        except httpx.RequestError as error:
            print(f"Request {i} failed: {error}")

times = [item["duration_ms"] for item in results]

if times:
    sorted_times = sorted(times)

    p50 = statistics.median(sorted_times)

    p95 = sorted_times[
        max(0, int(0.95 * len(sorted_times)) - 1)
    ]

    success = sum(
        1 for item in results
        if item["status"] == 201
    )

    print("\n--- LOAD TEST RESULTS ---")
    print("Total responses:", len(results))
    print("Successful requests:", success)
    print("Failed requests:", len(results) - success)
    print("p50:", round(p50, 2), "ms")
    print("p95:", round(p95, 2), "ms")

    with open("load_test_results.json", "w") as file:
        json.dump(results, file, indent=4)

    print("Results saved to load_test_results.json")