"""ReachReel domain error codes and translation to apcore ModuleError."""
from __future__ import annotations

from typing import Any

from apcore_kit.core import ErrorCodeRegistry, ModuleError

# (code, retryable, user_fixable, cli_exit_code, http_status)
REEL_ERROR_SPECS: tuple[tuple[str, bool, bool, int, int], ...] = (
    ("REEL_INVALID_ARGUMENT", False, True, 2, 400),
    ("REEL_CONFIG_MISSING", False, True, 2, 400),
    ("REEL_WORKDIR_NOT_FOUND", False, True, 2, 404),
    ("REEL_SOURCE_NOT_FOUND", False, True, 2, 404),
    ("REEL_INPUT_NOT_FOUND", False, True, 2, 404),
    ("REEL_VOICE_PROFILE_NOT_FOUND", False, True, 2, 404),
    ("REEL_PATH_ESCAPE", False, True, 2, 400),
    ("REEL_OUTPUT_UNWRITABLE", False, True, 2, 400),
    ("REEL_WORKDIR_BUSY", True, False, 1, 409),
    ("REEL_STALE_CUT_REVISION", False, True, 1, 409),
    ("REEL_VOICE_PROFILE_EXISTS", False, True, 1, 409),
    ("REEL_MISSING_STAGE_INPUT", False, True, 1, 400),
    ("REEL_PREREQUISITE_MISSING", True, True, 1, 503),
    ("REEL_STAGE_FAILED", False, False, 1, 500),
)

_SPEC_BY_CODE: dict[str, tuple[bool, bool, int, int]] = {
    code: (retryable, user_fixable, cli_exit, http_status)
    for code, retryable, user_fixable, cli_exit, http_status in REEL_ERROR_SPECS
}

EXIT_CODES: dict[str, int] = {code: cli_exit for code, _, _, cli_exit, _ in REEL_ERROR_SPECS}
HTTP_STATUS_CODES: dict[str, int] = {code: status for code, _, _, _, status in REEL_ERROR_SPECS}


def build_error_code_registry() -> ErrorCodeRegistry:
    """Create an ErrorCodeRegistry pre-populated with ReachReel domain error codes."""
    registry, _ = ErrorCodeRegistry.with_authority()
    registry.register("reachreel", {code for code, *_ in REEL_ERROR_SPECS})
    return registry


def make_module_error(
    code: str,
    message: str,
    *,
    suggestion: str | None = None,
    ai_guidance: str | None = None,
    details: dict[str, Any] | None = None,
) -> ModuleError:
    """Build a coded apcore ModuleError carrying ReachReel retryability metadata."""
    retryable, user_fixable, _, _ = _SPEC_BY_CODE.get(code, (False, False, 1, 500))
    return ModuleError(
        code=code,
        message=message,
        details=details,
        retryable=retryable,
        user_fixable=user_fixable,
        suggestion=suggestion,
        ai_guidance=ai_guidance,
    )


def translate_exception(exc: Exception) -> ModuleError:
    """Translate a ReachReel application or runtime exception into a coded ModuleError."""
    if isinstance(exc, ModuleError):
        return exc
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code in _SPEC_BY_CODE:
        suggestion = getattr(exc, "suggestion", None)
        return make_module_error(
            code,
            str(exc),
            suggestion=suggestion if isinstance(suggestion, str) else None,
        )
    if isinstance(exc, ValueError):
        return make_module_error("REEL_INVALID_ARGUMENT", str(exc))
    return make_module_error("REEL_STAGE_FAILED", str(exc))
