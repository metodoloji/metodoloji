#!/usr/bin/env python3
"""Jev runtime: the one network boundary, and everything that guards it.

Layering (docs/specs/spec-jev-integration/implementation.md):

    jev_questions.py   prompts + thresholds (data only)
    jev_runtime.py     config, key, redaction, cache, budget, transport, artifacts
    jev.py             CLI and surface orchestration

No module under `hooks/engine/**` may import this file, and nothing here is
called from a hook. `ask()` never raises: every failure becomes an unavailable
result that a caller can print and ignore.

Stdlib only. `urllib.request` is imported here and nowhere else under hooks/.
"""

from __future__ import annotations

import datetime
import hashlib
import importlib.util
import json
import math
import os
import pathlib
import re
import ssl
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass

import jev_questions as q

API_URL = "https://api.typesafe.ai/v1/systemone"
MIB = 1024 * 1024
MAX_BODY_BYTES = 2 * MIB
MAX_RESPONSE_BODY = 1 * MIB
MAX_ERROR_BODY = 8 * 1024
MAX_ERROR_DETAIL = 200
RETRY_STATUSES = (429, 529)
RETRY_DELAY_SECONDS = 0.5
MEMO_SECONDS = 24 * 60 * 60

_HERE = pathlib.Path(__file__).resolve().parent
_PLUGIN_ROOT = _HERE.parent.parent


# ── small helpers ────────────────────────────────────────────────────────────

def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_date(now: float) -> str:
    return datetime.datetime.fromtimestamp(
        now, datetime.timezone.utc).date().isoformat()


