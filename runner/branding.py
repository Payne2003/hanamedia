"""Centralized branding & product identity metadata.

Technical identifiers (`APP_NAME`, `QT_APP_NAME`, `DATA_DIR_NAME`, Inno Setup `AppId`) are preserved
for backward compatibility so existing user data, Chrome profiles, QSettings, and upgrades never break.
User-facing display labels live here so UI and docs remain consistent.
"""
from .paths import APP_NAME, DISPLAY_NAME

PRODUCT_NAME = DISPLAY_NAME          # "Reelix" (user-facing window/brand label)
TECHNICAL_NAME = APP_NAME            # "HanaMedia" (data dir, executable, repo/installer ID)
PRODUCT_SUBTITLE = "AI VIDEO STUDIO"
QT_APP_NAME = "HANA MEDIA"           # QSettings applicationName (do NOT change: preserves user prefs)
QT_ORG_NAME = "HANA MEDIA"           # QSettings organizationName (do NOT change)
REPO_SLUG = "Payne2003/hanamedia"
EXECUTABLE_WIN = "HanaMedia.exe"
EXECUTABLE_MAC = "HanaMedia.app"
