"""Formal Generation Job State Machine for Hybrid Automation Engine V2.0 (Section XV).

Enforces strict state transitions and separates 4 fundamentally different failure modes:
1. Pre-submission failure (`FAILED`, `SELECTOR_FAILED`, `MODEL_UNAVAILABLE`, `AUTH_REQUIRED`, etc.)
   -> Nothing submitted yet; safe to retry generation from scratch.
2. Uncertain submission (`SUBMISSION_UNKNOWN`)
   -> Generate click crossed or timed out without proof; NEVER auto-reclick Generate;
      must check provider history or ask user decision (`resolve_unknown`).
3. Post-generation download failure (`DOWNLOAD_FAILED`)
   -> Output already exists on provider; retry ONLY the download (`OUTPUT_READY -> DOWNLOADING`)
      without re-generating or spending credits.
4. Media validation failure (`VALIDATING_MEDIA -> DOWNLOAD_FAILED` or `FAILED`)
   -> Downloaded file is 0-byte, HTML error page, or corrupt; never mark `COMPLETED`.
"""
from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any


class JobState(str, Enum):
    # Normal lifecycle states (19)
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    QUEUED = "QUEUED"
    OPENING_BROWSER = "OPENING_BROWSER"
    CHECKING_AUTH = "CHECKING_AUTH"
    DISCOVERING_MODELS = "DISCOVERING_MODELS"
    SELECTING_MODEL = "SELECTING_MODEL"
    CONFIGURING_SETTINGS = "CONFIGURING_SETTINGS"
    UPLOADING_REFERENCES = "UPLOADING_REFERENCES"
    ENTERING_PROMPT = "ENTERING_PROMPT"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMITTING = "SUBMITTING"
    SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
    SUBMITTED = "SUBMITTED"
    GENERATING = "GENERATING"
    OUTPUT_READY = "OUTPUT_READY"
    DOWNLOADING = "DOWNLOADING"
    VALIDATING_MEDIA = "VALIDATING_MEDIA"
    COMPLETED = "COMPLETED"

    # Exception / intervention states (13)
    PAUSED = "PAUSED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    RATE_LIMITED = "RATE_LIMITED"
    INSUFFICIENT_CREDIT = "INSUFFICIENT_CREDIT"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    SELECTOR_FAILED = "SELECTOR_FAILED"
    BROWSER_DISCONNECTED = "BROWSER_DISCONNECTED"
    NETWORK_ERROR = "NETWORK_ERROR"
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    RETRY_WAITING = "RETRY_WAITING"
    MANUAL_INTERVENTION = "MANUAL_INTERVENTION"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


PRE_SUBMIT_STATES: frozenset[str] = frozenset({
    JobState.CREATED.value,
    JobState.VALIDATING.value,
    JobState.QUEUED.value,
    JobState.OPENING_BROWSER.value,
    JobState.CHECKING_AUTH.value,
    JobState.DISCOVERING_MODELS.value,
    JobState.SELECTING_MODEL.value,
    JobState.CONFIGURING_SETTINGS.value,
    JobState.UPLOADING_REFERENCES.value,
    JobState.ENTERING_PROMPT.value,
    JobState.READY_TO_SUBMIT.value,
    JobState.RETRY_WAITING.value,
})

POST_SUBMIT_ACTIVE_STATES: frozenset[str] = frozenset({
    JobState.SUBMITTING.value,
    JobState.SUBMISSION_UNKNOWN.value,
    JobState.SUBMITTED.value,
    JobState.GENERATING.value,
    JobState.OUTPUT_READY.value,
    JobState.DOWNLOADING.value,
    JobState.VALIDATING_MEDIA.value,
})

TERMINAL_STATES: frozenset[str] = frozenset({
    JobState.COMPLETED.value,
    JobState.CANCELLED.value,
})

