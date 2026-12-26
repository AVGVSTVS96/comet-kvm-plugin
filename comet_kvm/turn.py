"""One agent at a time on a Comet's keyboard, mouse, and power buttons."""

import asyncio
import fcntl
import hashlib
import json
import os
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import TextIO
from urllib.parse import urlsplit

from . import CometError

# Longer than an agent takes to observe the screen and decide its next input.
QUIET = 60


@dataclass
class Turn:
    file: TextIO
    attempted: bool = False

    def mark_attempt(self):
        # If the process dies during dispatch, even the same agent should
        # wait for any input still being delivered by the Comet.
        self.save(None)
        self.attempted = True

    def save(self, owner):
        self.file.seek(0)
        self.file.write(json.dumps({"agent": owner, "at": time()}))
        self.file.truncate()
        self.file.flush()


def agent():
    # A single OS session can contain many agents. Conversely, two commands
    # from one agent can have different OS sessions.
    identity = (
        os.environ.get("COMET_KVM_AGENT")
        or os.environ.get("CLAUDE_CODE_SESSION_ID")
        or os.environ.get("CODEX_THREAD_ID")
    )
    if identity:
        return hashlib.sha256(identity.encode()).hexdigest()[:16]
    return secrets.token_hex(8)


def record(url):
    state = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser()
    (state / "comet-kvm").mkdir(parents=True, exist_ok=True)
    return state / "comet-kvm" / urlsplit(url).netloc.replace(":", "_")


def _open_record(url):
    # Keep the same inode for flock, and overwrite without first erasing
    # the previous record.
    fd = os.open(record(url), os.O_CREAT | os.O_RDWR, 0o600)
    return os.fdopen(fd, "r+")


@asynccontextmanager
async def turn(url, me, *, mutation=True):
    with await asyncio.to_thread(_open_record, url) as file:
        # Held for the whole input, so another process's keys can't land between these.
        await asyncio.to_thread(fcntl.flock, file, fcntl.LOCK_EX)
        if not mutation:
            # Opening or closing a control socket can release someone else's
            # keys. Observations wait for active input but never claim a turn.
            yield None
            return
        file.seek(0)
        try:
            last = json.loads(file.read() or "{}")
            owner = last.get("agent")
            ago = int(time() - last.get("at", 0))
        except (ValueError, TypeError, AttributeError, OverflowError):
            # A killed writer can leave a partial record. Respect the quiet
            # period from the last write, then repair it on the next action.
            owner = None
            ago = int(time() - os.fstat(file.fileno()).st_mtime)
        if owner != me and ago < QUIET:
            raise CometError(
                f"Another agent may have used this Comet {ago}s ago. No input sent. "
                f"Observe the screen and wait until the Comet has been quiet for {QUIET}s."
            )
        current = Turn(file)
        try:
            yield current
        finally:
            if current.attempted:
                current.save(me)
