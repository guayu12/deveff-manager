from __future__ import annotations

import re
from typing import Literal

VersionKind = Literal["monthly", "temp_emergency", "maintenance", "closed_backlog", "other"]

_VERSION_SUFFIX = re.compile(
    r"(?P<prefix>.*?)(?<![\d.])(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
)


def classify_version_code(code: str | None) -> tuple[VersionKind, str | None]:
    match = _VERSION_SUFFIX.fullmatch((code or "").strip())
    if match is None:
        return "other", None
    prefix = match["prefix"].rstrip("-_ ") or None
    minor, patch = int(match["minor"]), int(match["patch"])
    if patch > 0:
        return "temp_emergency", prefix
    if minor == 88:
        return "closed_backlog", prefix
    if minor == 99:
        return "maintenance", prefix
    return "monthly", prefix