def utc_stamp(now: float) -> str:
    return datetime.datetime.fromtimestamp(
        now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write(path: pathlib.Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".jev-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _plugin_version() -> str:
    try:
        import tomllib
        with open(_PLUGIN_ROOT / "pyproject.toml", "rb") as fh:
            return str(tomllib.load(fh).get("project", {}).get("version", "unknown"))
    except Exception:
        return "unknown"


# ── configuration ────────────────────────────────────────────────────────────

KNOWN_SURFACES = tuple(q.SURFACES)
DEFAULT_SURFACES: tuple[str, ...] = ()
DEFAULT_MODEL = "jev-1.14.0"
EGRESS_MODES = ("off", "redacted", "full")

_INT_BOUNDS = {
    "timeout_ms": (250, 10000, 2500),
    "max_state_chars": (1000, 60000, 24000),
    "daily_call_cap": (0, 5000, 200),
    "cache_ttl_hours": (0, 8760, 168),
}


class ConfigError(Exception):
    """A value that cannot be repaired without the operator."""


@dataclass(frozen=True)
class JevConfig:
    enabled: bool = False
    surfaces: tuple[str, ...] = DEFAULT_SURFACES
    model: str = DEFAULT_MODEL
    timeout_ms: int = 2500
    max_state_chars: int = 24000
    egress: str = "off"
    daily_call_cap: int = 200
    cache_ttl_hours: int = 168
    error: str | None = None
    error_detail: str | None = None

    def static_gate(self, surface: str) -> str | None:
        """Everything that can be decided without a network attempt or a key."""
        if self.error:
            return self.error
        if not self.enabled or self.egress == "off":
            return "disabled"
        if surface not in q.SURFACES:
            return "unknown-surface"
        if surface not in self.surfaces:
            return "surface-not-allowed"
        return None

    def network_gate(self, surface: str, *, key_present: bool,
                     budget_exhausted: bool = False) -> str | None:
        code = self.static_gate(surface)
        if code:
            return code
        if not key_present:
            return "no-key"
        if budget_exhausted:
            return "budget-exhausted"
        return None


def _resolve_config_module():
    path = _HERE / "resolve_config.py"
    spec = importlib.util.spec_from_file_location("jev_resolve_config", path)
    if spec is None or spec.loader is None:
        raise ConfigError("resolve_config.py is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _as_bool(raw, warnings: list[str]) -> bool:
    if type(raw) is bool:
        return raw
    raise ConfigError(f"enabled must be true or false, got {type(raw).__name__}")


def _as_int(key: str, raw, warnings: list[str]) -> int:
    low, high, default = _INT_BOUNDS[key]
    if type(raw) is not int:
        raise ConfigError(f"{key} must be an integer, got {type(raw).__name__}")
    if raw < low or raw > high:
        clamped = min(high, max(low, raw))
        warnings.append(f"{key}={raw} clamped to {clamped} ({low}..{high})")
        return clamped
    return raw


def config_from_raw(raw: dict | None) -> tuple[JevConfig, list[str]]:
    """Validate a `[jev]` table. Raises ConfigError only on unrepairable values."""
    warnings: list[str] = []
    if raw is None:
        return JevConfig(), warnings
    if not isinstance(raw, dict):
        raise ConfigError("[jev] must be a table")

    enabled = _as_bool(raw.get("enabled", False), warnings)

    surfaces: list[str] = []
    raw_surfaces = raw.get("surfaces", [])
    if not isinstance(raw_surfaces, list):
        warnings.append("surfaces must be a list; ignored")
        raw_surfaces = []
    for item in raw_surfaces:
        if not isinstance(item, str):
            warnings.append(f"surfaces entry {item!r} is not a string; ignored")
            continue
        name = item.strip().lower()
        if name not in q.SURFACES:
            warnings.append(f"unknown surface {name!r}; ignored")
            continue
        if name not in surfaces:
            surfaces.append(name)

    model = raw.get("model", DEFAULT_MODEL)
    if not isinstance(model, str) or not re.fullmatch(r"jev-\d+\.\d+\.\d+", model.strip()):
        raise ConfigError(
            "model must be a pinned version like jev-1.14.0 "
            "(jev-latest is not allowed)")
    model = model.strip()

    egress = raw.get("egress", "off")
    if not isinstance(egress, str) or egress.strip().lower() not in EGRESS_MODES:
        raise ConfigError("egress must be one of off, redacted, full")
    egress = egress.strip().lower()

    values = {
        "timeout_ms": raw.get("timeout_ms", 2500),
        "max_state_chars": raw.get("max_state_chars", 24000),
        "daily_call_cap": raw.get("daily_call_cap", 200),
        "cache_ttl_hours": raw.get("cache_ttl_hours", 168),
    }
    parsed = {key: _as_int(key, value, warnings) for key, value in values.items()}

    return JevConfig(
        enabled=enabled,
        surfaces=tuple(surfaces),
        model=model,
        egress=egress,
        **parsed,
    ), warnings


def load_config(project_root: pathlib.Path | str) -> tuple[JevConfig, list[str]]:
    """Resolve `[jev]` through the project layer (project wins over plugin)."""
    root = pathlib.Path(project_root)
    try:
        resolved = _resolve_config_module().resolve(root, keys=["jev"])
        raw = resolved.get("jev")
        return config_from_raw(raw)
    except ConfigError as exc:
        return JevConfig(error="config-error", error_detail=str(exc)), []
    except Exception as exc:  # resolution must never raise into a surface
        return JevConfig(error="config-error",
                         error_detail=f"{type(exc).__name__}: {exc}"), []


# ── credentials ──────────────────────────────────────────────────────────────

def _clean_key(value: str) -> str | None:
    key = value.strip()
    if not key or len(key) > 512:
        return None
    if any(ord(ch) < 0x20 for ch in key):
        return None
    return key


def load_key(project_root: pathlib.Path | str) -> tuple[str | None, str, str | None]:
    """Return (key, source, error_code). The key is never logged by this module."""
    env_key = os.environ.get("TYPESAFE_API_KEY", "")
    key = _clean_key(env_key)
    if key:
        return key, "env", None
    if env_key.strip():
        return None, "absent", "key-invalid"

    file_env = os.environ.get("TYPESAFE_API_KEY_FILE", "").strip()
    path = pathlib.Path(file_env) if file_env else (
        pathlib.Path(project_root) / ".metodoloji" / "jev-key")
    if not path.exists():
        return None, "absent", "key-missing" if file_env else None
    try:
        if not path.is_file():
            return None, "absent", "key-invalid"
        if os.name == "posix":
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o077:
                return None, "file", "key-permissions"
        if path.stat().st_size > 4096:
            return None, "file", "key-invalid"
        key = _clean_key(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None, "file", "key-invalid"
    if not key:
        return None, "file", "key-invalid"
    return key, "file", None


def key_source(project_root: pathlib.Path | str) -> str:
    key, source, error = load_key(project_root)
    if error:
        return f"error ({error})"
    if key:
        return f"present ({source})"
    return "absent"


def key_fingerprint(key: str) -> str:
    return sha256_text(key)[:12]


# ── redaction ────────────────────────────────────────────────────────────────

_PATH_SECRET_STEMS = frozenset({
    "token", "tokens", "secret", "secrets", "credential", "credentials",
    "apikey", "api-key", "private-key", "privatekey",
})
_PATH_SECRET_SUFFIXES = ("-key", "_key", "-secret", "_secret", "-token", "_token")

_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]+-----.*?-----END [A-Z0-9 ]+-----",
    re.DOTALL)
_TOKEN_RES = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghs)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
)
_ASSIGNMENT_RE = re.compile(
    r"(?im)^([ \t]*(?:export[ \t]+)?[A-Za-z0-9_.-]*"
    r"(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL)"
    r"[A-Za-z0-9_.-]*[ \t]*[:=][ \t]*)(\S+)")
