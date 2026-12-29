import os
import re
import time
import httpx

from datetime import date
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from observability import setup, request_id
from messaging import publish_exam_scheduled

app = FastAPI(title="Exam Scheduler Service")

ROOM_SERVICE_URL = os.getenv(
    "ROOM_SERVICE_URL", "http://room-service:8002"
).rstrip("/")

ROOM_SERVICE_TIMEOUT = float(
    os.getenv("ROOM_SERVICE_TIMEOUT", "2")
)

ROOM_SERVICE_MAX_RETRIES = int(
    os.getenv("ROOM_SERVICE_MAX_RETRIES", "3")
)

log = setup(app, "exam_scheduler")


@app.get("/health/live")
def health_live():
    return {"status": "alive"}


@app.get("/health/ready")
async def health_ready():
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            response = await client.get(f"{ROOM_SERVICE_URL}/rooms")
            response.raise_for_status()
        return {"status": "ready"}
    except Exception:
        raise HTTPException(status_code=503, detail="Room service unavailable")

scheduled_exams = {}
idempotency_records = {}
dropped_reply_keys = set()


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


def handle_upstream_error(exc):
    if isinstance(exc, UpstreamTimeout):
        raise HTTPException(
            status_code=504,
            detail="Room Booking Service timed out"
        )

    if isinstance(exc, UpstreamUnavailable):
        raise HTTPException(
            status_code=503,
            detail="Room Booking Service is unavailable"
        )

    raise HTTPException(
        status_code=502,
        detail="Room Booking Service failed after retries"
    )


@app.middleware("http")
async def simulate_lost_first_reply(request, call_next):
    response = await call_next(request)

    if (
        os.getenv("DROP_FIRST_REPLY", "0") == "1"
        and request.method == "POST"
        and request.url.path == "/exams"
    ):
        key = request.headers.get("Idempotency-Key")

        if key and key not in dropped_reply_keys:
            dropped_reply_keys.add(key)

            log.warning(
                "simulated lost first reply",
                extra={"fields": {"idempotency_key": key}}
            )

            return JSONResponse(
                status_code=504,
                content={"detail": "Simulated lost first reply"}
            )

    return response


@app.get("/config")
def get_config():
    return {
        "room_service_url": ROOM_SERVICE_URL,
        "timeout": ROOM_SERVICE_TIMEOUT,
        "max_retries": ROOM_SERVICE_MAX_RETRIES
    }


@app.get("/rooms")
def get_rooms():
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

        return response.json()

    except (UpstreamTimeout, UpstreamUnavailable, UpstreamError) as exc:
        handle_upstream_error(exc)


@app.get("/exams/{exam_id}")
def get_exam(exam_id: str):
    if exam_id not in scheduled_exams:
        raise HTTPException(
            status_code=404,
            detail="Exam not found"
        )

    return scheduled_exams[exam_id]["result"]


@app.post("/exams", status_code=201)
def create_exam(
    exam: Exam,
    idempotency_key: str = Header(
        default=None,
        alias="Idempotency-Key"
    )
):
    if not idempotency_key:
        raise HTTPException(
            status_code=400,
            detail="Idempotency-Key header is required"
        )

    body = exam.model_dump()

    if idempotency_key in idempotency_records:
        saved = idempotency_records[idempotency_key]

        if saved["body"] != body:
            raise HTTPException(
                status_code=422,
                detail="Idempotency key was already used with a different request body"
            )

        log.info(
            "idempotency replay",
            extra={
                "fields": {
                    "exam_id": exam.id,
                    "idempotency_key": idempotency_key
                }
            }
        )

        return JSONResponse(
            status_code=200,
            content=saved["result"],
            headers={"X-Idempotency-Replay": "true"}
        )

    if exam.id in scheduled_exams:
        if scheduled_exams[exam.id]["exam"] == exam:
            result = scheduled_exams[exam.id]["result"]

            idempotency_records[idempotency_key] = {
                "body": body,
                "result": result
            }

            return JSONResponse(
                status_code=200,
                content=result,
                headers={"X-Idempotency-Replay": "true"}
            )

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

                idempotency_records[idempotency_key] = {
                    "body": body,
                    "result": result
                }

                log.info(
                    "exam booked",
                    extra={
                        "fields": {
                            "exam_id": exam.id,
                            "room_id": room["id"],
                            "idempotency_key": idempotency_key
                        }
                    }
                )

                # Publish the event after successful booking.
                try:
                    message_id = publish_exam_scheduled(
                        exam,
                        result
                    )

                    log.info(
                        "exam event published",
                        extra={
                            "fields": {
                                "exam_id": exam.id,
                                "message_id": message_id
                            }
                        }
                    )

                except Exception as exc:
                    log.error(
                        "exam event publishing failed",
                        extra={
                            "fields": {
                                "exam_id": exam.id,
                                "error": str(exc)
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

    except (
        UpstreamTimeout,
        UpstreamUnavailable,
        UpstreamError
    ) as exc:
        handle_upstream_error(exc)


