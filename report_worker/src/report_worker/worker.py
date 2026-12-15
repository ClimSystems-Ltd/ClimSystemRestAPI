"""One execution of the report job: take one message, build its reports, exit.

The Container Apps Job starts an execution for each message on the queue
(azure-queue scale rule). The execution:

1. receives a message and hides it for VISIBILITY_TIMEOUT_SECONDS;
2. skips it if the job already succeeded (a redelivered message);
3. marks the job running, fetches climate data, writes one PDF per site and
   the summary PDFs, then the Word (.docx) versions, zips them to
   {user_id}/{job_id}/reports.zip;
4. marks the job succeeded and deletes the message.

On an error the message is made visible again after RETRY_DELAY_SECONDS; after
MAX_ATTEMPTS deliveries the job is marked failed and the message moves to the
poison queue.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from report_worker.climate_data import get_climate_data
from report_worker.config import WorkerSettings
from report_worker.engine import GENERATORS
from report_worker.storage import Storage, utcnow

logger = logging.getLogger(__name__)

OUTPUT_BLOB = "reports.zip"
_ID = re.compile(r"^[0-9a-f]{32}$")
_USER = re.compile(r"^[A-Za-z0-9._@\-]{1,128}$")


class InvalidJob(ValueError):
    pass


def parse_job(content: str) -> dict[str, Any]:
    try:
        job = json.loads(content)
    except json.JSONDecodeError as exc:
        raise InvalidJob(f"message is not JSON: {exc}") from exc
    if not isinstance(job, dict):
        raise InvalidJob("message is not a JSON object")
    if not _ID.match(str(job.get("job_id", ""))):
        raise InvalidJob("bad job_id")
    if not _USER.match(str(job.get("user_id", ""))):
        raise InvalidJob("bad user_id")
    if job.get("report_type") not in GENERATORS:
        raise InvalidJob(f"unknown report_type {job.get('report_type')!r}")
    if not isinstance(job.get("sites"), list) or not job["sites"]:
        raise InvalidJob("no sites")
    return job


class StatusWriter:
    def __init__(self, storage: Storage, job: dict[str, Any]) -> None:
        self.storage = storage
        self.name = f"{job['user_id']}/{job['job_id']}/status.json"
        self.record = storage.get_json(self.name) or {
            "job_id": job["job_id"],
            "user_id": job["user_id"],
            "report_type": job["report_type"],
            "status": "queued",
            "progress": {"done": 0, "total": len(job["sites"])},
            "created_at": job.get("created_at") or utcnow(),
            "files": [],
        }

    def update(self, **fields: Any) -> None:
        self.record.update(fields)
        self.record["updated_at"] = utcnow()
        self.storage.put_json(self.name, self.record)


def build_zip(files: list[Path], target: Path) -> Path:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    return target


def process_job(job: dict[str, Any], storage: Storage, settings: WorkerSettings, attempt: int) -> None:
    status = StatusWriter(storage, job)
    total = len(job["sites"])
    status.update(
        status="running",
        attempts=attempt,
        started_at=status.record.get("started_at") or utcnow(),
        progress={"done": 0, "total": total},
        error=None,
    )

    generator = GENERATORS[job["report_type"]]
    options = job.get("options", {})
    climate = get_climate_data(
        settings,
        job["sites"],
        options.get("ssp", [126, 245, 585]),
        options.get("years", [2005, 2030, 2050, 2070]),
        generator.required_variables(job),
    )

    Path(settings.work_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{job['job_id']}-", dir=settings.work_dir))
    try:
        files = generator.generate(
            job,
            climate,
            work / "out",
            settings,
            on_site_done=lambda done: status.update(progress={"done": done, "total": total}),
        )
        archive = build_zip(files, work / OUTPUT_BLOB)
        storage.upload_file(f"{job['user_id']}/{job['job_id']}/{OUTPUT_BLOB}", archive, "application/zip")
        status.update(
            status="succeeded",
            finished_at=utcnow(),
            output_blob=OUTPUT_BLOB,
            files=[f.name for f in files],
            progress={"done": total, "total": total},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_once(settings: WorkerSettings, storage: Storage | None = None) -> int:
    """Process at most one message. Returns the process exit code."""
    storage = storage or Storage(settings)
    message = storage.receive()
    if message is None:
        logger.info("Queue is empty; nothing to do")
        return 0

    attempt = int(getattr(message, "dequeue_count", 1) or 1)
    try:
        job = parse_job(message.content)
    except InvalidJob as exc:
        logger.error("Invalid message %s: %s; moving it to the poison queue", message.id, exc)
        storage.to_poison(message)
        return 0

    status = StatusWriter(storage, job)
    if status.record.get("status") == "succeeded":
        logger.info("Job %s already succeeded; dropping the redelivered message", job["job_id"])
        storage.delete(message)
        return 0

    if attempt > settings.max_attempts:
        status.update(status="failed", finished_at=utcnow(), error=status.record.get("error") or "Too many attempts")
        storage.to_poison(message)
        return 0

    logger.info("Job %s: %s, %d sites, attempt %d", job["job_id"], job["report_type"], len(job["sites"]), attempt)
    try:
        process_job(job, storage, settings, attempt)
    except Exception as exc:
        logger.exception("Job %s failed on attempt %d", job["job_id"], attempt)
        final = attempt >= settings.max_attempts
        status = StatusWriter(storage, job)
        status.update(
            status="failed" if final else "queued",
            error=f"{type(exc).__name__}: {exc}"[:500],
            finished_at=utcnow() if final else None,
        )
        if final:
            storage.to_poison(message)
        else:
            storage.retry_later(message)
        return 1

    storage.delete(message)
    logger.info("Job %s succeeded", job["job_id"])
    return 0
