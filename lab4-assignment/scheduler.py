import os
import re
import time
import httpx

from datetime import date
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from observability import setup, request_id

app = FastAPI(title="Exam Scheduler Service")

ROOM_SERVICE_URL = os.getenv(
    "ROOM_SERVICE_URL", "http://127.0.0.1:8002"
).rstrip("/")

ROOM_SERVICE_TIMEOUT = float(
    os.getenv("ROOM_SERVICE_TIMEOUT", "2")
)

ROOM_SERVICE_MAX_RETRIES = int(
    os.getenv("ROOM_SERVICE_MAX_RETRIES", "3")
)

log = setup(app, "exam_scheduler")

scheduled_exams = {}


class Exam(BaseModel):
    id: str
    course_code: str
    day: str
    start_hour: int = Field(ge=8, le=20)
    end_hour: int = Field(ge=8, le=20)
    students: int = Field(ge=1, le=500)

    @field_validator("id")
    @classmethod
    def valid_exam_id(cls, value):
        if not re.fullmatch(r"EX\d{3,}", value):
            raise ValueError(
                "Exam ID must follow the pattern EX followed by at least 3 digits"
            )
        return value

    @field_validator("course_code")
    @classmethod
    def valid_course_code(cls, value):
        if not re.fullmatch(r"[A-Z]{2,4}\d{3,}", value):
            raise ValueError(
                "Course code must contain uppercase letters followed by digits"
            )
        return value

    @field_validator("day")
    @classmethod
    def valid_day(cls, value):
        try:
            exam_day = date.fromisoformat(value)
        except ValueError:
            raise ValueError("Day must use YYYY-MM-DD format")

        if exam_day < date.today():
            raise ValueError("Exam day cannot be in the past")

        return value

    @model_validator(mode="after")
    def check_hours(self):
        if self.end_hour <= self.start_hour:
            raise ValueError("End hour must be after start hour")
        return self


class UpstreamTimeout(Exception):
    pass


class UpstreamUnavailable(Exception):
    pass


class UpstreamError(Exception):
    pass


def send_request(method, url, **kwargs):
    rid = request_id()

    headers = kwargs.pop("headers", {})
    headers["X-Request-ID"] = rid

    last_error = None

    for attempt in range(ROOM_SERVICE_MAX_RETRIES + 1):
        try:
            with httpx.Client(
                timeout=ROOM_SERVICE_TIMEOUT
            ) as client:
                response = client.request(
                    method,
                    url,
                    headers=headers,
                    **kwargs
                )

            if response.status_code >= 500:
                last_error = UpstreamError(
                    f"Room service returned {response.status_code}"
                )

                if attempt < ROOM_SERVICE_MAX_RETRIES:
                    delay = 0.5 * (2 ** attempt)

                    log.warning(
                        "retry",
                        extra={
                            "fields": {
                                "attempt": attempt + 1,
                                "reason": str(last_error),
                                "wait_seconds": delay
                            }
                        }
                    )

                    time.sleep(delay)
                    continue

                raise last_error

            return response

        except httpx.TimeoutException as exc:
            last_error = UpstreamTimeout(str(exc))

        except httpx.ConnectError as exc:
            last_error = UpstreamUnavailable(str(exc))

        if attempt < ROOM_SERVICE_MAX_RETRIES:
            delay = 0.5 * (2 ** attempt)

            log.warning(
                "retry",
                extra={
                    "fields": {
                        "attempt": attempt + 1,
                        "reason": str(last_error),
                        "wait_seconds": delay
                    }
                }
            )

            time.sleep(delay)

    raise last_error


@app.get("/config")
def get_config():
    return {
        "room_service_url": ROOM_SERVICE_URL,
        "timeout": ROOM_SERVICE_TIMEOUT,
        "max_retries": ROOM_SERVICE_MAX_RETRIES
    }


@app.post("/exams", status_code=201)
def create_exam(exam: Exam):

    if exam.id in scheduled_exams:
        if scheduled_exams[exam.id]["exam"] == exam:
            return scheduled_exams[exam.id]["result"]

        raise HTTPException(
            status_code=409,
            detail="Exam ID already exists"
        )

    try:
        response = send_request(
            "GET",
            f"{ROOM_SERVICE_URL}/rooms"
        )

        if response.status_code != 200:
            raise HTTPException(
                status_code=502,
                detail="Could not retrieve rooms"
            )

        rooms = response.json()

        suitable_rooms = [
            room for room in rooms
            if room["capacity"] >= exam.students
        ]

        suitable_rooms.sort(
            key=lambda room: room["capacity"]
        )

        for room in suitable_rooms:
            booking = {
                "room_id": room["id"],
                "day": exam.day,
                "start_hour": exam.start_hour,
                "end_hour": exam.end_hour,
                "purpose": f"Exam {exam.course_code}"
            }

            booking_id = f"EXAM-{exam.id}"

            booking_response = send_request(
                "PUT",
                f"{ROOM_SERVICE_URL}/bookings/{booking_id}",
                json=booking
            )

            if booking_response.status_code in (200, 201):
                result = {
                    "exam_id": exam.id,
                    "course_code": exam.course_code,
                    "booked_room": room,
                    "booking_id": booking_id,
                    "status": "booked"
                }

                scheduled_exams[exam.id] = {
                    "exam": exam,
                    "result": result
                }

                log.info(
                    "exam booked",
                    extra={
                        "fields": {
                            "exam_id": exam.id,
                            "room_id": room["id"]
                        }
                    }
                )

                return result

            if booking_response.status_code == 409:
                continue

            if booking_response.status_code >= 500:
                raise HTTPException(
                    status_code=502,
                    detail="Room Booking Service returned an error"
                )

            raise HTTPException(
                status_code=502,
                detail="Could not book room"
            )

        raise HTTPException(
            status_code=409,
            detail="No free room large enough for this exam"
        )

    except UpstreamTimeout:
        raise HTTPException(
            status_code=504,
            detail="Room Booking Service timed out"
        )

    except UpstreamUnavailable:
        raise HTTPException(
            status_code=503,
            detail="Room Booking Service is unavailable"
        )

    except UpstreamError:
        raise HTTPException(
            status_code=502,
            detail="Room Booking Service failed after retries"
        )