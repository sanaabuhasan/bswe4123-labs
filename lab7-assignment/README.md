# Lab 7 – Docker and Container Orchestration

## Project Overview

This project implements a containerized, event-driven exam scheduling system using Python, FastAPI, Docker Compose, and RabbitMQ.

The system consists of:
- Room Booking Service
- Exam Scheduler
- RabbitMQ
- Notifier Consumers
- Timetable Consumer

When an exam is successfully scheduled, the Exam Scheduler publishes an event to RabbitMQ. The consumers process these events independently.

## Technologies Used

- Python 3.12
- FastAPI
- RabbitMQ
- Pika
- Docker
- Docker Compose
- HTTPX

## Project Structure

- Dockerfile
- .dockerignore
- compose.yaml
- .env
- requirements.txt
- room_service.py
- scheduler.py
- notifier.py
- timetable_consumer.py
- messaging.py
- exams.py
- exams.csv

## How to Run

Make sure Docker Desktop is running.

Start all services with three Notifier replicas and one Room Booking Service replica:

powershell
docker compose -f compose.yaml up -d --scale notifier=3 --scale room-service=1


Check the running containers:

powershell
docker compose -f compose.yaml ps


Exam Scheduler:
http://localhost:8001

RabbitMQ Management UI:
http://localhost:15672

Credentials are configured in the .env file.

## Docker Implementation

- Used Python 3.12 slim as the base image.
- Installed dependencies in a separate Docker layer to reuse the dependency cache when application code changes.
- Used .dockerignore to exclude unnecessary files from the build context.
- Created a non-root appuser and ran the application containers using this user.
- Configured environment variables through the .env file.
- Published only the Exam Scheduler port (8001) and RabbitMQ Management port (15672).
- Internal services communicate using Docker Compose service names.

## Health Checks and Service Dependencies

Both Room Booking Service and Exam Scheduler provide:

- /health/live
- /health/ready

Docker Compose health checks monitor the services.

Exam Scheduler starts after Room Booking Service and RabbitMQ become healthy.

Consumers use retry logic with increasing delays to wait for RabbitMQ availability.

## Reliability and Recovery Testing

Room Booking Service was intentionally stopped.

- Exam Scheduler readiness returned HTTP 503 while Room Booking Service was unavailable.
- After Room Booking Service was restarted, Exam Scheduler readiness returned ready.

This verifies service dependency detection and recovery.

## Scaling Tests

### Notifier Scaling

The Notifier service was scaled to three replicas:

powershell
docker compose -f compose.yaml up -d --scale notifier=3


All three replicas started successfully and processed messages from the shared RabbitMQ queue.

Logs confirmed that notifier-1, notifier-2, and notifier-3 processed events. Temporary processing failures triggered retry attempts, and messages were successfully processed afterward.

### Room Booking Service Scaling

The Room Booking Service was tested with three replicas.

Docker Compose successfully started all three containers and their health checks passed.

However, the service currently stores rooms and bookings in memory. Each replica therefore has separate data, so the service is not safe for horizontal scaling.

To support reliable scaling, the service needs a shared database, stateless application instances, and transaction-safe booking operations.

The final configuration was restored to one Room Booking Service replica.

## Batch Scheduling Test

A batch of 30 exams (EX101–EX130) was submitted using:

powershell
python .\exams.py schedule-batch --file .\exams.csv


Results:

- New exams: 15
- Replayed: 0
- Rejected: 15
- Unknown: 0
- Client p50 latency: 58.2 ms
- Client p95 latency: 98.7 ms

The first 15 exams were successfully scheduled. The remaining 15 were rejected because no available room had sufficient capacity.

## Final Container Status

The final Docker Compose configuration contains:

- 1 Exam Scheduler
- 1 Room Booking Service
- 1 RabbitMQ
- 3 Notifier replicas
- 1 Timetable Consumer

The Exam Scheduler, Room Booking Service, and RabbitMQ health checks reported healthy status.

## Conclusion

The project demonstrates containerization, Docker Compose orchestration, dependency management, health checks, service recovery, and horizontal scaling of message consumers.

Notifier successfully ran with three replicas and shared message processing through RabbitMQ.

The Room Booking Service can start with three replicas, but reliable horizontal scaling requires shared persistent storage and safe concurrent booking operations.
## Docker Image Size and Rebuild Time

The application images were inspected using docker image ls.

- Exam Scheduler image: 57.2 MB content size.
- Notifier image: 57.2 MB content size.
- Room Booking Service image: 57.2 MB content size.
- Timetable Consumer image: 57.2 MB content size.

The disk usage reported for each application image was 241 MB.

A comment was added to messaging.py to test Docker layer caching.

The Docker Compose rebuild completed successfully in 14.13 seconds.

The dependency installation layer was reused from cache because requirements.txt had not changed.

