#!/usr/bin/env python3
"""Append one team event to the log the room reads. Each session runs this once for every message it sends.

  python3 log.py --from tester --to lead --tag DONE --text "Đã viết xong 12 test case cho màn đăng nhập."

Tags: TASK DONE REVIEW ASK BLOCKED ONLINE RESOLVED NOTE NOW
  NOW       what this session is doing right now, one plain sentence
  ASK       a question only the owner can answer; it stays in "waiting" until a RESOLVED points at it
  RESOLVED  pass --ref with the id of the ASK or BLOCKED it closes
Keep --text to one or two short, plain sentences. Prints the new event's id.
The log path comes from config.json ("log"), or the QA_ROOM_LOG environment variable.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
TAGS = ["TASK", "DONE", "REVIEW", "ASK", "BLOCKED", "ONLINE", "RESOLVED", "NOTE", "NOW"]


def log_path():
    if os.environ.get("QA_ROOM_LOG"):
        return Path(os.environ["QA_ROOM_LOG"]).expanduser()
    p = "data/log.jsonl"
    if (HERE / "config.json").exists():
        p = json.loads((HERE / "config.json").read_text(encoding="utf-8")).get("log", p)
    p = Path(p).expanduser()
    return p if p.is_absolute() else HERE / p


ap = argparse.ArgumentParser(description="Append one event to the QA room log")
ap.add_argument("--from", dest="src", required=True, help="this session's name")
ap.add_argument("--to", default="", help="the session it is addressed to")
ap.add_argument("--tag", required=True, type=str.upper, choices=TAGS)
ap.add_argument("--text", required=True)
ap.add_argument("--ref", default="", help="for RESOLVED: id of the ASK or BLOCKED it closes")
ap.add_argument("--ts", default="", help="ISO time, only for back-filling past events")
a = ap.parse_args()

ev = {"id": uuid.uuid4().hex[:8], "ts": a.ts or dt.datetime.now().astimezone().isoformat(timespec="seconds"),
      "from": a.src, "to": a.to, "tag": a.tag, "text": a.text.strip()}
if a.ref:
    ev["ref"] = a.ref
path = log_path()
path.parent.mkdir(parents=True, exist_ok=True)
with open(path, "a", encoding="utf-8") as f:
    fcntl.flock(f, fcntl.LOCK_EX)
    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
print(ev["id"])