_ENTROPY_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{32,}")
_REDACTED_PREFIX = "[REDACTED"


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = Counter(value)
    total = len(value)
    return -sum((count / total) * math.log2(count / total)
                for count in counts.values())


def _path_token_is_secret(token: str) -> bool:
    if "/" not in token and "\\" not in token and not token.lower().startswith(
            (".env", "id_rsa")):
        return False
    lowered = token.lower()
    for segment in re.split(r"[/\\]+", lowered):
        if not segment:
            continue
        if segment == ".metodoloji" or segment.startswith(".env"):
            return True
        if segment == "id_rsa" or segment.startswith("id_rsa."):
            return True
        if segment.endswith((".pem", ".key")):
            return True
        stem = segment.rsplit(".", 1)[0] if "." in segment else segment
        if stem in _PATH_SECRET_STEMS or stem.endswith(_PATH_SECRET_SUFFIXES):
            return True
    return False


def _redact_paths(text: str) -> str:
    parts = re.split(r"(\s+)", text)
    for index, part in enumerate(parts):
        if not part or part.isspace():
            continue
        core = part.strip("`'\"()[]{}<>,;:")
        if not core or core.startswith(_REDACTED_PREFIX):
            continue
        if _path_token_is_secret(core):
            parts[index] = part.replace(core, "[REDACTED:PATH]")
    return "".join(parts)


def redact_text(text: str) -> str:
    """Deterministic, idempotent secret removal for anything leaving the machine."""
    if not isinstance(text, str) or not text:
        return text
    value = _PEM_RE.sub("[REDACTED:PEM]", text)
    value = _redact_paths(value)
    for pattern in _TOKEN_RES:
        value = pattern.sub("[REDACTED:TOKEN]", value)
    value = _ASSIGNMENT_RE.sub(lambda m: m.group(1) + "[REDACTED:VALUE]", value)
    value = _ENTROPY_TOKEN_RE.sub(
        lambda m: "[REDACTED:HIGH-ENTROPY]"
        if not m.group(0).startswith(_REDACTED_PREFIX)
        and _entropy(m.group(0)) >= 3.5 else m.group(0),
        value)
    return value


def redact_obj(value):
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_obj(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_obj(item) for key, item in value.items()}
    return value


