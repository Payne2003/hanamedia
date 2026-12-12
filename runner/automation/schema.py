"""SQLite Persistence Schema for HanaMedia Hybrid Automation Engine V2.0 (Section XX).

Integrates directly into HanaMedia's main `studio.sqlite3` database (no parallel DB)
with WAL mode, atomic transactions, job checkpoints, idempotency hashes, versioned
selectors, dynamic provider capabilities, download tracking, and media metadata.
"""
from __future__ import annotations

AUTOMATION_V2_SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_jobs (
    job_id TEXT PRIMARY KEY,
    legacy_job_id TEXT NOT NULL DEFAULT '',
    regenerate_of_job_id TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    scene_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'video' CHECK (kind IN ('video', 'image')),
    provider TEXT NOT NULL DEFAULT 'muse',
    model TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT 'auto',
    resolved_engine TEXT NOT NULL DEFAULT '',
    account_id TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'CREATED',
    priority INTEGER NOT NULL DEFAULT 50,
    prompt TEXT NOT NULL,
    prompt_hash TEXT NOT NULL,
    reference_tokens_json TEXT NOT NULL DEFAULT '[]',
    reference_hash TEXT NOT NULL DEFAULT '',
    settings_json TEXT NOT NULL DEFAULT '{}',
    settings_hash TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL,
    provider_job_id TEXT NOT NULL DEFAULT '',
    provider_url TEXT NOT NULL DEFAULT '',
    submission_at REAL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    output_dir TEXT NOT NULL DEFAULT '',
    output_path TEXT NOT NULL DEFAULT '',
    output_identifier TEXT NOT NULL DEFAULT '',
    error_code TEXT NOT NULL DEFAULT '',
    error_detail TEXT NOT NULL DEFAULT '',
    checkpoint_json TEXT NOT NULL DEFAULT '{}',
    automation_ms REAL NOT NULL DEFAULT 0.0,
    generation_ms REAL NOT NULL DEFAULT 0.0,
    download_ms REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_jobs_queue
    ON automation_jobs(state, priority DESC, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_auto_jobs_idem
    ON automation_jobs(idempotency_key, state);
CREATE INDEX IF NOT EXISTS idx_auto_jobs_proj
    ON automation_jobs(project_id, scene_id);

CREATE TABLE IF NOT EXISTS automation_job_events (
    event_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES automation_jobs(job_id) ON DELETE CASCADE,
    provider TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT '',
    prev_state TEXT NOT NULL DEFAULT '',
    next_state TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    error_code TEXT NOT NULL DEFAULT '',
    recovery_action TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_events_job
    ON automation_job_events(job_id, created_at ASC);

CREATE TABLE IF NOT EXISTS automation_outputs (
    output_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    output_index INTEGER NOT NULL DEFAULT 0,
    media_id TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL CHECK (media_type IN ('video', 'image')),
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    duration_sec REAL NOT NULL DEFAULT 0.0,
    validated INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_outputs_job
    ON automation_outputs(job_id, output_index ASC);

CREATE TABLE IF NOT EXISTS automation_browser_sessions (
    session_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    account_id TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL,
    profile_path TEXT NOT NULL,
    pid INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'idle',
    active_tabs INTEGER NOT NULL DEFAULT 0,
    last_health_at REAL NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_sessions_prof
    ON automation_browser_sessions(profile_path, status);

CREATE TABLE IF NOT EXISTS automation_provider_capabilities (
    capability_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    account_id TEXT NOT NULL DEFAULT 'default',
    models_json TEXT NOT NULL DEFAULT '[]',
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    discovered_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_selectors (
    selector_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    element_key TEXT NOT NULL,
    primary_locator_json TEXT NOT NULL,
    fallback_locators_json TEXT NOT NULL DEFAULT '[]',
    validation_rules_json TEXT NOT NULL DEFAULT '[]',
    selector_version INTEGER NOT NULL DEFAULT 1,
    confidence REAL,
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_count INTEGER NOT NULL DEFAULT 0,
    proposed_locator_json TEXT NOT NULL DEFAULT '',
    manual_override_json TEXT NOT NULL DEFAULT '',
    last_verified_at REAL,
    updated_at REAL NOT NULL,
    UNIQUE(provider, element_key)
);

CREATE TABLE IF NOT EXISTS automation_downloads (
    download_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    temp_path TEXT NOT NULL DEFAULT '',
    final_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    bytes_received INTEGER NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_dl_job
    ON automation_downloads(job_id, created_at ASC);

CREATE TABLE IF NOT EXISTS automation_media_metadata (
    metadata_id TEXT PRIMARY KEY,
    output_id TEXT NOT NULL DEFAULT '',
    job_id TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL CHECK (media_type IN ('video', 'image')),
    container TEXT NOT NULL DEFAULT '',
    video_codec TEXT NOT NULL DEFAULT '',
    audio_codec TEXT NOT NULL DEFAULT '',
    color_mode TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    aspect_ratio TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0.0,
    requested_duration_sec REAL NOT NULL DEFAULT 0.0,
    fps REAL NOT NULL DEFAULT 0.0,
    has_video INTEGER NOT NULL DEFAULT 0,
    has_audio INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    decode_ok INTEGER NOT NULL DEFAULT 0,
    validation_error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_diagnostics (
    diag_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'info',
    severity TEXT NOT NULL DEFAULT 'info',
    step TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    screenshot_path TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_diag_time
    ON automation_diagnostics(created_at DESC);

CREATE TABLE IF NOT EXISTS automation_engine_stats (
    provider TEXT NOT NULL,
    engine TEXT NOT NULL,
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_count INTEGER NOT NULL DEFAULT 0,
    avg_duration_ms REAL NOT NULL DEFAULT 0.0,
    last_error TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (provider, engine)
);
"""


def ensure_automation_v2_tables(db) -> None:
    """Idempotently create Hybrid Automation Engine V2.0 tables and extend `script_scenes`."""
    try:
        db.execute("PRAGMA journal_mode=WAL")
    except Exception:  # noqa: BLE001 — in-memory DB or read-only check
        pass
    db.executescript(AUTOMATION_V2_SCHEMA)

    # Extend script_scenes (Section XXIII) without altering existing locked prompts/data
    existing_cols = {row[1] for row in db.execute("PRAGMA table_info(script_scenes)").fetchall()}
    extra_cols = (
        ("selected_provider", "TEXT NOT NULL DEFAULT 'muse'"),
        ("selected_model", "TEXT NOT NULL DEFAULT ''"),
        ("generation_settings_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("generated_images_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("generated_videos_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("prompt_locked", "INTEGER NOT NULL DEFAULT 0"),
    )
    for col_name, col_def in extra_cols:
        if col_name not in existing_cols:
            db.execute(f"ALTER TABLE script_scenes ADD COLUMN {col_name} {col_def}")
