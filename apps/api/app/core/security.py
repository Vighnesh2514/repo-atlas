"""Secret detection.

Best-effort by design (docs/SECURITY.md §9). Two gates:

1. File names that conventionally hold credentials are never stored (scan time).
2. Content that looks like a private key or provider token is refused at read
   time, even if the file name looked harmless.
"""

from __future__ import annotations

import re

SECRET_FILE_NAMES = frozenset(
    {
        "credentials.json",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "netrc",
        ".netrc",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        "service-account.json",
    }
)

SECRET_FILE_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
    ".gpg",
    ".ppk",
)

SECRET_DIR_NAMES = frozenset(
    {
        ".ssh",
        ".aws",
        ".gnupg",
        ".terraform",
    }
)

_SECRET_CONTENT_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\b\s*[:=]\s*['\"][^'\"]{16,}['\"]"
    ),
)


def is_secret_file(name: str) -> bool:
    """True when a file name conventionally holds credentials."""
    lowered = name.lower()

    if lowered in SECRET_FILE_NAMES:
        return True
    # Every .env variant, including .env.example: environment files are excluded
    # as a class rather than trying to guess which ones contain real values.
    if lowered == ".env" or lowered.startswith(".env.") or lowered.startswith("secrets."):
        return True
    if lowered.startswith("service-account") and lowered.endswith(".json"):
        return True
    if lowered.endswith(SECRET_FILE_SUFFIXES):
        return True

    return False


def is_secret_dir(name: str) -> bool:
    return name.lower() in SECRET_DIR_NAMES


def looks_like_secret_text(head: str) -> bool:
    """Content guard applied before serving a file to the browser."""
    return contains_secret_patterns(head[:16_384] if head else "")


def contains_secret_patterns(text: str) -> bool:
    """Scan text for credential-shaped content.

    Used with the full indexed source during chunking (bounded by the file-size
    cap) and with a bounded sample when serving files.
    """
    if not text:
        return False
    return any(pattern.search(text) for pattern in _SECRET_CONTENT_PATTERNS)
