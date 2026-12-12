"""Core Interfaces & Data Structures for HanaMedia Hybrid Automation Engine V2.0 (Sections IV & XI).

Provides unified interfaces bridged cleanly across synchronous worker threads (Selenium / Official API)
and asynchronous event loops (Playwright), ensuring the PySide6 GUI thread never touches browser engines directly.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class BrowserLaunchConfig:
    provider: str
    account_id: str = "default"
    engine: str = "selenium"
    profile_dir: Path | None = None
    download_dir: Path | None = None
    executable_path: str = ""
    headless: bool = False
    proxy_server: str = ""
    window_width: int = 1366
    window_height: int = 920
    navigation_timeout_ms: int = 60_000
    action_timeout_ms: int = 20_000
    max_concurrent_tabs: int = 4
    cdp_endpoint: str = ""  # Loopback-only (127.0.0.1 / ::1) when connecting via CDP
    extra_args: list[str] = field(default_factory=list)


@dataclass
class LocatorSpec:
    """Structured locator definition supporting all 6 discovery levels."""

    type: str  # role | label | placeholder | text | testid | id | name | css | xpath | aria | ax | visual
    value: str = ""
    role: str = ""
    name: str = ""
    exact: bool = False
    container_css: str = ""
    nearby_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "value": self.value,
            "role": self.role,
            "name": self.name,
            "exact": self.exact,
            "container_css": self.container_css,
            "nearby_label": self.nearby_label,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> LocatorSpec:
        return cls(
            type=str(raw.get("type") or "css"),
            value=str(raw.get("value") or ""),
            role=str(raw.get("role") or ""),
            name=str(raw.get("name") or ""),
            exact=bool(raw.get("exact", False)),
            container_css=str(raw.get("container_css") or ""),
            nearby_label=str(raw.get("nearby_label") or ""),
        )


def unsupported_capability(capability: str, provider: str, detail: str = "") -> dict[str, Any]:
    """Explicit unsupported status (never raises fake errors or claims fake success)."""
    return {
        "ok": False,
        "status": "unsupported",
        "capability": capability,
        "provider": provider,
        "detail": detail or f"Provider '{provider}' does not expose '{capability}'.",
    }


class BrowserAutomationEngine(ABC):
    """Unified Browser Automation Engine interface (Section IV).

    Implementations expose thread-safe synchronous methods for HanaMedia worker threads
    AND async coroutine equivalents (`async_*`) for asyncio orchestration.
    """

    engine_id: str = "base"

    @abstractmethod
    def initialize(self) -> dict[str, Any]:
        ...

    @abstractmethod
    def launch_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        ...

    @abstractmethod
    def connect_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        ...

    @abstractmethod
    def navigate(self, url: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def find_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def click(self, target: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def fill(self, target: LocatorSpec | dict[str, Any], value: str, *, clear: bool = True, timeout_ms: int | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def upload_files(self, target: LocatorSpec | dict[str, Any], files: list[str | Path], *, timeout_ms: int | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def select_option(self, target: LocatorSpec | dict[str, Any], value: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def read_text(self, target: LocatorSpec | dict[str, Any] | None = None) -> str:
        ...

    @abstractmethod
    def wait_for(self, condition: dict[str, Any], *, timeout_ms: int = 15_000) -> dict[str, Any]:
        ...

    @abstractmethod
    def evaluate_js(self, script: str, *args: Any) -> Any:
        ...

    @abstractmethod
    def screenshot(self, output_path: str | Path | None = None) -> bytes:
        ...

    @abstractmethod
    def download(self, trigger: LocatorSpec | dict[str, Any], output_path: str | Path, *, timeout_ms: int = 120_000) -> dict[str, Any]:
        ...

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        ...

    @abstractmethod
    def close(self) -> None:
        ...

    # Async wrappers so asyncio callers can `await engine.async_click(...)` cleanly
    async def async_initialize(self) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.initialize)

    async def async_launch_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.launch_browser, config)

    async def async_connect_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.connect_browser, config)

    async def async_navigate(self, url: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.navigate, url, timeout_ms=timeout_ms)

    async def async_find_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.find_element, locator, timeout_ms=timeout_ms)

    async def async_click(self, target: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.click, target, timeout_ms=timeout_ms)

    async def async_fill(self, target: LocatorSpec | dict[str, Any], value: str, *, clear: bool = True, timeout_ms: int | None = None) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.fill, target, value, clear=clear, timeout_ms=timeout_ms)

    async def async_upload_files(self, target: LocatorSpec | dict[str, Any], files: list[str | Path], *, timeout_ms: int | None = None) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.upload_files, target, files, timeout_ms=timeout_ms)

    async def async_select_option(self, target: LocatorSpec | dict[str, Any], value: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.select_option, target, value, timeout_ms=timeout_ms)

    async def async_read_text(self, target: LocatorSpec | dict[str, Any] | None = None) -> str:
        import asyncio
        return await asyncio.to_thread(self.read_text, target)

    async def async_wait_for(self, condition: dict[str, Any], *, timeout_ms: int = 15_000) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.wait_for, condition, timeout_ms=timeout_ms)

    async def async_screenshot(self, output_path: str | Path | None = None) -> bytes:
        import asyncio
        return await asyncio.to_thread(self.screenshot, output_path)

    async def async_download(self, trigger: LocatorSpec | dict[str, Any], output_path: str | Path, *, timeout_ms: int = 120_000) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.download, trigger, output_path, timeout_ms=timeout_ms)

    async def async_health_check(self) -> dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self.health_check)

    async def async_close(self) -> None:
        import asyncio
        await asyncio.to_thread(self.close)


class GenerationProvider(ABC):
    """Base Provider Adapter interface (Section XI)."""

    provider_id: str = ""
    provider_name: str = ""
    official_url: str = ""
    supported_engines: tuple[str, ...] = ("selenium",)
    default_engine: str = "selenium"
    max_concurrency: int = 2

    def configuration(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "official_url": self.official_url,
            "supported_engines": list(self.supported_engines),
            "default_engine": self.default_engine,
            "max_concurrency": self.max_concurrency,
        }

    @abstractmethod
    def health_check(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def check_authentication(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def discover_models(self, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        ...

    @abstractmethod
    def get_capabilities(self, model: str = "") -> dict[str, Any]:
        ...

    def select_model(self, model: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("select_model", self.provider_id)

    def configure_generation(self, settings: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("configure_generation", self.provider_id)

    def submit_prompt(self, prompt: str, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("submit_prompt", self.provider_id)

    def upload_references(self, references: list[str | Path], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("upload_references", self.provider_id)

    def start_generation(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("start_generation", self.provider_id)

    def get_generation_status(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("get_generation_status", self.provider_id)

    def discover_outputs(self, job: dict[str, Any], engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("discover_outputs", self.provider_id)

    def download_outputs(self, job: dict[str, Any], output_path: str | Path, engine: BrowserAutomationEngine | None = None) -> dict[str, Any]:
        return unsupported_capability("download_outputs", self.provider_id)
