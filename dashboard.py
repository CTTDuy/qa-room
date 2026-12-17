#!/usr/bin/env python3
"""QA room: one page that shows what each AI coding session in a small team is doing,
what waits for the owner's decision, and what was said.

  python3 dashboard.py --demo --serve 8780   scripted demo, nothing else needed
  python3 dashboard.py --serve 8780          your own team (see README, config.json)

  /            the loop: one work stream, who talks to whom, services
  /room        the room (animated, the first design)
  /board       the same facts as plain tables
  /api/state   JSON the room polls every 4 seconds

It only reads: the board (markdown), the event log (JSON lines, written by log.py),
sessions.json, `ps` for each session's process, and optionally `git for-each-ref`.
It listens on 127.0.0.1 only and uses the standard library only.
"""
import argparse
import datetime as dt
import html
import http.server
import json
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULTS = {
    "title": "Cả nhóm",
    "owner": "bạn",
    "board": "data/board.md",
    "log": "data/log.jsonl",
    "sessions": "data/sessions.json",
    "busy_cpu": 1.5,
    "board_sections": ["Doing now", "Next"],
    "git": {"repo": "", "refs": [], "every_seconds": 120},
    "services": [],                                   # [{"name", "host", "port", "note"}] shown as on/off
    "posted_pattern": r"(?i)\bpush|posted|merged|đã đăng|đã gửi",   # a DONE matching this counts as "posted"
}
TAG_VI = {"TASK": "Giao việc", "DONE": "Xong", "REVIEW": "Review", "ASK": "Hỏi", "BLOCKED": "Bị chặn",
          "ONLINE": "Vào ca", "RESOLVED": "Đã quyết", "NOTE": "Ghi chú", "NOW": "Đang làm"}
STATE_VI = {"busy": "Đang làm", "idle": "Đang chờ", "offline": "Đã tắt", "blocked": "Bị chặn"}

cfg = dict(DEFAULTS)
demo = None            # Demo instance when --demo
branches_cache = []
services_cache = []


def check_services():
    """A service is 'on' when its TCP port accepts a connection."""
    global services_cache
    import socket
    out = []
    for v in cfg["services"]:
        ok = False
        try:
            with socket.create_connection((v["host"], int(v["port"])), timeout=0.8):
                ok = True
        except (OSError, ValueError):
            ok = False
        out.append({"name": v["name"], "where": f'{v["host"]}:{v["port"]}', "note": v.get("note", ""), "ok": ok})
    services_cache = out


def service_loop():
    while True:
        try:
            check_services()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(15)


def path(key):
    p = Path(cfg[key]).expanduser()
    return p if p.is_absolute() else HERE / p


def now():
    return dt.datetime.now().astimezone()


def ago(t):
    s = max(0, int((now() - t).total_seconds()))
    if s < 60:
        return "vừa xong"
    if s < 3600:
        return f"{s // 60} phút trước"
    if s < 86400:
        return f"{s // 3600} giờ {s % 3600 // 60} phút trước"
    return f"{s // 86400} ngày trước"


def norm_tag(tag):
    tag = str(tag).upper()
    return "ASK" if tag.startswith("ASK") else tag   # ASK-<NAME> is accepted as ASK


def read_log():
    if demo:
        return demo.events()
    out, p = [], path("log")
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
                e["t"] = dt.datetime.fromisoformat(e["ts"])
                if e["t"].tzinfo is None:
                    e["t"] = e["t"].astimezone()
                e["tag"] = norm_tag(e["tag"])
                e["from"], e["text"] = str(e["from"]), str(e["text"])
                out.append(e)
            except (ValueError, KeyError, TypeError):
                continue
    return sorted(out, key=lambda e: e["t"])


def sessions():
    if demo:
        return demo.sessions()
    p = path("sessions")
    rows = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    for s in rows:
        o = ""
        if str(s.get("pid", "")).isdigit() and int(s["pid"]) > 0:   # 0 or missing = not registered yet
            o = subprocess.run(["ps", "-p", str(s["pid"]), "-o", "pcpu="], capture_output=True, text=True).stdout.strip()
        s["alive"] = bool(o)
        try:
            s["cpu"] = float(o.replace(",", ".")) if o else 0.0
        except ValueError:
            s["cpu"] = 0.0
    return rows


