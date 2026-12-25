"""HTTP MCP server exposing the per-session task queue.

Run it once and leave it running::

    .venv\\Scripts\\python.exe -m queue_mcp.server

It listens on 127.0.0.1 only. Every tool takes ``session_id`` explicitly,
because an MCP server has no way to know which Claude Code session is calling
it -- unlike hooks, which get ``session_id`` on stdin for free.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer

from queue_mcp import guard, store, web

HOST = os.environ.get("QUEUE_MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("QUEUE_MCP_PORT", "8766"))

server = MCPServer(
    "queue",
    instructions=(
        "Per-session task queue. Work items through it one at a time: call "
        "queue_next to claim the next item, call queue_running as the work "
        "actually starts (spawn a forked subagent when the item's mode is "
        "'fork'), then call queue_complete with claim_next=true, which finishes "
        "the item and hands you the next one in one call. Stop when it returns "
        "drained=true. "
        "Always pass the current Claude Code session id as session_id. "
        "queue_history answers what has already been processed, across all "
        "sessions, including items that were dropped before they ran."
    ),
)


def _ok(**payload: Any) -> dict[str, Any]:
    return {"ok": True, **payload}


def _err(message: str) -> dict[str, Any]:
    return {"ok": False, "error": message}


@server.tool()
def queue_add(session_id: str, text: str, mode: str = "fork", position: int | None = None) -> dict[str, Any]:
    """Add an item to a session's queue.

    mode 'fork' runs the item in a forked subagent (keeps the main thread
    clear); mode 'inline' runs it in the main thread. position inserts rather
    than appends.
    """
    try:
        return _ok(item=store.add(session_id, text, mode, position))
    except (ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_list(session_id: str, include_finished: bool = False) -> dict[str, Any]:
    """List a session's queue with per-status counts."""
    try:
        return _ok(**store.listing(session_id, include_finished))
    except ValueError as exc:
        return _err(str(exc))


@server.tool()
def queue_next(session_id: str) -> dict[str, Any]:
    """Claim the next pending item and mark it in progress.

    Returns item=null when the queue is drained -- that is the signal to stop
    and hand control back to the user, not to look for more work.
    """
    try:
        item = store.claim_next(session_id)
    except (ValueError, OSError) as exc:
        return _err(str(exc))
    if item is None:
        return _ok(item=None, drained=True)
    return _ok(item=item, drained=False)


@server.tool()
def queue_running(session_id: str, item_id: int) -> dict[str, Any]:
    """Say that work on a claimed item has actually started.

    queue_next claims an item, which is not the same as working on it: when the
    work goes to a subagent, call this as the worker is launched. The board
    shows the difference as Claimed and Running, so somebody watching can tell
    a handover from a hold-up. Saying it twice is harmless.
    """
    try:
        return _ok(item=store.mark_running(session_id, item_id))
    except (KeyError, ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_current(session_id: str) -> dict[str, Any]:
    """Show the item currently in progress, if any."""
    try:
        return _ok(item=store.current(session_id))
    except ValueError as exc:
        return _err(str(exc))


@server.tool()
def queue_complete(
    session_id: str, item_id: int, result: str = "", failed: bool = False, claim_next: bool = False
) -> dict[str, Any]:
    """Mark an item done (or failed) and record a short result summary.

    With claim_next=true the next pending item is claimed in the same call and
    returned as next, so no separate queue_next is needed. drained=true then
    means the queue is empty: stop and hand control back to the user.
    """
    try:
        if claim_next:
            item, following = store.finish_and_claim(session_id, item_id, result, failed)
            return _ok(item=item, next=following, drained=following is None)
        return _ok(item=store.finish(session_id, item_id, result, failed))
    except (KeyError, ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_remove(session_id: str, item_id: int) -> dict[str, Any]:
    """Drop an item from the queue entirely."""
    try:
        return _ok(item=store.remove(session_id, item_id))
    except (KeyError, ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_edit(session_id: str, item_id: int, text: str | None = None, mode: str | None = None) -> dict[str, Any]:
    """Reword a queued item, or change how it runs. Finished items cannot be edited."""
    try:
        return _ok(item=store.edit(session_id, item_id, text, mode))
    except (KeyError, ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_move(session_id: str, item_id: int, position: int) -> dict[str, Any]:
    """Reorder an item; position 0 puts it next."""
    try:
        return _ok(item=store.move(session_id, item_id, position))
    except (KeyError, ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_clear(session_id: str, finished_only: bool = True) -> dict[str, Any]:
    """Remove finished items, or everything when finished_only is false."""
    try:
        return _ok(removed=store.clear(session_id, finished_only))
    except (ValueError, OSError) as exc:
        return _err(str(exc))


@server.tool()
def queue_history(
    session_id: str | None = None,
    since: str | None = None,
    until: str | None = None,
    outcome: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """What has actually been processed, newest first.

    Spans every session unless session_id is given. Each record carries the
    item, its outcome ('done', 'failed' or 'dropped'), when it was queued,
    started and finished, a computed duration_seconds and the result summary.
    since/until accept a bare YYYY-MM-DD or a full ISO timestamp, and until
    includes the whole of that day. counts and totals describe the full match,
    not just the page returned by limit.
    """
    try:
        return _ok(**store.history(session_id, since, until, outcome, limit))
    except ValueError as exc:
        return _err(str(exc))


@server.tool()
def queue_sessions() -> dict[str, Any]:
    """List every known queue, newest activity first."""
    return _ok(sessions=store.sessions(), last=store.last_session())


# The board rides on the same app, so there is one process and one port: the
# tools answer on /mcp, a browser gets the queue on /.
web.attach(server)


def main() -> None:
    print(f"queue-mcp listening on http://{HOST}:{PORT}/mcp  (data: {store.ROOT})")
    print(f"           board on http://{HOST}:{PORT}/")
    # The selector loop, not ``server.run``: Python's default Windows loop, the
    # Proactor, closes its listening socket when a client resets a connection
    # before the accept completes (WinError 64), and the process then lives on
    # answering nothing. That killed this server on every Claude Code session
    # churn for a month. The selector loop drops the aborted connection and
    # carries on; nothing here needs the Proactor (no asyncio subprocesses).
    # Our own uvicorn.Config rather than ``run_streamable_http_async``, only
    # to turn the access log off: one line per request was nearly all of a log
    # the orchestrator can only rotate between restarts. Startup lines and
    # errors still land in it.
    asyncio.run(_serve(), loop_factory=asyncio.SelectorEventLoop)


async def _watch_the_loop() -> None:
    """Say so in the log when something has held up every call at once."""
    while True:
        before = time.monotonic()
        await asyncio.sleep(1)
        late = time.monotonic() - before - 1
        if late > store.SLOW_SECONDS:
            store.log.warning("event loop held up for %.1fs", late)


async def _serve() -> None:
    config = uvicorn.Config(
        guard.wrap(server.streamable_http_app(host=HOST)),
        host=HOST,
        port=PORT,
        log_level=server.settings.log_level.lower(),
        access_log=False,
    )
    watcher = asyncio.create_task(_watch_the_loop())
    try:
        await uvicorn.Server(config).serve()
    finally:
        watcher.cancel()


if __name__ == "__main__":
    main()