def _string_handles(value):
    """(container, key, text) for every string, in insertion order."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, str):
                yield (value, index, item)
            else:
                yield from _string_handles(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                yield (value, key, item)
            else:
                yield from _string_handles(item)


def prepare_state(state: dict, config: JevConfig) -> tuple[dict, bool]:
    """Redact, cap per field, then cap the whole serialized state."""
    prepared = redact_obj(state)
    truncated = False

    def cap_fields(value):
        nonlocal truncated
        if isinstance(value, str):
            if len(value) > q.MAX_FIELD_CHARS:
                truncated = True
                return value[: q.MAX_FIELD_CHARS - 14] + "…[truncated]"
            return value
        if isinstance(value, list):
            return [cap_fields(item) for item in value]
        if isinstance(value, dict):
            return {key: cap_fields(item) for key, item in value.items()}
        return value

    prepared = cap_fields(prepared)
    text = canonical_json(prepared)
    attempts = 0
    while len(text) > config.max_state_chars and attempts < 200:
        attempts += 1
        handles = [handle for handle in _string_handles(prepared)
                   if isinstance(handle, tuple) and handle[2]]
        if not handles:
            break
        container, key, current = handles[-1]
        over = len(text) - config.max_state_chars
        keep = max(0, len(current) - over - 14)
        container[key] = (current[:keep] + "…[truncated]") if keep else ""
        truncated = True
        new_text = canonical_json(prepared)
        if new_text == text:
            break
        text = new_text
    return prepared, truncated


# ── cache ────────────────────────────────────────────────────────────────────

class Cache:
    def __init__(self, project_root, ttl_hours: int, now=time.time):
        self.dir = pathlib.Path(project_root) / ".metodoloji" / "jev-cache"
        self.ttl_hours = int(ttl_hours)
        self.now = now

    def _path(self, cache_key: str) -> pathlib.Path:
        return self.dir / cache_key[:2] / f"{cache_key}.json"

    def key(self, model: str, state: dict, questions: dict) -> str:
        material = {
            "v": 1,
            "prompt_version": q.PROMPT_VERSION,
            "model": model,
            "state": state,
            "questions": questions,
        }
        return sha256_text(canonical_json(material))

    def get(self, cache_key: str) -> dict | None:
        if self.ttl_hours <= 0:
            return None
        path = self._path(cache_key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            self._discard(path)
            return None
        try:
            if data.get("schema") != q.SCHEMA_CACHE:
                raise ValueError("bad schema")
            created = float(data["created_at"])
            ttl = float(data["ttl_hours"])
            answers = data["answers"]
            if (data.get("cache_key") != cache_key
                    or not isinstance(answers, dict) or not answers
                    or not math.isfinite(created) or not math.isfinite(ttl)
                    or ttl < 0):
                raise ValueError("bad envelope")
        except (KeyError, TypeError, ValueError):
            self._discard(path)
            return None
        if self.now() > created + ttl * 3600:
            self._discard(path)
            return None
        return {"answers": answers, "model": data.get("model"),
                "usage": data.get("usage") or {}}

    def put(self, cache_key: str, model: str, answers: dict, usage: dict) -> None:
        if self.ttl_hours <= 0 or not answers:
            return
        envelope = {
            "schema": q.SCHEMA_CACHE,
            "cache_key": cache_key,
            "created_at": self.now(),
            "ttl_hours": self.ttl_hours,
            "model": model,
            "answers": answers,
            "usage": usage,
        }
        try:
            _atomic_write(self._path(cache_key),
                          json.dumps(envelope, ensure_ascii=False))
        except OSError:
            pass

    def _discard(self, path: pathlib.Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    def purge(self, expired_only: bool = False) -> int:
        if not self.dir.is_dir():
            return 0
        removed = 0
        for path in self.dir.rglob("*.json"):
            try:
                if expired_only:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if self.now() <= float(data["created_at"]) + float(
                            data["ttl_hours"]) * 3600:
                        continue
                path.unlink()
                removed += 1
            except (OSError, ValueError, KeyError, TypeError):
                self._discard(path)
                removed += 1
        return removed

    def count(self) -> int:
        if not self.dir.is_dir():
            return 0
        return sum(1 for _ in self.dir.rglob("*.json"))


# ── budget and failure memo ──────────────────────────────────────────────────

class Budget:
    def __init__(self, project_root, cap: int, now=time.time):
        self.path = pathlib.Path(project_root) / ".metodoloji" / "jev-budget.json"
        self.cap = int(cap)
        self.now = now

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            return {
                "utc_date": str(data.get("utc_date") or ""),
                "calls": max(0, int(data.get("calls") or 0)),
            }
        except (OSError, ValueError):
            return {"utc_date": "", "calls": 0}

    def _write(self, calls: int) -> None:
        data = {"schema": q.SCHEMA_BUDGET, "utc_date": utc_date(self.now()),
                "calls": calls}
        try:
            _atomic_write(self.path, json.dumps(data))
        except OSError:
            pass

    def reserve(self) -> str | None:
        if self.cap <= 0:
            return "budget-exhausted"
        today = utc_date(self.now())
        data = self._read()
        calls = 0 if data["utc_date"] != today else data["calls"]
        if calls >= self.cap:
            return "budget-exhausted"
        self._write(calls + 1)
        return None

    def snapshot(self) -> dict:
        today = utc_date(self.now())
        data = self._read()
        calls = 0 if data["utc_date"] != today else data["calls"]
        return {"utc_date": today, "calls": calls, "cap": self.cap}


class Memo:
    """24h auth/payment failure memo, invalidated when the key changes."""

    def __init__(self, project_root, now=time.time):
        self.path = pathlib.Path(project_root) / ".metodoloji" / "jev-state.json"
        self.now = now

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        try:
            _atomic_write(self.path, json.dumps(data, ensure_ascii=False))
        except OSError:
            pass

    def blocked(self, fingerprint: str) -> str | None:
        data = self._read()
        if data.get("key_fingerprint") not in (None, fingerprint):
            self._write({})
            return None
        now = self.now()
        for field_name, code in (("auth_failed_until", "unauthorized"),
                                 ("payment_failed_until", "payment-required")):
            try:
                if float(data.get(field_name) or 0) > now:
                    return code
            except (TypeError, ValueError):
                continue
        return None

    def mark(self, error: str, fingerprint: str) -> None:
        field_name = {"unauthorized": "auth_failed_until",
                      "payment-required": "payment_failed_until"}.get(error)
        if not field_name:
            return
        data = self._read()
        data[field_name] = self.now() + MEMO_SECONDS
        data["key_fingerprint"] = fingerprint
        data["last_error"] = error
        self._write(data)

    def clear(self) -> None:
        data = self._read()
        if data.get("auth_failed_until") or data.get("payment_failed_until"):
            self._write({})


# ── transport ────────────────────────────────────────────────────────────────

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _default_transport(url: str, headers: dict, body: bytes,
                       timeout_s: float) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout_s) as response:
            return (response.status, dict(response.headers),
                    response.read(MAX_RESPONSE_BODY))
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read(MAX_ERROR_BODY)


def _error_detail(payload: bytes) -> str:
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    raw = data.get("error") or data.get("message") or ""
    if isinstance(raw, dict):
        raw = raw.get("message") or raw.get("type") or ""
    detail = redact_text(str(raw))[:MAX_ERROR_DETAIL]
    return detail.replace("\n", " ").strip()


def _status_error(status: int) -> str | None:
    if 200 <= status < 300:
        return None
    return {
        400: "bad-request",
        401: "unauthorized",
        402: "payment-required",
        413: "payload-too-large",
        415: "unsupported-encoding",
        422: "invalid-question",
        429: "rate-limited",
        529: "overloaded",
        500: "server-error",
        502: "server-error",
        503: "server-error",
        504: "server-error",
    }.get(status, "redirect" if 300 <= status < 400 else "server-error")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _probability(value) -> float | None:
    """A finite number in [0, 1], else None."""
    if not _is_number(value):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        return None
    return number


def parse_answers(questions: dict, raw_answers) -> dict:
    """Keep only well-formed answers; one bad answer never sinks the batch."""
    if not isinstance(raw_answers, dict):
        return {}
    kept: dict = {}
    for name, question in questions.items():
        raw = raw_answers.get(name)
        if not isinstance(raw, dict):
            continue
        kind = question.get("type")
        if kind == "noul":
            value = _probability(raw.get("noul"))
            if value is not None:
                kept[name] = {"type": "noul", "noul": value}
        elif kind == "choice":
            choice = raw.get("choice")
            options = question.get("criteria") or {}
            if not isinstance(choice, str) or choice not in options:
                continue
            probabilities = raw.get("probabilities")
            clean = {}
            if isinstance(probabilities, dict):
                for key, value in probabilities.items():
                    probability = _probability(value)
                    if key in options and probability is not None:
                        clean[key] = probability
            item = {"type": "choice", "choice": choice,
                    "probabilities": clean}
            confidence = _probability(raw.get("confidence"))
            if confidence is not None:
                item["confidence"] = confidence
            kept[name] = item
        elif kind == "score":
            score = raw.get("score")
            if isinstance(score, bool):
                continue
            text = str(score)
            if text not in ("0", "1", "2"):
                continue
            item = {"type": "score", "score": int(text)}
            probabilities = raw.get("probabilities")
            if isinstance(probabilities, dict):
                clean = {}
                for key, value in probabilities.items():
                    probability = _probability(value)
                    if str(key) in ("0", "1", "2") and probability is not None:
                        clean[str(key)] = probability
                item["probabilities"] = clean
            confidence = _probability(raw.get("confidence"))
            if confidence is not None:
                item["confidence"] = confidence
            kept[name] = item
    return kept


def _unavailable(error: str, *, detail: str = "", request_sha: str = "",
                 state_sha: str = "", model: str = "", prompt_version: int = 0,
                 truncated: bool = False, elapsed_ms: int = 0) -> dict:
    return {
        "ok": False,
        "answers": {},
        "model": model or None,
        "model_requested": None,
        "usage": {},
        "error": error,
        "detail": redact_text(detail)[:MAX_ERROR_DETAIL],
        "cached": False,
        "request_sha256": request_sha,
        "state_sha256": state_sha,
        "elapsed_ms": elapsed_ms,
        "prompt_version": prompt_version,
        "state_truncated": truncated,
        "partial": False,
    }


def ask(*, surface: str, state: dict, questions: dict, config: JevConfig,
        project_root, transport=None, now=time.time,
        no_cache: bool = False) -> dict:
    """One judged request. Never raises; every failure is an unavailable result."""
    started = now()
    prompt_version = q.PROMPT_VERSION
    state_sha = sha256_text(canonical_json(state if isinstance(state, dict) else {}))
    request_sha = ""

    def fail(error: str, detail: str = "") -> dict:
        return _unavailable(
            error, detail=detail, request_sha=request_sha, state_sha=state_sha,
            model=config.model, prompt_version=prompt_version,
            elapsed_ms=int((now() - started) * 1000))

    if not isinstance(questions, dict) or not questions:
        return fail("invalid-question", "no questions")
    if len(questions) > q.MAX_QUESTIONS:
        return fail("invalid-question",
                    f"{len(questions)} questions exceed {q.MAX_QUESTIONS}")

    prepared, truncated = prepare_state(state if isinstance(state, dict) else {},
                                        config)
    state_sha = sha256_text(canonical_json(prepared))
    body = {"model": config.model, "state": prepared, "questions": questions}
    body_text = canonical_json(body)
    body_bytes = body_text.encode("utf-8")
    request_sha = sha256_bytes(body_bytes)

    # The static gate is checked AFTER hashing so even a disabled run produces
    # a traceable artifact (the hash of the request it would have sent).
    code = config.static_gate(surface)
    if code:
        return fail(code, config.error_detail or "")
    if len(body_bytes) > MAX_BODY_BYTES:
        return fail("payload-too-large",
                    f"{len(body_bytes)} bytes exceed {MAX_BODY_BYTES}")

    cache = Cache(project_root, config.cache_ttl_hours, now=now)
    cache_key = cache.key(config.model, prepared, questions)
    if not no_cache:
        hit = cache.get(cache_key)
        if hit:
            return {
                "ok": True,
                "answers": hit["answers"],
                "model": hit.get("model") or config.model,
                "model_requested": config.model,
                "usage": hit.get("usage") or {},
                "error": None,
                "detail": "",
                "cached": True,
                "request_sha256": request_sha,
                "state_sha256": state_sha,
                "elapsed_ms": int((now() - started) * 1000),
                "prompt_version": prompt_version,
                "state_truncated": truncated,
                "partial": False,
            }

    key, _source, key_error = load_key(project_root)
    if key_error:
        return fail(key_error, "credential rejected or unavailable")
    if not key:
        return fail("no-key", "no TYPESAFE_API_KEY and no .metodoloji/jev-key")

    fingerprint = key_fingerprint(key)
    memo = Memo(project_root, now=now)
    blocked = memo.blocked(fingerprint)
    if blocked:
        return fail(blocked, "previous failure is still memoized")

    budget = Budget(project_root, config.daily_call_cap, now=now)
    budget_error = budget.reserve()
    if budget_error:
        return fail(budget_error,
                    f"daily cap {config.daily_call_cap} reached")

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"metodoloji-jev/{_plugin_version()}",
    }
    call = transport or _default_transport
    status = 0
    payload = b""
    calls = 0
    while True:
        calls += 1
        try:
            status, _headers, payload = call(
                API_URL, headers, body_bytes, config.timeout_ms / 1000)
        except TimeoutError:
            return fail("timeout", "request timed out")
        except ssl.SSLError:
            return fail("tls", "TLS verification failed")
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            return fail("network", f"{type(reason).__name__}: {reason}")
        except OSError as exc:
            return fail("network", f"{type(exc).__name__}: {exc}")
        except Exception as exc:  # a broken transport must not escape
            return fail("network", f"{type(exc).__name__}: {exc}")
        if status in RETRY_STATUSES and calls == 1:
            time.sleep(RETRY_DELAY_SECONDS)
            continue
        break

    error = _status_error(status)
    if error:
        detail = _error_detail(payload)
        if error in ("unauthorized", "payment-required"):
            memo.mark(error, fingerprint)
        return fail(error, f"HTTP {status}" + (f": {detail}" if detail else ""))

    try:
        data = json.loads(payload.decode("utf-8"))
        raw_answers = data["answers"]
    except (AttributeError, TypeError, ValueError, KeyError,
            UnicodeDecodeError):
        return fail("invalid-response", "response is not a Jev answer object")
    answers = parse_answers(questions, raw_answers)
    if not answers:
        return fail("invalid-response", "no answer matched the requested shape")

    model_answered = data.get("model") if isinstance(data.get("model"), str) else ""
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    memo.clear()
    cache.put(cache_key, model_answered or config.model, answers, usage)
    return {
        "ok": True,
        "answers": answers,
        "model": model_answered or config.model,
        "model_requested": config.model,
        "usage": usage,
        "error": None,
        "detail": "",
        "cached": False,
        "request_sha256": request_sha,
        "state_sha256": state_sha,
        "elapsed_ms": int((now() - started) * 1000),
        "prompt_version": prompt_version,
        "state_truncated": truncated,
        "partial": False,
    }


# ── judgment artifact ────────────────────────────────────────────────────────

_ARTIFACT_KEYS = (
    "schema", "prompt_version", "surface", "surface_version", "target",
    "model_requested", "model_answered", "asked_at", "request_sha256",
    "state_sha256", "state_truncated", "untrusted_inputs", "batches",
    "partial", "answers", "signals", "unavailable",
)
_FORBIDDEN_KEYS = frozenset({"decision", "verdict", "approved",
                             "gate_evidence", "token"})
_FORBIDDEN_VALUES = re.compile(r"\b(APPROVED|DENY|REJECTED|PASS|FAIL|verified)\b")


def new_artifact(*, surface: str, target: dict, result: dict, answers: dict,
                 signals: list[dict], now=time.time,
                 untrusted_inputs=(), batches: int = 1,
                 partial: bool = False) -> dict:
    unavailable = None
    if not result.get("ok"):
        unavailable = {
            "reason": str(result.get("error") or "unavailable"),
            "detail": str(result.get("detail") or "")[:MAX_ERROR_DETAIL],
        }
    return {
        "schema": q.SCHEMA_ARTIFACT,
        "prompt_version": int(result.get("prompt_version") or q.PROMPT_VERSION),
        "surface": surface,
        "surface_version": 1,
        "target": dict(target),
        "model_requested": result.get("model_requested") or result.get("model"),
        "model_answered": result.get("model"),
        "asked_at": utc_stamp(now()),
        "request_sha256": result.get("request_sha256") or "",
        "state_sha256": result.get("state_sha256") or "",
        "state_truncated": bool(result.get("state_truncated")),
        "untrusted_inputs": list(untrusted_inputs),
        "batches": int(batches),
        "partial": bool(partial),
        "answers": {} if unavailable else dict(answers),
        "signals": [] if unavailable else list(signals),
        "unavailable": unavailable,
    }


def validate_artifact(artifact: dict) -> list[str]:
    issues: list[str] = []
    if not isinstance(artifact, dict):
        return ["artifact is not an object"]
    for key in _ARTIFACT_KEYS:
        if key not in artifact:
            issues.append(f"missing key {key}")
    if artifact.get("schema") != q.SCHEMA_ARTIFACT:
        issues.append("wrong schema")
    if artifact.get("surface") not in q.SURFACES:
        issues.append("unknown surface")
    target = artifact.get("target")
    if not isinstance(target, dict) or not target.get("path"):
        issues.append("target must carry a path")
    for key in ("request_sha256", "state_sha256"):
        value = artifact.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value or ""):
            issues.append(f"{key} is not a sha256")
    asked_at = artifact.get("asked_at")
    if not isinstance(asked_at, str) or not asked_at.endswith("Z"):
        issues.append("asked_at is not a UTC stamp")
    unavailable = artifact.get("unavailable")
    if unavailable is not None:
        if not isinstance(unavailable, dict) or not unavailable.get("reason"):
            issues.append("unavailable must carry a reason")
        if artifact.get("answers") or artifact.get("signals"):
            issues.append("unavailable artifact must not carry answers or signals")
    signals = artifact.get("signals")
    if not isinstance(signals, list):
        issues.append("signals must be a list")
        signals = []
    for signal in signals:
        if not isinstance(signal, dict):
            issues.append("signal is not an object")
            continue
        if signal.get("severity") not in ("advisory", "needs-review"):
            issues.append(f"bad severity {signal.get('severity')!r}")
        p = signal.get("p")
        if (not _is_number(p) or not math.isfinite(float(p))
                or not 0.0 <= float(p) <= 1.0):
            issues.append("signal p is not a probability")
        if not signal.get("code"):
            issues.append("signal without a code")
    serialized = canonical_json(artifact)
    if _FORBIDDEN_VALUES.search(serialized):
        issues.append("artifact carries gate vocabulary")
    for forbidden in _FORBIDDEN_KEYS:
        if f'"{forbidden}"' in serialized:
            issues.append(f"artifact carries forbidden key {forbidden!r}")
    return issues


def artifact_path(project_root, surface: str, target_id: str,
                  request_sha: str, now=time.time) -> pathlib.Path:
    root = pathlib.Path(project_root)
    if surface == "record-preflight":
        return root / "docs" / "experiments" / ".semantic" / f"{target_id}.json"
    if surface == "story-advisory":
        return root / "docs" / "development" / ".semantic" / f"{target_id}.json"
    if surface == "review-second-opinion":
        stamp = datetime.datetime.fromtimestamp(
            now(), datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return (root / "docs" / "quality" / ".semantic"
                / f"review-{stamp}-{(request_sha or 'unknown')[:8]}.json")
    if surface == "deferred-dedupe":
        stamp = datetime.datetime.fromtimestamp(
            now(), datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return (root / "docs" / "development" / ".semantic"
                / f"deferred-{stamp}-{(request_sha or 'unknown')[:8]}.json")
    if surface == "external-claims":
        stamp = datetime.datetime.fromtimestamp(
            now(), datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return (root / "docs" / "quality" / ".semantic"
                / f"source-{stamp}-{(request_sha or 'unknown')[:8]}.json")
    raise ValueError(f"no default artifact path for surface {surface!r}")


def write_artifact(path, artifact: dict) -> None:
    issues = validate_artifact(artifact)
    if issues:
        raise ValueError("; ".join(issues))
    _atomic_write(pathlib.Path(path),
                  json.dumps(artifact, ensure_ascii=False, indent=2) + "\n",
                  mode=0o644)


def note_line(artifact: dict) -> str:
    if artifact.get("unavailable"):
        return (f"- **Semantic Review:** not run — "
                f"{artifact['unavailable']['reason']}")
    signals = artifact.get("signals") or []
    named = [f"{signal['code']} {float(signal['p']):.2f} {signal['severity']}"
             for signal in signals[:3]]
    if len(signals) > 3:
        named.append(f"+{len(signals) - 3} more")
    body = "; ".join(named) if named else "no signals"
    model = artifact.get("model_answered") or "unknown"
    sha = (artifact.get("request_sha256") or "")[:12]
    line = f"- **Semantic Review:** advisory — {len(signals)} signal(s) ({body}); " \
           f"model {model}; request sha256={sha}"
    return line if len(line) <= 300 else line[:299] + "…"
