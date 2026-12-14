import argparse
import csv
import hashlib
import json
import logging
import os
import sys
import time
import uuid

from datetime import datetime
from statistics import median
from urllib.parse import quote

import httpx


BASE_URL = os.getenv(
    "EXAM_SCHEDULER_URL",
    "http://127.0.0.1:8001"
).rstrip("/")

LOG = logging.getLogger("exams_client")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "time": datetime.fromtimestamp(
                record.created
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": "exams_client",
            "request_id": getattr(record, "request_id", "-"),
            "message": record.getMessage()
        }

        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry, ensure_ascii=False)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
LOG.addHandler(handler)
LOG.setLevel(logging.INFO)
LOG.propagate = False


def log_result(message, rid, **fields):
    LOG.info(
        message,
        extra={
            "request_id": rid,
            "fields": fields
        }
    )


def new_request_id():
    return uuid.uuid4().hex[:12]


def make_key(exam_id, body):
    return f"exam-{exam_id}"
def request(method, path, **kwargs):
    rid = new_request_id()

    headers = kwargs.pop("headers", {})
    headers["X-Request-ID"] = rid

    start = time.perf_counter()

    try:
        response = httpx.request(
            method,
            f"{BASE_URL}{path}",
            headers=headers,
            timeout=10,
            **kwargs
        )

        elapsed = round(
            (time.perf_counter() - start) * 1000,
            1
        )

        return response, rid, elapsed

    except httpx.RequestError as exc:
        elapsed = round(
            (time.perf_counter() - start) * 1000,
            1
        )

        log_result(
            "request failed",
            rid,
            path=path,
            duration_ms=elapsed,
            error=str(exc)
        )

        return None, rid, elapsed


def print_response(response, rid, elapsed):
    if response is None:
        print(
            f"Request ID: {rid} | Result: unknown "
            f"(no response received) | Time: {elapsed} ms"
        )
        return

    try:
        data = response.json()
    except ValueError:
        data = response.text

    print(
        f"Request ID: {rid} | "
        f"Status: {response.status_code} | "
        f"Time: {elapsed} ms"
    )

    if response.is_success:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return

    if isinstance(data, dict):
        error = data.get("error", data)
        details = error.get("details", []) if isinstance(error, dict) else []

        if details:
            print("Validation problems:")
            for item in details:
                print(
                    f"- {item.get('field', 'unknown')}: "
                    f"{item.get('problem', 'unknown problem')}"
                )
        else:
            print(f"Problem: {error}")

    else:
        print(f"Problem: {data}")


def rooms_command():
    response, rid, elapsed = request("GET", "/rooms")
    print_response(response, rid, elapsed)


def schedule_exam(body, key=None):
    if key is None:
        key = make_key(body["id"], body)

    # Retry POST only when an idempotency key is available.
    headers = {"Idempotency-Key": key}

    response, rid, elapsed = request(
        "POST",
        "/exams",
        json=body,
        headers=headers
    )

    if response is None or response.status_code >= 500:
        print("First attempt did not give a final answer; retrying...")

        response, rid, elapsed = request(
            "POST",
            "/exams",
            json=body,
            headers=headers
        )

    print_response(response, rid, elapsed)

    return response, elapsed


def schedule_command(args):
    body = {
        "id": args.id,
        "course_code": args.course_code,
        "day": args.day,
        "start_hour": args.start_hour,
        "end_hour": args.end_hour,
        "students": args.students
    }

    schedule_exam(body)


def show_command(args):
    response, rid, elapsed = request(
        "GET",
        f"/exams/{quote(args.id, safe='')}"
    )

    print_response(response, rid, elapsed)


def batch_command(args):
    counts = {
        "new": 0,
        "replayed": 0,
        "rejected": 0,
        "unknown": 0
    }

    times = []

    with open(
        args.file,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as file:
        reader = csv.DictReader(file)

        required = {
            "id",
            "course_code",
            "day",
            "start_hour",
            "end_hour",
            "students"
        }

        if not required.issubset(set(reader.fieldnames or [])):
            print("CSV is missing required columns:")
            print(", ".join(sorted(required)))
            return

        for row in reader:
            try:
                body = {
                    "id": row["id"].strip(),
                    "course_code": row["course_code"].strip(),
                    "day": row["day"].strip(),
                    "start_hour": int(row["start_hour"]),
                    "end_hour": int(row["end_hour"]),
                    "students": int(row["students"])
                }

            except (ValueError, TypeError) as exc:
                print(
                    f"Invalid CSV row {reader.line_num}: {exc}"
                )
                counts["rejected"] += 1
                continue

            key = make_key(body["id"], body)

            print(f"\nScheduling exam {body['id']}")

            response, elapsed = schedule_exam(body, key)
            times.append(elapsed)

            if response is None:
                counts["unknown"] += 1

            elif response.status_code in (200, 201):
                if response.headers.get("X-Idempotency-Replay") == "true":
                    counts["replayed"] += 1
                else:
                    counts["new"] += 1

            else:
                counts["rejected"] += 1

    print("\nBatch summary")
    print("--------------------")

    for name, count in counts.items():
        print(f"{name}: {count}")

    if times:
        ordered = sorted(times)

        p50 = median(ordered)
        p95 = ordered[
            min(
                len(ordered) - 1,
                int(0.95 * len(ordered))
            )
        ]

        print(f"Client p50: {p50:.1f} ms")
        print(f"Client p95: {p95:.1f} ms")


def main():
    parser = argparse.ArgumentParser(
        description="Safe Exams Office Client"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True
    )

    subparsers.add_parser("rooms")

    schedule_parser = subparsers.add_parser("schedule")
    schedule_parser.add_argument("--id", required=True)
    schedule_parser.add_argument("--course-code", required=True)
    schedule_parser.add_argument("--day", required=True)
    schedule_parser.add_argument("--start-hour", type=int, required=True)
    schedule_parser.add_argument("--end-hour", type=int, required=True)
    schedule_parser.add_argument("--students", type=int, required=True)

    show_parser = subparsers.add_parser("show")
    show_parser.add_argument("--id", required=True)

    batch_parser = subparsers.add_parser("schedule-batch")
    batch_parser.add_argument("--file", required=True)

    args = parser.parse_args()

    if args.command == "rooms":
        rooms_command()

    elif args.command == "schedule":
        schedule_command(args)

    elif args.command == "show":
        show_command(args)

    elif args.command == "schedule-batch":
        batch_command(args)


if __name__ == "__main__":
    main()