def board_tables():
    """Each markdown table under the configured '## ' sections, as a list of dicts keyed by the header row."""
    p = path("board")
    if not p.exists():
        return {}
    out, sec = {}, None
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            sec = line[3:].strip()
            continue
        if sec in cfg["board_sections"] and line.startswith("|") and not re.match(r"^\|[-:\s|]+\|$", line):
            out.setdefault(sec, []).append([c.strip() for c in line.strip().strip("|").split("|")])
    return {k: [dict(zip(v[0], r)) for r in v[1:]] for k, v in out.items()}


def refresh_branches():
    global branches_cache
    g = cfg["git"]
    if not g.get("repo") or not g.get("refs"):
        return
    r = subprocess.run(["git", "for-each-ref", "--sort=-committerdate",
                        "--format=%(refname:short)|%(objectname:short)|%(committerdate:iso-strict)|%(subject)", *g["refs"]],
                       cwd=str(Path(g["repo"]).expanduser()), capture_output=True, text=True, timeout=60)
    rows = []
    for line in r.stdout.splitlines():
        ref, sha, ts, subj = line.split("|", 3)
        rows.append({"name": ref, "sha": sha, "t": dt.datetime.fromisoformat(ts), "subject": subj})
    branches_cache = rows


def branch_loop():
    while True:
        try:
            refresh_branches()
        except Exception:  # noqa: BLE001  a broken git source must not take the page down
            pass
        time.sleep(max(15, int(cfg["git"].get("every_seconds", 120))))


def state():
    ev, ss, tables = read_log(), sessions(), board_tables()
    resolved = {e.get("ref") for e in ev if e["tag"] == "RESOLVED"}
    asks = [e for e in ev if e["tag"] == "ASK" and e["id"] not in resolved]
    blocked_by = {e["from"] for e in ev if e["tag"] == "BLOCKED" and e["id"] not in resolved}
    last_by = {e["from"]: e for e in ev if e["tag"] != "RESOLVED"}
    out = []
    for s in ss:
        st = ("offline" if not s["alive"] else "blocked" if s["name"] in blocked_by
              else "busy" if s["cpu"] >= cfg["busy_cpu"] else "idle")
        mine = [f'#{r.get("#", "")} {r.get("Task", "")[:90]}' for sec in cfg["board_sections"]
                for r in tables.get(sec, []) if s["name"] in r.get("Owner", "")]
        nows = [e for e in ev if e["from"] == s["name"] and e["tag"] == "NOW"]
        given = [e for e in ev if e.get("to") == s["name"] and e["tag"] == "TASK"]
        cur = nows[-1] if nows and (not given or nows[-1]["t"] >= given[-1]["t"]) else (given[-1] if given else None)
        le = last_by.get(s["name"])
        out.append({"name": s["name"], "role": s.get("role", ""), "short": s.get("short", ""), "model": s.get("model", ""),
                    "skin": s.get("skin", ""), "state": st, "cpu": s["cpu"], "tasks": mine[:6],
                    "now": {"text": cur["text"], "ago": ago(cur["t"])} if cur else None,
                    "last": {"tag": le["tag"], "text": le["text"], "ago": ago(le["t"])} if le else None})
    head = f"{sum(s['alive'] for s in ss)}/{len(ss)} phiên đang chạy · {len(asks)} việc chờ {cfg['owner']} quyết"
    if blocked_by:
        head += f" · bị chặn: {', '.join(sorted(blocked_by))}"
    if ev:
        head += f" · mới nhất: {ev[-1]['from']} {TAG_VI.get(ev[-1]['tag'], ev[-1]['tag']).lower()} {ago(ev[-1]['t'])}"
    shown = []
    for e in ev:   # drop an event that repeats the one just before it
        if shown and (shown[-1]["from"], shown[-1]["tag"], shown[-1]["text"]) == (e["from"], e["tag"], e["text"]):
            continue
        shown.append(e)
    today = now().date()
    tev = [e for e in ev if e["t"].date() == today]
    count = lambda tag: sum(e["tag"] == tag for e in tev)  # noqa: E731
    posted = sum(e["tag"] == "DONE" and bool(re.search(cfg["posted_pattern"], e["text"])) for e in tev)
    stats = {"msgs": len(tev), "tasks": count("TASK"), "done": count("DONE"), "asks": len(asks), "posted": posted}
    steps = [{"k": "Hỏi", "n": count("ASK")}, {"k": "Giao việc", "n": count("TASK")}, {"k": "Soạn", "n": count("NOW")},
             {"k": "Kiểm", "n": count("REVIEW")}, {"k": "Duyệt", "n": count("RESOLVED")}, {"k": "Đăng", "n": posted},
             {"k": "Xong", "n": count("DONE")}]
    for s in out:
        s["today"] = {"done": sum(e["from"] == s["name"] and e["tag"] == "DONE" for e in tev)}
    foot = ("Chế độ demo: dữ liệu giả, tự chạy theo kịch bản." if demo else
            f"Dữ liệu chỉ ở máy này: bảng {cfg['board']}, nhật ký {cfg['log']}.") + ' "Đang làm / Đang chờ" ước theo CPU.'
    return {"now": now().strftime("%H:%M:%S"), "title": cfg["title"], "owner": cfg["owner"], "headline": head, "foot": foot,
            "sessions": out, "tables": tables, "stats": stats, "steps": steps,
            "services": demo.services() if demo else services_cache,
            "asks": [{"from": a["from"], "text": a["text"], "ago": ago(a["t"])} for a in asks],
            "events": [{"id": e["id"], "from": e["from"], "to": e.get("to", ""), "tag": e["tag"], "text": e["text"],
                        "hhmm": e["t"].strftime("%H:%M"), "ago": ago(e["t"])} for e in shown[-80:]],
            "branches": [{"name": b["name"], "sha": b["sha"], "ago": ago(b["t"]), "subject": b["subject"][:80]} for b in branches_cache]}


