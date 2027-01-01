# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole-program register analysis of the translated guest code.

The translator copies the 16 general and every used vector register between C
locals and BbCpu around each call and return. All guest functions are known here,
so interprocedural liveness tells which copies somebody can read. The others go.

Nothing relies on the calling convention. What an indirect call may read is the
union over every function and the host bridge. What a function must leave valid is
the union over what follows every call that can reach it. At those points BbCpu
holds the same values as with full copies.

Masks: bits 0-15 general registers, 16-31 the low 128 bits of each vector
register, 32-47 the high 128 bits.
"""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import re
import struct

SPILL = "memcpy(c->r, r, sizeof(r));"
RELOAD = "memcpy(r, c->r, sizeof(r));"
FLAGS = "c->flags = rc_flags(fk, fa, fb, fr, fz, fcf, c->flags); fk = FK_CPU;"
FUNCTION = re.compile(r"^([^\n]*void f_([0-9a-f]+)\(BbCpu \*c\) \{\n)(.*?)(^\}\n)(?=\n|/\*|__attribute__|void |static |\Z)", re.M | re.S)
NAMES = {n: i for i, n in enumerate(
    "RAX RCX RDX RBX RSP RBP RSI RDI R8 R9 R10 R11 R12 R13 R14 R15".split())}
NAMES.update({str(i): i for i in range(16)})
RSP = 1 << 4
GPR = 0xffff
ALL = (1 << 48) - 1
# call_host (interp.c): rdi rsi rdx rcx r8 r9 rsp and the low half of xmm0-7 in,
# rax rdx and the low half of xmm0-1 out. A nested guest call restores everything.
HOST_USE = 1 << 7 | 1 << 6 | 1 << 2 | 1 << 1 | 1 << 8 | 1 << 9 | RSP | 0xff << 16
HOST_OUT = 1 << 0 | 1 << 2 | 1 << 16 | 1 << 17

R = r"(?<![>\w.])r\[(\w+)\]"
V = r"(?<![>\w.])vr\[(\d+)\]"
R_ANY = re.compile(R)
R_WRITE = re.compile(R + r"\s*(?:(\+\+|--)|([-+|&^*]|<<|>>)?=(?!=))")
R_PRE = re.compile(r"(?:\+\+|--)\s*" + R)
R_REF = re.compile(r"&\s*" + R)
V_ANY = re.compile(V)
V_SET = re.compile(r"rc_vset\(&vr\[(\d+)\], (?:[^;]*?), (\d+), (\d)\);")
V_COPY = re.compile(r"memcpy\(vr\[(\d+)\]\.b, \w+\.b, (\d+)\);(?: memset\(vr\[\1\]\.b \+ \2, 0, (\d+)\);)?")
V_LANE = re.compile(V + r"\.\w+\[[^\]]*\]\s*(?:[-+|&^*])?=(?!=)")
V_READ = re.compile(r"(?:= |=|, |\(|: )" + V + r"(?=[,;)])")
V_LANE_READ = re.compile(V + r"\)?\.\w+\[[^\]]*\](?!\s*(?:[-+|&^*])?=(?!=))")
SYNC_V = re.compile(r"(?: ?(?:c->v\[\d+\] = vr\[\d+\]|vr\[\d+\] = c->v\[\d+\]);)+")
LABEL = re.compile(r"^L_([0-9a-z]+): ?")
GOTO = re.compile(r"\bgoto L_([0-9a-z]+);")
DIRECT = re.compile(r"\bd_([0-9a-f]+)\(c\);")
CALL = re.compile(r"^(?:/\* [^*]* \*/ )?\{ extern RcFn d_([0-9a-f]+); memcpy\(c->r, r, sizeof\(r\)\);")
RETURN = re.compile(r"^\{ const uint64_t t = rc_lds\(r\[RSP\], 8\); r\[RSP\] \+= (\d+); memcpy\(c->r, r, sizeof\(r\)\);.* c->rip = t; return; \}$")
TRAILER = re.compile(r"^    dn = B \+ 0x([0-9a-f]+)ull; /\* past the end \*/\nL_dispatch:\n", re.M)
CONSTANT = re.compile(r"^dn=B\+0x([0-9a-f]+)ull; goto L_dispatch; /\* undecoded successor \*/$")
TAIL = "if (r[RSP] == entry_rsp)"


def effects(text, wide):
    """(read, written, certainly fully written) masks of one translated instruction."""
    read = write = 0
    sure = "if (" not in text and "while (" not in text
    targets = {}
    for m in R_WRITE.finditer(text):
        bit = 1 << NAMES[m[1]]
        write |= bit
        targets[m.start()] = bool(m[2] or m[3])
    for m in R_PRE.finditer(text):
        write |= 1 << NAMES[m[1]]
    for m in R_REF.finditer(text):
        write |= 1 << NAMES[m[1]]
    for m in R_ANY.finditer(text):
        if targets.get(m.start(), True):
            read |= 1 << NAMES[m[1]]
    kill = write if sure else 0
    if "vr[" in text:
        rest = text
        vw = vk = 0
        for m in V_SET.finditer(text):
            i, size, vex = int(m[1]), int(m[2]), int(m[3])
            vw |= 1 << 16 + i | 1 << 32 + i
            if size >= 16:
                vk |= 1 << 16 + i
            if size == 32 or vex and size >= 16:
                vk |= 1 << 32 + i
            if not (size == 32 or vex and size >= 16):
                read |= 1 << 16 + i | 1 << 32 + i
        rest = re.sub(r"rc_vset\(&vr\[\d+\], ", "W( ", rest)
        for m in V_COPY.finditer(rest):
            i, size = int(m[1]), int(m[2])
            vw |= 1 << 16 + i | 1 << 32 + i
            if m[3] and size + int(m[3]) == 32:
                vk |= 1 << 16 + i | 1 << 32 + i
            else:
                read |= 1 << 16 + i | 1 << 32 + i
                if size >= 16:
                    vk |= 1 << 16 + i
        rest = V_COPY.sub("", rest)
        for m in V_LANE.finditer(rest):
            vw |= 1 << 16 + int(m[1])
            read |= 1 << 16 + int(m[1])
        rest = V_LANE.sub("", rest)
        upper = 32 if wide else 0
        for pattern in (V_READ, V_LANE_READ):
            for m in pattern.finditer(rest):
                read |= 1 << 16 + int(m[1])
                if upper:
                    read |= 1 << 32 + int(m[1])
            rest = pattern.sub("@", rest)
        for m in V_ANY.finditer(rest):  # unknown form: read and written
            both = 1 << 16 + int(m[1]) | 1 << 32 + int(m[1])
            read |= both
            vw |= both
        write |= vw
        if sure:
            kill |= vk
    return read, write, kill


class Line:
    __slots__ = ("label", "text", "parts", "goto", "falls", "kind", "callee")


def parse(body):
    """Lines after the prologue, with their sync points and control flow."""
    # An immediate VEX.256 form is the only way to touch an upper half.
    wide = bool(re.search(r", 32, 1\)|, 32, vr\[|, 32\)|\.b ?\+ ?16|i ?< ?8;.*\.(?:f|d|sd)\[i\]", body))
    lines = []
    end = TRAILER.search(body)
    if not end or body.count("L_dispatch:\n") != 1:
        raise ValueError("Missing dispatch")
    for raw in body[:end.start()].splitlines():
        x = Line()
        m = LABEL.match(raw)
        x.label = m[1] if m else None
        x.text = text = raw[m.end():] if m else raw
        plain = SYNC_V.sub("", text)
        x.parts = []
        for chunk in re.split(r"(memcpy\(c->r, r, sizeof\(r\)\);|memcpy\(r, c->r, sizeof\(r\)\);)", plain):
            if chunk == SPILL:
                x.parts.append("S")
            elif chunk == RELOAD:
                x.parts.append("L")
            elif "r[" in chunk:
                x.parts.append(effects(re.sub(r"c->r\[RSP\] -= 8; rc_st\(c->r\[RSP\], 8, [^;]*\);", "", chunk), wide))
        x.goto = GOTO.findall(text)
        x.falls = not (text.startswith(("goto ", "{ dn = ", "dn=")) or
                       text.startswith("{ ") and text.endswith("return; }") and "L" not in x.parts)
        call = CALL.match(text) if "L" in x.parts else None
        x.callee = call[1] if call else None
        direct = DIRECT.search(text)
        if call:
            x.kind = "call"
        elif "rc->step(c)" in text:
            x.kind = "step"
        elif "rc->call(c, t," in text:
            x.kind = "indirect"
        elif RETURN.match(text):
            x.kind = "ret"
        elif TAIL in text:
            x.kind = "tail"
            x.callee = direct[1] if direct else None
        elif re.search(r"rc->bail\(c, ?entry_rsp\); return; \}", text):
            x.kind = "bound"
        else:
            x.kind = ""
            if "S" in x.parts or "L" in x.parts or re.search(r"\w\(c[,)]|\breturn\b", text):  # not seen before
                raise ValueError("Unknown CPU-state access: " + text[:300])
        fixed = CONSTANT.match(text)
        if fixed:
            x.kind, x.callee, x.goto = "past", fixed[1], []
        lines.append(x)
    past = Line()
    past.label, past.text, past.parts, past.goto = None, body[end.start():end.end()].split("\n")[0], [], []
    past.falls, past.kind, past.callee = False, "past", end[1]
    leave = Line()
    leave.label, leave.text, leave.parts = "dispatch", body[end.end():], ["S"]
    leave.goto, leave.falls, leave.kind, leave.callee = GOTO.findall(leave.text), False, "leave", None
    if leave.text.count(SPILL) != 1 or leave.text.count("rc->") != 2:
        raise ValueError("Unexpected dispatch: " + leave.text[-400:])
    # A constant exit never reaches a case of the switch.
    labels = {x.label for x in lines}
    if leave.text.count("    case 0x") != leave.text.count("goto L_") or any(
            x.kind == "past" and x.callee in labels for x in (*lines, past)):
        raise ValueError("Unexpected dispatch target")
    return [*lines, past, leave], wide


def split(body):
    """Prologue up to the (void) line, then the instructions.

    None for a hand-written replacement: it reads and writes BbCpu itself.
    """
    if "(void)fa;" not in body and "L_dispatch" not in body:
        return None
    at = body.index("(void)fa;")
    at = body.index("\n", at) + 1
    return body[:at], body[at:]


def flow(lines):
    """Successor lists and reachable lines."""
    where = {x.label: i for i, x in enumerate(lines) if x.label is not None}
    nxt = []
    for i, x in enumerate(lines):
        s = [where[g] for g in x.goto]
        if x.falls and i + 1 < len(lines):
            s.append(i + 1)
        nxt.append(s)
    seen = bytearray(len(lines))
    todo = [0]
    seen[0] = 1
    while todo:
        for j in nxt[todo.pop()]:
            if not seen[j]:
                seen[j] = 1
                todo.append(j)
    return nxt, seen


PLAIN, CALL_TO, UNKNOWN, RET, TAIL_TO, TAIL_UNKNOWN, STOP = range(7)
ENTRY = re.compile(r"c->rip ?= ?B ?\+ ?0x([0-9a-f]+)ull;")


# Host functions that always win over the linked module and never return.
NO_RETURN = {"Ou3iL1abvng#libkernel", "uMei1W9uyNo#libc"}  # __stack_chk_fail, exit


class Program:
    """What the analysis knows about every function of the linked image."""

    def __init__(self, names, slots, image):
        self.names, self.slots, self.image = names, slots, image

    def stub(self, at):
        """jmp [rip + slot]: an import, called through the slot."""
        return self.image[at:at + 2] == b"\xff\x25"


def event(x, program):
    """(kind, function) of a line that leaves the function, None for the others."""
    if x.kind == "call":
        return (CALL_TO, x.callee) if x.callee in program.names else (UNKNOWN, None)
    if x.kind == "indirect":
        return UNKNOWN, None
    if x.kind == "ret":
        return RET, None
    if x.kind in ("tail", "past", "bound"):
        target = x.callee
        if target is None:
            target = ENTRY.search(x.text)[1]
        if target in program.names:
            return TAIL_TO, target
        # Another fixed address is the AOT coverage stop, unless it is an import.
        return (TAIL_UNKNOWN if x.kind == "tail" or program.stub(int(target, 16)) else STOP), None
    if x.kind == "leave":
        return TAIL_UNKNOWN, None
    return (STOP, None) if x.kind == "step" else None


def summarize(lines, nxt, seen, program):
    """[(events, successors)] per basic block, entry first. None: unreachable."""
    heads = {0}
    for i, s in enumerate(nxt):
        if seen[i] and (len(s) != 1 or s[0] != i + 1):
            heads.update(s)
    heads = sorted(h for h in heads if seen[h])
    index = {h: n for n, h in enumerate(heads)}
    blocks = []
    for h in heads:
        events, i = [], h
        while True:
            x = lines[i]
            read = write = kill = 0
            for p in x.parts:
                if not isinstance(p, str):
                    read |= p[0] & ~kill
                    write |= p[1]
                    kill |= p[2]
            if x.kind and x.parts and "L" in x.parts and x.kind != "step" and (write or kill):
                raise ValueError("Register write inside a call: " + x.text[:200])
            if read or write:
                if events and events[-1][0] == PLAIN:
                    _, r0, w0, k0 = events[-1]
                    events[-1] = (PLAIN, r0 | read & ~k0, w0 | write, k0 | kill)
                else:
                    events.append((PLAIN, read, write, kill))
            e = event(x, program)
            if e:
                events.append(e)
            if x.kind != "step" and len(nxt[i]) == 1 and nxt[i][0] == i + 1 and i + 1 not in index:
                i += 1
                continue
            break
        blocks.append((events, [] if x.kind == "step" else sorted({index[j] for j in nxt[i]})))
    return blocks


def slot_targets(image_file):
    """({slot: (import name, linked guest function or None)}, image)."""
    data = Path(image_file).read_bytes()
    magic, size, _, ns, nr, ni, _ = struct.unpack_from("<8s6Q", data, 0)
    if magic != b"G3PROBE5":
        raise ValueError("Not a linked game image")
    pos = 56 + 8 + 32
    modules, = struct.unpack_from("<Q", data, pos)
    pos += 8 + modules * 56
    count, = struct.unpack_from("<Q", data, pos)
    bound = {i: a for i, a, kind in struct.iter_unpack("<3Q", data[pos + 8:pos + 8 + count * 24]) if kind == 1}
    pos += 8 + count * 24 + ns * 24
    names = [data[pos + i * 128:pos + i * 128 + 128].split(b"\0")[0].decode() for i in range(ni)]
    pos += ni * 128
    slots = {}
    for target, kind, symbol, _ in struct.iter_unpack("<4Q", data[pos:pos + nr * 32]):
        if kind == 1:
            at = bound.get(symbol)
            slots[target] = (names[symbol], None if at is None else f"{at:x}")
    if pos + nr * 32 + size != len(data):
        raise ValueError("Unexpected linked image layout")
    return slots, data[-size:]


SLOT_JUMP = re.compile(r"^\{ dn = rc_ld\(\(B \+ 0x([0-9a-f]+)ull\), 8\); goto L_dispatch; \}$")


def analyze_unit(job):
    """{function: blocks, ("import", slot) or None} of one translated unit."""
    path, program = job
    result = {}
    for m in FUNCTION.finditer(Path(path).read_text()):
        parts = split(m[3])
        if parts is None:
            result[m[2]] = None
            continue
        lines, _ = parse(parts[1])
        slot = SLOT_JUMP.match(lines[0].text)
        if slot and int(slot[1], 16) in program.slots:
            result[m[2]] = ("import", int(slot[1], 16))
            continue
        nxt, seen = flow(lines)
        result[m[2]] = summarize(lines, nxt, seen, program)
    return result


class Summary:
    """use: may be read before a write. kill: written on every way back to the
    caller. mod: may be written. ret: read by somebody after the return."""

    def __init__(self, graphs, program):
        self.graphs, self.program = graphs, program
        self.use = dict.fromkeys(graphs, 0)
        self.kill = dict.fromkeys(graphs, ALL)
        self.mod = dict.fromkeys(graphs, 0)
        self.any_use, self.any_mod = HOST_USE, HOST_OUT
        self.ret = dict.fromkeys(graphs, HOST_OUT)
        self.any_ret = HOST_OUT
        self.solve_calls()
        self.solve_returns()

    def callers(self):
        result = {f: set() for f in self.graphs}
        unknown = set()
        for f, blocks in self.graphs.items():
            if isinstance(blocks, tuple):
                bound = self.program.slots[blocks[1]][1]
                if bound in result:
                    result[bound].add(f)
                continue
            for events, _ in blocks or ():
                for e in events:
                    if e[0] in (CALL_TO, TAIL_TO):
                        result[e[1]].add(f)
                    elif e[0] in (UNKNOWN, TAIL_UNKNOWN):
                        unknown.add(f)
        return result, unknown

    def back(self, events, use, kill, sites=None):
        """(use, kill) before these events from the pair after them."""
        for e in reversed(events):
            k = e[0]
            if k == PLAIN:
                use, kill = e[1] | use & ~e[3], kill | e[3]
            elif k == CALL_TO:
                if sites is not None:
                    sites.append((e[1], use, kill))
                g = e[1]
                use, kill = self.use[g] | use & ~self.kill[g], kill | self.kill[g]
            elif k == UNKNOWN:
                if sites is not None:
                    sites.append((None, use, kill))
                use |= self.any_use
            elif k == RET:
                use, kill = self.join((use, kill), (0, 0), events, e)
            elif k == TAIL_TO:
                if sites is not None:
                    sites.append((e[1], 0, 0))
                use, kill = self.join((use, kill), (self.use[e[1]], self.kill[e[1]]), events, e)
            elif k == TAIL_UNKNOWN:
                if sites is not None:
                    sites.append((None, 0, 0))
                use, kill = self.join((use, kill), (self.any_use, 0), events, e)
        return use, kill

    @staticmethod
    def join(after, leaving, events, e):
        """A conditional exit: what follows the line, or the exit."""
        return after[0] | leaving[0], after[1] & leaving[1]

    def solve_function(self, blocks):
        """(use, kill) at the start of every block."""
        n = len(blocks)
        state = [(0, ALL)] * n
        before = [[] for _ in range(n)]
        for i, (_, out) in enumerate(blocks):
            for j in out:
                before[j].append(i)
        todo, queued = list(range(n)), bytearray(b"\1" * n)
        while todo:
            i = todo.pop()
            queued[i] = 0
            use, kill = 0, ALL
            for j in blocks[i][1]:
                use |= state[j][0]
                kill &= state[j][1]
            new = self.back(blocks[i][0], use, kill)
            if new != state[i]:
                state[i] = new
                for j in before[i]:
                    if not queued[j]:
                        queued[j] = 1
                        todo.append(j)
        return state

    def solve_calls(self):
        callers, unknown = self.callers()
        todo = set(self.graphs)
        while todo:
            changed = set()
            for f in sorted(todo):
                blocks = self.graphs[f]
                if blocks is None:
                    use, kill, mod = ALL, 0, ALL
                elif isinstance(blocks, tuple):
                    name, bound = self.program.slots[blocks[1]]
                    use, kill, mod = HOST_USE, HOST_OUT, HOST_OUT
                    if name in NO_RETURN:
                        kill = ALL
                    elif bound is not None:
                        known = bound in self.graphs
                        use |= self.use[bound] if known else ALL
                        kill &= self.kill[bound] if known else 0
                        mod |= self.mod[bound] if known else ALL
                else:
                    use, kill = self.solve_function(blocks)[0]
                    mod = 0
                    for events, _ in blocks:
                        for e in events:
                            if e[0] == PLAIN:
                                mod |= e[2]
                            elif e[0] in (CALL_TO, TAIL_TO):
                                mod |= self.mod[e[1]]
                            elif e[0] in (UNKNOWN, TAIL_UNKNOWN):
                                mod |= self.any_mod
                if (use, kill, mod) != (self.use[f], self.kill[f], self.mod[f]):
                    self.use[f], self.kill[f], self.mod[f] = use, kill, mod
                    changed |= callers[f]
                    if use & ~self.any_use or mod & ~self.any_mod:
                        self.any_use |= use
                        self.any_mod |= mod
                        changed |= unknown
            todo = changed

    def solve_returns(self):
        # Edges: what a call leaves to do, and the caller's own ret beyond it.
        edges = {f: [] for f in self.graphs}
        edges[None] = [(f, 0) for f in self.graphs]  # any function may be the target
        todo = [None]
        for f, blocks in self.graphs.items():
            if blocks is None:
                continue
            if isinstance(blocks, tuple):
                bound = self.program.slots[blocks[1]][1]
                if bound in self.graphs:
                    edges[f].append((bound, 0))
                continue
            state = self.solve_function(blocks)
            for events, out in blocks:
                use, kill = 0, ALL
                for j in out:
                    use |= state[j][0]
                    kill &= state[j][1]
                sites = []
                self.back(events, use, kill, sites)
                for g, after, written in sites:
                    edges[f].append((g, written))
                    self.add_ret(g, after)
        todo += list(self.graphs)
        queued = set(todo)
        while todo:
            f = todo.pop()
            queued.discard(f)
            have = self.any_ret if f is None else self.ret[f]
            for g, written in edges[f]:
                if self.add_ret(g, have & ~written) and g not in queued:
                    queued.add(g)
                    todo.append(g)

    def add_ret(self, g, mask):
        have = self.any_ret if g is None else self.ret[g]
        if not mask & ~have:
            return False
        if g is None:
            self.any_ret |= mask
        else:
            self.ret[g] |= mask
        return True
