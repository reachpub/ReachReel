"""Foreground confirmation for destructive ReachReel CLI requests."""
from __future__ import annotations

import signal
import sys
import threading
from types import FrameType

import click
from apcore_kit.cli import CliApprovalHandler
from apcore_kit.core import ApprovalRequest, ApprovalResult
from click.core import ParameterSource

from ..i18n import t

_DELETE_PROFILE = "reel.voice_profile.delete"


def _interactive_terminal() -> bool:
    return all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))


def _expire_prompt(signum: int, frame: FrameType | None) -> None:
    raise TimeoutError


def _confirm_delete(name: str, timeout: int) -> ApprovalResult:
    """Only borrow an idle POSIX timer on the main thread."""
    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "setitimer"):
        return ApprovalResult("rejected")
    if signal.getitimer(signal.ITIMER_REAL)[0] or signal.getsignal(signal.SIGALRM) is None:
        return ApprovalResult("rejected")
    previous = signal.signal(signal.SIGALRM, _expire_prompt)
    try:
        signal.setitimer(signal.ITIMER_REAL, timeout)
        if click.confirm(t("voice_profile.confirm_delete", name=name), default=False, err=True):
            return ApprovalResult("approved", approved_by="tty_user")
    except TimeoutError:
        return ApprovalResult("timeout")
    except (click.Abort, EOFError, KeyboardInterrupt, OSError):
        return ApprovalResult("rejected")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    return ApprovalResult("rejected")


class ReachReelApprovalHandler(CliApprovalHandler):
    """Keep Kit's grant handling and require command-specific consent for deletion."""

    async def request_approval(self, request: ApprovalRequest) -> ApprovalResult:
        if request.module_id != _DELETE_PROFILE:
            return await super().request_approval(request)

        ctx = click.get_current_context(silent=True)
        if (
            ctx is None
            or ctx.command.name != "delete"
            or ctx.parent is None
            or ctx.parent.command.name != "voice-profile"
            or ctx.parent.parent is not ctx.find_root()
            or ctx.find_root().command.name != "reachreel"
            or request.caller_id is not None
            or request.context.call_chain != [_DELETE_PROFILE]
        ):
            return ApprovalResult("rejected")

        from ..pipeline.context import voice_library_data_root
        from ..pipeline.voice_profiles import deletion_target

        name = request.arguments.get("name")
        if not isinstance(name, str):
            return ApprovalResult("rejected")
        try:
            target = deletion_target(name, voice_library_data_root(request.arguments.get("config_path")))
        except (ValueError, OSError, RuntimeError):
            return ApprovalResult("rejected")

        request.context.data["reachreel.delete_target"] = target
        if ctx.params.get("yes") is True and ctx.get_parameter_source("yes") is ParameterSource.COMMANDLINE:
            return ApprovalResult("approved", approved_by="command_line")
        if (
            ctx.params.get("format") not in (None, "text")
            or ctx.params.get("fields") is not None
            or ctx.params.get("stream")
            or ctx.params.get("strict_stream")
            or ctx.params.get("input") == "-"
            or not _interactive_terminal()
        ):
            return ApprovalResult("rejected")
        timeout = ctx.params.get("approval_timeout")
        return _confirm_delete(str(target[0]), self.timeout if timeout is None else max(1, min(timeout, 3600)))
