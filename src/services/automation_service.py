"""Lightweight external-change detection and delayed auto-composition.

The service is designed to be invoked by a systemd oneshot/timer. All state is
persisted under the existing state lock; composition runs outside the lock and
the candidate is applied only after a second fingerprint verification inside
the lock.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

import src.config as config
from src.backgrounds import BackgroundError, canonical_snapshot_fingerprint
from src.content.models import ContentError
from src.desktop import (
    CAP_APPLY_WALLPAPER,
    CAP_READ_CURRENT_WALLPAPER,
    CAP_RESOLVE_LOCAL_BACKGROUND,
    CAP_RESTORE_CONFIGURATION,
    BackendCapabilityError,
    BackendError,
    DisplayInfo,
)
from src.services.creation import ContentPlanError
from src.services.models import ApplyResult, ComposeResult, RefreshResult
from src.services.state import StateError, display_key
from src.services.wallpaper_catalog import CatalogError
from src.services.wallpaper_service import WallpaperService

AUTOMATION_MODES = ("configured", "background_only")
DEFAULT_AUTOMATION = {
    "enabled": False,
    "mode": "configured",
    "delay_minutes": 60,
    "check_interval_minutes": 15,
}
# A composing claim older than this is considered abandoned after a crash.
CLAIM_TIMEOUT_SECONDS = 10 * 60


def normalize_automation_config(cfg: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (cfg or {}).get("automation", {})
    if not isinstance(raw, Mapping):
        raw = {}
    enabled = raw.get("enabled", DEFAULT_AUTOMATION["enabled"])
    if not isinstance(enabled, bool):
        raise ContentError("automation.enabled must be a boolean")
    mode = raw.get("mode", DEFAULT_AUTOMATION["mode"])
    if not isinstance(mode, str) or mode not in AUTOMATION_MODES:
        raise ContentError(
            "automation.mode must be 'configured' or 'background_only'"
        )
    delay = raw.get("delay_minutes", DEFAULT_AUTOMATION["delay_minutes"])
    interval = raw.get(
        "check_interval_minutes", DEFAULT_AUTOMATION["check_interval_minutes"]
    )
    for name, value, allow_zero in (
        ("delay_minutes", delay, True),
        ("check_interval_minutes", interval, False),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ContentError(f"automation.{name} must be an integer")
        if value < 0 or (value == 0 and not allow_zero):
            qualifier = "non-negative" if allow_zero else "positive"
            raise ContentError(f"automation.{name} must be {qualifier}")
    return {
        "enabled": bool(enabled),
        "mode": mode,
        "delay_minutes": int(delay),
        "check_interval_minutes": int(interval),
    }


def _now_iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _state_automation(state: dict[str, Any]) -> dict[str, Any]:
    automation = state.get("automation")
    if not isinstance(automation, dict):
        automation = {}
        state["automation"] = automation
    for key in ("observed", "pending", "cancelled", "completed"):
        if not isinstance(automation.get(key), dict):
            automation[key] = {}
    return automation


class AutomationService:
    """Observe the desktop, schedule delayed composition and apply safely."""

    def __init__(
        self,
        wallpaper_service: WallpaperService | None = None,
        *,
        backend=None,
        state_store=None,
        config_loader=None,
        env=None,
        catalog=None,
        clock: Callable[[], datetime] | None = None,
        config_mutator=None,
    ):
        self.service = wallpaper_service or WallpaperService(
            backend=backend,
            state_store=state_store,
            config_loader=config_loader,
            env=env,
            catalog=catalog,
            config_mutator=config_mutator,
        )
        self._clock = clock or datetime.now

    def _now(self, now: datetime | None = None) -> datetime:
        if now is not None:
            return now
        value = self._clock()
        if isinstance(value, datetime):
            return value
        return datetime.fromtimestamp(float(value))

    def _store(self):
        return self.service._store()

    def configure(
        self,
        *,
        enabled: bool | None = None,
        mode: str | None = None,
        delay_minutes: int | None = None,
        check_interval_minutes: int | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if enabled is not None:
            updates["enabled"] = enabled
        if mode is not None:
            updates["mode"] = mode
        if delay_minutes is not None:
            updates["delay_minutes"] = delay_minutes
        if check_interval_minutes is not None:
            updates["check_interval_minutes"] = check_interval_minutes

        def mutate(cfg: dict[str, Any]) -> None:
            current = cfg.get("automation")
            if not isinstance(current, dict):
                current = {}
            merged = dict(DEFAULT_AUTOMATION)
            merged.update(current)
            merged.update(updates)
            normalized = normalize_automation_config({"automation": merged})
            cfg["automation"] = normalized

        mutator = self.service._config_mutator or config.mutate_config
        mutator(mutate)
        return normalize_automation_config(self.service._load_config())

    def status(self, display=None) -> dict[str, Any]:
        cfg = self.service._load_config()
        automation_cfg = normalize_automation_config(cfg)
        state = self.service._store().load()
        automation = _state_automation(dict(state))
        key = None
        return {
            "config": automation_cfg,
            "pending": automation.get("pending", {}),
            "observed": automation.get("observed", {}),
            "cancelled": automation.get("cancelled", {}),
            "completed": automation.get("completed", {}),
            "last_error": automation.get("last_error"),
            "display_key": key,
        }

    # --------------------------------------------------------------- internals
    @staticmethod
    def _cancel_pending(
        automation: dict[str, Any],
        key: str,
        *,
        now: str,
        reason: str,
    ) -> dict[str, Any] | None:
        pending = automation["pending"].pop(key, None)
        if isinstance(pending, dict):
            record = dict(pending)
            record["cancelled_at"] = now
            record["cancel_reason"] = reason
            automation["cancelled"][key] = record
            return record
        return None

    def _resolve_display(self, cfg, display):
        backend = self.service._resolve_backend(cfg)
        if backend is None:
            preferred = cfg.get("wallpaper_backend", "auto")
            return None, None, {
                "enabled": True,
                "action": "unsupported_desktop",
                "checked": False,
                "error": "unsupported_desktop",
                "message": self.service._unsupported_message(preferred),
            }
        missing = self.service._first_missing_capability(
            backend,
            (
                CAP_READ_CURRENT_WALLPAPER,
                CAP_RESOLVE_LOCAL_BACKGROUND,
                CAP_APPLY_WALLPAPER,
                CAP_RESTORE_CONFIGURATION,
            ),
        )
        if missing:
            return backend, None, {
                "enabled": True,
                "action": "unsupported_capability",
                "checked": False,
                "error": "unsupported_capability",
                "capability": missing,
                "message": self.service._capability_message(backend, missing),
            }
        (
            display_info,
            error_code,
            error_message,
            capability,
        ) = self.service._resolve_backend_display(backend, display)
        if error_code or display_info is None:
            code = error_code or "display_not_found"
            result = {
                "enabled": True,
                "action": code if code == "unsupported_capability" else "display_error",
                "checked": False,
                "error": code,
                "message": error_message or "No matching display found.",
            }
            if capability:
                result["capability"] = capability
            return backend, None, result
        filled = self.service._fill_display_resolution([display_info], cfg)
        return backend, filled[0], None

    def _discard_candidate(self, wallpaper_id: str | None) -> None:
        if not wallpaper_id:
            return
        try:
            entry = self.service._catalog().get(wallpaper_id)
            if not entry or entry.get("application_status") == "applied":
                return
            candidate_path = entry.get("image_path")
            state = self._store().load()
            active_path = (self.service.get_current_background().get("active_path"))
            if active_path and _same_path(active_path, candidate_path):
                return
            for display_entry in (state.get("displays") or {}).values():
                current = display_entry.get("current") or {}
                previous = display_entry.get("previous") or {}
                if _same_path(current.get("path"), candidate_path):
                    return
                if _same_path(previous.get("source_path"), candidate_path):
                    return
            self.service._catalog().delete(wallpaper_id)
        except (CatalogError, OSError, StateError):
            pass

    def _stale_cleanup(
        self,
        *,
        key: str,
        job_id: str,
        candidate_id: str | None,
        reason: str,
        now: str,
    ) -> None:
        self._discard_candidate(candidate_id)
        store = self._store()
        try:
            with store.locked():
                state = store.load()
                automation = _state_automation(state)
                pending = automation["pending"].get(key)
                if isinstance(pending, dict) and pending.get("id") == job_id:
                    self._cancel_pending(
                        automation, key, now=now, reason=reason
                    )
                    store.save(state)
        except (OSError, StateError):
            pass

    def _refresh_template_id(
        self,
        state: dict[str, Any],
        key: str,
        entry_state: Mapping[str, Any] | None,
    ) -> str:
        candidates: list[str] = []
        current = (entry_state or {}).get("current") or {}
        if isinstance(current, Mapping) and current.get("wallpaper_id"):
            candidates.append(str(current["wallpaper_id"]))
        automation = state.get("automation") if isinstance(state, Mapping) else None
        if isinstance(automation, Mapping):
            completed = automation.get("completed")
            record = completed.get(key) if isinstance(completed, Mapping) else None
            if isinstance(record, Mapping) and record.get("wallpaper_id"):
                candidates.append(str(record["wallpaper_id"]))
            observed = automation.get("observed")
            observed_record = observed.get(key) if isinstance(observed, Mapping) else None
            if (
                isinstance(observed_record, Mapping)
                and observed_record.get("genwal_owned")
                and observed_record.get("wallpaper_id")
            ):
                candidates.append(str(observed_record["wallpaper_id"]))
        for candidate in candidates:
            if candidate:
                return candidate
        return ""

    def _validate_refresh_target(
        self, template_id: str
    ) -> tuple[str, str, dict[str, Any] | None]:
        if not template_id:
            return "", "", {
                "detail": "no_template",
                "message": (
                    "Background-only refresh requires a previously applied "
                    "Gen-Wal wallpaper with a valid content plan."
                ),
            }
        try:
            fingerprint = self.service.get_content_plan_fingerprint(template_id)
        except CatalogError as exc:
            return template_id, "", {
                "detail": exc.code,
                "message": (
                    "Background-only refresh target wallpaper is unavailable: "
                    f"{exc.message}"
                ),
            }
        except ContentPlanError as exc:
            return template_id, "", {
                "detail": exc.code,
                "message": (
                    "Background-only refresh target has no valid content plan: "
                    f"{exc.message}"
                ),
            }
        return template_id, fingerprint, None

    def _no_refresh_target(
        self,
        *,
        store,
        now_iso: str,
        key: str,
        display_info,
        message: str,
        detail: str,
        template_id: str = "",
        save_error: bool = True,
    ) -> dict[str, Any]:
        if save_error:
            try:
                with store.locked():
                    state = store.load()
                    automation = _state_automation(state)
                    automation["last_error"] = {
                        "at": now_iso,
                        "code": "no_refresh_target",
                        "detail": detail,
                        "message": message,
                        "display_key": key,
                    }
                    store.save(state)
            except (OSError, StateError):
                pass
        result = {
            "enabled": True,
            "action": "no_refresh_target",
            "checked": True,
            "display_key": key,
            "display": display_info.to_dict(),
            "error": "no_refresh_target",
            "detail": detail,
            "message": message,
            "genwal_owned": False,
        }
        if template_id:
            result["template_wallpaper_id"] = template_id
        return result

    def _record_compose_error(
        self,
        store,
        *,
        now_iso: str,
        key: str,
        code: str,
        message: str,
        detail: str = "",
    ) -> None:
        try:
            with store.locked():
                state = store.load()
                automation = _state_automation(state)
                record = {
                    "at": now_iso,
                    "code": code,
                    "message": message,
                    "display_key": key,
                }
                if detail:
                    record["detail"] = detail
                automation["last_error"] = record
                store.save(state)
        except (OSError, StateError):
            pass

    # ------------------------------------------------------------------ check
    def check(
        self,
        display=None,
        *,
        now: datetime | None = None,
        log: bool = False,
    ) -> dict[str, Any]:
        cfg = dict(self.service._load_config())
        try:
            auto_cfg = normalize_automation_config(cfg)
        except ContentError as exc:
            return {
                "enabled": False,
                "action": "config_error",
                "checked": False,
                "error": "config_error",
                "message": str(exc),
            }
        if not auto_cfg["enabled"]:
            return {
                "enabled": False,
                "action": "disabled",
                "checked": False,
                "message": "Auto-compose is disabled.",
            }

        backend, display_info, error_result = self._resolve_display(cfg, display)
        if error_result is not None:
            return error_result

        now_dt = self._now(now)
        now_ts = now_dt.timestamp()
        now_iso = _now_iso(now_dt)
        delay_seconds = auto_cfg["delay_minutes"] * 60
        due_dt = now_dt + timedelta(seconds=delay_seconds)
        key = display_key(backend.id, display_info.id)
        store = self._store()

        action = "observed"
        action_data: dict[str, Any] = {}
        try:
            with store.locked():
                state = store.load()
                automation = _state_automation(state)
                try:
                    snapshot = backend.get_snapshot(display_info)
                    active_path = backend.path_from_snapshot(snapshot)
                except BackendCapabilityError as exc:
                    return {
                        "enabled": True,
                        "action": "unsupported_capability",
                        "checked": False,
                        "error": exc.code,
                        "capability": exc.capability,
                        "message": str(exc),
                    }
                except BackendError as exc:
                    return {
                        "enabled": True,
                        "action": "snapshot_error",
                        "checked": False,
                        "error": "snapshot_error",
                        "message": str(exc),
                    }

                entry_state = state.get("displays", {}).get(key)
                tracked = (entry_state or {}).get("current", {}).get("path")
                catalog_id = self.service.catalog_wallpaper_id_from_path(active_path)
                owned = bool(
                    catalog_id
                    or (entry_state and tracked and active_path and _same_path(active_path, tracked))
                )
                if owned:
                    if catalog_id and (not tracked or not _same_path(active_path, tracked)):
                        # Crash recovery: the wallpaper was applied but state
                        # was not saved. Reconcile from the catalog metadata.
                        try:
                            catalog_entry = self.service._catalog().require(catalog_id)
                            original = dict(
                                catalog_entry.get("original_background") or {}
                            )
                            if original.get("snapshot"):
                                state.setdefault("displays", {})[key] = {
                                    "backend": backend.id,
                                    "display": display_info.to_dict(),
                                    "current": {
                                        "path": active_path,
                                        "applied_at": now_iso,
                                        "wallpaper_id": catalog_id,
                                        "background": dict(
                                            catalog_entry.get("background") or {}
                                        ),
                                    },
                                    "previous": original,
                                    "original_background": original,
                                }
                                entry_state = state["displays"][key]
                        except CatalogError:
                            pass
                    cancelled = self._cancel_pending(
                        automation, key, now=now_iso, reason="genwal_active"
                    )
                    automation["observed"][key] = {
                        "genwal_owned": True,
                        "active_path": active_path,
                        "wallpaper_id": catalog_id
                        or ((entry_state or {}).get("current") or {}).get(
                            "wallpaper_id", ""
                        ),
                        "fingerprint": canonical_snapshot_fingerprint(snapshot),
                        "observed_at": now_iso,
                    }
                    store.save(state)
                    result = {
                        "enabled": True,
                        "action": "genwal_active",
                        "checked": True,
                        "display_key": key,
                        "display": display_info.to_dict(),
                        "genwal_owned": True,
                        "wallpaper_id": automation["observed"][key]["wallpaper_id"],
                        "cancelled": cancelled,
                        "message": (
                            "Gen-Wal's wallpaper is active; no composition started."
                        ),
                    }
                    if log:
                        print(result["message"])
                    return result

                # Externally-owned wallpaper.
                source = self.service._snapshot_source(
                    backend, snapshot, display_info
                )
                current_fp = source.fingerprint
                observed = automation["observed"].get(key)
                pending = automation["pending"].get(key)
                changed = False
                initial = not isinstance(observed, dict)
                if not initial:
                    changed = bool(observed.get("genwal_owned")) or (
                        observed.get("fingerprint") != current_fp
                    )
                    if not changed and observed.get("fingerprint") != current_fp:
                        changed = True
                elif observed is not None:
                    initial = True

                # Cancel a stale job when the external source moved on.
                cancelled_record = None
                if isinstance(pending, dict) and pending.get("source_fingerprint") != current_fp:
                    cancelled_record = self._cancel_pending(
                        automation, key, now=now_iso, reason="source_changed"
                    )
                    pending = None
                    changed = True

                if isinstance(pending, dict) and pending.get("status") == "composing":
                    claimed_at = float(pending.get("claimed_at_ts", 0) or 0)
                    if now_ts - claimed_at < CLAIM_TIMEOUT_SECONDS:
                        return {
                            "enabled": True,
                            "action": "in_progress",
                            "checked": True,
                            "display_key": key,
                            "pending": pending,
                            "message": "A composition job is already in progress.",
                        }
                    # Recover an abandoned claim after a crash/timeout.
                    pending["status"] = "pending"
                    pending["attempt"] = int(pending.get("attempt", 0) or 0)
                    automation["observed"][key] = {
                        "genwal_owned": False,
                        "active_path": active_path,
                        "fingerprint": current_fp,
                        "supported": source.supported,
                        "observed_at": now_iso,
                    }

                if initial and not changed:
                    automation["observed"][key] = {
                        "genwal_owned": False,
                        "active_path": active_path,
                        "fingerprint": current_fp,
                        "supported": source.supported,
                        "error": None if source.supported else source.error,
                        "observed_at": now_iso,
                    }
                    if not source.supported:
                        automation["last_error"] = {
                            "at": now_iso,
                            "code": source.error or "unsupported_source",
                            "message": source.message,
                            "display_key": key,
                        }
                    store.save(state)
                    if not source.supported:
                        result = {
                            "enabled": True,
                            "action": "unsupported_source",
                            "checked": True,
                            "display_key": key,
                            "display": display_info.to_dict(),
                            "error": source.error or "unsupported_source",
                            "message": source.message,
                        }
                    else:
                        result = {
                            "enabled": True,
                            "action": "baseline",
                            "checked": True,
                            "display_key": key,
                            "display": display_info.to_dict(),
                            "genwal_owned": False,
                            "message": "Recorded the current external background as baseline.",
                        }
                    if log:
                        print(result["message"])
                    return result

                if changed:
                    if cancelled_record is not None:
                        pass
                    if not source.supported:
                        self._cancel_pending(
                            automation,
                            key,
                            now=now_iso,
                            reason=source.error or "unsupported_source",
                        )
                        automation["observed"][key] = {
                            "genwal_owned": False,
                            "active_path": active_path,
                            "fingerprint": current_fp,
                            "supported": False,
                            "error": source.error,
                            "observed_at": now_iso,
                        }
                        automation["last_error"] = {
                            "at": now_iso,
                            "code": source.error or "unsupported_source",
                            "message": source.message,
                            "display_key": key,
                        }
                        store.save(state)
                        return {
                            "enabled": True,
                            "action": "unsupported_source",
                            "checked": True,
                            "display_key": key,
                            "display": display_info.to_dict(),
                            "error": source.error or "unsupported_source",
                            "message": source.message,
                            "genwal_owned": False,
                        }
                    template_id = ""
                    template_fingerprint = ""
                    job_mode = auto_cfg["mode"]
                    if job_mode == "background_only":
                        candidate_template = self._refresh_template_id(
                            state, key, entry_state
                        )
                        (
                            template_id,
                            template_fingerprint,
                            target_error,
                        ) = self._validate_refresh_target(candidate_template)
                        if target_error is not None:
                            result = self._no_refresh_target(
                                store=store,
                                now_iso=now_iso,
                                key=key,
                                display_info=display_info,
                                message=target_error["message"],
                                detail=target_error["detail"],
                                template_id=candidate_template,
                                save_error=False,
                            )
                            automation["last_error"] = {
                                "at": now_iso,
                                "code": "no_refresh_target",
                                "detail": target_error["detail"],
                                "message": target_error["message"],
                                "display_key": key,
                            }
                            store.save(state)
                            if log:
                                print(result["message"])
                            return result
                    job = {
                        "id": f"job_{uuid.uuid4().hex[:12]}",
                        "status": "pending",
                        "mode": job_mode,
                        "display_key": key,
                        "backend": backend.id,
                        "display": display_info.to_dict(),
                        "detected_at": now_iso,
                        "detected_at_ts": now_ts,
                        "due_at": _now_iso(due_dt),
                        "due_at_ts": due_dt.timestamp(),
                        "delay_minutes": auto_cfg["delay_minutes"],
                        "source_fingerprint": current_fp,
                        "snapshot": snapshot,
                        "source_path": active_path,
                        "source": source.to_dict(),
                        "template_wallpaper_id": template_id,
                        "template_plan_fingerprint": template_fingerprint,
                        "attempt": 0,
                    }
                    automation["pending"][key] = job
                    automation["observed"][key] = {
                        "genwal_owned": False,
                        "active_path": active_path,
                        "fingerprint": current_fp,
                        "supported": True,
                        "observed_at": now_iso,
                    }
                    automation.pop("last_error", None)
                    store.save(state)
                    result = {
                        "enabled": True,
                        "action": "scheduled",
                        "mode": job_mode,
                        "checked": True,
                        "display_key": key,
                        "display": display_info.to_dict(),
                        "pending": job,
                        "cancelled": cancelled_record,
                        "message": (
                            "External background change detected; background-only "
                            "refresh scheduled after "
                            f"{auto_cfg['delay_minutes']} minutes."
                            if job_mode == "background_only"
                            else "External background change detected; composition "
                            f"scheduled after {auto_cfg['delay_minutes']} minutes."
                        ),
                    }
                    if log:
                        print(result["message"])
                    return result

                if not isinstance(pending, dict):
                    automation["observed"][key] = {
                        "genwal_owned": False,
                        "active_path": active_path,
                        "fingerprint": current_fp,
                        "supported": source.supported,
                        "observed_at": now_iso,
                    }
                    if not source.supported:
                        automation["last_error"] = {
                            "at": now_iso,
                            "code": source.error or "unsupported_source",
                            "message": source.message,
                            "display_key": key,
                        }
                    store.save(state)
                    if not source.supported:
                        result = {
                            "enabled": True,
                            "action": "unsupported_source",
                            "checked": True,
                            "display_key": key,
                            "display": display_info.to_dict(),
                            "error": source.error or "unsupported_source",
                            "message": source.message,
                        }
                    else:
                        result = {
                            "enabled": True,
                            "action": "observed" if not initial else "baseline",
                            "checked": True,
                            "display_key": key,
                            "display": display_info.to_dict(),
                            "genwal_owned": False,
                            "message": "Observed the current external background.",
                        }
                    if log:
                        print(result["message"])
                    return result

                # Pending job with unchanged source.
                if pending.get("status") == "ready" and pending.get("candidate_wallpaper_id"):
                    action = "apply_ready"
                    action_data = dict(pending)
                elif now_ts >= float(pending.get("due_at_ts", 0) or 0):
                    pending["status"] = "composing"
                    pending["claimed_at"] = now_iso
                    pending["claimed_at_ts"] = now_ts
                    pending["attempt"] = int(pending.get("attempt", 0) or 0) + 1
                    automation["observed"][key] = {
                        "genwal_owned": False,
                        "active_path": active_path,
                        "fingerprint": current_fp,
                        "supported": True,
                        "observed_at": now_iso,
                    }
                    store.save(state)
                    action = "compose"
                    action_data = dict(pending)
                else:
                    store.save(state)
                    result = {
                        "enabled": True,
                        "action": "waiting",
                        "checked": True,
                        "display_key": key,
                        "display": display_info.to_dict(),
                        "pending": pending,
                        "message": "Waiting for the configured delay to elapse.",
                    }
                    if log:
                        print(result["message"])
                    return result
        except (OSError, StateError) as exc:
            return {
                "enabled": True,
                "action": "state_error",
                "checked": False,
                "error": "state_error",
                "message": str(exc),
            }

        if action == "compose":
            job = action_data
            job_mode = str(job.get("mode") or auto_cfg["mode"])
            template_id = str(job.get("template_wallpaper_id") or "")
            try:
                if job_mode == "background_only":
                    if not template_id:
                        raise ContentPlanError(
                            "content_plan_unavailable",
                            "Pending background-only job has no refresh target.",
                        )
                    expected_template_fp = str(
                        job.get("template_plan_fingerprint") or ""
                    )
                    if expected_template_fp:
                        current_template_fp = (
                            self.service.get_content_plan_fingerprint(template_id)
                        )
                        if current_template_fp != expected_template_fp:
                            self._stale_cleanup(
                                key=key,
                                job_id=job["id"],
                                candidate_id=None,
                                reason="no_refresh_target:template_plan_changed",
                                now=now_iso,
                            )
                            return self._no_refresh_target(
                                store=store,
                                now_iso=now_iso,
                                key=key,
                                display_info=display_info,
                                message=(
                                    "Background-only refresh target content plan "
                                    "changed before the job was due; nothing was applied."
                                ),
                                detail="template_plan_changed",
                                template_id=template_id,
                            )
                    composed: ComposeResult | RefreshResult = (
                        self.service.refresh_wallpaper(
                            template_id,
                            display=display_info,
                            reason="automation_external_change",
                        )
                    )
                else:
                    composed = self.service.compose_current_wallpaper()
            except BackendCapabilityError as exc:
                code = exc.code
                message = str(exc)
                self._stale_cleanup(
                    key=key,
                    job_id=job["id"],
                    candidate_id=None,
                    reason=f"compose_failed:{code}",
                    now=now_iso,
                )
                return {
                    "enabled": True,
                    "action": "unsupported_capability",
                    "checked": True,
                    "display_key": key,
                    "error": code,
                    "capability": exc.capability,
                    "message": message,
                }
            except (ContentPlanError, CatalogError) as exc:
                code = getattr(exc, "code", "compose_failed")
                if job_mode == "background_only":
                    message = (
                        "Background-only refresh target has no valid content "
                        f"plan: {getattr(exc, 'message', str(exc))}"
                    )
                    self._stale_cleanup(
                        key=key,
                        job_id=job["id"],
                        candidate_id=None,
                        reason=f"no_refresh_target:{code}",
                        now=now_iso,
                    )
                    return self._no_refresh_target(
                        store=store,
                        now_iso=now_iso,
                        key=key,
                        display_info=display_info,
                        message=message,
                        detail=code,
                        template_id=template_id,
                    )
                message = getattr(exc, "message", str(exc))
                self._stale_cleanup(
                    key=key,
                    job_id=job["id"],
                    candidate_id=None,
                    reason=f"compose_failed:{code}",
                    now=now_iso,
                )
                self._record_compose_error(
                    store,
                    now_iso=now_iso,
                    key=key,
                    code=code,
                    message=message,
                )
                return {
                    "enabled": True,
                    "action": "compose_failed",
                    "checked": True,
                    "display_key": key,
                    "error": code,
                    "message": message,
                }
            except (BackgroundError, ContentError) as exc:
                code = getattr(exc, "code", "compose_failed")
                message = getattr(exc, "message", str(exc))
                self._stale_cleanup(
                    key=key,
                    job_id=job["id"],
                    candidate_id=None,
                    reason=f"compose_failed:{code}",
                    now=now_iso,
                )
                self._record_compose_error(
                    store,
                    now_iso=now_iso,
                    key=key,
                    code=code,
                    message=message,
                )
                return {
                    "enabled": True,
                    "action": "compose_failed",
                    "checked": True,
                    "display_key": key,
                    "error": code,
                    "message": message,
                }

            candidate_id = composed.wallpaper_id
            # Publish candidate ID so a restart can apply it without composing
            # again. If the job was cancelled/replaced meanwhile, discard it.
            keep = False
            try:
                with store.locked():
                    state = store.load()
                    automation = _state_automation(state)
                    pending = automation["pending"].get(key)
                    if (
                        isinstance(pending, dict)
                        and pending.get("id") == job["id"]
                        and pending.get("status") == "composing"
                    ):
                        pending["status"] = "ready"
                        pending["candidate_wallpaper_id"] = candidate_id
                        pending["candidate_path"] = composed.path
                        pending["composed_at"] = now_iso
                        store.save(state)
                        keep = True
            except (OSError, StateError):
                keep = False
            if not keep:
                self._discard_candidate(candidate_id)
                return {
                    "enabled": True,
                    "action": "stale_cancelled",
                    "checked": True,
                    "display_key": key,
                    "job_id": job["id"],
                    "message": "The pending job changed during composition; candidate discarded.",
                }
            job["candidate_wallpaper_id"] = candidate_id
            job["source_fingerprint"] = (
                automation.get("pending", {}).get(key, {}).get("source_fingerprint")
                if isinstance(automation, dict)
                else job.get("source_fingerprint")
            ) or job.get("source_fingerprint")

        # Conditional apply (either freshly composed or recovered ready job).
        job = action_data if action == "apply_ready" else job
        candidate_id = job.get("candidate_wallpaper_id")
        expected_fp = job.get("source_fingerprint", "")
        if not candidate_id:
            self._stale_cleanup(
                key=key,
                job_id=job.get("id", ""),
                candidate_id=None,
                reason="missing_candidate",
                now=now_iso,
            )
            return {
                "enabled": True,
                "action": "stale_cancelled",
                "checked": True,
                "display_key": key,
                "message": "Pending job had no candidate wallpaper.",
            }
        apply_result: ApplyResult = self.service.apply_wallpaper_conditional(
            candidate_id,
            expected_fingerprint=expected_fp,
            job_id=job.get("id", ""),
            display=display_info,
        )
        if apply_result.applied:
            applied_mode = str(job.get("mode") or auto_cfg["mode"])
            result = {
                "enabled": True,
                "action": "applied",
                "mode": applied_mode,
                "checked": True,
                "display_key": key,
                "display": display_info.to_dict(),
                "applied": True,
                "wallpaper_id": candidate_id,
                "path": apply_result.path,
                "job_id": job.get("id", ""),
                "message": (
                    "Refreshed wallpaper applied after external change."
                    if applied_mode == "background_only"
                    else "Composed wallpaper applied after external change."
                ),
            }
            if applied_mode == "background_only" and job.get("template_wallpaper_id"):
                result["refresh_of"] = job.get("template_wallpaper_id")
            if log:
                print(result["message"])
            return result

        error_code = apply_result.error or "apply_failed"
        if error_code in ("source_changed", "genwal_active", "job_cancelled", "unsupported_source"):
            self._stale_cleanup(
                key=key,
                job_id=job.get("id", ""),
                candidate_id=candidate_id,
                reason=error_code,
                now=now_iso,
            )
            return {
                "enabled": True,
                "action": "stale_cancelled",
                "checked": True,
                "display_key": key,
                "display": display_info.to_dict(),
                "error": error_code,
                "job_id": job.get("id", ""),
                "message": apply_result.message,
            }
        return {
            "enabled": True,
            "action": "apply_failed",
            "checked": True,
            "display_key": key,
            "display": display_info.to_dict(),
            "error": error_code,
            "job_id": job.get("id", ""),
            "message": apply_result.message,
        }


def render_systemd_units(cli_path: str, interval_minutes: int) -> tuple[str, str]:
    """Return (service_unit, timer_unit) for periodic lightweight checks."""
    interval_minutes = max(1, int(interval_minutes))
    service = f"""[Unit]
