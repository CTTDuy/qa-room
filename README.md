# QA room

One local page that shows a small team of AI coding sessions (for example several Claude Code
sessions, each with its own role) working in the same "room": who is busy, who is blocked, what
each one is doing now, which questions wait for your decision, and what they said to each other.

Two designs over the same data. The loop (`/`):

![The loop page in demo mode](docs/loop.png)

The room (`/room`), the first design, kept as it was:

![The room in demo mode](docs/room.png)

Python standard library only. No build step, no account, nothing leaves your machine: the server
listens on `127.0.0.1` and only reads local files.

## Try it

```bash
python3 dashboard.py --demo --serve 8780
# open http://127.0.0.1:8780/
```

Demo mode plays a scripted conversation (`demo/script.json`) in a loop, so you can see the
characters hop, the message orbs fly and the "waiting for you" list fill and empty.

| Address | What it shows |
|---|---|
| `/` | The loop: today's counters, the steps of the work loop, messages flying between the sessions and you, sessions and services, and the last five events. |
| `/room` | The room. Drag or use ← → to turn it, click a character for details. |
| `/board` | The same facts as plain tables. |
| `/api/state` | The JSON both pages poll. |

## How it works

```
sessions ──log.py──▶ data/log.jsonl ─┐
you / lead ─edit──▶ data/board.md  ─┼─▶ dashboard.py ──▶ /api/state ──▶ loop.html, room.html
            data/sessions.json + ps ─┘      (optional: git for-each-ref)
```

- **The log** is the only thing sessions write. One JSON line per message, appended by `log.py`.
- **The board** is a markdown file with task tables. The page reads the tables under
  `## Doing now` and `## Next` and matches rows to sessions by the `Owner` column.
- **Session state** comes from the process: not running → *offline*; CPU above `busy_cpu` →
  *busy*; otherwise *idle*; an open `BLOCKED` event → *blocked*. Busy and idle are estimates.

## Use it with your own team

1. Copy the examples:

   ```bash
   mkdir -p data
   cp examples/config.json config.json
   cp examples/board.md data/board.md
   cp examples/sessions.json data/sessions.json
   ```

   `data/` and `config.json` are git-ignored, so your real tasks never get committed.

2. List your sessions in `data/sessions.json`: `name`, `pid` (the process id of that session's
   terminal program, e.g. from `pgrep -fl claude`; `0` means "not registered", shown as offline), `role`, `short` (label under the character),
   `model` (free text) and optionally `skin` (`white`, `blue`, `cream`, `coral`, `purple`; others get a plain
   coloured one). The file is re-read on every request, so you can edit it while the page is open.

3. Tell every session to log each message it sends. A line like this in the session's
   instructions is enough:

   > After every message you send to another session, run
   > `python3 /path/to/qa-room/log.py --from <your name> --to <their name> --tag <TAG> --text "<one or two plain sentences>"`.
   > When you start a new piece of work, log a `NOW` line that says what you are doing.

4. Start the page: `python3 dashboard.py --serve 8780`.

### Give each session its role from a file

Instead of pasting a role into every session, keep one file per role. `examples/agents/` has four
to start from (`lead`, `builder`, `checker`, `researcher`), in the format Claude Code reads for
[custom agents](https://code.claude.com/docs/en/sub-agents.md). Each one already carries the
logging habit from step 3.

```bash
mkdir -p ~/.claude/agents
cp examples/agents/*.md ~/.claude/agents/     # then replace /path/to/qa-room in each file
claude --name checker --agent checker          # one terminal per role
```

- A session started with `--agent` takes its instructions and tool limits from the file. `--name` is
  the name the other sessions message it by.
- A session that is already open can also call one of these agents for a single job. That agent
  starts with no memory of earlier work, so point it at your notes.
- `checker` has the file-editing tools removed. It keeps the shell so it can run and measure things,
  so it is not strictly read-only.
- Tried with the `claude` command in a terminal. Not tried: starting a role this way inside an
  editor extension.
- Put only the role in these files. Tasks, names and anything private belong in your own notes,
  which stay out of git.

### Tags

| Tag | Meaning |
|---|---|
| `TASK` | Work handed to another session (`--to`). Shown as that session's current work until it logs a `NOW`. |
| `NOW` | What this session is doing right now. |
| `DONE` | Work finished and reported. |
| `REVIEW` | Review notes sent to the author. |
| `ASK` | A question only the owner can answer. Stays in "waiting" until resolved. |
| `BLOCKED` | The session cannot continue. Its character turns red until resolved. |
| `RESOLVED` | Closes an `ASK` or `BLOCKED`: pass `--ref <id>` (the id `log.py` printed for it). |
| `ONLINE`, `NOTE` | A session came online; a side note. |

In the room, the chat column shows `ASK`, `DONE`, `BLOCKED`, `RESOLVED` and `REVIEW` by default; the "Tất cả" filter adds the rest.

### config.json

| Key | Default | Meaning |
|---|---|---|
| `title` | `Cả nhóm` | First part of the heading. |
| `owner` | `bạn` | How the page refers to you ("Chờ *bạn* quyết"). |
| `board`, `log`, `sessions` | under `data/` | File paths; relative paths start at this folder. |
| `busy_cpu` | `1.5` | CPU % above which a session counts as busy. |
| `board_sections` | `["Doing now", "Next"]` | Board headings whose tables are read. |
| `services` | empty | Things the team depends on, shown on/off on the loop page: `[{"name": "Test env", "host": "127.0.0.1", "port": 3000, "note": "..."}]`. "On" means the port accepts a connection; checked every 15 seconds. |
| `posted_pattern` | see file | A `DONE` whose text matches this regular expression counts as "posted / pushed" today. |
| `git.repo`, `git.refs` | empty | Optional: a local repository and ref patterns (e.g. `refs/heads/test-cases/*`) to show the latest commit per branch. Read with `git for-each-ref`, no fetch. |

The page text is in Vietnamese; the strings live in the two HTML files (`STATE_VI`, `TAG_VI`,
`VERB`, `SHORT`) and in `dashboard.py` (`TAG_VI`, `STATE_VI`).

## Files

| File | Role |
|---|---|
| `dashboard.py` | Server and state builder. |
| `loop.html` | The loop page: one file, inline CSS, JS and SVG characters. |
| `room.html` | The room page, same approach. |
| `log.py` | Appends one event to the log (file lock, safe for several sessions at once). |
| `demo/` | Scripted demo: sessions, conversation and board. |
| `examples/` | Starting files for your own team, including one role file per agent in `examples/agents/`. |

## Limits

- The counters on the loop page cover today only, and "posted" is a text match on `DONE` lines, so it is approximate.
- The first session in `sessions.json` is treated as the lead: resolved decisions fly to it.
- Busy/idle is a CPU guess, not a real signal from the session.
- A session that forgets to run `log.py` is invisible in the chat. The log is only as good as the habit.
- macOS and Linux only (`ps`, `fcntl`).
