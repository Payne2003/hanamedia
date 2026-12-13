# BENCHMARK REPORT — SELENIUM 4.x VS PLAYWRIGHT PYTHON (REAL MEASURED DATA)

## 1. Test Environment & Methodology

- **Measured At (UTC)**: `2026-12-12T16:27:46Z`
- **Runtime**: Python `3.12.16`, Ubuntu `24.04` Linux x86_64
- **Browser Binary**: `/usr/bin/google-chrome` (`Google Chrome 158.0.8127.36`, headless `--headless=new`)
- **Engines Compared**:
  - `SeleniumEngine` (`selenium 4.53.0` + `CDPSessionService`)
  - `PlaywrightEngine` (`playwright 1.65.2` + dedicated `_PlaywrightLoopRunner` single-thread `asyncio` loop)
- **Fixture Methodology**: Local loopback HTTP Studio Fixture serving dynamic model selection (`Veo 3.1 - Fast`, `Veo 3.1 - Quality`, `Imagen 4`), broken primary prompt selector forcing 3 fallback timeouts before self-healing to `.ProseMirror[contenteditable="true"]`, PNG reference file upload, simulated `120 ms` generation delay, and real H.264 MP4 download + FFmpeg 1-frame decode verification (`runs = 3` per engine).
- **Metric Separation**: Pure browser automation steps (`startup`, `navigate`, `discover`, `fill`, `upload`, `download`, `e2e_automation_ms`) are measured separately from provider generation wait (`e2e_generation_wait_ms`).

## 2. Measured Results Summary (Median of 3 Runs + Raw Samples)

| Metric | `SeleniumEngine` (Median) | `PlaywrightEngine` (Median) | Delta / Observation |
|---|---|---|---|
| **Task Success Rate** | `100.0%` (`3/3`) | `100.0%` (`3/3`) | Both engines completed full E2E + FFmpeg validation with zero failures. |
| **Browser Startup (`startup_ms`)** | `1438.53 ms` (`[1664.72, 1438.53, 1371.69]`) | `1222.76 ms` (`[1398.88, 1222.76, 1210.15]`) | Playwright persistent context startup is **15.0% faster**. |
| **Page Navigation (`navigate_ms`)** | `225.63 ms` (`[243.50, 208.02, 225.63]`) | `92.59 ms` (`[92.59, 88.37, 98.46]`) | Playwright CDP pipe navigation is **2.44× faster**. |
| **Cold 4-Step Self-Healing Discovery (`discover_ms`)** | `2467.51 ms` (`[2472.12, 2467.51, 2462.00]`) | `2459.89 ms` (`[2461.76, 2454.81, 2459.89]`) | Dominated by `3 × 800 ms` bounded timeout on intentionally broken primary/fallbacks before hitting `.ProseMirror`; once promoted (`selector_version=2`), subsequent lookups skip broken locators. |
| **Rich-Text Prompt Fill (`fill_ms`)** | `236.21 ms` (`[239.33, 236.21, 225.87]`) | `29.13 ms` (`[29.13, 24.79, 30.40]`) | Playwright native `locator.fill()` is **8.11× faster** than WebDriver HTTP round-trips. |
| **Reference Image Upload (`upload_ms`)** | `29.87 ms` (`[29.87, 30.81, 29.11]`) | `22.24 ms` (`[23.57, 16.35, 22.24]`) | Playwright `set_input_files()` is **1.34× faster**. |
| **MP4 Download Capture (`download_ms`)** | `293.50 ms` (`[293.50, 288.06, 295.60]`) | `60.37 ms` (`[60.37, 59.62, 67.47]`) | Playwright `expect_download` event stream is **4.86× faster** than filesystem `.crdownload` polling. |
| **Full Orchestrator Automation Phase (`e2e_automation_ms`)** | `10106.37 ms` | `9548.94 ms` | Includes cold browser launch + live model discovery + cold self-healing promotion + upload + submit. |
| **Provider Generation Wait (`e2e_generation_wait_ms`)** | `145.25 ms` | `87.30 ms` | Measured separately from automation overhead (fixture simulated `120 ms` render). |
| **Python Host Peak RSS (`process_peak_rss_mb`)** | `46.81 MB` | `56.60 MB` | `+9.79 MB` host RSS when Playwright's Node driver bridge is active. |
| **Wheel Disk Footprint (Unbundled Optional)** | Bundled in base app | `163.28 MB` (optional `requirements-automation.txt`) | Keeping `playwright` lazy/optional avoids inflating the base PyInstaller `.exe` installer. |

## 3. Architectural Conclusion

1. **Playwright Python** delivers substantially lower interaction and download latency (`8.1×` faster prompt fill, `4.9×` faster download completion detection, native Console/Network event streaming) and is configured as the preferred default engine for `google_flow` whenever `playwright` is installed.
2. **Selenium 4.x** remains rock-solid (`100%` success rate, smaller wheel footprint via `selenium-manager`) and is retained as the bundled **Legacy Stable Engine** and default for existing `muse` profiles so existing Windows `.exe` users experience zero disruption.