Description=Gen-Wal external wallpaper change check

[Service]
Type=oneshot
ExecStart={cli_path} auto-compose check
"""
    timer = f"""[Unit]
Description=Check for external wallpaper changes

[Timer]
OnBootSec=2min
OnUnitActiveSec={interval_minutes}min
Persistent=true

[Install]
WantedBy=timers.target
"""
    return service, timer


def write_systemd_units(
    cli_path: str,
    interval_minutes: int,
    *,
    unit_dir: str | None = None,
) -> tuple[str, str]:
    directory = unit_dir or os.path.expanduser("~/.config/systemd/user")
    os.makedirs(directory, exist_ok=True)
    service_text, timer_text = render_systemd_units(cli_path, interval_minutes)
    service_path = os.path.join(directory, "gen-wal-auto-compose.service")
    timer_path = os.path.join(directory, "gen-wal-auto-compose.timer")
    with open(service_path, "w", encoding="utf-8") as handle:
        handle.write(service_text)
    with open(timer_path, "w", encoding="utf-8") as handle:
        handle.write(timer_text)
    return service_path, timer_path


def remove_systemd_units(*, unit_dir: str | None = None) -> list[str]:
    directory = unit_dir or os.path.expanduser("~/.config/systemd/user")
    removed = []
    for name in (
        "gen-wal-auto-compose.service",
        "gen-wal-auto-compose.timer",
    ):
        path = os.path.join(directory, name)
        if os.path.exists(path):
            os.remove(path)
            removed.append(path)
    return removed


def _same_path(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except OSError:
        return os.path.abspath(left) == os.path.abspath(right)
