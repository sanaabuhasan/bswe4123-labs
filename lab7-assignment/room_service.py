import asyncio
import os
import random
from datetime import date
from typing import Dict

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from observability import setup, request_id

app = FastAPI(title="Campus Room Booking Service")

DELAY = float(os.getenv("ROOM_SERVICE_DELAY", "0"))
FAIL_RATE = float(os.getenv("ROOM_SERVICE_FAIL_RATE", "0.3"))


@app.middleware("http")
async def simulate_delay_and_failure(request, call_next):
    if request.url.path.startswith('/health/'):
        return await call_next(request)
    if DELAY > 0:
        await asyncio.sleep(DELAY)

    if random.random() < FAIL_RATE:
        raise RuntimeError("Simulated Room Booking Service failure")

    return await call_next(request)


log = setup(app, "room_booking")


@app.get("/health/live")
def health_live():
    return {"status": "alive"}


@app.get("/health/ready")
def health_ready():
    return {"status": "ready"}


class Room(BaseModel):
    id: str
    building: str
    capacity: int = Field(gt=0)


class Booking(BaseModel):
    room_id: str
    day: str
    start_hour: int = Field(ge=8, le=20)
    end_hour: int = Field(ge=8, le=20)
    purpose: str

    @field_validator("day")
    @classmethod
    def day_not_in_past(cls, value):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise ValueError("Day must use YYYY-MM-DD format")

        if parsed < date.today():
            raise ValueError("Day cannot be in the past")

        return value

    @model_validator(mode="after")
    def check_hours(self):
        if self.end_hour <= self.start_hour:
            raise ValueError("End hour must be after start hour")
        return self


rooms: Dict[str, Room] = {}
bookings: Dict[str, Booking] = {}


@app.get("/rooms")
def get_rooms():
    return list(rooms.values())


@app.post("/rooms", status_code=status.HTTP_201_CREATED)
def create_room(room: Room):
    if room.id in rooms:
        raise HTTPException(status_code=409, detail="Room already exists")

    rooms[room.id] = room
    log.info("room created", extra={"fields": {"room_id": room.id}})
    return room


@app.get("/rooms/{room_id}")
def get_room(room_id: str):
    if room_id not in rooms:
        raise HTTPException(status_code=404, detail="Room not found")

    return rooms[room_id]


@app.put("/bookings/{booking_id}")
def create_booking(booking_id: str, booking: Booking):

    if booking.room_id not in rooms:
        raise HTTPException(status_code=404, detail="Room not found")

    if booking_id in bookings:
        if bookings[booking_id] == booking:
            return bookings[booking_id]

        raise HTTPException(status_code=409, detail="Booking ID already exists")

    for existing in bookings.values():
        if (
            existing.room_id == booking.room_id
            and existing.day == booking.day
            and booking.start_hour < existing.end_hour
            and booking.end_hour > existing.start_hour
        ):
            raise HTTPException(status_code=409, detail="Booking time overlaps")

    bookings[booking_id] = booking

    log.info(
        "booking created",
        extra={"fields": {"booking_id": booking_id, "room_id": booking.room_id}}
    )

    return JSONResponse(
        status_code=201,
        content=booking.model_dump()
    )


@app.get("/bookings/{booking_id}")
def get_booking(booking_id: str):
    if booking_id not in bookings:
        raise HTTPException(status_code=404, detail="Booking not found")

    return bookings[booking_id]


@app.delete("/bookings/{booking_id}", status_code=204)
def delete_booking(booking_id: str):
    if booking_id not in bookings:
        raise HTTPException(status_code=404, detail="Booking not found")

    del bookings[booking_id]
    log.info("booking deleted", extra={"fields": {"booking_id": booking_id}})

