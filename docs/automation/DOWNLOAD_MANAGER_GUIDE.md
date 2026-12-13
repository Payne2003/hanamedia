# UNIFIED DOWNLOAD MANAGER & MEDIA VALIDATOR GUIDE

## 1. Atomic Download Pipeline (`runner/automation/download_manager.py`)

Every media output from `SeleniumEngine`, `PlaywrightEngine`, `OfficialAPIEngine`, or `ExtensionEngine` passes through `UnifiedDownloadManager`:

1. **Temporary `.part` Staging**: Bytes stream to a hidden `.part` file (`automation_downloads.status = 'downloading'`). Crashes or disconnects never leave half-written `.mp4` or `.png` files in user folders; startup `recover_after_crash()` sweeps any leftover `.part` files automatically.
2. **Real Media Validation Gate (`MediaValidator` — `runner/automation/media_validator.py`)**:
   - Rejects `0-byte` files, `.part`/`.crdownload`/`.tmp` suffixes, and disguised HTML/JSON error pages (`<!DOCTYPE html>`, `{"error":...}`).
   - **Videos (`imageio-ffmpeg`)**: Extracts container, video codec, audio codec, width, height, aspect ratio, FPS, stream flags, actual duration vs requested duration, SHA-256, and executes a **1-frame FFmpeg decode test** (`ffmpeg -v error -i <file> -frames:v 1 -f null -`) to reject truncated or corrupt streams.
   - **Images (`Pillow`)**: Executes `Image.open().verify()` followed by full pixel `img.load()`, recording format (`PNG`/`JPEG`/`WEBP`), color mode, width, height, aspect ratio, file size, and SHA-256.
   - **Zero Fake Upscaling**: Never stretches or re-encodes low-resolution outputs silently during validation.
3. **Collision-Free Atomic Commit**: `unique_destination_path()` guarantees existing completed files are never overwritten (`_v2`, `_v3`, …), followed by `os.replace()` and automatic registration into SQLite `automation_outputs`, `automation_media_metadata`, and HanaMedia's central `media` table (`MediaLibrary`).

## 2. Download-Only Retry (`retry_job_download`)

When a job reaches `OUTPUT_READY` (generation already finished on the provider) and fails during download or validation (`DOWNLOAD_FAILED`), calling `POST /api/automation/retry-download` (or `orchestrator.retry_job_download(job_id)`) re-executes **only** `DOWNLOADING -> VALIDATING_MEDIA -> COMPLETED` without incrementing generation attempts or re-submitting the prompt.