# Common exception/requeue exits permitted from pre-submit active steps (NEVER from SUBMITTING!)
_PRE_SUBMIT_EXITS = {
    JobState.QUEUED.value,
    JobState.PAUSED.value,
    JobState.AUTH_REQUIRED.value,
    JobState.RATE_LIMITED.value,
    JobState.INSUFFICIENT_CREDIT.value,
    JobState.MODEL_UNAVAILABLE.value,
    JobState.SELECTOR_FAILED.value,
    JobState.BROWSER_DISCONNECTED.value,
    JobState.NETWORK_ERROR.value,
    JobState.RETRY_WAITING.value,
    JobState.MANUAL_INTERVENTION.value,
    JobState.FAILED.value,
    JobState.CANCELLED.value,
}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    JobState.CREATED.value: {
        JobState.VALIDATING.value,
        JobState.QUEUED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.VALIDATING.value: {
        JobState.QUEUED.value,
        JobState.FAILED.value,
        JobState.MODEL_UNAVAILABLE.value,
        JobState.CANCELLED.value,
    },
    JobState.QUEUED.value: {
        JobState.OPENING_BROWSER.value,
        JobState.CHECKING_AUTH.value,  # Official API skips browser opening
        JobState.SUBMITTING.value,     # Official API fast path after auth/validation
        JobState.PAUSED.value,
        JobState.CANCELLED.value,
        JobState.FAILED.value,
    },
    JobState.OPENING_BROWSER.value: {
        JobState.CHECKING_AUTH.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.CHECKING_AUTH.value: {
        JobState.DISCOVERING_MODELS.value,
        JobState.SELECTING_MODEL.value,
        JobState.CONFIGURING_SETTINGS.value,
        JobState.UPLOADING_REFERENCES.value,
        JobState.ENTERING_PROMPT.value,
        JobState.READY_TO_SUBMIT.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.DISCOVERING_MODELS.value: {
        JobState.SELECTING_MODEL.value,
        JobState.CONFIGURING_SETTINGS.value,
        JobState.ENTERING_PROMPT.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.SELECTING_MODEL.value: {
        JobState.CONFIGURING_SETTINGS.value,
        JobState.UPLOADING_REFERENCES.value,
        JobState.ENTERING_PROMPT.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.CONFIGURING_SETTINGS.value: {
        JobState.UPLOADING_REFERENCES.value,
        JobState.ENTERING_PROMPT.value,
        JobState.READY_TO_SUBMIT.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.UPLOADING_REFERENCES.value: {
        JobState.ENTERING_PROMPT.value,
        JobState.READY_TO_SUBMIT.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.ENTERING_PROMPT.value: {
        JobState.READY_TO_SUBMIT.value,
        *_PRE_SUBMIT_EXITS,
    },
    JobState.READY_TO_SUBMIT.value: {
        JobState.SUBMITTING.value,
        *_PRE_SUBMIT_EXITS,
    },
    # POINT OF NO RETURN: SUBMITTING cannot jump back to QUEUED/READY_TO_SUBMIT without explicit verification!
    JobState.SUBMITTING.value: {
        JobState.SUBMITTED.value,
        JobState.GENERATING.value,
        JobState.OUTPUT_READY.value,
        JobState.SUBMISSION_UNKNOWN.value,
        JobState.AUTH_REQUIRED.value,
        JobState.RATE_LIMITED.value,
        JobState.INSUFFICIENT_CREDIT.value,
        JobState.FAILED.value,  # ONLY when provider deterministically rejected before/at submit (unsent=True)
    },
    JobState.SUBMISSION_UNKNOWN.value: {
        # Resolved either by discovering existing submission on provider or explicit user resolution
        JobState.SUBMITTED.value,
        JobState.GENERATING.value,
        JobState.OUTPUT_READY.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.QUEUED.value,      # ONLY via explicit user decision: "Confirm not submitted -> retry"
        JobState.CANCELLED.value,
        JobState.FAILED.value,
    },
    JobState.SUBMITTED.value: {
        JobState.GENERATING.value,
        JobState.OUTPUT_READY.value,
        JobState.BROWSER_DISCONNECTED.value,
        JobState.NETWORK_ERROR.value,
        JobState.RATE_LIMITED.value,
        JobState.INSUFFICIENT_CREDIT.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.GENERATING.value: {
        JobState.OUTPUT_READY.value,
        JobState.DOWNLOADING.value,
        JobState.BROWSER_DISCONNECTED.value,
        JobState.NETWORK_ERROR.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.PAUSED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.OUTPUT_READY.value: {
        JobState.DOWNLOADING.value,
        JobState.DOWNLOAD_FAILED.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.CANCELLED.value,
    },
    JobState.DOWNLOADING.value: {
        JobState.VALIDATING_MEDIA.value,
        JobState.DOWNLOAD_FAILED.value,
        JobState.NETWORK_ERROR.value,
        JobState.BROWSER_DISCONNECTED.value,
        JobState.CANCELLED.value,
    },
    # Media validation CANNOT mark COMPLETED if validation fails -> transitions to DOWNLOAD_FAILED or FAILED
    JobState.VALIDATING_MEDIA.value: {
        JobState.COMPLETED.value,
        JobState.DOWNLOAD_FAILED.value,
        JobState.FAILED.value,
    },
    JobState.DOWNLOAD_FAILED.value: {
        # Download-only retry: goes straight back to OUTPUT_READY / DOWNLOADING, NEVER re-submits prompt!
        JobState.OUTPUT_READY.value,
        JobState.DOWNLOADING.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.PAUSED.value: {
        JobState.QUEUED.value,
        JobState.GENERATING.value,
        JobState.OUTPUT_READY.value,
        JobState.CANCELLED.value,
    },
    JobState.RETRY_WAITING.value: {
        JobState.QUEUED.value,
        JobState.OPENING_BROWSER.value,
        JobState.DOWNLOADING.value,
        JobState.PAUSED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.AUTH_REQUIRED.value: {
        JobState.QUEUED.value,
        JobState.CHECKING_AUTH.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.CANCELLED.value,
        JobState.FAILED.value,
    },
    JobState.RATE_LIMITED.value: {
        JobState.RETRY_WAITING.value,
        JobState.QUEUED.value,
        JobState.PAUSED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.INSUFFICIENT_CREDIT.value: {
        JobState.PAUSED.value,
        JobState.QUEUED.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.MODEL_UNAVAILABLE.value: {
        JobState.QUEUED.value,
        JobState.SELECTING_MODEL.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.SELECTOR_FAILED.value: {
        JobState.RETRY_WAITING.value,
        JobState.MANUAL_INTERVENTION.value,
        JobState.QUEUED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.BROWSER_DISCONNECTED.value: {
        JobState.RETRY_WAITING.value,
        JobState.QUEUED.value,
        JobState.GENERATING.value,
        JobState.DOWNLOADING.value,
        JobState.SUBMISSION_UNKNOWN.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.NETWORK_ERROR.value: {
        JobState.RETRY_WAITING.value,
        JobState.QUEUED.value,
        JobState.GENERATING.value,
        JobState.DOWNLOADING.value,
        JobState.SUBMISSION_UNKNOWN.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.MANUAL_INTERVENTION.value: {
        JobState.QUEUED.value,
        JobState.READY_TO_SUBMIT.value,
        JobState.GENERATING.value,
        JobState.OUTPUT_READY.value,
        JobState.DOWNLOADING.value,
        JobState.COMPLETED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    },
    JobState.FAILED.value: {
        JobState.QUEUED.value,  # Explicit user retry of a failed pre-submit job
    },
    JobState.COMPLETED.value: set(),
    JobState.CANCELLED.value: {
        JobState.QUEUED.value,  # Explicit user re-queue
    },
}


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal job state transition is attempted."""


def can_transition(prev_state: str, next_state: str) -> bool:
    prev = str(prev_state or "").upper()
    nxt = str(next_state or "").upper()
    if prev == nxt and prev in ALLOWED_TRANSITIONS:
        return True
    return nxt in ALLOWED_TRANSITIONS.get(prev, set())


class JobStateMachine:
    """Thread-safe, SQLite-backed state machine recording every transition event."""

    def __init__(self, store):
        self.store = store

    def transition(
        self,
        job_id: str,
        next_state: JobState | str,
        *,
        error_code: str = "",
        detail: str = "",
        recovery_action: str = "",
        engine: str = "",
        provider_job_id: str = "",
        provider_url: str = "",
        output_path: str = "",
        checkpoint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import json

        target = next_state.value if isinstance(next_state, JobState) else str(next_state).upper()
        if target not in ALLOWED_TRANSITIONS:
            raise InvalidStateTransitionError(f"Unknown automation job state: {target}")

        now = time.time()
        event_id = "ev_" + uuid.uuid4().hex[:16]

        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT job_id, provider, engine, resolved_engine, state, attempt_count, submission_at, checkpoint_json "
                "FROM automation_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if not row:
                raise KeyError(f"Automation job not found: {job_id}")

            prev = str(row["state"])
            if not can_transition(prev, target):
                raise InvalidStateTransitionError(
                    f"Illegal state transition for job {job_id}: {prev} -> {target}"
                )

            attempt = int(row["attempt_count"] or 0)
            if target == JobState.SUBMITTING.value and prev != JobState.SUBMITTING.value:
                attempt += 1

            sub_at = row["submission_at"]
            if target in (JobState.SUBMITTING.value, JobState.SUBMITTED.value) and not sub_at:
                sub_at = now

            cp = json.loads(row["checkpoint_json"] or "{}")
            if isinstance(checkpoint, dict):
                cp.update(checkpoint)
            cp["last_state"] = target
            cp["updated_at"] = now

            eff_engine = engine or str(row["resolved_engine"] or row["engine"] or "")
            updates = [
                "state=?",
                "attempt_count=?",
                "submission_at=?",
                "error_code=?",
                "error_detail=?",
                "checkpoint_json=?",
                "updated_at=?",
            ]
            params: list[Any] = [
                target,
                attempt,
                sub_at,
                str(error_code or ""),
                str(detail or "")[:1000],
                json.dumps(cp, ensure_ascii=False),
                now,
            ]
            if engine:
                updates.append("resolved_engine=?")
                params.append(engine)
            if provider_job_id:
                updates.append("provider_job_id=?")
                params.append(provider_job_id)
            if provider_url:
                updates.append("provider_url=?")
                params.append(provider_url)
            if output_path:
                updates.append("output_path=?")
                params.append(output_path)

            params.append(job_id)
            db.execute(f"UPDATE automation_jobs SET {', '.join(updates)} WHERE job_id=?", params)
            db.execute(
                """INSERT INTO automation_job_events
                   (event_id, job_id, provider, engine, prev_state, next_state,
                    attempt, error_code, recovery_action, detail, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_id,
                    job_id,
                    str(row["provider"] or ""),
                    eff_engine,
                    prev,
                    target,
                    attempt,
                    str(error_code or ""),
                    str(recovery_action or ""),
                    str(detail or "")[:1000],
                    now,
                ),
            )

        return {
            "event_id": event_id,
            "job_id": job_id,
            "prev_state": prev,
            "next_state": target,
            "attempt": attempt,
            "error_code": error_code,
            "recovery_action": recovery_action,
            "timestamp": now,
        }

    def events(self, job_id: str) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM automation_job_events WHERE job_id=? ORDER BY created_at ASC, rowid ASC",
                (job_id,),
            ).fetchall()
        return [dict(r) for r in rows]
