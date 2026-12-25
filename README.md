# queue-mcp

A task queue for Claude Code. Line up work from another terminal, and Claude
drains it one item at a time.

## The problem

Type at the Claude Code prompt while a turn is running and your message gets
**steered** into that turn at the next tool boundary. It does not wait. That is
the right behaviour for "no, use the other file" mid-edit, but it makes it
impossible to line up three follow-ups and walk away.

This queue lives outside the conversation, so nothing you add can disturb the
running turn. Wanted upstream too:
[#50246](https://github.com/anthropics/claude-code/issues/50246) (217
reactions), [#73661](https://github.com/anthropics/claude-code/issues/73661),
[#82348](https://github.com/anthropics/claude-code/issues/82348),
[#63190](https://github.com/anthropics/claude-code/issues/63190).

## Install

Via [mcp-orchestrator](https://github.com/mrconter1/mcp-orchestrator), which
also keeps it running:

```
mcp_install("queue")
```

Or by hand:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run.ps1
claude mcp add --transport http --scope user queue http://127.0.0.1:8766/mcp
```

## Tell Claude to use it

**This step is what makes it automatic.** Installing the server only provides
the queue; Claude will not use it for anything until told to. Add this to your
`CLAUDE.md`, then talk to Claude exactly as usual and every task you give it
goes through the queue.

````markdown
## Task queue (queue-mcp)

The `queue` MCP server holds a per-session work queue. Drain it in order.

**Your session id** is the UUID in your scratchpad path. Pass it as
`session_id` to every queue tool. Never guess it, and never reuse one from an
earlier conversation.

**Everything the user asks you to do goes in the queue first, single tasks
included.** Do not weigh up whether a request is big enough to be worth
queueing. That judgment is exactly what fails: under momentum it always comes
out "this one is small, just start", and the rule quietly stops existing.

The test is **do vs say**, and it is the only judgment you make:
- If fulfilling the request means *doing* something, writing, editing, running,
  building, investigating, it goes in the queue before any of it starts.
- If it means only *saying* something, a question about this conversation, an
  opinion, a design you are discussing, answer inline and queue nothing.

On receiving a request that passes the test:

1. `queue_add` each step as its own item, in order, before doing any work. A
   chain ("do X, then Y") is one item per step.
2. Check `queue_current`. If nothing is in progress, `queue_next` immediately
   and start the first item.
3. If something is already in progress, just append and say so. Never jump the
   queue or run two items at once.

**The loop:**
1. `queue_next` claims one item and marks it in progress.
2. `queue_running` as the work actually starts, which on a forked item is when
   the subagent is launched. The board shows Claimed until then.
3. Do the work.
4. `queue_complete` with a one-line result. Mark `failed: true` if it did not
   work; do not silently mark it done.
5. Pass `claim_next: true` to `queue_complete` to get the next item in the same
   call instead of going back to step 1. Stop when it returns `drained: true`.

**Rules that matter:**
- **One at a time.** Never claim a new item while one is in progress.
- **`drained: true` means stop**, not "go look for more work".
- **A failed item does not block the queue.** Record it, report it, move on,
  and flag it in the final summary.
- **The queue records the user's intent, not yours.** Never queue work they did
  not ask for, beyond splitting their request into steps.
- **If the queue server is unreachable, say so and do the work anyway.** The
  queue is a coordination aid, not a gate.
````

Trim it to taste, but keep the do vs say test and the one-at-a-time rule. Those
two carry most of the behaviour.

## Adding work while it runs

```powershell
.\q.ps1 add "fix the failing auth test"
.\q.ps1 add --next "urgent: revert the migration"
.\q.ps1 list
```

Claude claims one item, works it, marks it done, then claims the next. It stops
when the queue reports `drained`.

## The board

Open <http://127.0.0.1:8766/> - the same port the tools answer on, no second
thing to start. One table, in the order the work happens, with a state against
every row: Waiting, Claimed (taken but not yet begun), Running, Finished, or
Failed with the result it failed with.

You can work from it as well as watch it: add a task, reword one, drop one, or
drag one up the order. Changes go through the same files the tools use, under
the same lock, so the board and the session can never disagree.

It keeps itself current over a server-sent event stream. Nothing to refresh, and
because the queue lives in files rather than in the process, restarting the
server is invisible to the page: it reconnects and carries on. A row you are
typing into is left alone while the rest of the page keeps up.

The picker at the top chooses between queues - this machine collects one per
Claude Code session - with the ones that still have work listed first. The
choice is kept in the URL, so a tab can be left on one queue.

## Tools

| Tool | Purpose |
| --- | --- |
| `queue_add` | Append or insert an item |
| `queue_list` / `queue_current` | What is queued, what is running |
| `queue_next` | Claim the next item |
| `queue_running` | Say the work has actually started, not just been claimed |
| `queue_complete` | Mark done or failed; `claim_next: true` also claims the next item |
| `queue_remove` / `queue_edit` / `queue_move` / `queue_clear` | Change the queue |
| `queue_sessions` / `queue_history` | Every known queue, and past work |

## Worth knowing

- **Queues are per session.** Every tool takes `session_id`, because an MCP
  server cannot tell which session is calling it.
- **Data lives in `~/.queue-mcp`.** Restarting the server loses nothing, and
  the board reconnects to it by itself.
- **The CLI writes the same files as the server**, so adding work does not
  depend on the server being up.
- **The loop is model-mediated, not enforced.** Claude queues and drains
  because `CLAUDE.md` tells it to, not because anything makes it. A `Stop` hook
  would make it strict.

Config: `QUEUE_MCP_PORT`, `QUEUE_MCP_HOST`, `QUEUE_MCP_HOME`.

## Optional bearer token on /mcp

Set `MCP_QUEUE_TOKEN_FILE` to a file path to lock the `/mcp` endpoint to callers that
send `Authorization: Bearer <token>` with a local Host. The file holds the
token DPAPI-encrypted for the current Windows user and is created on first
start if missing; a file that exists but cannot be decrypted locks the
endpoint (503). Unset, the server behaves exactly as before. Claude Code sends
the header through a `headersHelper` that decrypts the same file, so the
token never sits in plain text in `~/.claude.json`. Same design as the
orchestrator's `guard.py`.
