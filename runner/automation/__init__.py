"""HanaMedia Hybrid Automation Engine V2.0 public package exports."""
from __future__ import annotations

from .cdp_diagnostics import (
    BrowserDiagnosticsService,
    CDPSessionService,
    redact_diagnostic_text,
    redact_structure,
    validate_loopback_cdp_endpoint,
)
from .download_manager import UnifiedDownloadManager, unique_destination_path
from .extension_host import (
    ExtensionEngine,
    NativeMessagingProtocol,
    NativeMessagingSecurityError,
    clean_extension_id,
    generate_native_host_manifest,
    install_native_messaging_host,
    open_extension_folder,
    prepare_user_extension_dir,
    run_stdio_native_host,
)
from .interfaces import (
    BrowserAutomationEngine,
    BrowserLaunchConfig,
    GenerationProvider,
    LocatorSpec,
    unsupported_capability,
)
from .media_validator import MediaValidator
from .model_discovery import DynamicModelDiscovery, ModelUnavailableError
from .official_api_engine import OfficialAPIEngine
from .orchestrator import (
    BatchGenerationOrchestrator,
    IdempotencyGuard,
    check_hardware_backpressure,
)
from .playwright_engine import (
    PlaywrightEngine,
    ensure_playwright_driver,
    is_playwright_available,
)
from .providers import (
    GoogleFlowProviderAdapter,
    GoogleVeoAPIProviderAdapter,
    MuseProviderAdapter,
    ProviderRegistry,
)
from .router import MidFlightEngineSwitchError, SmartAutomationRouter
from .schema import AUTOMATION_V2_SCHEMA, ensure_automation_v2_tables
from .selectors import SelectorRegistry, SmartElementDiscovery
from .selenium_engine import SeleniumEngine
from .session_manager import BrowserSessionManager, ProfileConflictError
from .state_machine import (
    ALLOWED_TRANSITIONS,
    InvalidStateTransitionError,
    JobState,
    JobStateMachine,
    can_transition,
)
from .vision_fallback import (
    ActionValidator,
    VisionAutomationService,
    VisualStateDetector,
    is_opencv_available,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "AUTOMATION_V2_SCHEMA",
    "ActionValidator",
    "BatchGenerationOrchestrator",
    "BrowserAutomationEngine",
    "BrowserDiagnosticsService",
    "BrowserLaunchConfig",
    "BrowserSessionManager",
    "CDPSessionService",
    "DynamicModelDiscovery",
    "ExtensionEngine",
    "GenerationProvider",
    "GoogleFlowProviderAdapter",
    "GoogleVeoAPIProviderAdapter",
    "IdempotencyGuard",
    "InvalidStateTransitionError",
    "JobState",
    "JobStateMachine",
    "LocatorSpec",
    "MediaValidator",
    "MidFlightEngineSwitchError",
    "ModelUnavailableError",
    "MuseProviderAdapter",
    "NativeMessagingProtocol",
    "NativeMessagingSecurityError",
    "OfficialAPIEngine",
    "PlaywrightEngine",
    "ProfileConflictError",
    "ProviderRegistry",
    "SelectorRegistry",
    "SeleniumEngine",
    "SmartAutomationRouter",
    "SmartElementDiscovery",
    "UnifiedDownloadManager",
    "VisionAutomationService",
    "VisualStateDetector",
    "can_transition",
    "check_hardware_backpressure",
    "clean_extension_id",
    "ensure_automation_v2_tables",
    "ensure_playwright_driver",
    "generate_native_host_manifest",
    "install_native_messaging_host",
    "is_opencv_available",
    "is_playwright_available",
    "open_extension_folder",
    "prepare_user_extension_dir",
    "redact_diagnostic_text",
    "redact_structure",
    "run_stdio_native_host",
    "unique_destination_path",
    "unsupported_capability",
    "validate_loopback_cdp_endpoint",
]