def esc(s):
    return html.escape(str(s if s is not None else ""))


def board_page():
    st = state()
    cards = "".join(
        f'<tr><td><b>{esc(s["name"])}</b><div class="m">{esc(s["role"])} · {esc(s["model"])}</div></td>'
        f'<td class="s-{s["state"]}">{STATE_VI[s["state"]]}</td>'
        f'<td>{esc(s["now"]["text"]) if s["now"] else "-"}</td><td>{"<br>".join(esc(t) for t in s["tasks"]) or "-"}</td></tr>'
        for s in st["sessions"])
    asks = "".join(f'<li><b>{esc(a["from"])}</b> · {esc(a["ago"])}<br>{esc(a["text"])}</li>' for a in st["asks"]) \
        or "<li class='m'>Không có việc nào đang chờ.</li>"

    def table(sec):
        rows = st["tables"].get(sec, [])
        if not rows:
            return "<p class='m'>Bảng trống.</p>"
        cols = list(rows[0].keys())
        return ("<table><tr>" + "".join(f"<th>{esc(c)}</th>" for c in cols) + "</tr>"
                + "".join("<tr>" + "".join(f"<td>{esc(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows) + "</table>")

    tl = "".join(
        f'<tr><td class="m">{esc(e["hhmm"])}</td><td>{esc(TAG_VI.get(e["tag"], e["tag"]))}</td>'
        f'<td><b>{esc(e["from"])}</b>{" → " + esc(e["to"]) if e["to"] else ""}</td><td>{esc(e["text"])}</td></tr>'
        for e in reversed(st["events"][-40:])) or "<tr><td class='m'>Chưa có sự kiện.</td></tr>"
    br = "".join(f'<tr><td><b>{esc(b["name"])}</b></td><td><code>{esc(b["sha"])}</code> · {esc(b["ago"])}</td><td>{esc(b["subject"])}</td></tr>'
                 for b in st["branches"])
    secs = "".join(f"<h2>Bảng việc: {esc(sec)}</h2>{table(sec)}" for sec in cfg["board_sections"])
    return f'''<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="20"><title>QA room · bảng chi tiết</title><style>
body{{font-family:-apple-system,"Segoe UI",Roboto,sans-serif;margin:0;background:#f4f5f7;color:#111827}}
.wrap{{max-width:1180px;margin:0 auto;padding:20px 16px 48px}} h1{{font-size:20px;margin:4px 0}}
h2{{font-size:13px;margin:26px 0 8px;color:#374151;text-transform:uppercase;letter-spacing:.05em}}
.m{{color:#6b7280;font-size:12px}} .scroll{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #d1d5db;font-size:13px}}
th,td{{text-align:left;padding:7px 10px;border-bottom:1px solid #e5e7eb;vertical-align:top}} th{{background:#f9fafb;color:#4b5563}}
.s-busy{{color:#047857;font-weight:700}} .s-blocked,.s-offline{{color:#b91c1c;font-weight:700}} .s-idle{{color:#4b5563}}
.ask{{background:#fffbeb;border:1px solid #fcd34d;padding:8px 16px 8px 32px;margin:0}} .ask li{{margin:8px 0}}
</style></head><body><div class="wrap">
<div class="m"><a href="./">← Về phòng</a> · cập nhật {esc(st["now"])}, tự làm mới mỗi 20 giây</div><h1>{esc(st["headline"])}</h1>
<h2>Chờ {esc(st["owner"])} quyết</h2><ul class="ask">{asks}</ul>
<h2>Các phiên</h2><div class="scroll"><table><tr><th>Phiên</th><th>Trạng thái</th><th>Đang làm</th><th>Việc trong bảng</th></tr>{cards}</table></div>
<div class="scroll">{secs}</div>
{"<h2>Nhánh git</h2><div class='scroll'><table>" + br + "</table></div>" if br else ""}
<h2>Dòng thời gian</h2><div class="scroll"><table>{tl}</table></div>
<p class="m">{esc(st["foot"])}</p></div></body></html>'''


class Demo:
    """Plays demo/script.json in a loop: the first lines are back-dated, then one new line every few seconds."""

    def __init__(self, every=6.0, backfill=7):
        self.rows = json.loads((HERE / "demo/sessions.json").read_text(encoding="utf-8"))
        self.script = json.loads((HERE / "demo/script.json").read_text(encoding="utf-8"))
        self.ev, self.keys, self.i, self.lock = [], {}, 0, threading.Lock()
        for k in range(backfill):
            self._emit(now() - dt.timedelta(minutes=3 * (backfill - k)))
        threading.Thread(target=self._loop, args=(every,), daemon=True).start()

    def _emit(self, t):
        line = self.script[self.i % len(self.script)]
        self.i += 1
        e = {"id": uuid.uuid4().hex[:8], "t": t, "from": line["from"], "to": line.get("to", ""),
             "tag": norm_tag(line["tag"]), "text": line["text"]}
        if line.get("key"):
            self.keys[line["key"]] = e["id"]
        if line.get("ref"):
            e["ref"] = self.keys.get(line["ref"], "")
        with self.lock:
            self.ev = (self.ev + [e])[-200:]

    def _loop(self, every):
        while True:
            time.sleep(every)
            self._emit(now())

    def events(self):
        with self.lock:
            return list(self.ev)

    def services(self):
        up = int(time.time() / 45) % 4 != 3     # the mock goes down for a while now and then
        return [{"name": "Môi trường thử", "where": "127.0.0.1:3000", "note": "bản dựng mới nhất", "ok": True},
                {"name": "Dữ liệu giả", "where": "127.0.0.1:18090", "note": "cửa hàng sách mẫu", "ok": up},
                {"name": "Trang này", "where": "127.0.0.1", "note": "QA room", "ok": True}]

    def sessions(self):
        ev, out = self.events(), []
        for s in self.rows:
            mine = [e for e in ev if e["from"] == s["name"]]
            fresh = bool(mine) and (now() - mine[-1]["t"]).total_seconds() < 20
            out.append(dict(s, alive=not s.get("offline"), cpu=37.0 if fresh else 0.0))
        return out


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/api/state":
            body, ctype = json.dumps(state(), ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"
        elif p == "/board":
            body, ctype = board_page().encode("utf-8"), "text/html; charset=utf-8"
        elif p in ("/", "/room"):
            body, ctype = (HERE / ("loop.html" if p == "/" else "room.html")).read_bytes(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="QA room dashboard")
    ap.add_argument("--serve", type=int, default=8780, help="port on 127.0.0.1 (default 8780)")
    ap.add_argument("--demo", action="store_true", help="scripted demo data, no setup")
    ap.add_argument("--config", default=str(HERE / "config.json"))
    a = ap.parse_args()
    if Path(a.config).exists():
        user = json.loads(Path(a.config).read_text(encoding="utf-8"))
        cfg.update({k: v for k, v in user.items() if k != "git"})
        cfg["git"] = dict(DEFAULTS["git"], **user.get("git", {}))
    if a.demo:
        cfg.update(board="demo/board.md", title="Team QA demo")
        demo = Demo()
    else:
        threading.Thread(target=branch_loop, daemon=True).start()
        threading.Thread(target=service_loop, daemon=True).start()
    print(f"http://127.0.0.1:{a.serve}/", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", a.serve), H).serve_forever()
