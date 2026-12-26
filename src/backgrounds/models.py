"""Structured background source models."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class BackgroundError(RuntimeError):
    """Raised when a background source cannot be resolved or loaded."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


@dataclass
class BackgroundSource:
    """A resolved background source or a structured unsupported result.

    ``snapshot`` always carries the original desktop wallpaper configuration
    (for example desktop plugin identity + parameters) when the source came
    from a desktop.
    """

    kind: str
    provider: str = ""
    path: str | None = None
    display_id: str = ""
    plugin: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    snapshot: dict[str, Any] = field(default_factory=dict)
    fingerprint: str = ""
    width: int = 0
    height: int = 0
    format: str = ""
    supported: bool = True
    error: str | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "provider": self.provider,
            "path": self.path,
            "display_id": self.display_id,
            "plugin": self.plugin,
            "parameters": self.parameters,
            "snapshot": self.snapshot,
            "fingerprint": self.fingerprint,
            "width": self.width,
            "height": self.height,
            "format": self.format,
            "supported": self.supported,
            "error": self.error,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "BackgroundSource":
        if not isinstance(data, dict):
            raise BackgroundError("invalid_background_source", "Background source is not an object")
        params = data.get("parameters")
        snapshot = data.get("snapshot")
        return cls(
            kind=str(data.get("kind") or "unknown"),
            provider=str(data.get("provider") or ""),
            path=str(data["path"]) if data.get("path") else None,
            display_id=str(data.get("display_id") or ""),
            plugin=str(data["plugin"]) if data.get("plugin") is not None else None,
            parameters=dict(params) if isinstance(params, dict) else {},
            snapshot=dict(snapshot) if isinstance(snapshot, dict) else {},
            fingerprint=str(data.get("fingerprint") or ""),
            width=int(data.get("width", 0) or 0),
            height=int(data.get("height", 0) or 0),
            format=str(data.get("format") or ""),
            supported=bool(data.get("supported", True)),
            error=str(data["error"]) if data.get("error") else None,
            message=str(data.get("message") or ""),
        )
