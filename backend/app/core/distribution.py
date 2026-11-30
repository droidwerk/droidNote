"""Commercial distribution policy.

Signing: EV Authenticode + RFC 3161 timestamp. The Windows build signs
Setup, DroidNote.exe and droidnote-backend.exe when DROIDNOTE_CERT_THUMBPRINT
is set. Until a certificate is configured, SmartScreen will warn on first run.

Ollama: option C — pin a GitHub release, stream the installer to disk, verify
SHA-256 from the official asset digest, then run it. Never follow /latest.
Do not bundle the ~1 GB installer inside DroidNote-Setup.

Updater: deferred. Reinstall via NSIS must keep %APPDATA%\\DroidNote.
Do not enable tauri-plugin-updater until there is a signed update endpoint.

macOS: same pinned release, Ollama-darwin.zip. SHA-256 from the asset digest,
then codesign against Ollama's Developer ID team before it is installed.

Secrets: Windows DPAPI, macOS Keychain. Legacy plaintext is migrated on read.
"""

from __future__ import annotations

OLLAMA_SETUP_VERSION = "0.33.3"
OLLAMA_SETUP_URL = (
    f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_SETUP_VERSION}/OllamaSetup.exe"
)
# GitHub release asset digest for OllamaSetup.exe on v0.33.3.
OLLAMA_SETUP_SHA256 = "32cdcb1da477bc7fffbf1c1cdeeb99b1db003af094db56dd3c156abd04d34f8e"

OLLAMA_MAC_URL = (
    f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_SETUP_VERSION}/Ollama-darwin.zip"
)
# GitHub release asset digest for Ollama-darwin.zip on v0.33.3.
OLLAMA_MAC_SHA256 = "335f1a11299f5f60dc2d5f2651cf12af9d3c303812c68e978be3e45ea7d6eaf4"
# "Developer ID Application: Infra Technologies, Inc", conferido no zip acima.
OLLAMA_MAC_TEAM_ID = "3MU9H2V9Y9"

TIMESTAMP_URL = "http://timestamp.digicert.com"
SIGNING_ENV = "DROIDNOTE_CERT_THUMBPRINT"
