#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""watch.py PID FOLDER LOG: follows a session without touching the game, then writes FOLDER/summary.txt.
Every 10 s: memory and CPU use. If the game hangs: a sample of what it is doing. At the end: hitches, new effects, crash report."""
import os, re, shutil, subprocess as sp, sys, time
from pathlib import Path
pid, folder, log = int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
start = time.time(); crashes = Path.home() / "Library/Logs/DiagnosticReports"
notes, hung, seen_frame, moved, peak = [], False, None, time.time(), 0


def alive():
    try: os.kill(pid, 0); return True
    except OSError: return False


def tail(n=65536):
    try:
        with log.open("rb") as f:
            f.seek(0, 2); f.seek(max(0, f.tell() - n)); return f.read().decode(errors="replace")
    except OSError: return ""


def note(text):
    line = time.strftime("%H:%M:%S ") + text; notes.append(line)
    with (folder / "events.txt").open("a") as f: f.write(line + "\n")


with (folder / "usage.tsv").open("w", buffering=1) as table:
    table.write("time\tmemory_MB\tcpu_%\tframe\n")
    while alive():
        found = re.findall(r"^Host frame (\d+)", tail(), re.M); frame = int(found[-1]) if found else None
        now = time.time()
        if frame != seen_frame: seen_frame, moved, hung = frame, now, False
        elif frame and now - moved > 30 and not hung:  # the log has a line every 5 s
            hung = True; note(f"no new frame for 30 s after frame {frame}")
            sp.run(["/usr/bin/sample", str(pid), "2", "-file", str(folder / f"hang-frame{frame}.txt")], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        out = sp.run(["/bin/ps", "-o", "rss=,%cpu=", "-p", str(pid)], capture_output=True, text=True).stdout.split()
        if len(out) == 2:
            mem = int(out[0]) // 1024; peak = max(peak, mem)
            table.write(f"{time.strftime('%H:%M:%S')}\t{mem}\t{out[1].replace(',', '.')}\t{frame or ''}\n")
        for _ in range(10):
            if not alive(): break
            time.sleep(1)

time.sleep(4)  # let macOS write its crash report
text = log.read_text(errors="replace") if log.exists() else ""
reports = [p for p in crashes.glob("play-test*.ips") if p.stat().st_mtime >= start] if crashes.exists() else []
for p in reports: shutil.copy2(p, folder)
closed = "Mac window closed" in text
slow = []
for m in re.finditer(r"guest Flip interval through flip (\d+): .*?max ([\d.]+) ms.*\n(?:.*?on the submit thread pipelines ([\d.]+) ms)?", text):
    if float(m[2]) > 40: slow.append((float(m[2]), int(m[1]), float(m[3] or 0)))
effects = len(re.findall(r"Metal 4 first use (?:VS|PS) ", text))
frames = re.findall(r"^Host frame (\d+)", text, re.M)
end = "closed normally" if closed and not reports else "closed by a script" if "pending=End of bounded run" in text and not reports else "CRASH" if reports else "stopped without a normal exit (see log.txt)"
lines = [f"Session of {time.strftime('%Y-%m-%d %H:%M', time.localtime(start))}, {int((time.time() - start) / 60)} min, {frames[-1] if frames else 0} frames",
         f"End: {end}", f"Peak memory: {peak} MB", f"Effects first met while playing: {effects}",
         f"Pictures: {len(list(folder.glob('capture-*.png')))}",
         f"Groups of 300 frames with one over 40 ms: {len(slow)}"]
lines += [f"  near frame {f}: {ms:.0f} ms, {p:.0f} ms of effect preparation in the group" for ms, f, p in sorted(slow, reverse=True)[:15]]
lines += ["Events:"] + ["  " + n for n in notes] if notes else []
(folder / "summary.txt").write_text("\n".join(lines) + "\n")
if log.exists(): shutil.copy2(log, folder / "log.txt")
if not closed and "pending=End of bounded run" not in text:
    sp.run(["/usr/bin/osascript", "-e", 'display notification "The report is in the reports folder." with title "God of War III stopped on its own"'])
