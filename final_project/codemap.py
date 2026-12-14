#!/usr/bin/env python3
"""
codemap.py - builds a visual guide to a C lab project (no installs needed).

Run it any time the code changes:

    python codemap.py                 map the folder this script is in
                                      (use python3 if python isn't found)
    python codemap.py --from ../lab5  same, and link this lab to that one so its
                                      growth history continues (only needed once)
    python codemap.py --unlink        remove that link and the history it brought in
    python codemap.py --rename fan    change the project's name, on its page and history

It writes two files next to the code:

    CODEMAP.html            open this in a browser; share it with the group
    codemap_history.jsonl   one line per changed run; keep it with the code

To reuse it in a new lab, copy this script and the code files you need into the
new folder, then run it. Labs never link on their own, so if the new lab continues
an earlier one, add --from with that lab's folder. Leave it out for unrelated work.
Every run rereads the labs it links back to, so their numbers stay current. Those
folders aren't modified. Don't copy a history file into a new lab, because the file
also holds the project's name.

Icons: Lucide (ISC) and Simple Icons (CC0). Those logos belong to their companies and only link to their sites.

The page reads these comments, so writing them is how you document the project:

    // comment above a function, or at the end of its line   its description
    // comment at the very top of a .h or .c, before code    the module description
    #define LED_MASK PIN1 // PF1                             a row in the pin table
    "Limitations:" followed by "- item" lines                the Limitations section
    // NOTE: or LIMITATION: or TODO: or FIXME: or WARNING:   the Limitations section

Name interrupt handlers so they end in ISR or Handler, and the page includes them
in the next-lab steps. A function under another name counts once it's in the startup
file. Before then, the page only says it looks like a handler if it clears an interrupt flag.

The code is read with a small parser, not a compiler. It finds direct calls
reliably, but it does not evaluate #ifdef and cannot see what a function
pointer will point at when the program runs.
"""

import argparse
import hashlib
import html
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

OUTPUT_NAME = "CODEMAP.html"
WHATS_NEW_HOURS = 12     # changes closer together than this count as one batch
WHATS_NEW_LINES = 20     # fewer changed lines than this, with no function added or removed, isn't worth comparing against
HISTORY_NAME = "codemap_history.jsonl"
OLD_HISTORY_NAME = "codemap_history.json"
SKIP_DIRS = {"debug", "release", "targetconfigs", "__pycache__", "build", "out", "bin", "obj"}
DEVICE_HEADER = re.compile(r"^tm4c.*\.h$", re.I)
STARTUP_FILE = re.compile(r"startup.*\.c$", re.I)
HANDLER_NAME = re.compile(r"(handler|isr)$", re.I)
FLAG_CLEAR = re.compile(r"\b\w+_[MS]?(?:ICR|ISC)_R\s*\|?=[^;]*;")
PIN_NAME = re.compile(r"\bP[A-F][0-7]\b", re.I)
REGISTER = re.compile(r"\b([A-Z][A-Z0-9_]*_R)\b")
DECORATION = re.compile(r"^[\s\-=*/_#~]*$")
BANNER = re.compile(r"^(created on|author|transcribed|target |hardware |system clock|"
                    r"device includes|subroutines|global variables)", re.I)
SECTION_HEADING = re.compile(r"^(\S+|(\w+[\s-]+)*(functions?|func|declarations?|definitions?|"
                             r"subroutines|includes?|defines?|variables?|globals?))$", re.I)
NOT_FUNCTIONS = {"if", "for", "while", "switch", "return", "sizeof", "else", "do", "case"}


# ---------------------------------------------------------------- parsing ---

def poll_loop(body):
    """An empty 'while (x);' loop. A do-while's closing line doesn't count."""
    for match in re.finditer(r"while\s*\(([^;{]*)\)\s*;", body):
        if not body[:match.start()].rstrip().endswith("}"):
            return match
    return None


def strip_source(src):
    """Blanks comments and strings, keeping every offset and line number.
    Returns (code, {line: comment text})."""
    out = list(src)
    comments = defaultdict(list)
    i, line, n = 0, 1, len(src)

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif src.startswith("//", i):
            end = src.find("\n", i)
            end = n if end < 0 else end
            comments[line].append(src[i + 2:end].strip())
            blank(i, end)
            i = end
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            end = n if end < 0 else end + 2
            for offset, text in enumerate(src[i + 2:max(i + 2, end - 2)].split("\n")):
                comments[line + offset].append(text.strip(" *\t\r"))
            blank(i, end)
            line += src.count("\n", i, end)
            i = end
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            end = min(j + 1, n)
            blank(i, end)
            i = end
        else:
            i += 1
    return "".join(out), {k: " ".join(v).strip() for k, v in comments.items()}


def matching(code, start, opener="{", closer="}"):
    """Offset of the closer that matches the opener at start (or end of text)."""
    depth = 0
    for i in range(start, len(code)):
        if code[i] == opener:
            depth += 1
        elif code[i] == closer:
            depth -= 1
            if depth == 0:
                return i
    return len(code) - 1


def function_in_head(head):
    """Given the text before a '{', returns (name, params) if it is a function."""
    head = head.strip()
    if not head.endswith(")") or "=" in head:
        return None
    if re.match(r"(typedef|struct|union|enum)\b", head):
        return None
    depth = 0
    for i in range(len(head) - 1, -1, -1):
        depth += (head[i] == ")") - (head[i] == "(")
        if depth == 0:
            found = re.search(r"([A-Za-z_]\w*)\s*$", head[:i])
            if found and found.group(1) not in NOT_FUNCTIONS:
                return found.group(1), head[i + 1:-1].strip()
            return None
    return None


class Func:
    def __init__(self, name, params, signature, static, source, line, body, offset):
        self.name, self.params, self.signature = name, params, signature
        self.static, self.source, self.line = static, source, line
        self.body, self.offset = body, offset
        self.body_line = source.code.count("\n", 0, offset) + 1
        self.doc = ""
        self.calls = []     # [(name, count, in_loop, line)] in source order
        self.sites = defaultdict(list)  # (name, in_loop) -> [(call as written, line)]
        self.refs = []      # [(name, line)] project functions passed by name
        self.callers = set()
        self.blocks = False
        self.calls_pointer = bool(re.search(r"\]\s*\(", body))

    @property
    def module(self):
        return self.source.stem


class SourceFile:
    def __init__(self, path):
        self.path, self.name, self.stem = path, path.name, path.stem
        self.is_header = path.suffix.lower() == ".h"
        self.raw = path.read_text(encoding="utf-8", errors="replace")
        self.code, self.comments = strip_source(self.raw)
        self.includes = []      # [(name, is_system, line)]
        self.defines = {}       # name -> line
        self.pins = []          # [(macro, pin)]
        self.funcs, self.protos, self.globals, self.typedefs = [], {}, {}, set()
        self.vector_refs = []
        self.pp_text = ""
        self._read_preprocessor()
        self._read_top_level()
        self.code_lines = sum(1 for l in self.code.splitlines() if l.strip()) + self.pp_lines

    def _read_preprocessor(self):
        raw_lines = self.raw.splitlines()
        code_lines = self.code.split("\n")
        self.pp_lines, kept, i = 0, [], 0
        while i < len(code_lines):
            text = code_lines[i].strip()
            if not text.startswith("#"):
                i += 1
                continue
            number = i + 1
            raw = raw_lines[i] if i < len(raw_lines) else text
            found = re.match(r'\s*#\s*include\s*([<"])([^>"]+)[>"]', raw)
            if found:
                self.includes.append((found.group(2), found.group(1) == "<", number))
            else:
                kept.append(text)
                define = re.match(r"#\s*define\s+(\w+)", text)
                if define:
                    self.defines[define.group(1)] = number
                    pin = PIN_NAME.search(self.comments.get(number, ""))
                    if pin:
                        self.pins.append((define.group(1), pin.group(0).upper()))
            # blank the directive and any backslash-continued lines
            while True:
                self.pp_lines += 1
                continued = code_lines[i].rstrip().endswith("\\")
                if i > number - 1:
                    kept.append(code_lines[i])
                code_lines[i] = ""
                i += 1
                if not continued or i >= len(code_lines):
                    break
        self.code = "\n".join(code_lines)
        self.pp_text = "\n".join(kept)

    def _read_top_level(self):
        code, i, start, pending = self.code, 0, 0, ""
        while i < len(code):
            c = code[i]
            if c == "{":
                head = pending + code[start:i]
                end = matching(code, i)
                found = function_in_head(head)
                if found:
                    name, params = found
                    line = self._line_of_name(name, i)
                    signature = " ".join(head.split())
                    static = bool(re.search(r"\bstatic\b", head))
                    self.funcs.append(Func(name, params, signature, static, self, line,
                                           code[i + 1:end], i + 1))
                    pending, start = "", end + 1
                else:
                    if "=" in head:
                        self.vector_refs.extend(re.findall(r"\b[A-Za-z_]\w*\b", code[i:end]))
                    pending, start = head + " ", end + 1
                i = end + 1
            elif c == ";":
                self._read_statement(pending + code[start:i], i)
                pending, start = "", i + 1
                i += 1
            else:
                i += 1

    def _line_of_name(self, name, before):
        at = self.code.rfind(name, 0, before)
        return self.code.count("\n", 0, max(at, 0)) + 1

    def _read_statement(self, stmt, end):
        stmt = " ".join(stmt.split())
        if not stmt:
            return
        if stmt.startswith("typedef"):
            found = re.search(r"\(\s*\*\s*(\w+)\s*\)", stmt) or re.search(r"(\w+)\s*(\[[^\]]*\])?$", stmt)
            if found:
                self.typedefs.add(found.group(1))
            return
        before_equals = stmt.split("=")[0]
        if "(" in before_equals:
            found = re.search(r"([A-Za-z_]\w*)\s*\(", before_equals)
            if found and "=" not in stmt:
                self.protos[found.group(1)] = (self._line_of_name(found.group(1), end),
                                               stmt, bool(re.search(r"\bstatic\b", stmt)))
            return
        if re.match(r"extern\b", stmt) or re.match(r"(struct|union|enum)\s+\w*\s*$", stmt):
            return
        static = bool(re.search(r"\bstatic\b", stmt))
        depth, part, parts = 0, "", []
        for ch in stmt:
            depth += ch in "([" and 1 or 0
            depth -= ch in ")]" and 1 or 0
            if ch == "," and depth == 0:
                parts.append(part)
                part = ""
            else:
                part += ch
        parts.append(part)
        for piece in parts:
            found = re.search(r"([A-Za-z_]\w*)\s*(\[[^=]*\])?\s*(=.*)?$", piece)
            if found:
                self.globals[found.group(1)] = (self._line_of_name(found.group(1), end), static)

    def doc_at(self, line):
        """The comment on a line of code, or the block touching it from above."""
        trailing = self.comments.get(line, "")
        if trailing and not DECORATION.match(trailing):
            return trailing
        code_lines = self.code.split("\n")
        collected, at = [], line - 1
        while at >= 1 and at in self.comments and not code_lines[at - 1].strip():
            text = self.comments[at]
            if DECORATION.match(text):
                break
            collected.insert(0, text)
            at -= 1
        doc = " ".join(collected)[:300]
        return "" if SECTION_HEADING.match(doc) else doc

    def purpose(self):
        """First paragraph of comments before any code or #directive in the file."""
        code_lines = self.code.split("\n")
        found = []
        for number, raw in enumerate(self.raw.splitlines(), 1):
            if not raw.strip():
                if found:
                    break
                continue
            if number not in self.comments or raw.lstrip().startswith("#") or code_lines[number - 1].strip():
                break
            comment = self.comments[number]
            if comment.startswith("#"):     # commented-out code, not a description
                break
            if not comment or DECORATION.match(comment):
                if found:
                    break
                continue
            if BANNER.match(comment) or comment.lower() == self.name.lower():
                continue
            if found and re.fullmatch(r"[A-Z][a-z]+ [A-Z][a-z]+", comment):     # a title, then the author's name
                continue
            found.append(comment)
        return " ".join(found)

    def types(self):
        """Typedefs a reader needs: [(name, line, doc, signature, [(field, comment)])]."""
        found = []
        for match in re.finditer(r"typedef\s+struct[^{;]*\{(.*?)\}\s*(\w+)\s*;", self.code, re.S):
            first = self.code.count("\n", 0, match.start()) + 1
            fields = []
            for offset, text in enumerate(match.group(1).split("\n")):
                if text.strip():
                    number = self.code.count("\n", 0, match.start(1)) + 1 + offset
                    fields.append((" ".join(text.split()), self.comments.get(number, "")))
            found.append((match.group(2), first, self.doc_at(first), f"struct {match.group(2)}", fields))
        for match in re.finditer(r"typedef[^;{]*\(\s*\*\s*(\w+)\s*\)[^;]*;", self.code):
            first = self.code.count("\n", 0, match.start()) + 1
            found.append((match.group(1), first, self.doc_at(first), " ".join(match.group(0).split()), []))
        return found

    def limitation_notes(self):
        """Written limits: bullets under a 'limitations' heading, and tagged comments."""
        notes, active, listed = [], False, set()
        for number in sorted(self.comments):
            text = self.comments[number]
            if re.search(r"\blimitations?\b.*:\s*$", text, re.I):
                active = True
                continue
            if active:
                if text.startswith("- "):
                    notes.append([text[2:], number])
                    listed.add(number)
                    continue
                if text and not DECORATION.match(text) and (number - 1) in listed:
                    notes[-1][0] += " " + text
                    listed.add(number)
                    continue
                if listed:
                    active = False
                else:
                    continue
            tagged = re.search(r"\b(NOTE|LIMITATION|TODO|FIXME|WARNING)\b\s*:?\s*(.+)", text)
            if tagged:
                notes.append([f"{tagged.group(1).capitalize()}: {tagged.group(2)}", number])
            elif self.is_header and re.search(r"\bhard-?coded\b", text, re.I):
                notes.append([text, number])
        return [(text, number) for text, number in notes]


def raw_span(source, start, end):
    """The original text for a span of source.code, on one line. Preprocessor lines
    are shorter in source.code, so only lines and columns match the raw file."""
    code = source.code
    first, last = code.count("\n", 0, start), code.count("\n", 0, end)
    lines = source.raw.split("\n")[first:last + 1]
    lines[-1] = lines[-1][:end - (code.rfind("\n", 0, end) + 1)]
    lines[0] = lines[0][start - (code.rfind("\n", 0, start) + 1):]
    return " ".join(" ".join(lines).split())


def analyze_calls(func, known):
    body, seen = func.body, {}
    loops = []
    for found in re.finditer(r"\b(while|for)\s*\(", body):
        close = matching(body, found.end() - 1, "(", ")")
        rest = body[close + 1:]
        lead = len(rest) - len(rest.lstrip())
        if rest.lstrip().startswith("{"):
            loops.append((found.start(), matching(body, close + 1 + lead)))
        else:
            semi = body.find(";", close)
            loops.append((found.start(), semi if semi >= 0 else len(body)))
    for found in re.finditer(r"\bdo\s*\{", body):
        loops.append((found.start(), matching(body, found.end() - 1)))

    for found in re.finditer(r"\b[A-Za-z_]\w*\b", body):
        name = found.group(0)
        if name not in known or name == func.name:
            continue
        if body[max(0, found.start() - 1)] == "." or body[max(0, found.start() - 2):found.start()] == "->":
            continue
        line = func.body_line + body.count("\n", 0, found.start())
        if body[found.end():].lstrip().startswith("("):
            in_loop = any(a <= found.start() <= b for a, b in loops)
            key = (name, in_loop)
            if key in seen:
                seen[key][1] += 1
            else:
                seen[key] = [name, 1, in_loop, line]
                func.calls.append(seen[key])
            close = matching(body, body.index("(", found.end()), "(", ")")
            func.sites[key].append((raw_span(func.source, func.offset + found.start(), func.offset + close + 1), line))
        else:
            func.refs.append((name, line))


class Project:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.name = read_history(self.folder)[0].get("name") or self.folder.name
        self.sources, self.device, self.startup = [], None, None
        for path in sorted(self.folder.rglob("*")):
            parts = path.relative_to(self.folder).parts
            if not path.is_file() or path.suffix.lower() not in (".c", ".h"):
                continue
            if any(p.lower() in SKIP_DIRS or p.startswith(".") for p in parts[:-1]):
                continue
            if DEVICE_HEADER.match(path.name):
                self.device = path
            elif STARTUP_FILE.search(path.name):
                self.startup = SourceFile(path)
            else:
                self.sources.append(SourceFile(path))

        self.by_name = {s.name.lower(): s for s in self.sources}
        self.funcs = [f for s in self.sources if not s.is_header for f in s.funcs]
        self.funcs += [f for s in self.sources if s.is_header for f in s.funcs]
        self.table = defaultdict(list)
        for f in self.funcs:
            self.table[f.name].append(f)

        for f in self.funcs:
            analyze_calls(f, self.table)
            f.doc = self._doc_for(f)
        for f in self.funcs:
            for call in f.calls:
                target = self.resolve(call[0], f.source)
                if target:
                    target.callers.add(f)

        self.modules = sorted({s.stem for s in self.sources})
        self.edges = defaultdict(Counter)
        for f in self.funcs:
            for call in f.calls:
                target = self.resolve(call[0], f.source)
                if target and target.module != f.module:
                    self.edges[(f.module, target.module)][target.name] += call[1]

        self.vector = []
        if self.startup:
            self.vector = [n for n in dict.fromkeys(self.startup.vector_refs) if n in self.table]

        # a function can block by waiting, by polling a register, or by calling one that does
        for f in self.funcs:
            f.blocks = bool(re.match(r"wait", f.name, re.I) or poll_loop(f.body))
        for _ in self.funcs:
            for f in self.funcs:
                if not f.blocks and any(self.resolve(c[0], f.source) and self.resolve(c[0], f.source).blocks
                                        for c in f.calls):
                    f.blocks = True

        # callbacks: which function was handed over, by whom, through what, on which port
        self.callbacks = []
        for f in self.funcs:
            lines = f.source.raw.splitlines()
            for name, line in f.refs:
                text = lines[line - 1] if line - 1 < len(lines) else ""
                registrar = next((c[0] for c in f.calls if re.search(rf"\b{c[0]}\s*\(", text)), None)
                port = re.search(r"\bPORT([A-F])\b", text)
                self.callbacks.append({
                    "func": self.table[name][0], "by": f, "line": line,
                    "through": self.resolve(registrar, f.source) if registrar else None,
                    "port": port.group(1) if port else None,
                })

        self.examples = {}
        for f in self.funcs:
            lines = f.source.raw.splitlines()
            for name, _, _, line in f.calls:
                target = self.resolve(name, f.source)
                if not target or line - 1 >= len(lines):
                    continue
                text = lines[line - 1].split("//")[0].strip().rstrip("{").strip()
                outside = target.module != f.module
                if name not in self.examples or (outside and not self.examples[name][3]):
                    self.examples[name] = (text, f.source.name, line, outside)

    def public_in_header(self, func):
        return func.source.is_header or any(s.is_header and func.name in s.protos for s in self.sources)

    def module_requires(self, module):
        """Every other module this one needs to compile and link."""
        needed, stack = set(), [module]
        by_stem = {s.name.lower(): s.stem for s in self.sources}
        while stack:
            current = stack.pop()
            targets = {b for a, b in self.edges if a == current}
            for s in self.module_files(current):
                targets |= {by_stem[Path(n).name.lower()] for n, _, _ in s.includes
                            if Path(n).name.lower() in by_stem}
            for t in targets - {module} - needed:
                needed.add(t)
                stack.append(t)
        return sorted(needed)

    def reachable_functions(self, module):
        seen, stack = set(), [f for f in self.funcs if f.module == module]
        while stack:
            f = stack.pop()
            if f.name in seen:
                continue
            seen.add(f.name)
            for c in f.calls:
                target = self.resolve(c[0], f.source)
                if target:
                    stack.append(target)
        return seen

    def init_functions(self, module):
        return [f for f in self.funcs if f.module == module and not f.static
                and f.name.lower().startswith("init")]

    def setup_needed_first(self, module):
        """Init functions of direct dependencies that this module does not run itself."""
        reached = self.reachable_functions(module)
        direct = {b for a, b in self.edges if a == module}
        return [f for other in sorted(direct) for f in self.init_functions(other) if f.name not in reached]

    def device_needed(self, modules):
        if not self.device:
            return False
        return any(Path(n).name.lower() == self.device.name.lower()
                   for m in modules for s in self.module_files(m) for n, _, _ in s.includes)

    def comment_hash(self):
        text = "\n".join(s.comments[n] for s in sorted(self.sources, key=lambda s: s.name) for n in sorted(s.comments))
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]

    def direct_handlers(self):
        """Functions the hardware runs straight from the vector table, not through a callback."""
        callbacks = {c["func"].name for c in self.callbacks}
        found = []
        for f in self.funcs:
            if re.fullmatch(r"GPIO[A-F]_Handler", f.name) and f.name not in self.vector:
                continue    # only needed if a callback uses that port
            if f.static or f.name in callbacks or f.params not in ("", "void"):
                continue
            if f.name in self.vector or (not f.callers and (HANDLER_NAME.search(f.name) or FLAG_CLEAR.search(f.body))):
                found.append(f)
        return found

    def guessed_handler(self, func):
        """In direct_handlers only because it clears an interrupt flag, so it may not be one."""
        return func.name not in self.vector and not HANDLER_NAME.search(func.name)

    def required_handlers(self):
        names = self.active_handlers()
        return names + [f.name for f in self.direct_handlers() if f.name not in names and not self.guessed_handler(f)]

    def vector_label(self, func):
        """The comment on this interrupt's line in the startup file, or None if it can't be told."""
        if self.startup:
            listed = re.search(rf"^\s*{re.escape(func.name)},?\s*//\s*(.+?)\s*$", self.startup.raw, re.M)
            if listed:
                return listed.group(1)
        port = re.fullmatch(r"GPIO([A-F])_Handler", func.name)
        if port:
            return f"GPIO Port {port.group(1)}"
        callees = [self.resolve(name, func.source) for name, _, _, _ in func.calls]
        bodies = [func.body] + [t.body for t in callees if t]
        # the flag it clears says more than the first register it happens to touch
        for text in ["\n".join(FLAG_CLEAR.findall(b)) for b in bodies] + bodies:
            label = self.label_from_registers(text)
            if label:
                return label
        return None

    @staticmethod
    def label_from_registers(body):
        side = "B" if re.search(r"TIMER_\w*TB\w*", body) else "A"
        rules = [
            (r"\bGPIO_PORT([A-F])_", lambda m: f"GPIO Port {m.group(1)}"),
            (r"\bUART(\d)_", lambda m: f"UART{m.group(1)} Rx and Tx"),
            (r"\bSSI(\d)_", lambda m: f"SSI{m.group(1)} Rx and Tx"),
            (r"\bI2C(\d)_", lambda m: f"I2C{m.group(1)} Master and Slave"),
            (r"\bWTIMER(\d)_", lambda m: f"Wide Timer {m.group(1)} subtimer {side}"),
            (r"\bTIMER(\d)_", lambda m: f"Timer {m.group(1)} subtimer {side}"),
            (r"\bPWM0_(\d)_", lambda m: f"PWM Generator {m.group(1)}"),
            (r"\bPWM1_(\d)_", lambda m: f"PWM 1 Generator {m.group(1)}"),
            (r"\bNVIC_ST_", lambda m: "The SysTick handler"),
        ]
        for pattern, label in rules:
            found = re.search(pattern, body)
            if found:
                return label(found)
        adc = re.search(r"\bADC(\d)_", body)
        sequence = re.search(r"\bADC\d?_\w*?(?:SS|IN)[A-Z]*(\d)", body)
        if adc and sequence:
            return f"ADC{adc.group(1)} Sequence {sequence.group(1)}" if adc.group(1) == "1" else f"ADC Sequence {sequence.group(1)}"
        return None

    def active_handlers(self):
        """Port handlers that a registered callback depends on, like GPIOE_Handler."""
        names = []
        for c in self.callbacks:
            name = f"GPIO{c['port']}_Handler" if c["port"] else None
            if name in self.table and name not in names:
                names.append(name)
        return names

    def resolve(self, name, source):
        options = self.table.get(name, [])
        for f in options:
            if f.source is source:
                return f
        for f in options:
            if not f.static:
                return f
        return options[0] if options else None

    def _doc_for(self, func):
        for s in self.sources:
            if s.is_header and func.name in s.protos:
                doc = s.doc_at(s.protos[func.name][0])
                if doc:
                    return doc
        return func.source.doc_at(func.line)

    def module_files(self, module):
        return [s for s in self.sources if s.stem == module]

    def module_lines(self, module):
        return sum(s.code_lines for s in self.module_files(module))

    def module_purpose(self, module):
        files = sorted(self.module_files(module), key=lambda s: not s.is_header)
        for s in files:
            text = s.purpose()
            if text:
                return text
        return ""

    def closure(self, source):
        """Every project file visible from source through #include."""
        seen, stack = {source.name.lower()}, [source]
        while stack:
            for name, _, _ in stack.pop().includes:
                key = Path(name).name.lower()
                if key in self.by_name and key not in seen:
                    seen.add(key)
                    stack.append(self.by_name[key])
        return [self.by_name[k] for k in seen if k in self.by_name]


# ------------------------------------------------------------ health notes ---

def health_checks(p):
    problems, notes = [], []
    device_names = set()
    if p.device:
        device_names = set(re.findall(r"^\s*#\s*define\s+(\w+)", p.device.read_text(errors="replace"), re.M))

    for s in p.sources:
        visible = p.closure(s)
        words = set(re.findall(r"\b[A-Za-z_]\w*\b", s.code + "\n" + s.pp_text))
        for name, is_system, line in s.includes:
            key = Path(name).name.lower()
            target = p.by_name.get(key)
            on_disk = target.name if target else (p.device.name if p.device and p.device.name.lower() == key else None)
            if on_disk and on_disk != Path(name).name:
                problems.append(f"{s.name}:{line} includes \"{name}\" but the file is named {on_disk}. "
                                "That works on Windows and fails on case-sensitive systems.")
            if target and target.stem != s.stem:
                offered = set(target.defines) | target.typedefs | set(target.protos) | set(target.globals)
                offered |= {f.name for f in target.funcs}
                if not (offered & words):
                    notes.append(f"{s.name}:{line} includes {target.name}, but nothing from it appears to be used.")
            elif p.device and key == p.device.name.lower() and not (device_names & words):
                notes.append(f"{s.name}:{line} includes {p.device.name}, but no register or device name appears to be used.")
        counts = Counter(i[0] for i in s.includes)
        for name, count in counts.items():
            if count > 1:
                notes.append(f"{s.name} includes {name} {count} times.")

        for f in s.funcs:
            for name, count, _, line in f.calls:
                target = p.resolve(name, s)
                if not target or target.source is s:
                    continue
                if not any(name in v.protos or target in v.funcs for v in visible):
                    where = [x.name for x in p.sources if x.is_header and name in x.protos]
                    fix = f"include {where[0]}" if where else f"declare it in {target.module}.h"
                    problems.append(f"{s.name}:{line} calls {name}() but can't see its declaration; {fix}.")
                if target.static and target.source not in visible:
                    problems.append(f"{s.name}:{line} calls {name}(), which is static (private) in {target.source.name}.")
            repeated = Counter()
            for name, count, _, _ in f.calls:
                repeated[name] += count
            for name, count in repeated.items():
                if name.lower().startswith("init") and count > 1:
                    notes.append(f"{f.name}() calls {name}() {count} times; one is normally enough.")

    for s in p.sources:
        if not s.is_header:
            continue
        for name, (line, _, _) in s.protos.items():
            options = p.table.get(name)
            if not options:
                problems.append(f"{s.name}:{line} declares {name}(), but no .c file here defines it.")
            elif all(f.static for f in options):
                problems.append(f"{s.name}:{line} declares {name}() as public, but "
                                f"{options[0].source.name}:{options[0].line} defines it as static.")

    for name, options in p.table.items():
        public = [f for f in options if not f.static]
        if len(public) > 1:
            problems.append(f"{name}() is defined in " + " and ".join(f.source.name for f in public) + ".")

    owners = defaultdict(list)
    for s in p.sources:
        for name, (line, static) in s.globals.items():
            if not static and not s.is_header:
                owners[name].append(f"{s.name}:{line}")
    for name, places in owners.items():
        if len(places) > 1:
            problems.append(f"Global {name} is defined in more than one file: " + ", ".join(places) + ".")

    referenced = {name for f in p.funcs for name, _ in f.refs}
    no_callers = []
    guessed = [f for f in p.direct_handlers() if p.guessed_handler(f)]
    for f in p.funcs:
        if f.name != "main" and not f.callers and f.name not in referenced \
                and f.name not in p.vector and not HANDLER_NAME.search(f.name) and f not in guessed:
            no_callers.append(f.name + "()")
    if no_callers:
        notes.append("No caller found for: " + ", ".join(sorted(no_callers)) +
                     ". Fine for library code; otherwise it may be dead code or not hooked up yet.")

    if guessed:
        notes.append("Nothing calls " + ", ".join(sorted(f.name + "()" for f in guessed)) + " and it clears an interrupt flag, "
                     "so it looks like an interrupt handler. If it is, add it to the vector table.")
    handlers = [f for f in p.funcs if f.name.endswith("_Handler")]
    active = p.required_handlers()
    if not p.startup:
        if active:
            problems.append("No startup file in this folder yet. Create the CCS project, then put "
                            + ", ".join(active) + " in the vector table, or the interrupt never reaches your code.")
        elif handlers or referenced:
            notes.append("No startup file in this folder yet, so this page can't show which function each interrupt runs.")
    else:
        for name in active:
            if name not in p.vector:
                problems.append(f"{p.startup.name} doesn't list {name}, but this code needs it as an interrupt handler. "
                                f"Add {name} to the vector table.")
        for name in p.vector:
            for f in p.table[name]:
                if f.params and f.params != "void":
                    problems.append(f"{p.startup.name} puts {name}() directly in the vector table, but it takes "
                                    f"parameters ({f.params}), so it looks like a callback rather than a handler. "
                                    "Hardware passes it no value, and any flag clearing its dispatcher does gets skipped.")
        missing = [f.name for f in handlers if f.name not in p.vector and f.name not in active]
        if missing:
            notes.append("Not in the vector table: " + ", ".join(missing) +
                         ". That's fine for ports you don't use; those interrupts won't reach these handlers.")
    return problems, notes


# ----------------------------------------------------------------- history ---

def snapshot(p, when=None):
    return {
        "when": when or datetime.now().isoformat(timespec="minutes"),
        "label": p.name,
        "modules": {m: p.module_lines(m) for m in p.modules},
        "functions": sorted(f"{f.module}.{f.name}" for f in p.funcs),
        "comments": p.comment_hash(),
    }


def snapshot_lines(snap):
    return sum(snap["modules"].values())


def read_history(folder):
    """Returns (settings, records). One JSON object per line, so Git can merge two
    people's runs by keeping both. The settings line holds the project's name and its link."""
    folder, records, settings = Path(folder), [], {}
    names, former = [], set()
    path = folder / HISTORY_NAME
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                if line.strip():
                    print(f"warning: skipped an unreadable line in {path.name}")
                continue
            if "settings" in item:
                settings.update(item["settings"])
                names.append(item["settings"].get("name"))
                former.update(item["settings"].get("former_names", []))
            elif "when" in item:
                records.append(item)
    elif (folder / OLD_HISTORY_NAME).exists():
        try:
            records = json.loads((folder / OLD_HISTORY_NAME).read_text(encoding="utf-8"))
        except (ValueError, OSError):
            print(f"warning: could not read {OLD_HISTORY_NAME}; starting a new history")
    if former:
        # a merge can keep two settings lines, and entries added before someone's rename
        current = next((n for n in reversed(names) if n and n not in former), settings.get("name"))
        settings["name"] = current
        settings["former_names"] = sorted(former)
        for record in records:
            if record.get("label") in former:
                record["label"] = current
    unique = {json.dumps(r, sort_keys=True): r for r in records}
    return settings, list(unique.values())


def save_history(folder, settings, history):
    with open(Path(folder) / HISTORY_NAME, "w", encoding="utf-8") as out:
        out.write(json.dumps({"settings": settings}, sort_keys=True) + "\n")
        for record in history:
            out.write(json.dumps(record, sort_keys=True) + "\n")
    old = Path(folder) / OLD_HISTORY_NAME
    if old.exists():
        old.unlink()


def split_history(records, name):
    """Earlier labs in the order they appear, then this project, each in time order."""
    labels = list(dict.fromkeys(r["label"] for r in records if r["label"] != name))
    by_time = lambda r: r["when"]
    earlier = [r for label in labels for r in sorted((x for x in records if x["label"] == label), key=by_time)]
    return earlier, sorted((r for r in records if r["label"] == name), key=by_time)


def project_name(folder):
    return read_history(folder)[0].get("name") or Path(folder).name


def is_project(folder, wanted):
    """True if this folder holds that project, under its current or a former name."""
    settings = read_history(folder)[0]
    return wanted == (settings.get("name") or Path(folder).name) or wanted in settings.get("former_names", [])


def subfolders(base):
    try:
        return sorted(d for d in base.iterdir() if d.is_dir() and not d.name.startswith(".")
                      and d.name.lower() not in SKIP_DIRS)
    except OSError:
        return []


def nearby_folders(folder):
    """Closest first: siblings, then one level further in any direction."""
    siblings = subfolders(folder.parent)
    uncles = subfolders(folder.parent.parent)
    further = [d for sibling in siblings for d in subfolders(sibling)] + uncles \
        + [d for uncle in uncles if uncle != folder.parent for d in subfolders(uncle)]
    return [siblings, further]


TOLD_ABOUT = set()


def find_linked(folder, settings):
    """The linked lab's folder, or None to use its saved numbers. The saved path is tried
    first, then the project's name nearby. It never guesses between equally close matches."""
    link = settings.get("link")
    if not link:
        return None
    folder = Path(folder).resolve()
    wanted = settings.get("link_name")
    at_path = (folder / link).resolve()
    if at_path.is_dir() and (not wanted or is_project(at_path, wanted)):
        return at_path
    if not wanted:
        return None
    for group in nearby_folders(folder):
        matches = [d for d in group if d != folder and ((d / HISTORY_NAME).exists() or any(d.glob("*.c")))
                   and is_project(d, wanted)]
        if len(matches) == 1:
            return matches[0]
        if matches:
            if wanted not in TOLD_ABOUT:
                TOLD_ABOUT.add(wanted)
                print(f"found {len(matches)} folders named {wanted}. Run with --from to choose one: "
                      + ", ".join(d.name for d in matches))
            return None
    return None


def rename_project(folder, new_name):
    new_name = new_name.strip()
    if not new_name:
        sys.exit("--rename needs a name")
    settings, records = read_history(folder)
    old_name = settings.get("name") or Path(folder).name
    earlier, own = split_history(records, old_name)
    if any(r["label"] == new_name for r in earlier):
        sys.exit(f"can't rename to {new_name}: a linked lab already uses that name")
    for record in own:
        record["label"] = new_name
    settings["former_names"] = sorted((set(settings.get("former_names", [])) | {old_name}) - {new_name})
    if not settings["former_names"]:
        del settings["former_names"]
    settings["name"] = new_name
    save_history(folder, settings, earlier + own)
    print(f"renamed {old_name} to {new_name}")


def same_content(a, b):
    if a["modules"] != b["modules"] or a["functions"] != b["functions"]:
        return False
    return not (a.get("comments") and b.get("comments")) or a["comments"] == b["comments"]


def live_history(folder, seen, saved):
    """A linked lab's full chain, read fresh without changing anything in its folder."""
    folder = Path(folder).resolve()
    if folder in seen:
        return []
    settings, records = read_history(folder)
    project = Project(folder)
    earlier, own = split_history(records, project.name)
    linked = find_linked(folder, settings)
    if linked:
        earlier = live_history(linked, seen | {folder}, saved)
    if project.sources:
        newest = max(s.path.stat().st_mtime for s in project.sources)
        current = snapshot(project, datetime.fromtimestamp(newest).isoformat(timespec="minutes"))
        if not own or not same_content(own[-1], current):
            # reuse the saved time for the same content, so every machine writes the same file
            known = next((r for r in saved if r["label"] == current["label"] and same_content(r, current)), None)
            own.append(known or current)
    return earlier + own


def chain_of(folder):
    """Every folder this one links back through."""
    found, current = [], Path(folder).resolve()
    while current not in found:
        found.append(current)
        linked = find_linked(current, read_history(current)[0])
        if not linked:
            break
        current = linked
    return found


def update_history(p, from_folder, unlink=False):
    settings, records = read_history(p.folder)
    settings["name"] = p.name
    earlier, own = split_history(records, p.name)
    if unlink:
        settings.pop("link_name", None)
        if settings.pop("link", None) or earlier:
            print(f"unlinked: removed {len(earlier)} entries from other labs")
        else:
            print("this lab isn't linked to another lab")
        earlier = []
    if from_folder:
        other = Path(from_folder).resolve()
        if not other.is_dir():
            sys.exit(f"--from folder not found: {other}")
        if other == p.folder or p.folder in chain_of(other):
            sys.exit(f"can't link to {other.name}: it would make the chain loop back to this lab")
        settings["link"] = os.path.relpath(other, p.folder).replace("\\", "/")
        settings["link_name"] = project_name(other)
        # a lab that now holds a name this project used to have keeps its own entries
        kept = set(settings.get("former_names", [])) - {project_name(f) for f in chain_of(other)}
        if kept:
            settings["former_names"] = sorted(kept)
        else:
            settings.pop("former_names", None)
    if settings.get("link"):
        parent = find_linked(p.folder, settings)
        if parent:
            settings["link_name"] = project_name(parent)
            earlier = live_history(parent, {p.folder}, earlier)
        else:
            print(f"using the saved numbers for linked lab {settings.get('link_name') or settings['link']}")
    current = snapshot(p)
    last = own[-1] if own else None
    if last and "comments" not in last:     # written by an older version of this script
        last["comments"] = current["comments"]
    if not last or not same_content(last, current):
        own.append(current)
    history = earlier + own
    save_history(p.folder, settings, history)
    return history


# ------------------------------------------------------------- HTML pieces ---

def e(text):
    return html.escape(str(text), quote=True)


def anchor(module):
    return "mod-" + re.sub(r"\W", "-", module)


def layout_modules(p):
    """Assigns each module a row by its longest call path from main."""
    children = defaultdict(set)
    for a, b in p.edges:
        children[a].add(b)
    connected = {m for pair in p.edges for m in pair}
    main_mod = p.table["main"][0].module if p.table.get("main") else None

    # drop edges that close a cycle so the rows are always well defined
    forward, state = defaultdict(set), {}

    def visit(m):
        state[m] = 1
        for c in sorted(children[m]):
            if state.get(c) == 1:
                continue
            forward[m].add(c)
            if c not in state:
                visit(c)
        state[m] = 2

    if main_mod:
        visit(main_mod)
    for m in sorted(connected):
        if m not in state:
            visit(m)

    level = {m: 0 for m in connected}
    for _ in range(len(connected) + 1):
        for a in list(forward):
            for b in forward[a]:
                level[b] = max(level[b], level[a] + 1)
    rows = defaultdict(list)
    for m, row in level.items():
        rows[row].append(m)
    loose = [m for m in p.modules if m not in connected]
    if main_mod and main_mod not in connected:
        rows[0].append(main_mod)
        loose.remove(main_mod)
    if loose:
        rows[(max(rows) + 1) if rows else 0] = loose

    # order each row under the modules that call into it
    order = {}
    for row in sorted(rows):
        def weight(m):
            parents = [order[a] for a, b in p.edges if b == m and a in order]
            return (sum(parents) / len(parents)) if parents else 0
        rows[row].sort(key=lambda m: (weight(m), m))
        for i, m in enumerate(rows[row]):
            order[m] = i - (len(rows[row]) - 1) / 2
    return [rows[r] for r in sorted(rows)]


def rounded_path(points, radius=7):
    """Right-angled path with soft corners, like a trace on a circuit board."""
    d = f"M{points[0][0]:.1f} {points[0][1]:.1f}"
    for i in range(1, len(points) - 1):
        (ax, ay), (x, y), (bx, by) = points[i - 1], points[i], points[i + 1]
        if (ax == x == bx) or (ay == y == by):
            continue
        r1 = min(radius, (abs(x - ax) + abs(y - ay)) / 2)
        r2 = min(radius, (abs(bx - x) + abs(by - y)) / 2)
        sx = x + (r1 if ax > x else -r1 if ax < x else 0)
        sy = y + (r1 if ay > y else -r1 if ay < y else 0)
        ex = x + (r2 if bx > x else -r2 if bx < x else 0)
        ey = y + (r2 if by > y else -r2 if by < y else 0)
        d += f" L{sx:.1f} {sy:.1f} Q{x:.1f} {y:.1f} {ex:.1f} {ey:.1f}"
    return d + f" L{points[-1][0]:.1f} {points[-1][1]:.1f}"


def module_graph(p):
    rows = layout_modules(p)
    if not rows:
        return "<p>No modules found.</p>"
    node_w, node_h, gap_x, pad = 150, 58, 48, 14
    widest = max(len(r) for r in rows)
    width = widest * node_w + (widest - 1) * gap_x + gap_x * 2
    left, row_of = {}, {}
    for row_index, row in enumerate(rows):
        x = (width - (len(row) * node_w + (len(row) - 1) * gap_x)) / 2
        for m in row:
            left[m], row_of[m] = x, row_index
            x += node_w + gap_x

    out_edges, in_edges = defaultdict(list), defaultdict(list)
    for a, b in p.edges:
        out_edges[a].append(b)
        in_edges[b].append(a)
    for m in left:
        out_edges[m].sort(key=lambda t: left[t])
        in_edges[m].sort(key=lambda t: left[t])

    # an arrow that skips a row runs down a gap, never behind a box it doesn't touch
    gap_use = Counter()

    def through_gap(row_index, wanted_x):
        lefts = sorted(left[m] for m in rows[row_index])
        gaps = [lefts[0] - gap_x / 2] + [v + node_w + gap_x / 2 for v in lefts]
        gap = min(gaps, key=lambda g: abs(g - wanted_x))
        used = gap_use[(row_index, gap)]
        gap_use[(row_index, gap)] += 1
        return gap + ((used + 1) // 2) * 7 * (1 if used % 2 else -1)

    # the x position of each vertical run comes first, then each sideways run gets its own lane
    routes, requests = {}, defaultdict(list)
    for (a, b) in sorted(p.edges, key=lambda e: (row_of[e[0]], left[e[0]], left[e[1]])):
        x1 = left[a] + node_w * (out_edges[a].index(b) + 1) / (len(out_edges[a]) + 1)
        x2 = left[b] + node_w * (in_edges[b].index(a) + 1) / (len(in_edges[b]) + 1)
        if row_of[b] <= row_of[a]:
            routes[(a, b)] = ("back", x1, x2)
            continue
        skipped = list(range(row_of[a] + 1, row_of[b]))
        xs = [x1] + [through_gap(r, x1 + (x2 - x1) * (i + 1) / (len(skipped) + 1)) for i, r in enumerate(skipped)] + [x2]
        routes[(a, b)] = ("down", xs, None)
        for i in range(len(xs) - 1):
            if abs(xs[i] - xs[i + 1]) > 0.5:
                requests[row_of[a] + i].append((min(xs[i], xs[i + 1]), max(xs[i], xs[i + 1]), (a, b), i))

    lane_of, lane_count = {}, defaultdict(int)
    for gap_index, wanted in requests.items():
        ends = []
        for lo, hi, edge, i in sorted(wanted):
            for k, end in enumerate(ends):
                if lo > end + 10:
                    ends[k] = hi
                    lane_of[(edge, i)] = k
                    break
            else:
                ends.append(hi)
                lane_of[(edge, i)] = len(ends) - 1
        lane_count[gap_index] = len(ends)

    tops, y = {}, pad
    gap_top = {}
    for row_index in range(len(rows)):
        tops[row_index] = y
        y += node_h
        gap_top[row_index] = y
        if row_index < len(rows) - 1:
            y += max(44, lane_count[row_index] * 9 + 24)
    height = y + pad

    parts = [f'<svg class="graph" viewBox="0 0 {width} {height}" style="max-width:{width}px" role="img" '
             f'aria-label="Modules of {e(p.name)} and which ones call which">',
             '<defs><marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" '
             'orient="auto"><path class="arrow-head" d="M0 0 8 4 0 8z"/></marker></defs>']
    for edge, route in routes.items():
        a, b = edge
        names = p.edges[edge]
        if route[0] == "back":
            _, x1, x2 = route
            d = f"M{x1:.1f} {tops[row_of[a]]} L{x2:.1f} {gap_top[row_of[b]]}"
        else:
            xs = route[1]
            points = [(xs[0], gap_top[row_of[a]])]
            for i in range(len(xs) - 1):
                if (edge, i) in lane_of:
                    lane_y = gap_top[row_of[a] + i] + 14 + lane_of[(edge, i)] * 9
                    points += [(xs[i], lane_y), (xs[i + 1], lane_y)]
            points.append((xs[-1], tops[row_of[b]] - 1))
            d = rounded_path(points)
        tip = f"{a} calls {b}: " + ", ".join(sorted(names))
        parts.append(f'<path class="edge" data-from="{e(a)}" data-to="{e(b)}" d="{d}" marker-end="url(#arrow)"/>'
                     f'<path class="edge-hit" data-tip="{e(tip)}" d="{d}"/>')
    for m in left:
        x, y = left[m], tops[row_of[m]]
        count = sum(1 for f in p.funcs if f.module == m)
        detail = f"{count} function{'' if count == 1 else 's'}, {p.module_lines(m)} lines"
        calls = sorted(out_edges[m])
        users = sorted(in_edges[m])
        said = f"{m} calls {', '.join(calls) if calls else 'no other modules'}."
        said += f" It is used by {', '.join(users)}." if users else ""
        root = " root" if any(f.name == "main" and f.module == m for f in p.funcs) else ""
        pins = "".join(f'<rect class="pin" x="{x - 5 if side == 0 else x + node_w}" y="{y + 12 + i * 15}" width="5" height="4"/>'
                       for side in (0, 1) for i in range(3))
        parts.append(f'<g class="node{root}" tabindex="0" role="link" data-module="{e(m)}" data-said="{e(said)}" '
                     f'aria-label="{e(m)}, {e(detail)}">{pins}'
                     f'<rect class="chip" x="{x}" y="{y}" width="{node_w}" height="{node_h}" rx="14"/>'
                     f'<circle class="dot" cx="{x + 10}" cy="{y + 10}" r="2.5"/>'
                     f'<text class="node-name" x="{x + node_w / 2}" y="{y + 26}">{e(m)}</text>'
                     f'<text class="node-info" x="{x + node_w / 2}" y="{y + 44}">{e(detail)}</text></g>')
    parts.append("</svg>")
    return "".join(parts)


def fn_anchor(func):
    return "fn-" + re.sub(r"\W", "-", f"{func.module}-{func.name}")


def fn_link(func):
    return f'<a class="fn" href="#{fn_anchor(func)}">{e(func.name)}()</a>'


def where(func):
    return f'<span class="where">{e(func.source.name)}:{func.line}</span>'


def is_callback(p, func):
    return any(c["func"] is func for c in p.callbacks)


def module_order(p):
    return [m for row in layout_modules(p) for m in row]


def written_calls(caller, name, in_loop):
    """Calls from main and to wait functions as written, so startup values and wait times stay visible."""
    rows = []
    if caller.name != "main" and not re.match(r"wait", name, re.I):
        return ""
    for text, line in caller.sites[(name, in_loop)]:
        if not re.search(r"\(\s*(void)?\s*\)$", text):
            rows.append(f'<span class="doc"><code>{e(text)}</code><span class="where">{e(caller.source.name)}:{line}</span></span>')
    return "".join(rows)


def call_tree(p, func, seen, depth=0, tags="", calls=""):
    """One function and everything it calls. Each function expands only once."""
    label = f'{fn_link(func)}{where(func)}{tags}'
    doc = f'<span class="doc">{e(func.doc)}</span>' if func.doc else ""
    doc += calls
    if func.name in seen:
        return f'<div class="leaf">{label}<span class="seen">shown above</span>{calls}</div>'
    seen.add(func.name)

    children = []
    for name, count, in_loop, _ in func.calls:
        target = p.resolve(name, func.source)
        if not target:
            continue
        child_tags = f'<span class="tag">{count} calls</span>' if count > 1 else ""
        if in_loop:
            child_tags += '<span class="tag">in a loop</span>'
        children.append(f'<li>{call_tree(p, target, seen, depth + 1, child_tags, written_calls(func, name, in_loop))}</li>')
    for name, line in func.refs:
        target = p.resolve(name, func.source)
        if target:
            children.append(f'<li><div class="leaf handoff">Registers {fn_link(target)} to run later, on an interrupt'
                            f'<span class="where">{e(func.source.name)}:{line}</span></div></li>')
    if func.calls_pointer:
        for c in p.callbacks:
            if c["through"] and c["through"].module == func.module:
                children.append(f'<li><div class="leaf handoff">Runs the registered callback {fn_link(c["func"])}</div></li>')
    if not children:
        return f'<div class="leaf">{label}{doc}</div>'
    opened = " open" if depth < 1 else ""
    return (f'<details class="branch"{opened}><summary>{label}{doc}</summary>'
            f'<ul class="tree">{"".join(children)}</ul></details>')


def program_flow(p):
    mains = p.table.get("main")
    if not mains:
        return "<p class='lede'>This folder has no <code>main()</code> yet.</p>"
    main_func, seen = mains[0], {"main"}

    def group(calls):
        items = []
        for name, count, in_loop, _ in calls:
            target = p.resolve(name, main_func.source)
            if target:
                tags = f'<span class="tag">{count} calls</span>' if count > 1 else ""
                items.append(f'<li>{call_tree(p, target, seen, 0, tags, written_calls(main_func, name, in_loop))}</li>')
        return "".join(items)

    once = group([c for c in main_func.calls if not c[2]])
    loop = group([c for c in main_func.calls if c[2]])
    parts = [f'<p class="flow-start">{fn_link(main_func)}{where(main_func)}</p>']
    if once:
        parts.append(f'<h3>Runs once at startup</h3><ul class="tree root-tree">{once}</ul>')
    if loop:
        parts.append(f'<h3>Repeats in the main loop</h3><ul class="tree root-tree">{loop}</ul>')
    return "".join(parts)


def interrupt_section(p):
    parts = []
    for c in p.callbacks:
        steps = []
        handler = None
        if c["port"]:
            steps.append(f'<span class="step event">Pin event on Port {e(c["port"])}</span>')
            handler = (p.table.get(f'GPIO{c["port"]}_Handler') or [None])[0]
        if handler:
            steps.append(f'<span class="step">{fn_link(handler)}</span>')
            for name, _, _, _ in handler.calls:
                target = p.resolve(name, handler.source)
                if target and target.calls_pointer:
                    steps.append(f'<span class="step">{fn_link(target)}</span>')
        steps.append(f'<span class="step final">{fn_link(c["func"])}</span>')
        through = f' through {fn_link(c["through"])}' if c["through"] else ""
        doc = f'<p>{e(c["func"].doc)}</p>' if c["func"].doc else ""
        parts.append(f'<div class="chain" role="list">{"".join(steps)}</div>'
                     f'<p class="note">Set up by {fn_link(c["by"])}{through} at '
                     f'<span class="where">{e(c["by"].source.name)}:{c["line"]}</span>.</p>{doc}')
    active = set(p.required_handlers())
    gpio_active = set(p.active_handlers())
    for f in p.direct_handlers():
        if f.name in gpio_active:
            continue
        label = p.vector_label(f)
        event = f"Interrupt: {label}" if label else "Hardware interrupt"
        status = ("Listed in the vector table." if f.name in p.vector
                  else "Looks like a handler because nothing calls it and it clears an interrupt flag. If it is, add it to the vector table."
                  if p.guessed_handler(f) else "Must be added to the vector table.")
        doc = f'<p>{e(f.doc)}</p>' if f.doc else ""
        parts.append(f'<div class="chain" role="list"><span class="step event">{e(event)}</span>'
                     f'<span class="step final">{fn_link(f)}</span></div><p class="note">{status}</p>{doc}')
    unused = [f for f in p.funcs if f.name.endswith("_Handler") and f.name not in active and f.name not in p.vector]
    if unused:
        parts.append('<p class="note">Ready but not used here: ' + ", ".join(fn_link(f) for f in unused) + '.</p>')
    if not parts:
        return "<p>This project has no interrupt handlers or callbacks.</p>"
    return "".join(parts)


def block_reason(p, func):
    """A plain sentence on why a function can hold up the main loop."""
    found = poll_loop(func.body)
    if found:
        line = func.body_line + func.body.count("\n", 0, found.start())
        comment = func.source.comments.get(line, "")
        condition = " ".join(found.group(1).split())
        why = f"Its comment says: {e(comment)}." if comment else f"It loops on <code>{e(condition)}</code>."
        return f"Stays in a loop until its condition changes. {why}"
    if re.match(r"wait", func.name, re.I):
        return "Waits before returning."
    for c in func.calls:
        target = p.resolve(c[0], func.source)
        if target and target.blocks:
            return f"Calls {fn_link(target)}, which can block."
    return "Can hold up the main loop."


def painted_signature(signature, name):
    text = e(signature)
    text = re.sub(r"\b(void|bool|char|int|const|static|volatile|unsigned|size_t|typedef|struct|\w+_t)\b",
                  r'<span class="t">\1</span>', text)
    return re.sub(rf"\b{re.escape(name)}\b", f'<span class="f">{e(name)}</span>', text, count=1)


def signature_of(p, func):
    for s in p.sources:
        if s.is_header and func.name in s.protos:
            return s.protos[func.name][1]
    return func.signature


def fn_entry(p, func):
    badges = ""
    if func.blocks:
        badges += '<span class="tag wait" data-tip="While this runs, the rest of the main loop waits. Interrupts still run.">Can block</span>'
    if func.name.endswith("_Handler") or func in p.direct_handlers():
        badges += '<span class="tag">Interrupt entry</span>'
    if is_callback(p, func):
        badges += '<span class="tag">Runs in an interrupt</span>'
    doc = e(func.doc) if func.doc else '<span class="missing">No comment yet.</span>'
    rows = []
    example = p.examples.get(func.name)
    if example:
        rows.append(f'<dt>Example</dt><dd><code class="inline-code">{e(example[0])}</code>'
                    f'<span class="where">{e(example[1])}:{example[2]}</span></dd>')
    callers = sorted(func.callers, key=lambda f: f.name)
    if callers:
        rows.append("<dt>Called by</dt><dd>" + ", ".join(fn_link(c) for c in callers) + "</dd>")
    targets = []
    for c in func.calls:
        target = p.resolve(c[0], func.source)
        if target and target not in targets:
            targets.append(target)
    if targets:
        rows.append("<dt>Calls</dt><dd>" + ", ".join(fn_link(t) for t in targets) + "</dd>")
    rows.append(f'<dt>Defined in</dt><dd><span class="where plain">{e(func.source.name)}:{func.line}</span></dd>')
    waits = f'<p class="waits"><b>Can block.</b> {block_reason(p, func)}</p>' if func.blocks else ""
    return (f'<article class="fn-entry" id="{fn_anchor(func)}"><h4><code>{e(func.name)}</code>{badges}</h4>'
            f'<pre class="code sig"><code>{painted_signature(signature_of(p, func), func.name)}</code></pre><p>{doc}</p>{waits}'
            f'<dl class="facts">{"".join(rows)}</dl></article>')


def define_rows(source):
    rows = []
    for name, line in source.defines.items():
        if re.search(r"_H_?$", name):
            continue
        found = re.search(rf"#\s*define\s+{re.escape(name)}\b(.*)", source.pp_text)
        value = " ".join(found.group(1).split()) if found else ""
        rows.append((name, value, source.comments.get(line, "")))
    return rows


def api_section(p):
    sections = []
    for m in module_order(p):
        files = p.module_files(m)
        funcs = [f for f in p.funcs if f.module == m]
        public = sorted([f for f in funcs if p.public_in_header(f) and f.name != "main"], key=lambda f: f.line)
        internal = sorted([f for f in funcs if not p.public_in_header(f) and f.name != "main"], key=lambda f: (f.source.name, f.line))
        requires = p.module_requires(m)
        names = [s.name for s in sorted(files, key=lambda s: s.is_header)]
        required_files = names + [s.name for r in requires for s in sorted(p.module_files(r), key=lambda s: s.is_header)]
        if p.device_needed([m] + requires):
            required_files.append(p.device.name)
        facts = []
        purpose = p.module_purpose(m)
        if requires:
            facts.append("<dt>Uses</dt><dd>" + ", ".join(f'<a href="#{anchor(r)}">{e(r)}</a>' for r in requires) + "</dd>")
        users = sorted({a for a, b in p.edges if b == m})
        if users:
            facts.append("<dt>Used by</dt><dd>" + ", ".join(f'<a href="#{anchor(u)}">{e(u)}</a>' for u in users) + "</dd>")
        inits = p.init_functions(m)
        if inits:
            facts.append("<dt>Set up with</dt><dd>" + ", ".join(fn_link(f) for f in inits) + "</dd>")
        first = p.setup_needed_first(m)
        if first:
            facts.append("<dt>Call first</dt><dd>" + ", ".join(fn_link(f) for f in first) + "</dd>")
        if m != "main":
            facts.append(f'<dt>To reuse, copy</dt><dd><code class="inline-code">{e(", ".join(required_files))}</code></dd>')

        body = []
        for s in files:
            for name, line, doc, signature, fields in s.types():
                rows = "".join(f'<tr><td><code>{e(a)}</code></td><td>{e(b)}</td></tr>' for a, b in fields)
                table = (f'<div class="scroll"><table><thead><tr><th>Field</th><th>Meaning</th></tr></thead>'
                         f'<tbody>{rows}</tbody></table></div>') if rows else f'<pre class="code sig"><code>{e(signature)}</code></pre>'
                doc_html = f"<p>{e(doc)}</p>" if doc else ""
                body.append(f'<article class="fn-entry"><h4><code>{e(name)}</code><span class="tag">Type</span></h4>'
                            f'{doc_html}{table}<dl class="facts"><dt>Defined in</dt><dd><span class="where plain">{e(s.name)}:{line}</span></dd></dl></article>')
        body += [fn_entry(p, f) for f in public]
        if internal:
            title = f'Internal functions ({len(internal)})'
            body.append(f'<details class="more"><summary>{title}</summary>'
                        '<p class="note">These aren\'t in a header. They exist to support the functions above.</p>'
                        f'{"".join(fn_entry(p, f) for f in internal)}</details>')
        constants = [row for s in files if s.is_header for row in define_rows(s)]
        if constants:
            rows = "".join(f'<tr><td><code>{e(a)}</code></td><td><code>{e(b)}</code></td><td>{e(c)}</td></tr>' for a, b, c in constants)
            body.append(f'<details class="more"><summary>Constants ({len(constants)})</summary><div class="scroll"><table>'
                        f'<thead><tr><th>Name</th><th>Value</th><th>Comment</th></tr></thead><tbody>{rows}</tbody></table></div></details>')
        if m == "main":
            main_func = next((f for f in funcs if f.name == "main"), None)
            if main_func:
                body.insert(0, '<p>The entry point. See <a href="#flow">Program flow</a> for what it does, in order.</p>')
        purpose_html = f'<p>{e(purpose)}</p>' if purpose else '<p class="missing">No description yet. Add a comment at the very top of the file.</p>'
        sections.append(f'<section class="module" id="{anchor(m)}"><h3>{e(m)}</h3>'
                        f'<p class="files">{e(" + ".join(names))}</p>{purpose_html}'
                        f'<dl class="facts module-facts">{"".join(facts)}</dl>{"".join(body)}</section>')
    return "".join(sections)


def commands_section(p):
    found = []
    for s in p.sources:
        for name in re.findall(r'isCommand\s*\(\s*&?\w+\s*,\s*"(\w+)"', s.raw):
            if name in [row[0] for row in found]:
                continue
            usage, meaning = name, ""
            for text in s.comments.values():
                if text.startswith(name) and ";" in text:
                    usage, meaning = [t.strip() for t in text.split(";", 1)]
                    break
            found.append((name, usage, meaning))
    if not found:
        return ""
    baud = ""
    for s in p.sources:
        for text in s.comments.values():
            match = re.search(r"(\d{4,7})\s*baud(,?\s*8N1)?", text)
            if match:
                baud = match.group(0)
    rows = "".join(f'<tr><td><code>{e(u)}</code></td><td>{e(m) or "<span class=missing>No comment yet.</span>"}</td></tr>' for _, u, m in found)
    intro = f"Type these in a serial terminal set to {e(baud)}, then press Enter." if baud else "Type these in a serial terminal, then press Enter."
    return (f'<h2 id="commands">Terminal commands</h2><p class="lede">{intro}</p>'
            f'<div class="scroll"><table><thead><tr><th>Command</th><th>What it does</th></tr></thead><tbody>{rows}</tbody></table></div>')


def pins_section(p):
    rows = sorted((pin, name, s.name) for s in p.sources for name, pin in s.pins)
    if rows:
        body = "".join(f'<tr><td><code>{e(a)}</code></td><td><code>{e(b)}</code></td><td>{e(c)}</td></tr>' for a, b, c in rows)
        pins = f'<div class="scroll"><table><thead><tr><th>Pin</th><th>Name in code</th><th>File</th></tr></thead><tbody>{body}</tbody></table></div>'
    else:
        pins = '<p class="missing">No pins found. Add them to #define comments, like <code>#define LED PIN1 // PF1</code>.</p>'
    used = defaultdict(set)
    port_owner = next((s.stem for s in p.sources if "PORTA" in s.defines), None)
    for s in p.sources:
        bodies = "\n".join(f.body for f in s.funcs)    # a register only listed in a table isn't in use
        words = set(re.findall(r"\b\w+\b", bodies))
        text = bodies + "\n" + "\n".join(line for line in s.pp_text.splitlines()
                                          if (re.findall(r"#\s*define\s+(\w+)", line) or [""])[0] in words)
        for register in REGISTER.findall(text):
            head = register.split("_")[0]
            if head == "GPIO":
                head = "_".join(register.split("_")[:2])
            if head != "SYSCTL":
                used[head].add(s.stem)
        if port_owner and s.stem != port_owner:
            for port in re.findall(r"\bPORT([A-Z])\b", bodies):
                used[f"GPIO_PORT{port}"].add(f"{s.stem} (through {port_owner})")
    rows = "".join(f'<tr><td><code>{e(k)}</code></td><td>{e(", ".join(sorted(v)))}</td></tr>' for k, v in sorted(used.items()))
    hardware = (f'<h3>Peripherals in use</h3><p>Check this before giving a new lab the same timer, PWM, or port. It comes from registers used inside functions and ports passed to functions, so anything only listed in a table is left out.</p>'
                f'<div class="scroll"><table><thead><tr><th>Peripheral</th><th>Module</th></tr></thead><tbody>{rows}</tbody></table></div>') if rows else ""
    return pins + hardware


def limitations_section(p):
    parts = []
    for m in module_order(p):
        notes = [(text, s.name, line) for s in p.module_files(m) for text, line in s.limitation_notes()]
        fixed = [f"{name} is fixed to {pin}" for s in p.module_files(m) for name, pin in s.pins]
        items = "".join(f'<li>{e(t)}<span class="where">{e(f)}:{l}</span></li>' for t, f, l in notes)
        if fixed and m != "main":
            items += f'<li>Pins are set in this module\'s code: {e("; ".join(fixed))}. Change them there to rewire it.</li>'
        if items:
            parts.append(f'<h3><a class="plain-link" href="#{anchor(m)}">{e(m)}</a></h3><ul class="limits">{items}</ul>')
    blocking = [f for f in p.funcs if f.blocks and p.public_in_header(f)]
    if blocking:
        rows = "".join(f'<tr><td>{fn_link(f)}</td><td>{block_reason(p, f)}</td></tr>'
                       for f in sorted(blocking, key=lambda f: f.name))
        parts.append(f'<h3>Functions that can block</h3><p>While one of these runs, the rest of the main loop waits. '
                     f'Interrupts still run. This matters for anything that has to keep up on a schedule, like a control loop.</p>'
                     f'<div class="scroll"><table><thead><tr><th>Function</th><th>Why it waits</th></tr></thead><tbody>{rows}</tbody></table></div>')
    silent = [m for m in module_order(p) if m != "main"
              and not any(s.limitation_notes() or s.pins for s in p.module_files(m))]
    if silent:
        parts.append(f'<p class="note">No limits written down yet for: {e(", ".join(silent))}. That doesn\'t mean they have none. '
                     'Add a <code>// LIMITATION: ...</code> comment and it appears here.</p>')
    return "".join(parts)


def split_sequence(name):
    """Splits 'CSE4342_Lab_06' into ('CSE4342_Lab_', '06', ''). The last number counts
    only if it has 3 digits or fewer, so a course number isn't taken for a lab number."""
    match = re.search(r"(\d+)(\D*)$", name)
    if not match or len(match.group(1)) > 3:
        return None
    return name[:match.start()], match.group(1), match.group(2)


def next_lab_name(name):
    """The next folder in the series, keeping its style: lab-06 becomes lab-07. None if it has no number."""
    parts = split_sequence(name)
    if not parts:
        return None
    prefix, digits, suffix = parts
    return f"{prefix}{str(int(digits) + 1).zfill(len(digits))}{suffix}"


def readable_name(name):
    """lab7 reads as 'lab 7', and CSE4342_Lab_06 as 'CSE4342 Lab 6'."""
    parts = split_sequence(name)
    if parts:
        name = f"{parts[0]} {int(parts[1])} {parts[2]}"
    return " ".join(re.sub(r"[_\-.]+", " ", name).split())


GIT_SETUP = [
    ("git --version", "Check whether you already have Git. If you see a version number, skip the two install rows."),
    ("xcode-select --install", "On a Mac, this installs Git."),
    ('git config --global user.name "Your Name"', "Git needs your name before it lets you commit."),
    ('git config --global user.email "you@example.com"', "Use the email on your GitHub account."),
    ("git clone <team-repo-url>", "Copy the team's repo to your computer."),
    ("cd <repo-folder>/<lab-folder>", "Go into the lab you're working on. Run every command below from inside it."),
]
GIT_DAILY = [
    ("git pull --no-rebase --no-edit", "Get the team's latest work. Do this before you start."),
    ("python codemap.py", "Update this page and its history. Use python3 on a Mac."),
    ("git add -A", "Include all your changes in the next commit."),
    ('git commit -m "What you changed"', "Save them with a short description."),
    ("git push", "Send them to the team's repo. If it's rejected, someone pushed first, so pull and push again."),
]
GIT_FINISH = [
    ("python codemap.py", "Rebuild the page. It won't run until any code conflicts are fixed."),
    ("git add -A", "Mark everything as resolved."),
    ('git commit -m "Merge team changes"', "Finish the merge."),
    ("git push", "Send it to the team's repo."),
]
GIT_UNDO = [
    ("git status", "See what's changed. Conflicted files start with UU."),
    ("git merge --abort", "Cancel a merge and go back to how things were before the pull."),
    ("git restore <file>", "Throw away your uncommitted changes to one file. This can't be undone."),
]
CONFLICT_EXAMPLE = """<<<<<<< HEAD
    waitMicrosecond(250000); // your version
=======
    waitMicrosecond(500000); // your teammate's version
>>>>>>> 89f13f7"""


def git_section():
    def table(rows):
        body = "".join(f'<tr><td class="git-cmd"><code class="inline-code">{e(cmd)}</code></td><td>{e(why)}</td></tr>' for cmd, why in rows)
        return f'<div class="scroll"><table><tbody>{body}</tbody></table></div>'
    return (
        '<h3>Set up once</h3>'
        '<p>On a Windows PC without Git, install it from <a href="https://git-scm.com/downloads">git-scm.com/downloads</a>, then reopen your terminal. '
        'The repo owner adds everyone as a collaborator on GitHub first. Your first push asks you to sign in. If a Mac asks for a password, GitHub needs a personal access token, not your account password.</p>'
        + table(GIT_SETUP)
        + '<h3>Every time you work</h3>' + table(GIT_DAILY)
        + '<h3>If a pull says there is a conflict</h3>'
        '<p>You and a teammate changed the same thing. Your work is safe. Run <code>git status</code> to see which files are affected, then follow the case that matches.</p>'
        '<p><b>Only CODEMAP.html is listed.</b> Nothing needs fixing by hand, because this page is generated. A message saying "Cannot merge binary files: CODEMAP.html" is normal. Go straight to the commands below.</p>'
        '<p><b>A code file is listed.</b> You both edited the same lines, so you choose what stays. Git puts both versions in the file:</p>'
        f'<pre class="code panel"><code>{e(CONFLICT_EXAMPLE)}</code></pre>'
        '<p>Keep the version you want, or combine them, then delete the rest, including the three marker lines. Save the file, then run the commands below.</p>'
        + table(GIT_FINISH)
        + '<h3>Checking and undoing</h3>' + table(GIT_UNDO)
    )


def next_lab_data(p):
    data = {"project": p.name, "next": next_lab_name(p.name) or "the next project", "device": p.device.name if p.device else None,
            "modules": {}, "order": [], "setup": [], "clock": None}
    main_func = (p.table.get("main") or [None])[0]
    main_module = main_func.module if main_func else None
    for m in module_order(p):
        if m == main_module:
            continue
        data["modules"][m] = {
            "files": [s.name for s in sorted(p.module_files(m), key=lambda s: s.is_header)],
            "header": next((s.name for s in p.module_files(m) if s.is_header), None),
            "requires": [r for r in p.module_requires(m) if r != main_module],
            "purpose": p.module_purpose(m),
            "device": p.device_needed([m]),
            "handlers": [{"name": f"GPIO{c['port']}_Handler", "label": f"GPIO Port {c['port']}"} for c in p.callbacks
                         if c["port"] and c["by"].module == m and f"GPIO{c['port']}_Handler" in p.table]
                        + [{"name": f.name, "label": p.vector_label(f)} for f in p.direct_handlers() if f.module == m],
            "first": [f.name for f in p.setup_needed_first(m)],
        }
    seen = set()
    if main_func:
        for name, _, in_loop, _ in main_func.calls:
            target = p.resolve(name, main_func.source)
            if target and not in_loop and name.lower().startswith("init") and name not in seen:
                seen.add(name)
                data["order"].append({"name": name, "module": target.module, "noargs": target.params in ("", "void")})
            # startup calls the generated main can't write for us, like pin setup with this lab's values
            if target and not in_loop and target.module != main_module \
                    and not (name.lower().startswith("init") and target.params in ("", "void")):
                for text, line in main_func.sites[(name, False)]:
                    data["setup"].append({"name": name, "module": target.module, "text": text, "where": f"{main_func.source.name}:{line}"})
    for m in data["modules"]:
        for f in p.init_functions(m):
            if f.name not in seen and not any(f in caller.source.funcs or f.name == c[0] for caller in p.funcs
                                              if caller.module != m for c in caller.calls):
                seen.add(f.name)
                data["order"].append({"name": f.name, "module": m, "noargs": f.params in ("", "void")})
    for f in p.funcs:
        if "systemclock" in f.name.lower():
            data["clock"] = f.module
    return data


def search_index(p):
    index = [{"n": m, "k": "Module", "h": "#" + anchor(m)} for m in p.modules]
    index += [{"n": f.name + "()", "k": f.module, "h": "#" + fn_anchor(f)} for f in p.funcs if f.name != "main"]
    index += [{"n": name, "k": s.stem + " type", "h": "#" + anchor(s.stem)} for s in p.sources for name, *_ in s.types()]
    return index


def nice_when(snap):
    try:
        return datetime.fromisoformat(snap["when"]).strftime("%b %d, %H:%M")
    except ValueError:
        return snap["when"]


def line_chart(title, unit, values, history):
    """A single-series line starting from zero, with one hover target per run."""
    w, h, left, right, top, bottom = 440, 190, 42, 44, 16, 26
    top_value = max(values) or 1
    step = 10 ** max(len(str(int(top_value))) - 1, 0)
    ceiling = max(((int(top_value) // step) + 1) * step, 1)
    x = lambda i: left + (w - left - right) * (i / (len(values) - 1) if len(values) > 1 else 0.5)
    y = lambda v: top + (h - top - bottom) * (1 - v / ceiling)
    grid = []
    for tick in (0, ceiling // 2, ceiling):
        grid.append(f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(tick):.1f}" y2="{y(tick):.1f}"/>'
                    f'<text class="axis" x="{left - 6}" y="{y(tick) + 4:.1f}" text-anchor="end">{tick}</text>')
    points = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(values))
    line = f'<polyline class="series" points="{points}"/>' if len(values) > 1 else ""
    marks = []
    for i, v in enumerate(values):
        tip = f'{history[i]["label"]}, {nice_when(history[i])}: {v} {unit}'
        marks.append(f'<circle class="mark" cx="{x(i):.1f}" cy="{y(v):.1f}" r="4"/>'
                     f'<circle class="hit" cx="{x(i):.1f}" cy="{y(v):.1f}" r="14" data-tip="{e(tip)}" tabindex="0" aria-label="{e(tip)}"/>')
    end = (f'<text class="end-label" x="{x(len(values) - 1) + 9:.1f}" y="{y(values[-1]) + 4:.1f}">{values[-1]}</text>')
    first = f'<text class="axis" x="{x(0):.1f}" y="{h - 7}" text-anchor="{"start" if len(values) > 1 else "middle"}">{e(history[0]["label"])}</text>'
    last = ""
    if len(values) > 1 and history[-1]["label"] != history[0]["label"]:
        last = f'<text class="axis" x="{x(len(values) - 1):.1f}" y="{h - 7}" text-anchor="end">{e(history[-1]["label"])}</text>'
    return (f'<figure class="chart"><figcaption>{e(title)}</figcaption>'
            f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{e(title)}, latest value {values[-1]}">'
            f'{"".join(grid)}{line}{"".join(marks)}{end}{first}{last}</svg></figure>')


def whats_new(p, history):
    """Plain-language comparison with the last substantial batch of changes, or else the previous lab."""
    if len(history) < 2:
        return ""
    new = history[-1]
    # the latest state a while ago, so a merge's entries are all counted together
    cutoff = datetime.fromisoformat(new["when"]) - timedelta(hours=WHATS_NEW_HOURS)
    own = [r for r in history[:-1] if r["label"] == new["label"]]

    def substantial(r):
        lines = sum(abs(new["modules"].get(m, 0) - r["modules"].get(m, 0)) for m in {*new["modules"], *r["modules"]})
        return set(r["functions"]) != set(new["functions"]) or lines >= WHATS_NEW_LINES

    settled = [r for r in own if datetime.fromisoformat(r["when"]) <= cutoff and substantial(r)]
    others = [r for r in history[:-1] if r["label"] != new["label"]]
    old = settled[-1] if settled else (others[-1] if others else own[0])
    limit = 6

    def listed(names):
        shown = ", ".join(names[:limit])
        return shown + (f", and {len(names) - limit} more" if len(names) > limit else "")

    def fn_html(entry):
        module, _, name = entry.partition(".")
        target = next((f for f in p.table.get(name, []) if f.module == module), None)
        return fn_link(target) if target else f"<code>{e(name)}()</code>"

    rows = []
    added_modules = sorted(set(new["modules"]) - set(old["modules"]))
    removed_modules = sorted(set(old["modules"]) - set(new["modules"]))
    if added_modules:
        rows.append(("New modules", listed([f'<a href="#{anchor(m)}">{e(m)}</a>' for m in added_modules if m in p.modules])))
    if removed_modules:
        rows.append(("Removed modules", e(listed(removed_modules))))
    added = sorted(set(new["functions"]) - set(old["functions"]))
    removed = sorted(set(old["functions"]) - set(new["functions"]))
    short = lambda entry: entry.partition(".")[2]
    old_names, new_names = {short(f) for f in old["functions"]}, {short(f) for f in new["functions"]}
    moved_fns = [f for f in added if short(f) in old_names]
    added = [f for f in added if short(f) not in old_names]
    removed = [f for f in removed if short(f) not in new_names]
    if moved_fns:
        rows.append(("Moved to another module", listed([fn_html(f) for f in moved_fns])))
    if added:
        rows.append(("New functions", listed([fn_html(f) for f in added])))
    if removed:
        rows.append(("Removed functions", listed([f"<code>{e(f.partition('.')[2])}()</code>" for f in removed])))
    moved = sorted(((m, new["modules"][m] - old["modules"][m]) for m in new["modules"]
                    if m in old["modules"] and new["modules"][m] != old["modules"][m]), key=lambda t: -abs(t[1]))
    if moved:
        word = lambda d: "line" if abs(d) == 1 else "lines"
        rows.append(("Code changed in", listed([f'<a href="#{anchor(m)}">{e(m)}</a> ({d:+d} {word(d)})' for m, d in moved])))
    if old.get("comments") and old.get("comments") != new.get("comments"):
        rows.append(("Comments", "Updated"))
    if not rows:
        rows.append(("Changes", "Nothing to list."))
    body = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows)
    since = readable_name(old["label"]) if old["label"] != new["label"] else nice_when(old)

    def count(n, word):
        return f"{n} {word}" + ("" if n == 1 else "s")

    parts = []
    if added_modules:
        parts.append(count(len(added_modules), "new module"))
    if removed_modules:
        parts.append(count(len(removed_modules), "removed module"))
    if added:
        parts.append(count(len(added), "new function"))
    if removed:
        parts.append(count(len(removed), "removed function"))
    if moved_fns:
        parts.append(count(len(moved_fns), "moved function"))
    if moved and not parts:
        parts.append(f"code changed in {count(len(moved), 'module')}")
    if not parts:
        parts.append("comments updated" if len(rows) == 1 and rows[0][0] == "Comments" else "nothing to list")
    return (f'<details class="whatsnew"><summary><b>What\'s new since {e(since)}:</b> {e(", ".join(parts))}</summary>'
            f'<dl class="facts">{body}</dl><p class="note more-note">For line-by-line changes, see the commit history.</p></details>')


def growth_section(history):
    lines = [snapshot_lines(h) for h in history]
    funcs = [len(h["functions"]) for h in history]
    charts = line_chart("Lines of code", "lines", lines, history) + line_chart("Functions", "functions", funcs, history)
    rows = "".join(f'<tr><td>{e(h["label"])}</td><td>{e(nice_when(h))}</td><td class="num">{len(h["modules"])}</td>'
                   f'<td class="num">{len(h["functions"])}</td><td class="num">{snapshot_lines(h)}</td></tr>'
                   for h in reversed(history))
    table = ('<details class="data"><summary>Show every run as a table</summary><div class="scroll"><table><thead><tr>'
             '<th>Lab</th><th>When</th><th class="num">Modules</th><th class="num">Functions</th><th class="num">Lines</th>'
             f'</tr></thead><tbody>{rows}</tbody></table></div></details>')
    chain = " &#8594; ".join(e(readable_name(label)) for label in dict.fromkeys(h["label"] for h in history))
    note = f'<p class="note">Chain: {chain}. Numbers from linked labs refresh on each run.</p>' if "&#8594;" in chain else ""
    return f'{note}<div class="charts">{charts}</div>{table}'


def health_section(problems, notes):
    if not problems and not notes:
        return '<p class="all-clear">Nothing flagged.</p>'
    items = "".join(f'<li class="problem"><span class="badge">Fix</span><span>{e(t)}</span></li>' for t in problems)
    items += "".join(f'<li><span class="badge quiet">Look</span><span>{e(t)}</span></li>' for t in notes)
    return f'<ul class="health">{items}</ul>'


# ---------------------------------------------------------------- the page ---

# Figtree, Newsreader and Geist Mono, Latin subset, SIL Open Font License 1.1. Built into each page so it needs no network.
FONT_FIGTREE = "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"
FONT_MONO = "d09GMgABAAAAAFpYABQAAAAApxQAAFniAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGoItG5AUHIQqP0hWQVKEPj9NVkFSPAZgP1NUQVSBOACFEC9+EQgK8mTbBQuEEgAwgZVSATYCJAOIEAQgBYkGB4hDDAcbw5c1bJt2M7tbVRJAlsiNDOR2kIQS+Ssy4Y6HjQOzbMz90f//OUGOMRpUN1DL/hMJxhmyXe5uugdqtXuue0yY04k9dA91tfF6upgbQUQQQZanb3vGFmLGl4iwbIuxS0urM2/LFaiRudMd+hf6hP97YIpj85q195l1AfJ12fEFOPxF8hX9BN+iznrCjwwQETFJzIeJlJ9yYNok/3orWwS4TfyIxBWfJB7yZzpvv6Q7E0EVYmrjMgxUGaogtCbO/jy/zT/3PXjAI0XoBzzawCqMxlyzKseq/a7b+au3/nNdrnSZxjL5ilEAPfyBu7v3t4nORgPOEsiigAKiiIK0DdGcHishBW+gJXhEiX+IyX+S//zHnuRjTwimCTTooIy6T6xsY9bN23k3pxOzTkT/vqb+d87F7tOt7hYaw3aSR35+lI/sP1z7mS0u1lORWjO8WM5iR5ABeoQOkEMOkCPLJEutxnsXxzSxyeaOCGl7RnWlCRwhB8D85zT7dmAyHiAPcQZK6QLwaQ+nffdeTlV+dnq6LmHal1LCjmMrtiLbkoX0JbYkyyCdW5OxaeoXkFOhZY/mytndAN4m/J8Hyt0DsHCVcmZz0LLxgKha4Rls51Nn/z9SZhTSaDSKjIQAgb0CYxaHm/32+aXww+l/Uf6iujD8XPS/qXLem8Mmb8bezCYbjtx8+kFinLh2ZrVK1wVyYt0VlX0vWjF5ookTIMuyOytm9nsXZV/f5IdSm0UzCIcwJ5S/wTx7/L9iIW+Orh2RpX58Xt9XBYM6uSOuveMO2kIX6aThvLE729vbAbQTP4D/U1VXfp/A4o5Hv2cqVXoK3Mqw1SlTXsZMWcbDP4DHw+l0ECU5AiGatDsN9wYhhWJqm7LXMrVWt9qmZMuYYc6wjBn2/J+paTsfON5b0oFLxa88zuO8irXpFPFUdK5dNMMlIC4IklrydE8LKC2XJ78ljicPyLvnIRRJKqbwccEantKQSlBMlVW0TqFyru2qcVe7clHaXYhF2Ro++rFVefxZzBKRFLUWsx1ohC4amt9589gu9fP3y5IPiplldWziWEPQd++p/uZn8TLby4lIEJEQBreVv/vq/4+1/gPD2ZZOOU7jKCkpKuINb0pGtry/QkjMeZc4umgjrwyFIgr/bY6Pg3AmtKmCiBA0RLSs77AdBU5skT3C3ktgSEgwghA5ycwzyhxjgjnJbFFzNZHnJuJuNOqthdlsCzqaYKjsPxVIRBsLwok9quYmm0PwdIK74Ip3fLBIoAD5WdX8ybkb5bBy78Gj3mPkVl72vP/8ohfSDE6V9TaU1dPk7DmP99rHq2T9iF32ZZRHayaYxwUPBNH8A56Vqp6ouJJKq1DNKUo7DnfLS8+uWNx4cuUC7CKBQH/9phViDIIUAAcI2LLNVtsEm5SAYJ9RAbCbNBCgJ4ss2F7vhU4QXPRZPAkEGID6CgjsCNRBdvGITgcCoFRxkH10RhuD5QYhEUQQkt4Iaj0lBWoVw4MLoMWGJ6gm/fveZWYhLfs0wbDqU3oIODf+VL0cAL3ZMYUKXa6bK9fVL0AY7sj2+gDkQuwyKn5mwYZarl0HNW16m9mcWHlmPfXHPli92cBpMG4DbpSj/NkXJKhy5ZaqiQbYKvg9lyNldQIUE29XkdBHXm9f27Kt3i9T/+Qi21obQUmjlOKe++QoNkuiAG2ArY/c38/Wet3zHnCTP7iS6ifX+bAFit10D7p0mqXdcLahLGIgk8f3j0F9cwI80U04KyMGP9pODEnct+6kqxpJ+a0hhmySPMS8s7nqs9TZyM+uuFN8pkwhg9QgIOCF8pmKFyG9xFeb4OtsVQOlSMaUqZ3iM6ir0qGGCoJto6gS0sLr5uMsozYReWurLuclYUZYTqzmmqpESkuCRb4z1DrUoAX2kHzoSUyQ55yBhCktJTPrCVsGmYAipLLl8zTTh/WYcKQO5IQ2ApSoCNFIcbN1QuLtsVK6qKoxgcFpKhJegoVnyiYAIzgfLK2ttJWtsladlhCGlnISuu2dlSKxhfAMCdPBifAMWz44UcrWr6xmrQNZ2KZtr2pT8qDoUL9FUQR12VYKtNIDaBl9iGHduAmQYOIgLjKWlAQzECJOyHCA2oHCzJ6RRzQnn8hkCAc7kRMMgoiROLtUQAtszr0G2MPe+vm9p1AqWpgrh66upOxZggv32okrZxWtME1JBANJ9oKevB4WWe/bZcRFMLl0CDZ6tsCuW/9jlf+kaUud7ySHJBfFu86yaE3JTVKC9Qz4mvv3naMZQAT8oUId8wBw1AlDVXAKotTmPCEyY0iEEZqnDfzUA3hEuJHgmTDir+2cCDIxEC7z9KDdTCRIKGcSiCojB06sqGKiCKLIhI/k5vN0ZdKJUFOJhGSCWwWVI5BJIUQmEVjTF2yIOhormPqqIYEkixSR0aTY/A6qdKBC/MUGPavTVLwTGH3utRCx+0c2LX7PsLOYB8IDJh7iz6oEHAUL5lHhAvbe0Ha5JgbmBHDaI2CcP8tUCnFmT2YceM/KjmUA8t9X9gPGi8Z6RgG03VF+yVQmR2KwhM5AcMA2NljYrzmSwDMBvaKVgBYf+E+ZxSaRPQ0K9ypdIaWmarz/55ABIs4q1M7eT3qtmJKQA2phsfz+HBRB85+uIVFfSwsevZIEqSiQwArmWc7lAEPJZo0BCCWWkaaqMNvoB2Fk6EVAtYSFFNy80YUJvTk5wUjkBD0opMhb8Bgap+0qaIJL1U8GgyFOeNmlgB4RUKZPiova8LBFdY3aV4SG/r8kcfHwCQiJ+BHzJyElI6egpKJG0dDSoekZGJmYWVgFCBQkmE2IUGHCRYgUJVqMWHHiJdhQZovVZnc4YcTl9qCYFyd8/kAwRLaGI1Q0Fk8k6bZUe7qjs6u7p7evf2BwaHhkNJMdG1+fm5icmp6ZPX9ufsPCBYsbSVXNVrtj4afnl9e394/Pr++f3z+OF0RJVlRNN0zLdlzPD8IoTtIsL8qqbgbD0Xgync0BRJjs7O7tHxweNY6bJ602ftrpEmdkrz+g6CHDcrwgSrKiarphWraDXM8PDkaH40kCiDebF2VlbJAkFIQhHDEQExGIBQgASfYGhwbabvAv/mu48duKJeeNLo5xeNkShio0WoHyyAGdnsAo/SyDCcoN1SrAgf40OYXIpEQlwPHecRk417gLfCjHHJFZCBXoiWL8yz8NWru5+g7g3mWvgzKwSsB4c0HJJBiwAJ4Gu/RrTDGS/vKBHDI/HwmaTbxcTsNMMNNSf2cZhAuEJw/hshyGss7IaXcsZUD5KK42So83eUz9msfxTJ4wujppS/HJwmIBgJODHByHgckoc79sO6ExUMIkmG8XnwVF2KtTVVZd7RDOwDm48S6hVbSWNtAWOoq201mcl/Q8/ff6IwaWr8R44ew22JM607MT8AZnd/nTCpo6+Ug6oe9g7+9CteqB/w/0Wk2gCajqqzHY/v0fzwLgjzvEneJy+YfjzyOfvSm0Pxv09DYkCTjOcy2QeyB9uYlMvMHSZPJ4z9nrhiPqfHHbTRO5v8Ne2Om4ckeNSr4DOkV4C0KqGp8QnTSFSVSbghGIIw/V+z/nmPM+ORWAnXyqOg9pdD9koarG4IitHD3ey9nOeqLCBzvsU+OZWs9Vu8vHjzmu+Oh+mPDQe1z4EIPgszsOhoAN5rrqb3/5xwEEDAMbEwsHjz/OKjW+RgIGVkwVgQleqRgU3d7OZqI09DQzpFKtOnTBTNUXKaNcQ7mQUYxK8FpNR8KtZxprliAJ3TbjjbyAPNFFCPQ32yISHKQJZcGF0GfwLYuxCEgBZPDVA1rIUOVIVmW4Su5CRqpGE9kmo9UAfiFj1aFfyHj16BcyUSP6ucguI7S2QkbUlJ1lxjS1PwBI8DTanwKIC45BjlzjWazAAG5HeTx0n5GcM0UPl4bxyOKs3xKzcH0r7INgPkg4gDF1vOfakwsT4fYuFmBT7MfrU9ha4V5xnA7J6fMAYh7uwT1C6ajZRDEQXzqIxR2vqwl/p0CBVw8E4ArvO3tARdcRl0lGwR3jS5bi4T4TIMDQTmleEsvB2MKzPRjtlVBSF7DWIL1iOxpTPrA/KmGg8/SMUVocBmIlA6lIHIbGvlqYfMwO7N5HjwvRC8JW3hXzkcwK1o/S3K1V52Tnj+XSCxhb5OWpNBd3ORkOBiJ2X2AOa+N91nZ7v48xPCPn/LdaZ7V3ZTbrmqYI6H7C0nyNBeJ1Kp2U6cVjnBeTLZ/42G86SA+P1I96jsboYkifyS+I/5PA4sJuoCb1qnPKfESKhLAIklh69wxCjOEDBvSHeETmk13o6LFkVCSFlmd/vf2/01e688nv9mHQCYK97xsjTIDD+KY7IFaU0IKFe1cFsTnIaFh2P//exAjEzrkl8F6ClWp5iEjCFaNbgBELY4VEoCz6tNvEx1CnHVDDBUYakcq29QZTUUCdeoxi1KQRiOrvwfYpcV3bMT0qgitzSSsyXpSy8r/jHEkSOy2GCo+s+DIJwjvt1Kb597uvY0StDBWbe4sz483hx9gFX5lwpRv5U+ZO+eVtVr/Gsv4a8V+dyhuMopTVbgm2tcbC40mqzdR1RM31cV1BqhqwcEpo+8B5hkqOtCJZqkLygAF4Z8KKRhSZMuxvXMnIX1z0tvcEQo5B59zTDrMtN752UdthrL8B8Niq0gqQU/Q7we7qH2rxu4zSpadrBVPCixAalOgvtHr25WavJUYw6yrWHXruc0yzFU+5Ey2hvIPe6pbjyNjK6QiHtlW2U4vJmxfnOzQv7ixKyxZGnxeEVGB8izjnc1auUd6ovq9OCfM5tgYZVG0LQMtYUfKCm7l+vJEe+Rml1OVQ1Ib/U3dZau4WBA1gaNrNLvOhQMKt4o7QG66IWwYgEcOmj7FNJSuiAaVNqDyArojV1IlL1P6mhajJihCaaXfNV8qKiUzVFwo33liyi7h5z9WOsbIm1UOyblkk5/cwK51FD7CiVj21Pf2cS1IjXzhwjbpUjW5ynmji2Ujn4YwyGJTwz4wpNYq0cUi5+HOFsVx5q2Cm/d80M2028JU4ysvcftTL+CkvqCvyCL+ucgU9kT/AIHqM/fYui9DP4a92Hcqsb4tVxErdoqa86Uupne5uQQb1WdFO2IiEp/5zwl1MVlfsoSJZaoJZ41CbqOdViXO0JPOvHW5lLkwx1R3M/Slk7/kpdEqhg76792gNp146ZA3Pmr0Xjo+6aV2getgVWvLkNvk3hemajrFsjcu2fr6OiHIXOLqX+fm8nbJ+OnIBsSl9+SVLh9K6HbW+VozYb1Fgk0vyAeGOaj0nXADY16S2CnXCCvFgIZQrStJpV8/PKblJu7t87sat8iNzAZyMEExmLLz456kg9ZXMzJ+qfTEFsyHeXB9W/YL7fkjC3PXrFf/NnNanFO44j6q7d93Cn9zyL0dL1HmPTagZypUe4VidUp0NN1F/stFuB93NUxpyiqQTfaLcooI1MlAI8tK5Ti5+mEzabLYEuOTd3WRtl4SEeym4VPibW/7laeICXsRzLGPnRhOHvJvsWgE+t5BPulnYVlBIyILH2pmXz10ka4noi2N58rJ1xfTomnMltpcQj8l5zEBVitEVhylY79l7OrGiL+gPvMRd/Fxe8lteJ/XZ7dUS+bgxAXBqhol0fkuuZQYZJ6VOd26wP2Qob9BFbrsUuI5FvgyhBjOXFL/Hs3WUb6cFVlt+JCykUzBSAALdfCcfN4gBLXgDpmiH4c3kn2YS7vjdliN4vgxuN0crD/Ubtz43u8m4DRokZr1VDVTbTunmCllOD2hO4lhLTsCxokUwngxUq7+uGvyDcENG/m8rNY1/YS3RrOo83G9XfE+CxgIkqUOhc6yZsQ1n+b9iE+Lv2erR/nfDDcLWZPTAqdvYUOVRO+UdYicrd+2AjrMwpBNyQEcsO2hHGkUG0p0AafFZQ7r1BujcZA74IN+68TUAWPx59XTVwaaCpazpKUy4aO1tsU/Ww2S7i3seQa79ldpwbfmTegvWg2Kexn3MLRqiZOUjkFeC9S/+mvr3eL1VrNFWrSFuoa3XL1HHAdfF3oXDo9RV0CUfFY4TKbbdZgEeFaIHJOGQcQ/cfsbyVJ6sDKDO0ECx2cSvcZUbp+GGd+7/Uu0OOdKSXFRVrw4t3MV2VGKFGO37UaTIUJEcaRIiyJKorAK5dSEPFpf1TfdyrHfQrdEYVfhEmq+9aaDqhkNn0y4MURpfcI9wL6+y1W1p2W0mW6GJwltY23OR+SLbRj0r3cznQo8ffiv/PsBStiPGDYWixP5hIx5guTLJgBbsRqKde7qDUvwhbIYI/l5XbOlm23qbOx5hiXkIAUFdGIdBXs6PvHtzh9rcor3tTarpIeNKiCDz++74WdhSPEe+BKcE8mDoalQYLlTaOcnkrnNUJENq4j259wy7r+gEecfcXNXDXpuanRhpxT3mUL/LRa8bIzpI3T73Ri+NBoOQMTCBttPCNBw0JByxhp2eefH1KQ/n7nyLNiM3LO+d5rEvWV2k7A/P/Ob8uuxCd/f51HfY464J/dLMinbK0+IokyuuDXbcfh2VVFdYObkV74G6M0oWrsPyPcC49EHtxEj9FZf5R1bbwsIU4rDovLfruw7e1a6Rh+Wg9o1Lk32UOjxzSCue0vQq880Bij76J503nTsRPvH5KapoivVYcehTyl6XU4BeeXKqZICWSz0+MVRgT0iVvpbU4tD63ZG9Aa9Fb/I5iL3UNOEy6fRHkpgGivLoVNK6nJvAeoqOprfMrc20MSr84YDR5EfEG1Nt4sXxBTPZo9Eyis5nTW7bCuiV61M7w8QVuRxx+c7WVGskMJjbvmNHbudgwHpT30bR54I9g593O0Hvyj3h3bM1ZJiEgLTcNxl2XTM3YV+eoiNwr8nVX4YkGRVwMOIwBBDJxlSbdDGImLTeFmm6/sbwXwPkqutmvKzu5pcD60qf/rfvvT0ZEwbvvR2Q1O2N+6l7fDNglaMDFnM2j4gwz4viEaLMVPTN2OPpeTvAjo8mo8aGv3ziPb2ypXngjHAr6J1S/5zcRwFGaJuQPb0cb96DSfpg81dYsnqhHtCVOXLny72xFflqH5CVU5NR6/L0bJNjiQq3zU4bIhGD3ylebG8Xb/TDBgLYLgSLa9bglfKuwTOnTg0+1KVCdaqe6h3hcPV2VZGKMiJTO9e+EqSbooZlzRo4nHT7WjTOy10r/1HXn7ssfNnnt2lPe5OYqLV0ut0hx6aIzVVjZqmQ2wmHXNQsyB2lHmnt7nLBpLP1kc9RcjJkSR80dY9pybeOrsQqwZzpTWSsP3HL/XLfEOkvMu+6IZT9VUJX3hxfNN4DKfyYLGxBV6EWhmvNM31ED9MrEeXRxmmbiQBiswdgYjPQl/smbJ5RBpZk9CpxQghBLjaHz/vQGRReh1fRkMSrsxrpIQjHB8zWPqYzyaCFCCxUIwG7lvt0Ho2wYtX9FnmrxWiLZVQgL/cWxabeyoGsfHxx39zzsZuJrm0+X7AtsQ3mVjTwy2uXUqf3sfsgNaHAhMATdPqRoi6ulEGRAX0fb8ZV7NAB9JjrbGfv4fqDp+ihrsd6XMc5HjiP99bm7iVfw+43ruYBFNtTN5t6+/GX8CcKnCuGQnyFU+YmiVjF7fwsK2wyvHg6UVBGjKfozqFc37uszgoeQR4sMZybQlR0oaFGIa7HBHxErlxq6n8R1ywBVxX3jB/Ytj2+P9yCmUSTSfGfq3rIE8KG1Vc6C1hxFKcEV3IzdQ5fDF4dLSY5Hj7vVCLCKIkQESeBZ8eEp1dnYyEFrhKS/gp30XaVXrLuibYlrJvYzRWemgL+4mZPXdVjN/Nn/CuUZevO7z26ZrTPpZ+PRpHd60OEXP6htpR/ENZ4lIK43SpIuFXAVExkXJYNFGWZz7gJS1uzpfXGOOOUw6jFw4OplCGuXQ3uX7nVG5P7tKtAUXGGdqjM3fT9yq0i54qfMfP8nYLsOkFIfX6dBAmrXRD3KDWwfzDV5h8C/5Yu0IwsduY2WrcsRDqYlXi6cEshOc8/0fFjUd6ozTIRIi250Ro3JJQOghsVU5aZUbs3hJOpdIBM4kRt0Wj7ZxRoin2jLvMGijLPD7txz5DTMp+s2ZzvJKOeFkR9tj9RhU7S37ktDH8As9iCBHi1JcdL+G4kbmwiuC0fVRHnCZAsmQYKbZ6b44xTV225fpM5Jo1oWlyDsHnC5zfl+mHEmNDWUeR39rjEgJIodbemQWuBIOhuVqL+dDgcTIPeFSrw0KW/e2qlpiAkoS1RyhbQ40anP0BYAUm8dt3OX4imJ48Sd1Mgc4y4Xjxc/fXKtflOFo75SUCvUHfy6sdf/PBt9aibfx/I7AYVDbUcLWeB2IQTBF4laSA+JEDCCpw3dWi3OUupglwMuGhfSo7aaYr3d1IU9iZH+pdUEaYo9zPcl0FAuZ/09t+u8OMNUhupk9LGKGUjTH6rFOaJEI0NyIrxUQ2zqByLeC2VO+SjDL+Oo8FUqvXj9BcInCzumTh+wcbE0bDOaxVMxUQtdNTpTxxb3Lfxa3FEPB8jxQs4CoVq7KyELdO4vYbtOIc2m005HvpliZEvwfk8MQ5Cx64P5s2ctg1y2EK9AdUrAa4cTSEpWpe36fTqn594ug60t9vQo0RkgjgM8+Mu2cyaUjH+iRf+d4WyQNdMhjkgc7G//Xb7qvVPDBmGBhrSBYEYDXqXqZFu0fCduYyAecy5+syiPEeddFtme8qhOJ03I/jlc6oMGT8Owx8y+5X5/k0BaOLOHS/svJN4kbnvO6bbhZgy/lFx8D65duZFAnTFnh6VkdTEGeOowWFxcgXV7acu9pfGJDaZUoElpTCSUGr9C3FGW5FXYF7g1V15+PfWkqTEIlfpkTQfkL+5dF2dLXB3pi/sjsbQfLBFa6CIPr1lZNZJOkOUzdk87G80y0Nyu8ehU91nT8K88G9gLuDDiH+of4Qs/n7itbPEQwIKikPtw+koZQ/ovSY7RmJWikVuWSl3JlHw++N+gy6//xKkIoKFwXnqvjcwFu7loKQG1gx7Al82QP+o8B5UtPvsjrO9R1dVSPfh1zCCFccIW/2Jbm7D46zUiXuP7278OvXxbh2EqdAESlxVXv8EAX6daflPpsiZsmt5eQ31f2LRVVu7Gh1eHHUtlO7mcK2cvOKqBm5Td/Zds7VWWB1ec2xmDSsCZDPBtjRJnpoKBlIdITKV9julT0VHPR0YdD8UdR+Y6av+N7QKb8/6wHjSspybUMbpQHCM7sKJnNRYMhCBUI9oYzyJtAxpsNpJxqX/owD1Zffld4rOdQtAV/TODymAfMrZ6cyQofD+/QLzb9+HFcQCRViSUTywY34CH9DqUzY9P0i5cNGPMY/cWbubAsLyiflsfjzBYDgpg1PmY38RHnaZt15ppIzC19ICDB4j4nLrsklGYWime8DTp9RHLUiYJMtYscK+gaAb7pjQgK2XpILR91KPY87YJclv8zuBtNzTr7EmiSRjPmi1ecKUD+J7EZGq2S9hpJT75yhZE+N/w091Wf12YwbDbNlRG1CUk+Ne876+RP3FzslhJOSIS/W+l5KsezdaEiOIclueq/LqUVKgRQcsplE8aB/PWrEIGk2ECDLqUvtEMkyjEfmwZvBwNuntqTeCAzZTHwYzfJ3HbL81bKKBrBxdr4LbPYG2Xt+ayofzCxGjId4JORxdkD5uRHD/i5WFa+jegGePeVyFRtCk02UPEWSIJOyumMWTMrmNJi1isZhdFi1VgPS14n7+vf1fw35zIoUoOsas6FfHSZyMPRn5bjjYlrA19rqtRuuVt74WfdNo/Vt46A2OPfC/EjRgb4n/FJpmJGwuzM6/dPen7bk09sTu/4N9sGFg/9H/AZkZjY6k09QwhrWulRpBLXIFhrqVXhn/H3kwpyYAPj74zUeAjfzXASC2/NmAiK1gGWl+7se7rUHhiypVFrYAcv2UQN1Os8sGqfV3bfvg+qozZpCZg2eU9dUKibCzviEsqzHV1NfUVL9H60oqf26DLWbHXyqe8M86LddA2oEOoU9pj/5q/z7WrqdvPZI9AMRmE9ri/CkuauRvE9LF/HrB7Tb5h9XmDSUjzuxjp1h8RoffA5rNzlDZ22Kvt2fpjab5V2s0zPyT8D2cXLseGg7da2bIuwxDjdOe8lsTZh3/QtuO3wQqp85m/1Ul+O2G0G38GHxDN4n2Nmi2i8zHb9plguMNH9WyL2Yv2hcy9VfwdW7uHPh+SbdRP3t23HISVLxoYHXk90g+6/NWwugp6OAlX+S4VEXYwCuI5syOpp83vLjg3ydzbZRjYPLNxmiXy0b4fUwsyWDA9r5hEw53a/Vt1uabe06eePUh/pgnswnrl35WqdBHTPJb+07uuq+lT2ph6h1OhEu3YcBXMFTwSHJd9rSGekSjfZhqppKH55pHeOC27mjXjsuIy47j7+471H/o7u5vrFueUiDd8oS35/aLXM/Di/Y9/vaW1qO1YCRTuSpF5gR8nenuGcDM36HBEOj5J3gwCCo7psZQIHgP0ZMJuKn9nDIcD9l11RqBRg5wS73e0CL7CQz8nKHOclaICA5sHobitwGHZuJEh39Qpp3Wh/XTWtmg/35O8UQwrgwoUz5DDGcW4AWGuC8V94oHwRMzv23bGPcWFHiZxtgRJLJZOXgmk5Zyoj+86AZ7MqsAvZdrA+9obmDvlz1A5u27uNp3w9lLPLDyKuJ4KBXdFVzt84OBlWODgzwGkOhc1ZvOVv/2vrwpm87/iQBmZ+lf43qHS/+Ck54JolJM5LzOyxYmlTdHJsdNSDgbMR7uOl+49WcJ7+355Eb+NmWkIRVCxOOIp5mtEzAvIQehBZ7ikYJArbCljHWybGS8VThFOmBNVOXs4h/p7ZVfELGaGn46b8GhipsjeW4RdKJWpl4bVOhvBd+X9091tylrUCvszvzC0AVSsVYySmImFx1qWXqe7efTRpjFgrFHqVF9/md6aVtI66rOu7WOCvGoIMRiXB9/06IUTAkk94okx3eBMkgfVWtou11LJ9T6jyrJ2egc0Dnc3UoTicQYix4jrNR0rWtyKoLlrrKIOC6S///K/U1+mNadEtqstNjg64syFjCNqSnvIYkOwSsDlQkZrZAcP3hkXinTISlhk0E1zOeyCZao7tUD62RPO9SguTi+qR27djSDLW9qj8c3t3uXM6Peaze3x2xoj1+/K9XesMeHelC3qz0l1yhPO+TXNXfY7c3pbVuoGRMokaA7n5ZJNNoA7NQGNVJH9tG42puOAvkdpqJmgpB2m0wpR6dbuluXFKdSoqt5mzNt0fVYrblc2ux0dprDSqdF7mnuWbBXyZrqPi+c43BPKqeu1mr+WFv1a4MWbO+fenqug07OsNM8ne5OW9J7RfEfxlOiDkvHGTEB2cWyHGkzqlA0Y5hElh2SZqyI9l4AnF8mFDXxeE0iYSP46iPFq96xnwCeSZEpkL97RLAn8MdHAR8V2z9ynH7weEki47bMU5RlQ8Y1ItFly+ahRmOH2dzkeGhzmDZ5RL+OicVjv4rEv3ZId/x6cu70tm0zTVu3bZ3B3caZ4UwfcLZN3yFQkJwj5mrwcaqBx3vfaYmsxStpnQRX0xEfUq1rsHaXO2Be+Bhjh14egGhauDV/omhndDHRcdO5f0XHk4bl3MTpcMZdJhsZvQgv5C2OhzGSN1AZXm/tdhRW1qwnOlfKXU1GfaJDa/V1qLWhbE/BI59wuWjjF0L5u0fvIK5Nyke/vyQOAvuDDwbPHPkct5B3GKta/w9+H5SebclT0O1/JEsTu7PZ/q9e/d0q+oFM28iqq2M1smM3DH1LV13e9dngOzAyePfzogKME9t1a8mpNnb26WEo55yk+QgaYMTTBHfo6eDV4jNd48nA9q/55a8YRzGKa0/ruoWxPrPoue8PXVWpurZlzQDuhG+jiWv+ApnJneRwYixTWbIWkDp2PWX163wGp7cVtW3tEgpCpxIuPfsU+D1jjdDRWCRptbYwFp1PPMMdr9ePcF9S7OQNT/g/TqyTxaMBs7W8rLR0uBFlZbqjuWAOmHffBWVnPlxaKjRNCoLre7sT3TEeAv+HSKCLJhfT8CJ4J5p+Ysn0ymhqa7pHNNBT8ZiBjLb5PFIzfCvPeKvGLiU8QOYQu8WzzbtYM6w3ORjoqqwoKbWUs+YqW2poCZtb+s+AkkqroEViB8vj3hIv8ASs2tMs4U8S1uOLzYvzZerTIkMd+J/LEjRQvBP+1wn+sldqVKcq/e9RB7VnBmZo8vxBXRkG3fpNfu4HZc3ioLMrLHjzHAUNAtcOfzU/7xWErB2V9/1QAFMhoEuDmQ6t5TaS66llrpvc+krlNtHSDNzRjvYGNMvv6LxO+oU577GTwzTXY0Cu28B166t9aLnEBdIjY2d5Z3k/lS677LB6clijyM7GzsbORp9WO7z4UwV2jugc0Tmic8RhEygkfaOjYSSE2z0rc7hXtdd/l6NpVbY5m93Wnmzehg1zTLun5HA3bfU/Z3tu+P8YaG/YL4dnzBm7xwJ/W/2GbP+d/j+V5CvZcQPIDik1k+yw9oaZOTy13S1H/Q8bdih5MQsm7ziJ5PBsandvlmZWZGccq2EWEd0B6PLv4P8fr2Bt0EZt0mZt0Va28clk+/qY8FolbAgbw6awOWwJW8M2tq+m2VBHVIY/23lTEj1t5LqbudbbVGct6Avz5UNrOX+5Z67AeucSdvo0qVmAZ0EdOMW72FpSnWrnQ2F2FptWU/+qEJbR5wpaa5vM7DW4JrP10Zfyltm5zS3ryTZlm7Mt0O6LYI1P6O0Gd/L6uztZX+40dOkCcH8W34KlIOiP6jMLqSO7suJIUHbZ6pfdFrW+1Zx4Y9e9lWKpq9l6iIQ6F1bJgOrArSFGmZ4bDd2r3fhqYqzXc0gjoAYVQDr4UTx9hEjHM9bTjEeP6yEVkoByPGO9nkMbAaDMx+yxNcnSQ6OmVRUxWu6tGkcVRKUllarK7hPjib5EvO7iB6qixkNdQ4eNXzepDueY6PUWohVO3rOFVWOvSVpdz6hprqIQGfTEagZkbXGJUaOryObo+kExEeqjl9UWL7uGHSAHupRtEG+04l+G47C48YpL2AxxROBPcZpJuV5KH70siV7uJjuSaUFVbGNxAOJfgeOwuLGnSjZDHBH4U5zmfHkyilTx1FL0QCF2kdTXei6wwzE1LRbCnMpsaDAn4hZjWrGWR13Ppry9Sj5C0b13V1jYqJY9eelOfL12lJHurYoNpY/HquF2SXNlLW4pA71aNdvKVA90nOPV5D+Q3qTcwVWCgMBAmSobgDITuFZt/kipHHoaKn6e+PTM2hzkGBe61t/c4j6rospoQKMrbk4rOtDZaqtvqCUtd2X7e+XbP0Zx+vV9vAhufjh/F6PWCRj7mBuY19yb7pz7xv1BCAuMBfGC8YKFgmMsjFnGrGVymRJmC9PCfDxWrU6s7l19iiMpbCscLJws3MhZyzlCqoqCRXTRVNGGop3kT+QGcjt5kHySzxVGsbJ4C/cY9yy3g8cuqSJS9293Ee+92Ev386+oqmyv4Ijgrf4k8AqZ5WvKxeX+8mz5RcItwn3CyxZeMVBxb0WdX9Cag2t2s4A1yNpfiVUOz2D9Yp58XRJdla4KqQpVpaourTpa5Vubrp1ae986v3W6dVfM3v1d687LbsqeyN7KRdWW6l3VD+UvFBy2gd3OzrAX2HvYv7O3sw+zqxW+GlNzsuZ0zS36ftaosNo1tc21ulq4tqt2unZP7fba03VT6r6l/OtvbbA0XNVwXctrbGqUNZoafY2XNHqbck2P0VoOxmnnjHJ2cM7R9+lvepIr5PZzz+ce4l40hPOCvAxvI6+Ut5F3iHfL0MRX8jP8ef4t/FP8ZgFTsFbAp5PqBNgXPp+oftcJFeBtDjwgAxWgAAAc3P3KfgGYC09HT4qmXAFP7zpPmTP+x1f0C7CmbH1nwOb3ay/yv/nW/LVKC8xBFgV3HVDAFhYADpr+OAZswAQALYQE8rXhEqIBJhCHPw+fT5tdAh+o/XrM6lzSS/w7YA3zzS3ws/jY1tmh0Mm6zrkb9y6C7W3w9O5T3eNk7GkwL/++/7PGj4omH+j77tS+UN79HTgMf/vtJ1JAnpMHygikTIoUO9J4fpwIiXStGtSiw10jl83XV2VO/gMrTwloz2dcyHH4KQoZ99l3GKl0V2TWXbaoMrFhT7uCCApy8uTjv/6t5hL75v7DP2+a+YJ+k1WerzRpwFZK6G4c/hTLDUEvT2SPUNrtbRWUBLFOMkj7eD8g6dBnfEQf3CB8OScwq1PmVhsPiS0ONbjU82OE0oAGpkUoWeonfQILhDaR2CLu3z+qFpsHFNYZOvHx1kU/rMWE1l4OOIte4O2dLYTPS4DPHy6z97rOXBcfjMBCyGELAhsEAgAxpN3RlAXBG9K/YqrNPRJWwlrIda3PA20QTDwsvssm2CDRxfGTa+Zv5TvhmwfXQcRgTTRz9zaPLwaoZKllCQRjAgCG1LDDkpL/vBqd184d3bkIpGX2uzR0XnvL8wODMYqMr/83sIYMJNHQ+Imm4PlESadvwO/ly8Mgi8Um1mDi7fD4qRZ3eEKX/+uru77zoRvrqkAvbzmVwVPGctLe13ZX/JygeT4qe6Qsp+aI3t0nsSPGJLQDHbM81S4TS2MEqoKHbc0uVsPwmoKJV0cto99QFZJBBebVPe9v7i8W07coms406qO//P9yWWbwoC4cXceESncBWTI6onofI3xWArzzk1UHvziXrjlTsXXdg31JQQc6SiL0PV9Z3V4sUAtX0Ryh4jJeYoIeI9iXX9rviMT/3rzaamX40VPZtY/Bctu8MqNDJurrLFg4j1+k8uK3wLdI8E/VAZRrF+CCBxJ3DnmkAZNjAmRwFqtEG1RQXbFZbMldQS5zzba19jCaskjuByxnHN/rGyy01iKhy6OodlluHRpaTE834H2pFgTwrQd9QVZ1r0jffaLI9HvJYywiutDGybiJu7ZW3qpB7cjJ3y6K2ccfrC5en4sEoSMEz8yAdI3MEiwUGzabG0aCbzm/1GCsGK6t8YIOAlyJP55jDf7X79phkj64Wd+BiD//+RJ8JMO16aVh+uibzqb03lX8ZQ2+u91ZYXD0rf/9/8PVDzwHl0+ykw87gVaBIAd11YX0/2Udzf+FWpKECq/1IXu1N3cTvPw/N68S7f5Q59QPvAFX4X6t8z1kOg10diAD0hPsV/S+sYK2lGsIW7XQsuB/juBcGJNIoX2Sp60IlXa9xY3Ab42DbOnQyLUgHq0UIigHXCXB4fBu52/CeysQvfG7k1MjprgFa0tXJLrhT38aZkJ9dyv+fF6mEAwOt0BtRi7oDf0o9o293jtg+q29L0L84C99htWQoLEM3W2GXXqeYOzC1YX5j7usAD3LuRLQUTj48ukUAbQxTsMGAk6vtW6emxypd8hb6cakiVYK0SoSpRKlQP/gX/sCEfrdQ2ofDutDGvNnugvrmNg00nt5IRRoVYLDEdzA9H9b3u8NiY1XDjfrC1eXlr5lf0cgASj3GUrBRQ1R8n2uiui1Vuj/yEW3rl2xa0cpMJLMTkwm4OYCVTlJoES25rZ1/0Ze1mtL4vq0cZHK4oDOqZSdM6yHcAhXcg6TrNYDk4hLGMcKZwj/GMbN78QReC12nIYpaHvJ/ZN8El79m+FVmIwOoEeUe7U5xUuak2cS09V0n11MpQlQPNP3cW5QCIXXsyzx1QBAeDp+WrFliES9trgwO21fy9n1LP+XhV8AOJ5OQ+8zJnVeDpoCShbtEWIWzBHdErD+dDNRBmxbrWiZsFuqjOeiZ60y8/TbuMt+39KXb8NKka8lN3YMfCodtx7iAAVHfrkrsoERHRq+KXRLm2GM/urWf7/71+HvceHxP4wb8OslsVt5LQVKK/Er/qw36OqA+FTci46OYAQUGeZWqewE13EqNDHpK7Qjz3d1g4Ols6xa7edauSERhrIRJZQkrKA22nTUnbawpNwJs8OIuFajgb2kcEOt2RnTTKqzSeMhNy60n8xNm7C0b/VKJkD+7CTv989XDVQZ7XowsvV/vvzhfL70G4SC+HakiZUojFXL7ZByz16xa3lqtmZpSrTjKk+kqRypueVq71CTuSSJo6YrwxpIlQSgCcjUQD2FpwsTcPSA1xi8LlyAHgSvs1JQayAK4AsC0VUtyyAqFqg4bxWw1WqZ4CUADFJM9taugWCwx2BObTC2Ebd1JwqKWxWuZH/MPRwIwW/eZgeu585oeQAV3mXfmE+C3xKf/CNYxOqg7HKods+RMc9awktRcuNRzVxdHn1FLP8xVd7ksSxjXt/cn3u76fcpzNmBul1z748hEhIcupRoGVc/qEYLFQNFSdFvvLInzPXK8OFZeg60IAKfwvUNeH3uPtt682Leuw8Oa//p/1TnAafwnTl85IMQpJQVRXAdjJZzFdrw84+sS53gV+BQsFJPMLoIf7gISJFTrQ6GgOxt9hf2f5nvsK/YH7KftvwXjHTGQGVB5J3CbC3hOLXyTad7XrV5XD5tohxRWqAgzbBjUBm5FPe0+xdtQAqsmSMj7NoRVChY2TNc6JBJ9I3IxGZQUzA1imF+C/GVdEnChURw6my2xPGARbtvfYMKc0tJbpFBg2bpRhQ4yS9mTo9w3FvbPyZtTM1I36/5tDOEmyUoyDVED2t3mpZq3woCEvD3XczkfIoChIs1VNgkOg/8engQnSkAp7H0D7gGk2nSZLJPYH0uWAjL4l1RN4sbjkRjOGbsRTzcFYTh3MRYVvpKxI1WeLuynkalqpbSbLMW7pPVqTXLfnM3V0ewAYnlwGeeLfKr/Fs4JjnJkpnPDDaK7ldH2Ka8/ePWuRSQZAxHsCckC9IwijcR1vB7udzxPBdA1JlSS5bkSc3I5NHfu9iZMzGEekZP3Ay4GaS0vPDoLNz5TDkb6v3/sTDygIlRQ0t2Vmse33Evv6GpF3tGb6xysSGCxtMDeFDZCFpJ9aUG6nqtjBKVmSdrSMNT+pAOIBcK6sqndGvoLD8Y1FTTS6actsEpt5f2uP2CrfhmjFFMPDjeSZh41FXzHrP2yto6bgF/RDM5hAYOh+UrZXtzOB59Sa3VvW67u1EQBCfFw5PP+CZReX1fhRIT92dImxUDd05VIKStwA8zKGmn4XJ0ItHWgXyQDMlpHwckkoaAzrrKe0ltbnSEfYR2Xi6cqCpIOC40j/Oo9APtyAjEwMYpI818NO9N2UaEtpI0NLTRu6dWMbOLOXhRthq3ImdO80JJoQnB1Lo6aKC5VBxcfmSW+KrdyJQ8DBioDuSoL254QVgTA8/1GyQ5LNHLKPQt4c0V8lBX+/9vIoibaO0VPJ13ZRgtdqgJN3EuBspzeOQDK8TXeROFncn3aIYeEMTr6v1W54xhLz8/JeDCJCouBAYnelWQXo2KXGvDaJkEOkYjkDTeT5G7lFgCBn1gkDK5ulBMbirSWTHeVqY5tooQlc1GjW1ylGQjio1sQ7wEFvSXQHmqRQ5oDZLIxAzsHwuqm+Dreus4Ali9j8jB4eQmR7Of31hv8qahpFJmqKFYh8L3g3PwUv/CDb/88ybMzNrULst2j8ZbmCiVH04LW6RtjRgO0lh1KymvB/f/+w/3vIEzr8sPaZCe9q/nS7oCr4Ky4+Q/XVS6FVJm//P+aGtnE28BWpKIoe+/+Ft6lSRz8NwAI1GK+3NNVoJfmL4bPsLXXmuuDfz4li6//+6uOu3sM1pE3gpUVsWPupsO9NrigAOxe7tRMBZgrIqgoAIQaAEMdE7Tj8PLXsDy4WM0dH6izk4tYJTKcmTimInLGj2swYlWIC7ZM2NF4lwF1qawwuQAMTQZfPP8m/KJwStRSgeTnv1prMia4OMavCIbDGGDaZh+6SK9/R3pT9xUgZjG96BHIQs7YXhzVU6SZ1maeGK+BcE4anLOzG6UZjNd/ywenjbA+B57QmJB05Rw7cQEsICCyTyB0za0bOvntnytNxSOh2eUIHsEqkds7zcekUiSW8eNo14os328CVNkQYQjskvuy7zXONfTCFMYEK1GMoQPLZYtKZaOmLXKCNggrJR1UlVe9kbpUC64N0eitcsfAyCfyHbeY5UrdPdVjQb2s7vs10bD8VavW4Y27B/wUnN15GHKDRawSR7fd7oGvjg8QzHpm/pCCSImUiwFGTJfAUTdikH9OtLui1du1IBYN4e9cPgO2vhscfeEqO3OeiCAFj2z6KnRGdkiZuQ/oNCPLzJ6oQM6oJUaQqvLikKFaCh4SYz6CoGKZl3PoPpjbS3C+0Mxfax8RXj5H4je16MD59c951uDPzyZRwYXEihBSbmEXJW/93Bv+t2z0RYq+AqDCmNL7txdx1fLiw/a0X8EyH84/x0ivvjSIrKCAQyhjEsMHIS0yUIO2gJBfbjar6VmetRZgI+JDXkVccghVLYDpXKPPAl05bTRaOw17NdAvK0HhdAjbUC6Rb2wN062PA/5yaFU8GDx1JQHC3afN/L2lNShYg/EpCe2p5P9dWbiqekv+GpCifWM2nVeRGT9xhCtdst+t+iklMSU9mrBu8WF2NYpdsRT8rvjSQwjIuQhKp5Sq2p4cmo67avcS+ixYJAHGgRCFJ0jdE02ZAVFBztU7NkSf0WmbXr8pArzT3S/4Cb1j/Mh+t6rk/P1xnAjQ8H+hd9W4fCgbsl5j2hKDaprQUhd024deh7CGPXh0lJBVKudxoUIWgqmgI644nEJUYk2CNjlgliB/bMuv8VmdhrVOeRdid0VPv5A1F/SKip6ZsuUDz+7/fCWC27d2wEql8jlCBna40bDfXRg281s830i7C/khhJnBsQbvIyqV3VNS+n/97Sq09s6dapVQ3jWbvmewDthMTQFp2iXFPFYKb2/NkiUPRISOwA984wxV/m3B24kz0HNeoWAphyWDLQHnO5oNOp5wBvgv3BRUeKNg52R3A93Rkgfjfkd7mS3Iu5fDLxwCLRWU0BaQ9jmBWfBpZMDUyyl/7ZLhyJlqi4d4tSRJay1dHh3KYYqjpLWgN2KSZJs61TFWpDkqQOLB/XhhHYaOQLpRp+m9eiZbCSpGMk2P6BJcuo36dPa86AUJ/NnDWldIx88aR51xq+/AjLr8FSCdoUc2aC+sj3aruoco2yE83pza7tf18vj80b3kIpVtGCMPpEQUu7JstR5VEXQlQ65dMiot+ERdINuUUOSv9pgIBoay6ul8qxmacxgKS6qS5oKVqXtliKcaay8jSYbVQwNtUIaEvfYMAftNqED3NvQqnQA6rdh4y77leFWu+iUVUFQ0865Ya89yHg1P95WOFbnneFe/ThmynsxS5zR9boFfUei56peYlEkc7ak3FTKy13PhEobyKeWD252e4Wvz6Vh0Vlkzne7/f4y1Y9twnNLJedPLYmJf+v1MZ5pCQMf9vjDxjHmr+PKBGRqtTGHHDn7MdHHT3uEaCMb2iJBtfB25zWcHJ834lMqmWlV3CWs8iK3Peu0SywEkU4khj03lkH3HKIhxq4LkrkuXGVw20Dp1FQoOSyVCmYTM0R5hUA36nrKXYU9a8U4bTjDtXSj65HsDYF3IBc1yaoLsixKiioj7Th9Z6Tz9d24S48HQZYFuxRTKrq/mMciGArDyBrHpEuXW1Yl2oz36wfTPh2M1zZL2vb+hgkjynfQ5jRFKqiYmqVgdI4zLzUtRz4JPN1xRC8RVKu1OocG1ip4HMvx4lS5yUxaqob+tW3nxWJXoW3Mp6Vs0GMM+93yc1rLRLKPsFVVeRxRsRnTK8gYLu5Ct03cX+uOF5cuhTgs790peLXGlIIQux5yDVkV6A19wwkpuJ1GK0Xot/GBIIl+ue2U/lzUmJBZawDxKZ2e2n2qafAKGlDSnLOOhZvHX3IpyC/A7BqmOhmh90cT67znVF3qw6ZIzNB1wjWe73vIrOU4cOcQudwtDQzZu72w5xjC2M6/KkKaPPmlPNgGcofdxkdH7f+c3v9/MrH/osWSL7uU6CZCvfZkSDg+wYzb9KngRen0LNlbI5s1QkSnWr00at/c33UKAQvY4kTzSHYN0TQoG554q3mYB6ylkvWvpFvGLGjr/eQ6o8t+gKXypGl+Qj/r9DgWkp+oDPrLF/gem11IXX5mM5iP149IY/pBt10yxUIBfPBLjSK7CvrHxkMFH78xLpo/Art3thgKot8lZ0u/UmmNvRZcn83fWBgtj56BCVv+8aL4MYTfWOpvp99Nn46u7dbQHYDfZhh/H7awTX+5jKgLfyUI1KCm3aQZfl2efiuoz7m7+1PIMbjSs/J3emrubg7YtTXxrFd8WK4sQSWIvgtJdeFLiwZMFoEo9uaeF5TBN9X2bYnXjd294jCu2SSGjzHG7R9Hd1kf+b7ZFb/GrT8ZVGpWYO3r9f1wfreqIP0R0QldlaBmtA+Bz+xkIp031fRvuby4Br71MeqdP3268vfXSdNda59+h0ARDMdZTtJsHp8lMFkSp7WGwQ3/rFNMVdWCqcGClAxPiO6xekqqkGpoJCXd5V0aEEWyXi+ramUkqvJCS6mUq6COi8orzJrMthycfS5QhIK51siMikTaoOVIGDCHoe87BRN06yDLnu5wdFszvSwHFXkFdhpEJLRWsWxxG/k+Mh57ga1IY6DuSPYw17Hs1TEUIiA8xoxmRQjNJmYQUrSgXqxEsdrdKUTb9TYov2wE6PXWHgWxMykxgRru05PmNzPGxBB8/RqCMmxAsxFLcnDC3AYKeucL0M8+3nPdF/MwluvgERp/khhfrI/GmnRMmuZpqUFJMsIm4HmogYfd0kjjxLsOJvkm0oDYUZxKyoZB+PX1zv3y6hR5DDiNZv6Jk40gNJJ4jQMVPJA8d4qC8ypgPCIyzpzgjKyE2KgvPjRPL5EifHpw84gY05/z20389aIu/PW7pY2xNRADjtAB5R2CFKikl1R0ppmG7KxAx6iOMH4lm0zrYH/MSkZJyXYHWsbM02ObSjgTzVwTGAKmyuS42dwYSrBbs0f/PUPj/3ugFn9DeaLWDQ2PLCOcv/F7UZJijJotSnTDGvF4i4e8ScY2d22Zd43rxc1XphthKAxdxQxsGnSJ8GrhlIlm2nESGpZBkKjBn4p3EtzAVJDUjuPrR08YLeaCVS0FIUepSdmdJHeNBW08MeRoPZcpV1vBbDWLhf4MSwS+3j1APvxj0D+Yx1PRzQ/+HeR1d+yC96ufWOmH8DohGBKBH9Oibgf1IUJqH611jl3iajw/+8ywfirFPZdBx1hZ778G5NQtiHcWgzeGvw/OwpWHSPdeK+0r4NJNIPyK+Z9fvs5bwe7fm8P3wNoC1H85jUQprufRpTP/HKlrPl0kjg/OViTPu9IkukMnr3TVWVxTt0XazWOqAi3fCjK17al/bnLEyrHFP0VlmE1KljYI/c6r5h9uavXxClh7F76QXrTpJvJts0UCBOVpMdW174UvH8JpdXrYTHtG3PVfqLiKkWVcao7Vg2GsKIFZqbGxte9I00oSxLsYZKMVM5QVO57wtgqeWN4qufuSr1izkcckUu596J/i0p0Z8/75s//1tSSnrI94uN7S59E5yJYjT49aEFeSBmEdps4OHcf6tzubtn3+0Eslno0DjKg4alql9AHT/QPnEWrEJIXr+a7slRkl1dluVFUEBZYgVM5Rhfx8GsjbeZu4PZ/Z++kWuCxhnN/vD0aDIzbVWMgJ6aeeyNLOZDLV3nxtQpW+f6Pf2dv6l2SwVQ4mk31enm5vXl32H49ORsyDiWxSBcjF4uEZSv2fXUTXu1BmuJQkG6kZZ3N1oQ18Ag1g12Uf2PVTCmLyhDCgOK0kuaJXCpek1KjAO0UYW4Wbx94b+abl+6V/ZJJLs3sQ3x5tkTzOdTcXzAR8knBDKb/FfQNqNvEG9H6KZiB9gfeBHug6Rp61/1eE66RtlTVir8Q0oQy2oOmKYouZnyRRBJ1Dfkvdo7e4nFu7lRaDQPxyZyGtHX/iomZOb9ql6822O1mKDc8LW3AdOhHLvSVtrhyMVHCHGMOkMqI025qVfj/WFaeCWcs44vfOJHm/oHLMcMVrIOwsh4t054e/zDKI282t608WbjCAIe5nDv0p1+v5/75Y+xUWkywFZ8LkpQ4i9KbalARtMJLOSO3gwtX7kL3JCpGYf3G0ObG+dQZAYCnYGKA7dB9qvGw2nTJ3AdRPrXRYVRz5DSaIyJa9kl0e/LaPhJi4gPZp3mfn01osXK6IQvjQCY5Ti2UriAiUQ1kDmxmNXD4TZ8oVzTVC4mS8dsTQ1ma5BS2ubgpi4pgQzPuk8NoRKCY+JST44JEcgYv50+vIhk6lBX/gRia1Nx/5UfNBEANNBUFTOjGnmxpZrs8H7AgvEECEfKlStNmEZbfpYjpeaL39O0nYYelkg0IYiAN7jAVzCxl4M3RAMerQqDUIB3lHjSvAWVLlJp9AUEhr8JUf310uGM7vKqAPnLTfGUSEFGqrhjQSBTELbBYz8MFiokOzyv4TcBOztudDq+6tMupF5PJo4njeKM0labtFiDIfQlq7dgzvvK192R6VYdI+k6HzzGv7fCNrSjmnbC5WBVY6g9I/G57Qw5EuyK+EqBIT81FmM1YX+MwWjEKK+IOpvDEw4SYCTVFlQk3KC0l4zx8Xl9lYRiEK221Fxxi18jS0dZnTtcx9h5lNZ3aGSmntb+j35x70gp7U2HPIxnu0NqZAUUXjI2VBMKtGkSpuZSQyWideX9CcreDBFP2Z8NhjtJeSZjNYddwe10RdwcBbmY+Vqmvvavun6wGiOs+1J6eUW9b1+bEbVxcj0GnI0Ntm5Kcj2MjQVstaWLczUis/N54XsJnFBKY6KCDm/bGh1YhO8l2lrsgtcH2pM35HSejZu+UmWQ5u1wDnNqVvCaRAKtXPo5JP5QD8NI0NaDbVqmz8gmOs/NDg9QWBmDrjKWYQxR4zto9mV53S1ALmvB+3Pe9ZZoOQJbUKlyTqD9MgiV0rqOvVYwpdP5zL0FVxn5bGjMUDcUXocVe9Po2JL5LEwMTIJ6huCDQ+Weh2aiwmRqI7O6mhcFw6aMpYgpQqyMRoN36xZ42DYCDAczE0g5DUgjZfjMgiWQuv1O7x9AGKuNFBSPdnfdDCwzUPwUFR0QJaimBaWF7qbjQlofQCAm1mQrO9zC+YeZSAFjTfTi8IaK+n6ExZLUShI/DjLJtqkc1nEfO2HduQ48OLjGC21WIokpLv9zGxTupFf2QDRTHOaBHoBSSwAnaKSNGiBJ+iBh4RY/Ao+sARg5FLndyPpMHyot7Qql65RsMjGU3hWgfLSh5NTA9AuisVvMCVLaPQnewqaAKSoie1QiQgUjCCWooGNCBMgZDJiMnhViEgnvPeUDMwBEyyHLSZbyuFdQPbzzhMGgfJZW0vRYZOPy3OIcPOncrngDt6wK1enjeEoQu9mMO90Z+//zB9JD/K0OmtDuVxe9JC8NnhbE5lpdACf96Ob3MDEztWwNYdVPAUl0VsuyQudn0OpuvfwndsqJX90y3CzKGz0eFGf0Pe5xha9kptF/RIfZA8w48Ri+jWicLZJvjKcH5BZLfI8j3X1NH7cUzcaHWL6ULkqY+mouWL+Zi93Gfn8pOiDflXphnuEhztER5KZpggJtiuF1/qVAxyIUcbjmNizWS0aLMiJ+I9YonKkCUTbVsxDE0rfH0QsglGWh2PypJAsPz0vuJ1SBq7OWRb5dGGH8nUsHt8KO2MO/uv3tCtKLuARPCs1W1R423rac5kO9vopK5cnu2ia4DnYt9a53EtolrDL3PPuCqTEwuyHmWCgzRQZWKFA/kg1JLbOb1hhlVp38KM5gUvBGlV1AsxxD5EY8YvVXuGZ04lynxIT9Z6xDJHCy+rj7KqM9jd93nByuBg/14UmDPBJQHSnA7rjukg7vX7jKh5hevXr/OdxmBedrmzQa0wOMRN0Kwd+ul4MmP277vfm3BqS6ORcfg3PHbawWr+xd0nfhl8WNs/xBGYAML2aBVtK5bv7+JKjMfLx7jDGb6bC1jB2ix/cFkxNU46DyA44TG+6V2eh5TcEN/z64ABaJBTbZkNGG88a54Td/MGcM+5bkPZ+QXaLp/rS+IQEIAWpWdGuX1mnddLz7vrgFMgTMMPyqzinbnfYKJ97N5kcnT6ZHzVfBJdaq3kl/VHZB9v3Q2/2vPJankkCrjA+gUSCTpCELG0E3GXXN1knSf3qJ4AvacQS5+y0xjv95KS6LvLXJJxy9/GLfg++00/S2zcEcHmb8CG8M6L75kQ4d5aiw9hlRvW34b/wFHQpmFBPFSiR4qFzAk2nIwgKs4RfNX8y/BSn6YQ6X7n9db+a+X9rcpsZYyZwwFB6ff1rJWH2MrQ96aLbFwTHlbGBUCBx+Hql53DPcTDDvWVfrca6vYp+F15FlPoBt2H60k34nGeRuQ1Q7XdZIk3KAMk2qxaBuG5eIUqpFIo0thNErREmkz1xGrQVterAhOKlMr/xwcss7oYHYzoabL8UhsJSK+MxngnLgo8DjbSJq6PWWq/lKUgPG8FUI/8xbKP6Qbhjkyy5kF7uPUqx/O4kLXmqAafjjtIQoHPB7XPFzX4hNYh30sS5HVIoaGv1I2oFkom5TCIMRGuOvdZTbFAjkv7QeLyacqpuF4i/rfdosTieTsI8d5KxV7coSMxpIUvvaaswdPRcGvom9xyw2uicQ0u+wCGDuBMq3VJsPPiUtEDzgDn0kEDby1UhLGXP1/48vWr1eQE//EAj5igReXzt6fB/vm83G/8Y7dniBhaHCIc1q95CjTQhPhcpiiMj32mcrZKmH+sop/gevN3Nkw/m41GSxzrSQbXcQr6JuS4ODe0AAJg97Nz8XHcfzsAVoMYxBXjTjrVW1Zj4xH/lDDQidiCR7OrMgpsXa9lp2MbA07By3BpalVaV/Hxji6etp6fTwLyFUJ03UOfmWYPVji4NV+E/lbxx+Nx893hBUKEHWfrThdPcbD68s3pLYx7dxxI2Lnzxjh9bzj0X3aa05u99YZzeezjL2x7sI3A+AmH145Fp+kRCf6gsLXX+FWbebG9va7ECmgK3h/blXus2P+TC0IMNzGR/39QdCc7wl4fRFUdJckRKtWBmoKa6w8e90UZuxl12YgX9kK5tiu4mpkE1vs5WqkS6RB0wrTIaOQ5poIGnwzmizxPn6DS8Fivk0S0ZceOLJWo30nBdazy4myPlBt5yVCCAR3P1YZGmqmZyneLLXMeSwhOw7U0cutJ8JLtKaWkibCJPD5FQB6XdCoxtqLMGs9CVV20DRhkwbK83I5NNz2Fiy40z0KRKqogHaWJbnu8Qd03PCFYSUNO0VitGbnQapB9w2G2J1GS5thLpCh7kufrku3gE6HPUgEzZzdKDByNlDb3mC1WC5HVWl7zZG9l4voKzjyZurFspAMsIM1IlCLrhGcyJYy6ltgqNUHKNzmPCWET1VASr7txolBtbdAAo5quFEtZuOqQ5I5meupTizy/dmZbS+bw5dMRjlFNGz5Ug68XnSobNRyshwGGPc8h1/WunB19cvsSScfFnA06HTV9uSmX044eFKl51F2pY0dNivUtCYUQTYjQEi9s/SBgmZ7/XpTVl7ml6f9f/l1Kbv73bLB6CDfWSYNjMx/9MEyP/Xn+yUgbrbDWVdVd9/YrmTX+QIa5stdxpsXEw692SYu/KFei7V+sg/mGx3e8NKF6U7LbgR6Vdd1EsPHS4ZfUimp8oYRxwPk+21Dn8h/P/+f7v7F++3+n3nxzgdLkRMoahBQMfH18d5vBz/ALvcujrvk3B3b12WWD4KnQCXQ8tlcaBsemaaWpd7BzRk8IuJtnguE/tpmUU26ytthVZ9eJMqTUOKY5RPA6HZro61l1qd2oNDAI7RVds954oYF7Q8I2Wrfc+FkBznO03toOYYhmSvSaWhksJ1sEd2U6o6jvTJLV7GQft90hhN6g+eWTfxqGfqUx3+1dxNGyW52HV2JxUYn9c+d6vOVeJo9FcUXsxN3hyjpi3FM5bWOpPfFNYJ0dkCa2TjnQdOdlJh8vWeNJvWiC0eyozFBgCK2kcCLJuOsjgydLkeXMOAsRBT4YBXNS3JQuKbgSOjIUhAXpRoIrQbuvv9OfSM7GkZqnMtXoSYd72sQSlZ112YlPhA9Eewzap2zTV6DVFt+E1hlgQRP+p8/X/whP3GAQtadUAQ0IGGgkmOC9jCchlZSftv2LvZ/YdKC+/9fGkqRiEpUFLvQWOIeOGXSwwaAzLqnGFTDjUDJl4M2IQtshTnuIgDcYa5lBA1UWuiwtocHL9kB0KXKO7OyU7nn3knGGhXl3sjKieT7PiddsekLVSJI3U0rlNL8quG2ds+YjS3NHS9br51IPwirDWYY7sS1r0PU82QUyqMijtNPmEQW3ggxzXoTIeryerdou2yZljYbFLAjgAzP1cFB3Y5spOu51kMYv29IOi7uuGd4MKs+QXDccwzvSuCN51YIdOz6cxrlLKoWmjQPMoLfJucMDdx49LS8Z+yQVU4n4zCt+zXnMCoV7/htYmMLCX+TT0GTvSiNzwp9TxoyQ2r2ov7BW1PgI3MbgtrMMEktxFwYN6aZllijQ5g1w4gKUW/6a1LqIjXOTuoiQ0gt1KyrqCaRmRPusSCMPxmH09wP6eiixcLPRs40oWucDGgCvAMd11ejfGpSZQjJoRA9auWvfivIHXolnXTvkGgUpBikUd05Xe8nGhzvu01u949aLX51qI48KQm6Z4Twb1OvKLgdu1QyC29biA+ERfXPwVm8HVyHkQm40lGXHg3LBcQol1l+WkEhlx6wgdaLM1eieLptGJZpoZ4sh3+/gM9Vo0N64SoNW8yPSKxeTsU3Wfrd9v4mlGI/bUja2wcwCR5guBa6zg9J84ZUVNgLfxKzSkFI7hAaPUk6ghIDLQ3wqfcJHBK/iQz9NfXWoKGhydHW43ALKQkd5Mjvy4uChGSTL8x5rlCIlqx6+PCoXgSuWuCfLbelxVXg/B/HlMsa5IM//ywbIRsNQyXyoXug8ZR1melALfKodMoE3HS86jp7T+kW8VuhylDJaRXbkOn2HHN+f3ri8Jd+/bd2286WVYRls933o167eIafc7JBAV4EErMRcpUq4PElC1XRPblKapUuVGzVu4NFeKoiyyhL/IoQPjyeOXPRpov7P3avEdpIdO18GHiS3smSXpCWSt/GQSLOHpsQZaR7JMc7lCd8ONH7vhXCTokNj6mkUj+iha1pCqgctigL5UCRP0pZ1go8OEtnuiqzFK1Vnc7BkE/PoQ3ozPRA3Skf1BLd8GsfrLClaBdbA9t8+KKvJm2F+ladR/MNPzlPNi828J+WByF47nQcUOEMnBB8TBR0Rk1gUpzu5gWgqayzj7UGHL8iG+diBkgejp8MVNcbgC9LJuH2MpGF4ANZe0VLask6sVlgXY/fESvR7R0cbY88N2/CY7qiyQQtN8Gaif3i0LoL+Hs/Hj1FNemB/9be1EcPgzcoqtOQ84qA9MyFujY65xsekn8yzA+6tTPgtr/4Ex+NRCJirgaxSuTjATTn15uwt887j3+wn1+cEwYLc8BcHuE5n//aDYP/MGmeb63V6xkStIrpmwATWZXM3F6x7aXKIdGtJ9u2q0Hl/uoUxDkkbdYS4Ri4yjsjO63Kd90ECEhszhM/TueWqxswhByxQh67MPA/cJ97lG/T4umTjEiFcly7QGQul4LpjdP6ycPctWN06mlkHUzmcPVxaXmZzWxSVoH1ak/v7oju9tmjWuoKdOKPbYLVklnqZ9rMZ1o33nGm53TGuFYVz8+qnt5lFnJKLJ/nu0veXhWxwOcLZ+/pX1fHI6lRLVrn2dK5WxaX75y88pU2E0qbitl68TW8Lj3uXelL1vrgfOuaI2L4SLInsUa8gQ5UjHy681bxkPekP8CY3fC2U8G5/GIprCC19cou23xiyTZTOgbWDhOJtwD4h02S3VlQjLHCl1UnDoOgwgEOiu0YaFwuFnhn577Axlp65no+ez2BgTxeYM1IyVsN22BoMpo6MZM0ysuIJAoMCFkpVlTTowe3SJsfUbW1cGnFo+g4hh08JVtd/gvy1c+sSv/luhd1NiR/cASrJCC2y9Jp8SyxLCDTViFZqyN4eKY+ykyj0rhDJQxKCtFAAIDWDjUJzAVf6Q3p3WRnFTlhQoFJ2QmoKbIzzSo/Vy3l6i34fzLSDf+qvup/1mNwLNo0Yku7Z/R8/REwFqcue+uus0BOwFGEkLixNFhdIp2KURDpiUokeVCuXRzXrKFqkEuzDNkUfgiecaDNTZEs9KaOIrnxqJ4WTE1s0H6Y5WQwnWpDDSCYs4/CWZM7DxZIjcpvyKMqaQnfqUY/Gns3nxcqjS3VCX0zOcCS8ysZjxDJQM6mgFcwSBVpNrsQYNPmjnw9wmzjIJ9oCdM6A9/eW1rffePUMKhCYfbsEIUKHrt+L4rbf/+JhChjg2smtgn7abtalhttM/3AB4P+1g7ERLexmXRrcWBe+ewrljw4u6J3zDMxKffM0fX/h0SUXj/CP3vg1vHk8vcMuWrhe2b4e3M23uHDHBuogxQ3mM3+7G9RaxcT4StTDtUWcX/dbidfnO7nKf2KInqr8lqoKlff4nPt+w9U9j6zb2UmhXM/kavyEW8ununko9Ny2fb81IMwhrDLVMHQ5z+sKiojcMN7W0wrVXQiNriFSlP+k85pBYQWUxza1sLEoCq6YR4oH8OPhB04LAYTGXBS8stZdbAuHy5jbT48UqVLAeWdaFWbgImx0eenmXHj6ufEDs5OJ2NTmUttkPgv6It1DPMQ/HyYPTLXmKtZ15mNLKcHAOw9d9kzP4u4W8jAmdpVQzm2TyFQ4QFtmVlkdbMsNgjHrrI/E98SCd/RC01P2yS7YNoM74cEFGEkQZzc4Qug5Kdy7W7t5g9u/lGtfBxuzjUJ8ctUFt4ImwWg6aYlhHLONqlRxOtQjNTbTsr8aH7lrCaKkOCEnwl1gBTOqlfOS063cdc+rOoDHM3QFQGtrVwH3/TOus4RoiKbys6HtPmXCJVp4AFn6sWU4VJAWUWQLhglKVYBWHYeKBR9zThHLFZt2F2paGK0n+NPmRkazxIdx7aqSXpb0yiPJwFrDcGo4ooJDB1UELMatgkBk8V4u3Yvq7qcwJbzQr3iZZNzWnSfqovipNbBKdCH+qtejd/o/RVJ9SkFE4yfiCfWs2v7m+31N4ej1JlQpxOKXPHQmsOOI0r6SoCu3kdv/CAHy5vfSvKobKkz6Y+P4e4B/jyuPA/Dfovidrd8yJVjpMQA6MICArx6fl+PMRHWqbTpZ7AVa540h/gioXVMELRE0VY1o92qwvkRCElu1QEbRpGhQg2jQmdzrQlIjkCRAzephQQu1BC858Bhtw2tJVGdNW5CYQrNmikQCPUvzSwCiCn11C2FtBsIqaCLBBZmD3MC1XMlmruZS37h/r0t1SFyyfg+2zQB8xw/67jFEQYQ8fjgejyZm6XVVziegrPb6h30f/MZXInWKZf5SlUiKqKeM/XwduSWZlz9iCDBc5BRZGYltdpJGqb1rMELQZCH8YMiopgw8n4isX/QYy7mFZ/ybhvc5jJuuxLLBDpdfYoOXqthmBm8g/K5u1GKmsXiQhWx4ZUyKSLnF8R4o86mFSMo4CyMogyxcfDFZDKYCFpMqby2CIRdPEIhN6WwIoHcWW/6wM9uSQGWIJUWSfEtGQAyWHDIKS4FWm1LWhlCqsghLDc9Xi4J209IgcsbSYvKHpYPtB4uGUmLpEXNZBixSLCOkaMuElkyYYZDCcn000OaOMCajSxZuUucdNaQHpo/9EIggYMzqHKOAQFfTSJOsCzxm246cLoh9O5veaaKN5063RkS4lEk8cX56LRCAXjElMZqoFf5OMGAwcXJG2sh1iU2yNaAMQmf3tbg+Pa6pTjtugpmKsl2LPo/sN6vJo0MVsmYf5dXnDBQR4Ws4YOpIBTkxhZwc6gUcmtlTG6hpNKe/CA5XN9QsYtZ1dfGzFI2z5ELS1cLa+XIBBBwQR5AWnICu3IdjDEg5FsMqe3gIm4pNjrWPcmtJhGKAUbH9lG5KPed7qDIdCEbpjWp4oxVRK6VxpdR5zp0dVQU5sfgI0w2Y7KlgVOl2c49bDgqJ9BL7kkSfJz3tGe4HB2vUFFnFbgj7QYANGJCHMBxX1PqWArL7q14z6HUSiPg6hW5D7Ibth2VlnMhiLImvkhx/Eb2eCPL0b5g0bSb5fCcQhlfIQzQr7Hzmx4PNWVpwe8R3iBC5K8oL6B96kROy/hv3taM+ErEjv2paCAuxEQeRiIt4iI8ESIhE+inWX4lSZcpVqFTFKR7rbYhaSo1addLqNWgEjwk/QhpaOzFsZrDJBSvwEcRSiRxwUAYuniGGSZHmokt0kHCHcjLIfxETyYhjpeXWWG2tJTFrYaj3ljqNFSvL/ELgG7f30PR0fjTcFukJgJ1AgwzWZoihhhluhJFGGW2MscYZbwKlMq3zWJ0nqj0N3uxXuDvXN91XPJUdUiNa7bg6pPxjPaNU2MccDplz2pa4Jyf6hFm1eizbV/VPzgxk0QaaGL1CmpbbDAxNr02aGJplEC8nMV9dTpqUHco6d6DnGJRToVCuMDtCc4RCMXOF2RXKERo+rQsCIQNjKgaktHMVMp6RBrtrfajVix/WXeDBy8tH3rtX1XXSletWzkyNFwb0x8UmVUdpK+pArmt60M90r4Q9U5ONK8NUlpvowsmh0d5juziDY2MjrC8crizpHZt083VE6jeGSV7bez/74naknK/ed1z3WFuv4WYAAA=="
FONT_SERIF = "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"
FONT_CSS = ('@font-face{font-family:"Figtree";font-weight:300 900;font-display:swap;src:url(data:font/woff2;base64,' + FONT_FIGTREE + ') format("woff2")}'
            '@font-face{font-family:"Newsreader";font-weight:500;font-display:swap;src:url(data:font/woff2;base64,' + FONT_SERIF + ') format("woff2")}'
            '@font-face{font-family:"Geist Mono";font-weight:100 900;font-display:swap;src:url(data:font/woff2;base64,' + FONT_MONO + ') format("woff2")}')

def onboard_prompt(title, device):
    board = f" The device header is {device}." if device else ""
    return f"""You're helping our team with an embedded C lab project called {title}.{board} Below is a code map generated from our source: its modules, program flow, interrupts, API, pins, limitations, and automatic checks. Our source files follow it.

How to read it: the map comes from reading the source without compiling it, so it can't evaluate #ifdef or see what a function pointer holds at runtime, and its descriptions are only as accurate as our comments. The source is complete except for the startup file and device header. If the map and the source disagree, trust the source.

Before I ask anything, reply with:
1. What the program does and how the modules fit together, in a few sentences.
2. The startup order, what repeats in the main loop, and what runs in interrupts.
3. What I should know before changing code: functions that block, shared pins and peripherals, limitations, and anything under Things to check.
4. What you can't tell from the code, such as wiring or sensor behavior, and what you'd want to see or test first.

For the rest of this chat:
- Base answers on this map and source, and name the file and function you mean.
- Say when you're guessing. Don't invent register names, pin assignments, or values. Ask for the datasheet instead.
- Ask to see a file before proposing edits to code that isn't shown here.
- Keep C simple and match the style already in this code.

Keep this first reply short, then ask what I want to work on. Don't write any code yet.

--- CODE MAP ---

"""


def source_text(p):
    """Every project file, for the AI catch-up. It's copied, not shown on the page."""
    files = sorted(p.sources, key=lambda s: (s.is_header, s.name))
    return "\n\n--- SOURCE FILES ---\n\n" + "\n\n".join(f"=== {s.name} ===\n{s.raw.rstrip()}" for s in files) + "\n"


PAGE = r"""<!doctype html>
<!-- Fonts: Figtree, Newsreader and Geist Mono, SIL Open Font License 1.1. Icons: Lucide, ISC License, Copyright (c) 2026 Lucide Icons and Contributors; Simple Icons, CC0. -->
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>%%TITLE%% Code Map</title>
<script>try{var t=localStorage.getItem('codemap-theme');if(t&&t!=='system')document.documentElement.setAttribute('data-theme',t)}catch(e){}</script>
<style>
/* Layout: a reference manual. Sidebar to find your place, one reading column, nothing boxed unless it needs to stand apart.
   Color: neutrals plus one accent. Red and amber only carry warnings. The circuit board is the one loud thing on the page.
   Corners: 6px inside a block, 12px for controls, 16px for blocks. */
%%FONTS%%
:root{--r-s:6px;--r:12px;--r-l:16px;--font:"Figtree","Segoe UI",-apple-system,BlinkMacSystemFont,Roboto,sans-serif;--serif:"Newsreader",Georgia,"Times New Roman",serif;--mono:"Geist Mono",Consolas,"SF Mono",Menlo,monospace;--ease-out:cubic-bezier(.23,1,.32,1);--gutter-l:max(16px,env(safe-area-inset-left,0px));--gutter-r:max(16px,env(safe-area-inset-right,0px));--weight:430;--bg:#fafbfb;--surface:#f0f3f3;--surface-2:#e4e9e9;--line:#e1e6e6;--ink:#182022;--ink-2:#3f4a4d;--ink-3:#626e71;--accent:#0f5f68;--accent-soft:#e1eff0;--warn:#ad2f26;--warn-soft:#faeae7;--wait:#775400;--wait-soft:#f7efdb;--board:#0f3a40;--trace:#d0a34f;--trace-on:#f2cf80;--chip:#0a2529;--chip-line:#3d6a70;--silk:#eef5f5;--silk-2:#a9c4c7;}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--weight:400;--bg:#131718;--surface:#1c2122;--surface-2:#272d2f;--line:#2a3032;--ink:#e7ecec;--ink-2:#b4bdbf;--ink-3:#8e989a;--accent:#7cc7cf;--accent-soft:#1c3235;--warn:#f0a79e;--warn-soft:#3a2320;--wait:#e3c477;--wait-soft:#332b18;--board:#0e2f34;--trace:#c0964a;--trace-on:#ecc877;--chip:#091f22;--chip-line:#35595e;--silk:#e8f0f0;--silk-2:#a0bbbe;color-scheme:dark}}
:root[data-theme="dark"]{--weight:400;--bg:#131718;--surface:#1c2122;--surface-2:#272d2f;--line:#2a3032;--ink:#e7ecec;--ink-2:#b4bdbf;--ink-3:#8e989a;--accent:#7cc7cf;--accent-soft:#1c3235;--warn:#f0a79e;--warn-soft:#3a2320;--wait:#e3c477;--wait-soft:#332b18;--board:#0e2f34;--trace:#c0964a;--trace-on:#ecc877;--chip:#091f22;--chip-line:#35595e;--silk:#e8f0f0;--silk-2:#a0bbbe;color-scheme:dark}
:root[data-theme="light"]{color-scheme:light}
*{box-sizing:border-box}
html{background:var(--bg);scroll-padding-top:32px;-webkit-text-size-adjust:100%;overscroll-behavior-y:none;scrollbar-color:var(--surface-2) transparent}
body{margin:0;background:var(--bg);color:var(--ink-2);font:var(--weight) 16px/1.65 var(--font);overscroll-behavior-y:none;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
::selection{background:var(--accent-soft);color:var(--ink)}
a{color:var(--ink);text-decoration:underline;text-decoration-color:var(--accent);text-decoration-thickness:1.5px;text-underline-offset:3px}
:focus-visible{outline:none;box-shadow:0 0 0 2px var(--bg),0 0 0 4px var(--accent);border-radius:var(--r-s)}
code,pre{font-family:var(--mono)}
code{font-size:.875em;color:var(--ink)}
svg.i,.btn svg,.copy svg,.route svg,.to-top svg,.theme-switch svg,.search-clear svg,#toast svg{width:16px;height:16px;flex:none;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round}

/* page frame */
.shell{display:grid;grid-template-columns:280px minmax(0,1fr);min-height:100vh}
.side{position:sticky;top:0;align-self:start;height:100vh;overflow-y:auto;background:var(--bg);display:flex;flex-direction:column;padding:24px 16px;overscroll-behavior:contain;scrollbar-width:thin}
.content{min-width:0;padding:56px 40px 120px}
.page{display:grid;grid-template-columns:minmax(0,1fr);max-width:760px;margin:0 auto}
.doc{min-width:0}
.rail{display:none}
@media (min-width:1360px){
  .page{max-width:none;grid-template-columns:minmax(0,760px) 200px;gap:56px;justify-content:center}
  .rail:not([hidden]){display:block;position:sticky;top:56px;align-self:start;max-height:calc(100vh - 112px);overflow-y:auto;font-size:14px;line-height:20px}
}
.rail b{display:block;font-weight:600;color:var(--ink);padding:6px 0;margin-bottom:2px}
.rail a{display:block;color:var(--ink-3);text-decoration:none;padding:6px 0;overflow-wrap:anywhere}
.rail a.is-code{font:13px/20px var(--mono)}
.rail a.on{color:var(--accent)}

/* sidebar */
.brand{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:0 4px 0 16px}
.brand-name{font-weight:600;font-size:15px;line-height:20px;color:var(--ink);text-decoration:none;min-width:0}
.brand-tools{display:flex;align-items:center;gap:8px;flex:none}
.theme-switch{display:flex;padding:2px;border-radius:var(--r);background:var(--surface)}
.theme-switch button{display:flex;align-items:center;justify-content:center;width:26px;height:26px;padding:0;color:var(--ink-3);background:transparent;border:0;border-radius:10px;cursor:pointer}
.theme-switch button[aria-pressed="true"]{background:var(--bg);color:var(--accent)}
.theme-switch svg{width:14px;height:14px}
.menu-btn{display:none;font:600 14px var(--font);color:var(--ink);background:var(--surface);border:0;border-radius:var(--r);height:36px;padding:0 14px;cursor:pointer}
.navpanel{display:flex;flex-direction:column;gap:20px;margin-top:20px;flex:1}
.search{position:relative}
.search input{width:100%;height:36px;font:inherit;font-size:14px;color:var(--ink);background:var(--surface);border:0;border-radius:var(--r);padding:0 36px 0 16px}
.search input::placeholder{color:var(--ink-3)}
.search input::-webkit-search-cancel-button{display:none}
.search input:focus{outline:none;box-shadow:0 0 0 2px var(--accent)}
.search-key{position:absolute;top:7px;right:8px;font:500 12px/22px var(--mono);width:22px;text-align:center;color:var(--ink-3);background:var(--bg);border-radius:var(--r-s);pointer-events:none}
.search input:focus~.search-key,.search input.typed~.search-key{display:none}
.search-clear{position:absolute;top:6px;right:6px;width:24px;height:24px;padding:0;display:flex;align-items:center;justify-content:center;background:transparent;border:0;border-radius:var(--r-s);color:var(--ink-3);cursor:pointer}
.search-clear[hidden]{display:none}
.search-clear svg{width:14px;height:14px}
.results{list-style:none;margin:6px 0 0;padding:0;font-size:14px}
.results a{display:flex;justify-content:space-between;gap:10px;padding:6px 12px 6px 16px;border-radius:var(--r);color:var(--ink);text-decoration:none;overflow-wrap:anywhere}
.results a span{color:var(--ink-3);font-size:12px;white-space:nowrap}
.results a.first{background:var(--surface)}
.results .none{padding:6px 16px;color:var(--ink-3)}
nav[aria-label="Sections"]{display:flex;flex-direction:column;gap:20px}
.nav-group{margin:0!important}
.nav-group b{display:block;font-size:14px;line-height:24px;font-weight:600;color:var(--ink);padding:6px 16px}
.nav-group a{display:block;padding:6px 12px 6px 16px;border-radius:var(--r);font-size:14px;line-height:24px;color:var(--ink-2);text-decoration:none}
.nav-group a.on{background:var(--accent-soft);color:var(--accent)}
.nav-group a.sub{display:none;padding-left:28px;font:13px/24px var(--mono)}
.in-api .nav-group a.sub{display:block}
.side-foot{position:sticky;bottom:-24px;margin:auto -16px -24px;padding:12px 16px 20px 32px;display:flex;align-items:center;justify-content:space-between;gap:8px;background:var(--bg);font-size:14px}
.side-foot b{font-weight:600;color:var(--ink)}
.ai-links{display:flex;gap:2px;flex:none}
.ai-links a{display:flex;align-items:center;justify-content:center;width:32px;height:32px;color:var(--ink-2);border-radius:var(--r);transition:transform 140ms var(--ease-out)}
.ai-links a:active{transform:scale(.94)}
.ai-links svg{width:16px;height:16px;fill:currentColor}
.side{scroll-padding-bottom:80px}
.nav-count{float:right;font-size:12px;font-weight:600;color:var(--warn)}
.crumb{display:none;font-size:13px;color:var(--ink-3);padding-top:8px;margin-top:8px;border-top:1px solid var(--line)}
.crumb b{color:var(--ink);font-weight:600}

/* type */
h1,h2,h3,h4{color:var(--ink);font-weight:600;text-wrap:balance}
h1,h2{font-family:var(--serif);font-weight:500}
h1{font-size:42px;line-height:1.1;letter-spacing:-.015em;margin:0}
h2{font-size:29px;line-height:1.25;letter-spacing:-.01em;margin:72px 0 12px;scroll-margin-top:32px}
h3{font-size:18px;line-height:1.4;margin:40px 0 8px;scroll-margin-top:32px}
h4{font-size:16px;line-height:1.5;margin:0 0 12px;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px}
h4 code{font-size:15px;font-weight:600}
p{margin:0 0 14px;max-width:68ch}
.lede{font-size:18px;line-height:1.55;margin:12px 0 0}
.note{font-size:14px;color:var(--ink-3)}
.missing{color:var(--ink-3);font-style:italic}
.summary{margin:0 0 20px}
.plain-link{color:inherit;text-decoration:none}
.anchor{margin-left:8px;color:var(--ink-3);text-decoration:none;font-weight:var(--weight);opacity:0}
.anchor::before{content:"#"}
h2:hover .anchor,h3:hover .anchor,h4:hover .anchor,.anchor:focus-visible{opacity:1}
summary{cursor:pointer}

/* controls */
.btn{display:inline-flex;align-items:center;gap:8px;height:36px;padding:0 14px;font:500 14px var(--font);color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:var(--r);cursor:pointer;text-decoration:none;transition:transform 140ms var(--ease-out)}
.btn:active,.menu-btn:active,.route:active,.to-top:active{transform:scale(.97)}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}
.show-one{display:flex;align-items:center;gap:10px;margin:16px 0 0;font-size:14px;color:var(--ink-3)}
.select-wrap{position:relative;min-width:0}
.select-wrap select{appearance:none;-webkit-appearance:none;max-width:100%;height:36px;padding:0 36px 0 14px;font:500 14px var(--font);color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:var(--r);cursor:pointer}
.select-wrap svg{position:absolute;top:10px;right:12px;width:16px;height:16px;fill:none;stroke:var(--ink-3);stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round;pointer-events:none}
.tag{display:inline-block;font:500 12px/20px var(--font);color:var(--ink-2);background:var(--surface);border-radius:var(--r-s);padding:0 8px;margin-left:8px;white-space:nowrap}
h4 .tag{margin-left:0}
.tag.wait{color:var(--wait);background:var(--wait-soft)}
.to-top{position:fixed;right:max(24px,env(safe-area-inset-right,0px));bottom:max(24px,env(safe-area-inset-bottom,0px));z-index:8;width:40px;height:40px;display:flex;align-items:center;justify-content:center;border-radius:var(--r);background:var(--bg);color:var(--ink);border:1px solid var(--line);transition:transform 140ms var(--ease-out)}
.to-top[hidden]{display:none}

/* overview */
.hero-top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
.meta{display:flex;flex-wrap:wrap;gap:2px 20px;margin:16px 0 0;font-size:14px;color:var(--ink-3);font-variant-numeric:tabular-nums}
.stats{display:contents}
.stats b{font-weight:600;color:var(--ink)}
.alert{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;background:var(--warn-soft);border-radius:var(--r);padding:10px 16px;margin:24px 0 0;font-size:14px;color:var(--ink)}
.alert a{color:inherit;text-decoration-color:currentColor}
.routes{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:32px 0 0}
.route{display:flex;flex-direction:column;gap:4px;padding:20px;border:1px solid var(--line);border-radius:var(--r-l);color:var(--ink);text-decoration:none;transition:transform 140ms var(--ease-out),border-color 125ms ease}
.route svg{width:18px;height:18px;color:var(--accent);margin-bottom:10px}
.route b{font-weight:600;font-size:15px}
.route span{font-size:14px;line-height:1.45;color:var(--ink-3)}
.copying .toolbar,.copying .show-one,.copying #copy-page{display:none}
.whatsnew{margin:32px 0 0;border-top:1px solid var(--line);padding-top:12px}
.whatsnew>summary{font-size:15px;color:var(--ink-2);padding:6px 0}
.whatsnew>summary b{font-weight:600;color:var(--ink)}
.whatsnew .facts{margin-top:12px}
.whatsnew .more-note{margin:12px 0 0}
.whatsnew+details.terms{margin-top:12px}
details.terms{margin:32px 0 0;border-top:1px solid var(--line);padding-top:12px}
details.terms dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:8px 20px;margin:12px 0 0;font-size:15px}
details.terms dt{font-weight:600;color:var(--ink)}
details.terms dd{margin:0}
.more>summary,details.terms>summary{font-weight:600;font-size:15px;color:var(--ink);padding:6px 0}

/* module map: the one loud thing */
.board{background:var(--board);border-radius:var(--r-l);padding:24px 24px 16px;margin:20px 0 0}
.graph-wrap{overflow-x:auto}
.graph{display:block;width:100%;min-width:660px;height:auto;margin:0 auto}
.edge{fill:none;stroke:var(--trace);stroke-width:1.6;stroke-linecap:round;transition:opacity 125ms ease}
.edge-hit{fill:none;stroke:transparent;stroke-width:12}
.arrow-head{fill:var(--trace)}
.node{cursor:pointer;transition:opacity 125ms ease}
.node:focus,.node:focus-visible{outline:none;box-shadow:none}
.chip{fill:var(--chip);stroke:var(--chip-line);stroke-width:1.5}
.pin{fill:var(--trace);opacity:.75}
.dot{fill:var(--silk-2)}
.node.root .chip{stroke:var(--trace-on);stroke-width:2}
.node:hover .chip,.node:focus-visible .chip{stroke:var(--trace-on);stroke-width:2.5}
.node-name{font:600 15px var(--mono);fill:var(--silk);text-anchor:middle}
.node-info{font:12px var(--font);fill:var(--silk-2);text-anchor:middle}
.graph.focus .edge{opacity:.16}
.graph.focus .edge.on{opacity:1;stroke:var(--trace-on);stroke-width:2.4}
.graph.focus .node.off{opacity:.35}
.readout{color:var(--silk-2);font-size:14px;margin:12px 0 0;min-height:1.6em;max-width:none}

/* program flow */
.flow-start{margin:16px 0 0}
.tree{list-style:none;margin:0;padding:0 0 0 16px;border-left:1px solid var(--line)}
.root-tree{border:0;padding:0}
.root-tree>li{padding:4px 0;margin:4px 0}
.tree li{margin:6px 0}
.branch>.tree{margin:6px 0 2px 6px}
.branch>summary{border-radius:var(--r-s)}
.branch>summary::marker{color:var(--ink-3)}
.leaf,.branch>summary{padding:2px 4px}
.fn{font:600 14px var(--mono);color:var(--ink);text-decoration:none;overflow-wrap:anywhere}
.where{font:12px var(--mono);color:var(--ink-3);margin-left:8px;white-space:nowrap}
.where.plain{margin-left:0;font-size:13px}
.doc-line,.doc{display:block}
.leaf>.doc,.branch>summary>.doc{color:var(--ink-3);font-size:14px;line-height:1.45;max-width:none;margin:2px 0 0}
.branch>summary>.doc{padding-left:18px}
.seen{font-size:12px;color:var(--ink-3);margin-left:8px}
.handoff{color:var(--ink-3);font-size:14px}
.chain{display:flex;flex-wrap:wrap;align-items:center;gap:8px 28px;margin:16px 0 12px}
.step{position:relative;background:var(--surface);border-radius:var(--r);padding:6px 14px;font-size:14px;color:var(--ink)}
.step.event{background:transparent;box-shadow:inset 0 0 0 1px var(--line);color:var(--ink-2)}
.step.final{background:var(--accent-soft)}
.step:not(:last-child)::after{content:"\2192";position:absolute;right:-20px;top:50%;transform:translateY(-50%);color:var(--ink-3)}

/* API reference */
.module{margin-top:64px;scroll-margin-top:32px}
.module:first-of-type{margin-top:40px}
.module h3{font:600 20px/1.3 var(--mono);letter-spacing:-.01em;margin:0}
.files{font:13px var(--mono);color:var(--ink-3);margin:4px 0 12px}
.facts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 20px;margin:12px 0 0;font-size:14px}
.facts dt{color:var(--ink-3)}
.facts dd{margin:0;min-width:0}
.module-facts{margin:16px 0 8px}
.inline-code{font-size:13px;overflow-wrap:anywhere}
.fn-entry{padding:24px 0;border-top:1px solid var(--line);scroll-margin-top:16px}
.fn-entry:target{background:var(--accent-soft);box-shadow:0 0 0 12px var(--accent-soft);border-color:transparent;border-radius:var(--r-s)}
.more{margin-top:16px;border-top:1px solid var(--line);padding-top:10px}
.codewrap{position:relative;min-width:0;margin:0 0 14px}
.code{background:var(--surface);color:var(--ink);border-radius:var(--r);padding:12px 44px 12px 16px;margin:0;overflow-x:auto;font-size:13.5px;line-height:1.6}
.code code{font-size:inherit}
.code .t{color:var(--accent)}
.code .f{color:var(--ink);font-weight:600}
.code .c{color:var(--ink-3)}
.copy{position:absolute;top:6px;right:6px;display:flex;align-items:center;justify-content:center;width:28px;height:28px;padding:0;background:transparent;border:0;color:var(--ink-3);border-radius:var(--r-s);cursor:pointer}
.copy svg{width:14px;height:14px}
.copy.done{color:var(--accent)}
.inline-copy{position:static;display:inline-flex;width:22px;height:22px;vertical-align:middle;margin-left:4px}
.waits{font-size:14px;color:var(--wait);background:var(--wait-soft);border-radius:var(--r);padding:8px 14px;max-width:none}
.waits a.fn{color:inherit;font-size:13px}
.waits code{font-size:13px;color:inherit}

/* tables and lists */
.scroll{overflow-x:auto;margin:12px 0}
table{border-collapse:collapse;width:100%;font-size:14px}
th{text-align:left;color:var(--ink-3);font-weight:500;font-size:13px;border-bottom:1px solid var(--line);padding:8px 20px 8px 0;white-space:nowrap}
td{vertical-align:top;border-bottom:1px solid var(--line);padding:10px 20px 10px 0}
tr:last-child td{border-bottom:0}
td code{font-size:13px}
.num{text-align:right;font-variant-numeric:tabular-nums}
.git-cmd{width:46%;white-space:nowrap}
.git-cmd .inline-code{white-space:normal}
.limits{margin:8px 0 0;padding-left:20px}
.limits li{margin:8px 0;max-width:68ch}
.health{list-style:none;margin:16px 0 0;padding:0;display:grid;gap:8px}
.health li{display:grid;grid-template-columns:44px minmax(0,1fr);gap:8px;padding:12px 16px;border-radius:var(--r);background:var(--surface);font-size:15px;color:var(--ink)}
.health li.problem{background:var(--warn-soft)}
.badge{font-size:13px;font-weight:600;color:var(--warn)}
.badge.quiet{color:var(--ink-3)}
.all-clear{font-weight:600;color:var(--ink)}

/* next lab */
ol.steps{list-style:none;counter-reset:step;margin:24px 0 0;padding:0}
ol.steps>li{counter-increment:step;position:relative;padding:0 0 32px 44px;min-width:0}
ol.steps>li::before{content:counter(step);position:absolute;left:0;top:0;width:28px;height:28px;border-radius:var(--r-s);background:var(--surface);color:var(--ink);font:600 14px/28px var(--font);text-align:center;font-variant-numeric:tabular-nums}
ol.steps h3{margin:0 0 6px;font-size:16px;line-height:28px}
.picker{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px;margin:12px 0}
.picker label{display:flex;gap:10px;padding:12px 14px;border:1px solid var(--line);border-radius:var(--r);font-size:14px;cursor:pointer;min-width:0}
.picker label.auto{background:var(--accent-soft);border-color:transparent}
.picker input{accent-color:var(--accent);margin-top:4px;flex:none;align-self:flex-start}
.picker b{display:block;font:600 13.5px var(--mono);color:var(--ink)}
.picker small{display:block;color:var(--ink-3);font-size:12.5px;line-height:1.4;overflow-wrap:anywhere;margin-top:2px}
.filelist{list-style:none;margin:12px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:2px 16px;font:13.5px/1.8 var(--mono);color:var(--ink)}
#cmd{white-space:pre-wrap;overflow-wrap:anywhere}
.warnline{color:var(--warn);font-size:14px}

/* growth */
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:32px;margin:20px 0}
.chart{margin:0}
.chart figcaption{font-weight:600;font-size:15px;margin-bottom:4px;color:var(--ink)}
.chart svg{display:block;width:100%;height:auto}
.grid{stroke:var(--line);stroke-width:1}
.axis{font:12px var(--font);fill:var(--ink-3)}
.end-label{font:600 13px var(--font);fill:var(--ink)}
.series{fill:none;stroke:var(--accent);stroke-width:2;stroke-linejoin:round}
.mark{fill:var(--accent);stroke:var(--bg);stroke-width:2}
.hit{fill:transparent;cursor:default}
.data{font-size:14px;margin:6px 0}
.changes{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 20px;font-size:14px;margin:8px 0}
.changes dt{color:var(--ink-3)}.changes dd{margin:0;overflow-wrap:anywhere}

/* floating */
#tip{position:fixed;left:0;top:0;z-index:20;max-width:320px;background:var(--ink);color:var(--bg);font-size:13px;line-height:1.35;padding:6px 10px;border-radius:var(--r-s);pointer-events:none;opacity:0;visibility:hidden;transform:scale(.97);transform-origin:left bottom;transition:opacity 125ms var(--ease-out),transform 125ms var(--ease-out),visibility 125ms}
#tip.show{opacity:1;visibility:visible;transform:none}
#tip.instant{transition-duration:0ms}
#toast{position:fixed;left:0;top:0;z-index:30;display:inline-flex;align-items:center;gap:6px;background:var(--ink);color:var(--bg);font:600 13px var(--font);padding:6px 12px;border-radius:var(--r);pointer-events:none;white-space:nowrap;opacity:0;visibility:hidden;transform:scale(.97);transition:opacity 125ms var(--ease-out),transform 125ms var(--ease-out),visibility 125ms}
#toast.show{opacity:1;visibility:visible;transform:none}
#toast svg{width:14px;height:14px;stroke-width:2.4}

/* typing "turkey" sends a giant one across the screen. Each foot stays planted while the body passes over it. */
.turkey{--w:clamp(240px,min(84vw,66vh),760px);--step:.42s;--swing:25deg;--dip:2.4%;position:fixed;left:0;bottom:env(safe-area-inset-bottom,0px);z-index:40;width:var(--w);height:calc(var(--w)*1.125);pointer-events:none;animation:turkey-cross 6s linear forwards}
.turkey svg{display:block;width:100%;height:100%;overflow:visible;animation:turkey-bob var(--step) ease-in-out infinite}
.turkey .leg{transform-origin:26px 52px;animation:turkey-step calc(var(--step)*2) linear infinite}
.turkey .leg+.leg{transform-origin:33px 52px;animation-delay:calc(var(--step)*-1)}
.turkey .head{transform-origin:43px 32px;animation:turkey-peck var(--step) ease-in-out infinite}
@keyframes turkey-cross{from{transform:translateX(calc(var(--w)*-1.05))}to{transform:translateX(100vw)}}
@keyframes turkey-bob{0%,100%{transform:translateY(var(--dip))}50%{transform:translateY(0)}}
@keyframes turkey-step{0%,100%{transform:rotate(calc(var(--swing)*-1)) scaleY(1)}50%{transform:rotate(var(--swing)) scaleY(1)}75%{transform:rotate(0deg) scaleY(.7)}}
@keyframes turkey-peck{0%,100%{transform:rotate(5deg)}50%{transform:rotate(-3deg)}}
@keyframes turkey-visit{0%,100%{opacity:0}15%,85%{opacity:1}}
@media (hover:hover) and (pointer:fine){
  .nav-group a:not(.on):hover,.results a:hover{background:var(--surface);color:var(--ink)}
  .btn:hover,.menu-btn:hover{background:var(--surface)}
  .route:hover{border-color:var(--ink-3)}
  .select-wrap select:hover{background:var(--surface)}
  .copy:hover,.search-clear:hover{background:var(--surface-2);color:var(--ink)}
  .theme-switch button:not([aria-pressed="true"]):hover{color:var(--ink)}
  .ai-links a:hover{background:var(--surface);color:var(--ink)}
  .to-top:hover{background:var(--surface)}
  .branch>summary:hover{background:var(--surface)}
  a.fn:hover{color:var(--accent)}
}
@media (hover:none){.anchor{display:none}}
@media (pointer:coarse){
  .search input,.select-wrap select{font-size:16px}
  .theme-switch button{width:36px;height:36px}
  .theme-switch button svg{width:16px;height:16px}
  .ai-links a{width:40px;height:40px}
}
@media (max-width:960px){
  .shell{display:block}
  body::before{content:"";position:fixed;inset:0 0 auto;height:env(safe-area-inset-top,0px);z-index:10;background:var(--bg)}
  .side{position:sticky;top:env(safe-area-inset-top,0px);z-index:9;height:auto;max-height:100vh;border-bottom:1px solid var(--line);padding:10px var(--gutter-r) 10px var(--gutter-l);box-shadow:0 -100vh 0 100vh var(--bg);clip-path:inset(-200vh 0 -1px 0)}
  .brand{padding:0}
  .menu-btn{display:block}
  .navpanel{display:none;margin-top:12px}
  .side.open .navpanel{display:flex}
  .side-foot{position:static;margin:0;padding:4px 0 4px 16px}
  .crumb{display:block}
  .side.open .crumb{display:none}
  .content{padding:32px var(--gutter-r) 96px var(--gutter-l)}
  html{scroll-padding-top:88px}
  h2,h3,.module,.fn-entry{scroll-margin-top:88px}
  h2{margin-top:56px}
}
@media (max-width:760px){
  .routes{grid-template-columns:minmax(0,1fr)}
  .git-cmd{white-space:normal;width:auto;min-width:190px}
}
@media (max-width:560px){
  h1{font-size:36px}
  .lede{font-size:17px}
  .facts,.changes,details.terms dl{grid-template-columns:minmax(0,1fr);gap:0}
  .facts dd,.changes dd,details.terms dd{margin-bottom:8px}
  .where{display:inline-block;margin-left:0}
  .tag{margin-left:0}
  .step:not(:last-child)::after{display:none}
  .chain{gap:6px}
  .board{padding:16px 16px 12px}
}
@media (prefers-reduced-motion:reduce){
  .btn:active,.menu-btn:active,.route:active,.to-top:active,.ai-links a:active{transform:none}
  #tip,#toast{transform:none}
  .turkey{left:calc(50% - var(--w)/2);animation:turkey-visit 3s ease forwards}
  .turkey svg,.turkey .leg,.turkey .head{animation:none}
}
</style></head><body>
<div class="shell">
<aside class="side" id="side">
  <div class="brand">
    <a class="brand-name" href="#overview">%%TITLE%% code map</a>
    <div class="brand-tools"><div class="theme-switch" role="group" aria-label="Theme"><button type="button" data-set-theme="system" aria-label="System theme" title="System"><svg viewBox="0 0 24 24" aria-hidden="true"><rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/></svg></button><button type="button" data-set-theme="light" aria-label="Light theme" title="Light"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg></button><button type="button" data-set-theme="dark" aria-label="Dark theme" title="Dark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401"/></svg></button></div>
    <button class="menu-btn" id="menu" type="button" aria-expanded="false" aria-controls="navpanel">Menu</button></div>
  </div>
  <div class="crumb" id="crumb"></div>
  <div class="navpanel" id="navpanel">
    <div class="search">
      <input id="q" type="search" placeholder="Search functions" aria-label="Search modules and functions" autocomplete="off">
      <button class="search-clear" id="q-clear" type="button" aria-label="Clear search" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg></button>
      <kbd class="search-key" aria-hidden="true">/</kbd><ul class="results" id="results" hidden></ul>
    </div>
    <nav aria-label="Sections">
      <div class="nav-group"><b>Understand</b>
        <a href="#overview">Overview</a><a href="#map">Module map</a><a href="#flow">Program flow</a><a href="#interrupts">Interrupts</a>
      </div>
      <div class="nav-group"><b>Reference</b>
        %%NAV_COMMANDS%%<a href="#api">API reference</a>%%NAV_MODULES%%<a href="#pins">Pins and peripherals</a><a href="#limits">Limitations</a>
      </div>
      <div class="nav-group"><b>Build</b>
        <a href="#next">Start the next lab</a><a href="#git">Git commands</a><a href="#check">Things to check%%NAV_PROBLEMS%%</a><a href="#growth">Growth</a>
      </div>
    </nav>
    <div class="side-foot"><b>Catch up with AI</b><div class="ai-links"><a href="https://chatgpt.com/" target="_blank" rel="noopener" data-ai="ChatGPT" aria-label="Catch up with ChatGPT" title="ChatGPT: copies this page, your source code, and a starting prompt, then opens the site. Paste and send. This shares the page and code with that service."><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M22.2819 9.8211a5.9847 5.9847 0 0 0-.5157-4.9108 6.0462 6.0462 0 0 0-6.5098-2.9A6.0651 6.0651 0 0 0 4.9807 4.1818a5.9847 5.9847 0 0 0-3.9977 2.9 6.0462 6.0462 0 0 0 .7427 7.0966 5.98 5.98 0 0 0 .511 4.9107 6.051 6.051 0 0 0 6.5146 2.9001A5.9847 5.9847 0 0 0 13.2599 24a6.0557 6.0557 0 0 0 5.7718-4.2058 5.9894 5.9894 0 0 0 3.9977-2.9001 6.0557 6.0557 0 0 0-.7475-7.0729zm-9.022 12.6081a4.4755 4.4755 0 0 1-2.8764-1.0408l.1419-.0804 4.7783-2.7582a.7948.7948 0 0 0 .3927-.6813v-6.7369l2.02 1.1686a.071.071 0 0 1 .038.052v5.5826a4.504 4.504 0 0 1-4.4945 4.4944zm-9.6607-4.1254a4.4708 4.4708 0 0 1-.5346-3.0137l.142.0852 4.783 2.7582a.7712.7712 0 0 0 .7806 0l5.8428-3.3685v2.3324a.0804.0804 0 0 1-.0332.0615L9.74 19.9502a4.4992 4.4992 0 0 1-6.1408-1.6464zM2.3408 7.8956a4.485 4.485 0 0 1 2.3655-1.9728V11.6a.7664.7664 0 0 0 .3879.6765l5.8144 3.3543-2.0201 1.1685a.0757.0757 0 0 1-.071 0l-4.8303-2.7865A4.504 4.504 0 0 1 2.3408 7.872zm16.5963 3.8558L13.1038 8.364 15.1192 7.2a.0757.0757 0 0 1 .071 0l4.8303 2.7913a4.4944 4.4944 0 0 1-.6765 8.1042v-5.6772a.79.79 0 0 0-.407-.667zm2.0107-3.0231l-.142-.0852-4.7735-2.7818a.7759.7759 0 0 0-.7854 0L9.409 9.2297V6.8974a.0662.0662 0 0 1 .0284-.0615l4.8303-2.7866a4.4992 4.4992 0 0 1 6.6802 4.66zM8.3065 12.863l-2.02-1.1638a.0804.0804 0 0 1-.038-.0567V6.0742a4.4992 4.4992 0 0 1 7.3757-3.4537l-.142.0805L8.704 5.459a.7948.7948 0 0 0-.3927.6813zm1.0976-2.3654l2.602-1.4998 2.6069 1.4998v2.9994l-2.5974 1.4997-2.6067-1.4997Z"/></svg></a><a href="https://gemini.google.com/app" target="_blank" rel="noopener" data-ai="Gemini" aria-label="Catch up with Gemini" title="Gemini: copies this page, your source code, and a starting prompt, then opens the site. Paste and send. This shares the page and code with that service."><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11.04 19.32Q12 21.51 12 24q0-2.49.93-4.68.96-2.19 2.58-3.81t3.81-2.55Q21.51 12 24 12q-2.49 0-4.68-.93a12.3 12.3 0 0 1-3.81-2.58 12.3 12.3 0 0 1-2.58-3.81Q12 2.49 12 0q0 2.49-.96 4.68-.93 2.19-2.55 3.81a12.3 12.3 0 0 1-3.81 2.58Q2.49 12 0 12q2.49 0 4.68.96 2.19.93 3.81 2.55t2.55 3.81"/></svg></a><a href="https://claude.ai/new" target="_blank" rel="noopener" data-ai="Claude" aria-label="Catch up with Claude" title="Claude: copies this page, your source code, and a starting prompt, then opens the site. Paste and send. This shares the page and code with that service."><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m4.7144 15.9555 4.7174-2.6471.079-.2307-.079-.1275h-.2307l-.7893-.0486-2.6956-.0729-2.3375-.0971-2.2646-.1214-.5707-.1215-.5343-.7042.0546-.3522.4797-.3218.686.0608 1.5179.1032 2.2767.1578 1.6514.0972 2.4468.255h.3886l.0546-.1579-.1336-.0971-.1032-.0972L6.973 9.8356l-2.55-1.6879-1.3356-.9714-.7225-.4918-.3643-.4614-.1578-1.0078.6557-.7225.8803.0607.2246.0607.8925.686 1.9064 1.4754 2.4893 1.8336.3643.3035.1457-.1032.0182-.0728-.164-.2733-1.3539-2.4467-1.445-2.4893-.6435-1.032-.17-.6194c-.0607-.255-.1032-.4674-.1032-.7285L6.287.1335 6.6997 0l.9957.1336.419.3642.6192 1.4147 1.0018 2.2282 1.5543 3.0296.4553.8985.2429.8318.091.255h.1579v-.1457l.1275-1.706.2368-2.0947.2307-2.6957.0789-.7589.3764-.9107.7468-.4918.5828.2793.4797.686-.0668.4433-.2853 1.8517-.5586 2.9021-.3643 1.9429h.2125l.2429-.2429.9835-1.3053 1.6514-2.0643.7286-.8196.85-.9046.5464-.4311h1.0321l.759 1.1293-.34 1.1657-1.0625 1.3478-.8804 1.1414-1.2628 1.7-.7893 1.36.0729.1093.1882-.0183 2.8535-.607 1.5421-.2794 1.8396-.3157.8318.3886.091.3946-.3278.8075-1.967.4857-2.3072.4614-3.4364.8136-.0425.0304.0486.0607 1.5482.1457.6618.0364h1.621l3.0175.2247.7892.522.4736.6376-.079.4857-1.2142.6193-1.6393-.3886-3.825-.9107-1.3113-.3279h-.1822v.1093l1.0929 1.0686 2.0035 1.8092 2.5075 2.3314.1275.5768-.3218.4554-.34-.0486-2.2039-1.6575-.85-.7468-1.9246-1.621h-.1275v.17l.4432.6496 2.3436 3.5214.1214 1.0807-.17.3521-.6071.2125-.6679-.1214-1.3721-1.9246L14.38 17.959l-1.1414-1.9428-.1397.079-.674 7.2552-.3156.3703-.7286.2793-.6071-.4614-.3218-.7468.3218-1.4753.3886-1.9246.3157-1.53.2853-1.9004.17-.6314-.0121-.0425-.1397.0182-1.4328 1.9672-2.1796 2.9446-1.7243 1.8456-.4128.164-.7164-.3704.0667-.6618.4008-.5889 2.386-3.0357 1.4389-1.882.929-1.0868-.0062-.1579h-.0546l-6.3385 4.1164-1.1293.1457-.4857-.4554.0608-.7467.2307-.2429 1.9064-1.3114Z"/></svg></a></div></div>
  </div>
</aside>
<a class="to-top" id="to-top" href="#overview" aria-label="Back to top" title="Back to top" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 7-7 7 7"/><path d="M12 19V5"/></svg></a>
<main class="content"><div class="page"><div class="doc">

<section id="overview">
<div class="hero-top"><h1>%%TITLE%%</h1>
<button class="btn" id="copy-page" type="button"><svg viewBox="0 0 24 24" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg><span>Copy page</span></button></div>
<p class="lede">A guide to how this code fits together, generated from the source. Use it to follow the program, look up a driver, or start the next lab.</p>
<div class="meta">%%STATS%%<span>Updated %%WHEN%%</span></div>
%%ALERT%%
<div class="routes">
  <a class="route" href="#flow"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6a9 9 0 0 0-9 9V3"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/></svg><b>Follow the program</b><span>What runs at startup and what repeats</span></a>
  <a class="route" href="#api"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m16 18 6-6-6-6"/><path d="m8 6-6 6 6 6"/></svg><b>Look up a driver</b><span>Functions, examples, and what to call first</span></a>
  <a class="route" href="#next"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg><b>Start %%NEXT_TITLE%%</b><span>Pick modules and get a starting main.c</span></a>
</div>
%%WHATS_NEW%%
<details class="terms"><summary>New to these terms?</summary><dl>
  <dt>Module</dt><dd>A .c file and its matching .h file. The .h lists what other files can use.</dd>
  <dt>Blocking</dt><dd>The CPU stays inside the function until it finishes or a condition is met, so the rest of the main loop waits. %%BLOCK_EXAMPLE%%Interrupts still run.</dd>
  <dt>Interrupt</dt><dd>The hardware pauses whatever is running, runs a handler, then resumes.</dd>
  <dt>Vector table</dt><dd>The list in the startup file that tells the hardware which handler to run for each interrupt.</dd>
  <dt>Callback</dt><dd>A function you hand to another module so that module can run it later.</dd>
</dl></details>
</section>

<h2 id="map">Module map</h2>
<p>Each chip is a module. A trace means the chip above calls functions in the chip below. Hover over a trace to see which functions, or select a chip to open its reference.</p>
<div class="board"><div class="graph-wrap">%%GRAPH%%</div><p class="readout" id="readout" aria-live="polite"></p></div>

<h2 id="flow">Program flow</h2>
<p>Read from the top down. Calls appear in source order, and each function expands once. Select a function name to open its reference.</p>
<div class="toolbar"><button class="btn" id="expand-all" type="button">Expand all</button><button class="btn" id="collapse-all" type="button">Collapse all</button></div>
<div id="flow-tree">%%TREE%%</div>

<h2 id="interrupts">Interrupts</h2>
<p>This code runs when the hardware signals an event, in between whatever the main loop is doing. Nothing in the main loop calls it.</p>
%%INTERRUPTS%%

%%COMMANDS%%

<h2 id="api">API reference</h2>
<p>Modules run from the top of the program down to the lowest-level drivers. Examples are real lines from this code.</p>
<div class="show-one"><label for="api-show">Show</label><div class="select-wrap"><select id="api-show" autocomplete="off"></select><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></div></div>
<div id="api-list">%%API%%</div>

<h2 id="pins">Pins and peripherals</h2>
<p>Pins come from <code>#define</code> comments, so they're only as accurate as those comments.</p>
%%PINS%%

<h2 id="limits">Limitations</h2>
<p>Read this before reusing a module. Written limits come from comments in the code. Blocking is worked out from the code.</p>
%%LIMITS%%

<h2 id="next">Start the next lab</h2>
<p>Everything you need to begin %%NEXT_TITLE%% without a starting skeleton from anyone else. Follow these in order.</p>
<ol class="steps">
  <li><h3>Create the project</h3>
    <p>%%STEP_PROJECT%%</p></li>
  <li><h3>Pick your modules</h3>
    <p>Tick what the new lab needs. Anything a module depends on is added automatically.</p>
    <div class="picker" id="picker"></div>
    <p class="warnline" id="clock-warn" hidden></p></li>
  <li><h3>Copy the files</h3>
    <p>Copy these files from the <code>%%PROJECT%%</code> folder into %%NEXT_PLACE%%.</p>
    <ul class="filelist" id="filelist"></ul></li>
  <li><h3>Replace main.c</h3>
    <p>Start from this. Setup calls keep the order %%PROJECT%% uses. Delete any include you end up not using.</p>
    <pre class="code panel"><code id="skeleton"></code></pre></li>
  <li id="irq-step"><h3>Connect the interrupts</h3>
    <div id="irq-body"></div></li>
  <li><h3>Generate this page for the new lab</h3>
    <p>If the new lab continues this one, run this once in the new folder (use <code>python3</code> on a Mac):</p>
    <pre class="code panel"><code>python codemap.py --from ../%%PROJECT%%</code></pre>
    <p>For unrelated work, leave out <code>--from</code>. Either way it writes that lab's own <code>CODEMAP.html</code> and <code>codemap_history.jsonl</code>. After that, plain <code>python codemap.py</code> is all you need whenever the code changes.</p></li>
  <li><h3>Check for conflicts</h3>
    <p>Compare the new lab's wiring with <a href="#pins">Pins and peripherals</a>, read the <a href="#limits">Limitations</a> of what you copied, and clear anything under <a href="#check">Things to check</a>.</p></li>
</ol>

<h2 id="git">Git commands</h2>
<p>All the Git you need for this project. The whole team works in one shared repo. Replace anything in angle brackets with your own value.</p>
%%GIT%%

<h2 id="check">Things to check</h2>
<p>Automatic checks from reading the source. They can be wrong, and they don't replace compiler warnings or testing on the board. "Fix" means likely broken. "Look" means worth a second look.</p>
%%HEALTH%%

<h2 id="growth">Growth</h2>
<p>Each run with changes to the code or its comments adds a point.</p>
%%GROWTH%%

</div><nav class="rail" id="rail" aria-label="On this page" hidden></nav></div></main></div>
<div id="tip" role="tooltip"></div>
<div id="toast" role="status" aria-live="polite"></div>
<script id="data" type="application/json">%%DATA%%</script>
<script>
(function(){
  var DATA=JSON.parse(document.getElementById('data').textContent),NEXT=DATA.next,$=function(id){return document.getElementById(id);};
  var showAllModules=function(){};
  var COPY_ICON='<svg viewBox="0 0 24 24" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>',DONE_ICON='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';
  function copyNow(text){var t=document.createElement('textarea'),was=document.activeElement;t.value=text;t.style.position='fixed';t.style.opacity='0';document.body.appendChild(t);t.select();
    var ok=false;try{ok=document.execCommand('copy');}catch(e){}t.remove();if(was&&was.focus)was.focus();return ok;}
  function copyText(text,after){
    function fallback(){after(copyNow(text));}
    if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(text).then(function(){after(true);},fallback);else fallback();}
  var toastEl=document.getElementById('toast'),toastTimer=null;
  function showToast(near,ok,said){
    toastEl.innerHTML=ok?DONE_ICON+'<span></span>':'<span>Could not copy</span>';if(ok)toastEl.querySelector('span').textContent=said||'Copied';
    var r=near.getBoundingClientRect(),w=toastEl.offsetWidth,h=toastEl.offsetHeight;
    var top=r.top-h-8;if(top<8)top=r.bottom+8;
    toastEl.style.left=Math.max(8,Math.min(r.left+r.width/2-w/2,innerWidth-w-8))+'px';
    toastEl.style.top=top+'px';
    toastEl.classList.add('show');clearTimeout(toastTimer);
    toastTimer=setTimeout(function(){toastEl.classList.remove('show');},1300);}
  function copyButton(getText){var b=document.createElement('button');b.type='button';b.className='copy';b.innerHTML=COPY_ICON;b.setAttribute('aria-label','Copy');b.title='Copy';
    b.addEventListener('click',function(){copyText(getText(),function(ok){showToast(b,ok);if(!ok)return;b.innerHTML=DONE_ICON;b.classList.add('done');b.title='Copied';setTimeout(function(){b.innerHTML=COPY_ICON;b.classList.remove('done');b.title='Copy';},1500);});});return b;}
  function addCopy(pre){if(pre.parentElement.classList.contains('codewrap'))return;var w=document.createElement('div');w.className='codewrap';pre.parentNode.insertBefore(w,pre);w.appendChild(pre);w.appendChild(copyButton(function(){return pre.textContent;}));}

  // tooltips for the graph and charts
  var tip=$('tip'),timer=null,owner=null,lastHide=0;
  function place(t,x,y){tip.textContent=t;
    var w=tip.offsetWidth,h=tip.offsetHeight;
    tip.style.left=Math.max(8,Math.min(x+12,innerWidth-w-8))+'px';
    tip.style.top=Math.max(8,y-h-10)+'px';}
  function reveal_tip(instant){clearTimeout(timer);tip.classList.toggle('instant',instant);
    if(instant)tip.classList.add('show');else timer=setTimeout(function(){tip.classList.add('show');},250);}
  function hide_tip(){clearTimeout(timer);if(tip.classList.contains('show'))lastHide=Date.now();owner=null;tip.classList.remove('show');}
  document.addEventListener('mousemove',function(ev){
    var el=ev.target.closest&&ev.target.closest('[data-tip]');
    if(!el){if(owner)hide_tip();return;}
    place(el.getAttribute('data-tip'),ev.clientX,ev.clientY);
    if(el!==owner){owner=el;reveal_tip(tip.classList.contains('show')||Date.now()-lastHide<400);}});
  document.addEventListener('focusin',function(ev){
    var el=ev.target.closest&&ev.target.closest('[data-tip]');
    if(el){var r=el.getBoundingClientRect();place(el.getAttribute('data-tip'),r.left,r.top);owner=el;reveal_tip(true);}});
  document.addEventListener('focusout',hide_tip);

  // opening a link inside a closed section
  function reveal(hash){if(!hash||hash.length<2)return;var el=document.getElementById(hash.slice(1));if(!el)return;
    if(el.closest('.module[hidden]')||(el.closest('#api')&&document.querySelector('.module[hidden]')))showAllModules();
    for(var n=el;n;n=n.parentElement)if(n.tagName==='DETAILS')n.open=true;}
  document.addEventListener('click',function(ev){
    var a=ev.target.closest&&ev.target.closest('a[href^="#"]');if(!a)return;
    reveal(a.getAttribute('href'));side.classList.remove('open');menu.setAttribute('aria-expanded','false');});
  addEventListener('hashchange',function(){reveal(location.hash);});
  var side=$('side'),menu=$('menu');
  menu.addEventListener('click',function(){var o=side.classList.toggle('open');menu.setAttribute('aria-expanded',o);});
  reveal(location.hash);

  // module map
  var graph=document.querySelector('.graph');
  var readout=$('readout'),idle='Hover over a chip to trace its connections.';
  if(readout)readout.textContent=idle;
  function mark(m,said){if(!graph)return;graph.classList.toggle('focus',!!m);var near={};near[m]=1;
    graph.querySelectorAll('.edge').forEach(function(p){var hit=p.dataset.from===m||p.dataset.to===m;p.classList.toggle('on',hit);if(hit){near[p.dataset.from]=1;near[p.dataset.to]=1;}});
    graph.querySelectorAll('.node').forEach(function(n){n.classList.toggle('off',!!m&&!near[n.dataset.module]);});
    if(readout)readout.textContent=said||idle;}
  function go(m){location.hash='mod-'+m.replace(/\W/g,'-');}
  document.querySelectorAll('.node').forEach(function(n){var m=n.dataset.module;
    n.addEventListener('mouseenter',function(){mark(m,n.dataset.said);});n.addEventListener('mouseleave',function(){mark(null);});
    n.addEventListener('focus',function(){mark(m,n.dataset.said);});n.addEventListener('blur',function(){mark(null);});
    n.addEventListener('click',function(){go(m);});
    n.addEventListener('keydown',function(ev){if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();go(m);}});});

  // current section in the sidebar, and this module's functions in the right rail
  var rail=$('rail');
  function railItems(section){
    if(section.classList.contains('module'))return [].map.call(section.querySelectorAll(':scope > .fn-entry[id]'),function(it){return {id:it.id,text:it.querySelector('h4 code').textContent,code:true};});
    var found=[],add=function(h){if(h.closest('.module')||h.closest('.whatsnew'))return;if(!h.id)h.id='h-'+h.firstChild.textContent.trim().toLowerCase().replace(/\W+/g,'-');found.push({id:h.id,text:h.firstChild.textContent.trim()});};
    if(section.tagName==='SECTION')section.querySelectorAll('h3').forEach(add);
    else for(var n=section.nextElementSibling;n&&n.tagName!=='H2';n=n.nextElementSibling){if(n.tagName==='H3')add(n);else n.querySelectorAll('h3').forEach(add);}
    return found;}
  function fillRail(section){var items=railItems(section);
    rail.hidden=items.length<2;rail.innerHTML='';if(rail.hidden)return;
    var head=document.createElement('b');head.textContent='On this page';rail.appendChild(head);
    items.forEach(function(it){var a=document.createElement('a');a.href='#'+it.id;a.textContent=it.text;if(it.code)a.className='is-code';rail.appendChild(a);});spy();}
  function spy(){if(rail.hidden)return;var hit=null,line=Math.min(innerHeight*.3,200);
    rail.querySelectorAll('a').forEach(function(a){a.classList.remove('on');var t=document.getElementById(a.getAttribute('href').slice(1));if(t&&t.getBoundingClientRect().top<=line)hit=a;});
    if(hit)hit.classList.add('on');}
  var links={},pinned=null,pinY=null,current=null,waiting=false;
  document.querySelectorAll('.nav-group a').forEach(function(a){links[a.getAttribute('href').slice(1)]=a;});
  var marks=Object.keys(links).map(function(id){return document.getElementById(id);}).filter(Boolean);
  function setActive(id){if(id===current||!links[id])return;current=id;
    Object.keys(links).forEach(function(k){links[k].classList.remove('on');links[k].removeAttribute('aria-current');});
    var hit=links[id];hit.classList.add('on');hit.setAttribute('aria-current','true');
    var g=hit.closest('.nav-group').querySelector('b').textContent,crumb=$('crumb');crumb.innerHTML='';crumb.append(g+'  >  ');
    var c=document.createElement('b');c.textContent=hit.textContent;crumb.appendChild(c);
    side.classList.toggle('in-api',id==='api'||id.indexOf('mod-')===0);
    var box=side.getBoundingClientRect(),r=hit.getBoundingClientRect();     // keep it visible in a long sidebar
    if(r.top<box.top+8)side.scrollTop-=box.top+8-r.top;else{var edge=box.bottom-document.querySelector('.side-foot').offsetHeight-8;if(r.bottom>edge)side.scrollTop+=r.bottom-edge;}
    var section=document.getElementById(id);fillRail(section);}
  function fromScroll(){waiting=false;spy();
    if(pinned){if(pinY===null||Math.abs(scrollY-pinY)<4)return;pinned=null;}
    var line=Math.min(innerHeight*.3,200),found=null;
    marks.forEach(function(m){if(m.offsetParent!==null&&m.getBoundingClientRect().top<=line)found=m;});
    setActive((found||marks[0]).id);}
  // a jump can land anywhere, even on a short section near the end, so it stays selected until the page moves again
  function pin(id){if(!links[id])return false;pinned=id;pinY=null;setActive(id);setTimeout(function(){pinY=scrollY;},120);return true;}
  function jumped(){var id=location.hash.slice(1);if(!pin(id)){pinned=null;fromScroll();}}
  var toTop=$('to-top');toTop.hidden=scrollY<innerHeight;
  addEventListener('scroll',function(){if(!waiting){waiting=true;setTimeout(fromScroll,40);}toTop.hidden=scrollY<innerHeight;},{passive:true});
  addEventListener('resize',fromScroll);
  addEventListener('hashchange',jumped);
  document.querySelectorAll('a[href^="#"]').forEach(function(a){a.addEventListener('click',function(){var id=a.getAttribute('href').slice(1);if(!pin(id)){pinned=null;setTimeout(fromScroll,40);}});});
  if(location.hash)jumped();else fromScroll();

  // search
  var q=$('q'),results=$('results');
  var qClear=$('q-clear');
  function clearSearch(){q.value='';q.classList.remove('typed');results.innerHTML='';results.hidden=true;qClear.hidden=true;}
  qClear.addEventListener('click',function(){clearSearch();q.focus();});
  q.addEventListener('input',function(){var v=q.value.trim().toLowerCase();qClear.hidden=!q.value;q.classList.toggle('typed',!!q.value);results.innerHTML='';results.hidden=!v;if(!v)return;
    var hits=DATA.search.filter(function(s){return s.n.toLowerCase().indexOf(v)>=0;}).slice(0,8);
    if(!hits.length){var none=document.createElement('li');none.className='none';none.textContent='No matches';results.appendChild(none);return;}
    hits.forEach(function(h,i){var li=document.createElement('li'),a=document.createElement('a'),k=document.createElement('span');
      a.href=h.h;a.textContent=h.n;k.textContent=h.k;a.appendChild(k);if(i===0)a.className='first';li.appendChild(a);results.appendChild(li);});});
  q.addEventListener('keydown',function(ev){if(ev.key==='Enter'){var a=results.querySelector('a');if(a){a.click();location.hash=a.getAttribute('href').slice(1);clearSearch();}}
    if(ev.key==='Escape'){clearSearch();q.blur();}});
  addEventListener('keydown',function(ev){var k=ev.key==='k'&&(ev.ctrlKey||ev.metaKey);
    if(k||(ev.key==='/'&&document.activeElement!==q&&!ev.ctrlKey&&!ev.metaKey)){ev.preventDefault();side.classList.add('open');q.focus();}
    if(ev.key==='Escape'&&side.classList.contains('open')){side.classList.remove('open');menu.setAttribute('aria-expanded','false');}});

  // a turkey for anyone who types its name
  var leg=function(x){return '<g class="leg"><path d="M'+x+' 52V70m0 0h6m-6 0-3 1" fill="none" stroke="#d99a35" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></g>';};
  var TURKEY='<svg viewBox="0 0 64 72" aria-hidden="true">'+leg(26)+leg(33)
    +[[-92,'#a33f26','#e09a3e'],[-70,'#c2542d','#f2c879'],[-48,'#e09a3e','#a33f26'],[-26,'#a33f26','#e09a3e'],[-4,'#c2542d','#f2c879'],[18,'#e09a3e','#a33f26'],[40,'#a33f26','#e09a3e']].map(function(f){
      return '<g transform="rotate('+f[0]+' 24 42)"><ellipse cx="24" cy="20" rx="6.4" ry="17" fill="'+f[1]+'"/><ellipse cx="24" cy="9" rx="4.2" ry="5" fill="'+f[2]+'"/></g>';}).join('')
    +'<ellipse cx="30" cy="42" rx="15.5" ry="13.5" fill="#8a5230"/><ellipse cx="25" cy="42" rx="9.5" ry="7" transform="rotate(-14 25 42)" fill="#6c3d22"/>'
    +'<g class="head"><path d="M41 36 46 22" stroke="#8a5230" stroke-width="6" stroke-linecap="round"/><circle cx="47" cy="18" r="6" fill="#a86f47"/><circle cx="49" cy="16.5" r="1.9" fill="#fff8ee"/><circle cx="49.5" cy="16.5" r="1" fill="#1c1410"/><path d="M52.5 15.5l7.5 3-7.5 2.5z" fill="#e9a93a"/><path d="M51.5 20.5c2.6 2.6 2.6 6.5 0 9-2.6-2.5-2.6-6.4 0-9" fill="#c8322b"/></g></svg>';
  var TURKEY_STEP=.42,TURKEY_TIME=7,TURKEY_LEG=18/64;    // seconds per step, seconds to cross any screen, leg length as a share of its width
  function walkTurkey(){if(document.querySelector('.turkey'))return;var t=document.createElement('div');t.className='turkey';t.innerHTML=TURKEY;
    t.addEventListener('animationend',function(ev){if(ev.target===t)t.remove();});document.body.appendChild(t);
    if(matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    // bigger screens get longer strides, and the crossing speed always matches the stride so feet don't slide
    var w=t.offsetWidth,far=innerWidth+w*2.05,reach=2*TURKEY_LEG*w,angle=Math.asin(far/(TURKEY_TIME/TURKEY_STEP)/reach);
    angle=Math.min(40,Math.max(18,(angle||Math.PI)*180/Math.PI))*Math.PI/180;
    t.style.setProperty('--swing',angle+'rad');t.style.setProperty('--dip',25*(1-Math.cos(angle))+'%');
    t.style.animationDuration=far/(reach*Math.sin(angle))*TURKEY_STEP+'s';}
  q.addEventListener('input',function(){if(q.value.trim().toLowerCase()==='turkey'){clearSearch();q.blur();walkTurkey();}});
  var typed='';
  addEventListener('keydown',function(ev){if(ev.key==='Escape'){var t=document.querySelector('.turkey');if(t)t.remove();}
    if(ev.ctrlKey||ev.metaKey||ev.altKey||ev.key.length!==1||/INPUT|TEXTAREA/.test(ev.target.tagName))return;
    typed=(typed+ev.key.toLowerCase()).slice(-6);if(typed==='turkey'){typed='';walkTurkey();}});

  // theme
  var themeBtns=document.querySelectorAll('[data-set-theme]');
  function showTheme(t){themeBtns.forEach(function(b){b.setAttribute('aria-pressed',b.dataset.setTheme===t);});}
  themeBtns.forEach(function(b){b.addEventListener('click',function(){var t=b.dataset.setTheme,r=document.documentElement;
    if(t==='system')r.removeAttribute('data-theme');else r.setAttribute('data-theme',t);
    showTheme(t);try{localStorage.setItem('codemap-theme',t);}catch(e){}});});
  showTheme(document.documentElement.getAttribute('data-theme')||'system');

  // next-lab builder
  var picker=$('picker'),names=Object.keys(DATA.modules);
  names.forEach(function(m){var mod=DATA.modules[m],l=document.createElement('label'),c=document.createElement('input'),t=document.createElement('span'),b=document.createElement('b'),s=document.createElement('small');
    c.type='checkbox';c.id='pick-'+m.replace(/\W/g,'-');c.checked=true;c.dataset.module=m;b.textContent=m;s.textContent=mod.purpose||'';
    t.appendChild(b);t.appendChild(s);t.style.minWidth='0';l.htmlFor=c.id;l.id='label-'+c.id;l.appendChild(c);l.appendChild(t);picker.appendChild(l);c.addEventListener('change',build);});
  function chosen(){return names.filter(function(m){return document.getElementById('pick-'+m.replace(/\W/g,'-')).checked;});}
  function paint(lines){return lines.map(function(l){var t=l.replace(/&/g,'&amp;').replace(/</g,'&lt;');
    if(/^\s*\/\//.test(l))return '<span class="c">'+t+'</span>';
    if(/^#/.test(l))return '<span class="t">'+t+'</span>';
    return t.replace(/(\/\/.*)$/,'<span class="c">$1</span>');}).join('\n');}
  function build(){
    var direct=chosen(),all={},auto={};
    direct.forEach(function(m){all[m]=1;});
    direct.forEach(function(m){DATA.modules[m].requires.forEach(function(r){if(DATA.modules[r]){all[r]=1;if(direct.indexOf(r)<0)auto[r]=m;}});});
    names.forEach(function(m){var id='pick-'+m.replace(/\W/g,'-'),l=document.getElementById('label-'+id),s=l.querySelector('small');
      document.getElementById(id).indeterminate=!!auto[m];l.classList.toggle('auto',!!auto[m]);s.textContent=auto[m]?'Added because '+auto[m]+' needs it':(DATA.modules[m].purpose||'');});
    var list=Object.keys(all),files=[],device=false;
    list.forEach(function(m){files=files.concat(DATA.modules[m].files);device=device||DATA.modules[m].device;});
    if(device&&DATA.device)files.push(DATA.device);
    files.push('codemap.py');
    var fl=$('filelist');fl.innerHTML='';files.forEach(function(f){var li=document.createElement('li');li.textContent=f;fl.appendChild(li);});
    var warn=$('clock-warn');warn.hidden=!DATA.clock||!!all[DATA.clock];
    if(!warn.hidden)warn.textContent='You removed '+DATA.clock+'. Timing in other modules may depend on the clock it sets, so keep it unless you set the clock another way.';

    var calls=DATA.order.filter(function(o){return o.noargs?all[o.module]:direct.indexOf(o.module)>=0;}),inc={};
    direct.forEach(function(m){inc[m]=1;});calls.forEach(function(o){if(o.noargs)inc[o.module]=1;});
    var setup=DATA.setup.filter(function(o){return all[o.module];}),carried={};setup.forEach(function(o){carried[o.name]=1;inc[o.module]=1;});
    var out=['// main.c for '+NEXT+', generated from '+DATA.project+"'s code map",'#include <stdint.h>','#include <stdbool.h>'];
    list.forEach(function(m){if(inc[m]&&DATA.modules[m].header)out.push('#include "'+DATA.modules[m].header+'"');});
    out.push('','int main(void)','{');
    calls.forEach(function(o){if(!carried[o.name])out.push(o.noargs?'    '+o.name+'();':'    // '+o.name+'() takes a config. See its reference in '+DATA.project+"'s code map.");});
    if(setup.length){out.push('','    // TODO: '+DATA.project+"'s main also ran these at startup. Carry over what this lab needs, with their defines and variables.");
      setup.forEach(function(o){out.push('    //   '+o.text+';  ('+o.where+')');});}
    out.push('','    while (true)','    {','        // this lab\'s logic goes here','    }','}');
    $('skeleton').innerHTML=paint(out);

    var handlers=[],seen={};list.forEach(function(m){DATA.modules[m].handlers.forEach(function(h){if(!seen[h.name]){seen[h.name]=1;handlers.push(h);}});});
    var body=$('irq-body');body.innerHTML='';
    if(!handlers.length){var p=document.createElement('p');p.textContent='Nothing you picked uses interrupts, so skip this step.';body.appendChild(p);return;}
    var intro=document.createElement('p');intro.textContent='Open the startup file CCS generated and make these edits, or the interrupt goes to the default handler and your code never sees it.';body.appendChild(intro);
    var lines=['// in the "To be added by user" section'];handlers.forEach(function(h){lines.push('extern void '+h.name+'(void);');});
    lines.push('','// in the vector table, replacing IntDefaultHandler on each line below');
    handlers.forEach(function(h){lines.push(('    '+h.name+',').padEnd(44)+'// '+(h.label||'on the line for this interrupt'));});
    var pre=document.createElement('pre');pre.className='code panel';var code=document.createElement('code');code.innerHTML=paint(lines);pre.appendChild(code);body.appendChild(pre);addCopy(pre);
    var how=document.createElement('p');how.className='note';how.textContent='This list covers functions registered as callbacks, functions in the startup file, and functions that look like an interrupt handler (named with ISR or Handler at the end, or clearing an interrupt flag with no caller). Add any others yourself.';body.appendChild(how);
  }
  build();

  // copy buttons on every code block and example
  document.querySelectorAll('pre.code').forEach(addCopy);
  document.querySelectorAll('.inline-code').forEach(function(el){
    var b=copyButton(function(){return el.textContent;});b.classList.add('inline-copy');el.parentNode.insertBefore(b,el.nextSibling);});
  var pageBtn=$('copy-page');
  function pageText(){var y=scrollY,root=document.documentElement,shut=[].filter.call(document.querySelectorAll('.doc details'),function(d){return !d.open;}),hid=modules.filter(function(m){return m.hidden;});
    shut.forEach(function(d){d.open=true;});hid.forEach(function(m){m.hidden=false;});root.classList.add('copying');
    var text=document.querySelector('.doc').innerText;
    root.classList.remove('copying');shut.forEach(function(d){d.open=false;});hid.forEach(function(m){m.hidden=true;});scrollTo(0,y);return text;}
  pageBtn.addEventListener('click',function(){copyText(pageText(),function(ok){showToast(pageBtn,ok);});});
  document.querySelectorAll('[data-ai]').forEach(function(a){a.addEventListener('click',function(){var text=DATA.onboard+pageText()+DATA.source,said='Copied. Paste it into '+a.dataset.ai+'.';
    if(copyNow(text))showToast(a,true,said);else copyText(text,function(ok){showToast(a,ok,said);});});});

  // program flow
  function setAll(open){document.querySelectorAll('#flow-tree details').forEach(function(d){d.open=open;});}
  $('expand-all').addEventListener('click',function(){setAll(true);});
  $('collapse-all').addEventListener('click',function(){setAll(false);});

  // show one module at a time in the API reference
  var show=$('api-show'),modules=[].slice.call(document.querySelectorAll('#api-list .module'));
  function filter(name){modules.forEach(function(m){m.hidden=name!=='all'&&m.id!==name;});show.value=name;}
  showAllModules=function(){filter('all');};
  [['all','All modules']].concat(modules.map(function(m){return [m.id,m.querySelector('h3').textContent];})).forEach(function(item){
    var o=document.createElement('option');o.value=item[0];o.textContent=item[1];show.appendChild(o);});
  show.addEventListener('change',function(){filter(show.value);});
  filter('all');

  // link icons on headings
  document.querySelectorAll('h2[id], .module[id] > h3, .fn-entry[id] > h4').forEach(function(h){
    var id=h.id||h.parentElement.id,a=document.createElement('a');a.className='anchor';a.href='#'+id;a.setAttribute('aria-label','Link to this section');h.appendChild(a);});
  reveal(location.hash);
})();
</script></body></html>
"""


def lab_title(name):
    text = readable_name(name)
    return text[:1].upper() + text[1:]


def build_page(p, history):
    problems, notes = health_checks(p)
    lines = sum(p.module_lines(m) for m in p.modules)
    public = sum(1 for f in p.funcs if p.public_in_header(f) and f.name != "main")
    cells = [(len(p.modules), "modules"), (public, "public functions"), (len(p.funcs), "functions in all"), (lines, "lines of code")]
    stats = '<p class="stats">' + "".join(f"<span><b>{v}</b> {k}</span>" for v, k in cells) + "</p>"
    alert = ""
    if problems:
        word = "problem" if len(problems) == 1 else "problems"
        alert = f'<div class="alert"><span class="badge">Fix</span><span>{len(problems)} likely {word} found. <a href="#check">See what to check</a>.</span></div>'
    nav_modules = "".join(f'<a class="sub" href="#{anchor(m)}">{e(m)}</a>' for m in module_order(p))
    commands = commands_section(p)
    data = next_lab_data(p)
    data["search"] = search_index(p)
    next_name = next_lab_name(p.name)
    next_title = readable_name(next_name) if next_name else "the next project"
    next_place = f"your new <code>{e(next_name)}</code> folder" if next_name else "your new project folder"
    part = f" for the {e(p.device.stem.upper())}" if p.device else ""
    step_project = (f"In CCS, create an empty project{part} in {next_place}. "
                    "CCS generates the startup file and linker script, so don't copy those from another lab.")
    waiter = next((f for f in sorted(p.funcs, key=lambda f: (not poll_loop(f.body), f.name)) if f.blocks), None)
    block_example = f"<code>{e(waiter.name)}()</code> is one here. " if waiter else ""
    filled = {
        "TITLE": e(lab_title(p.name)),
        "PROJECT": e(p.name),
        "NEXT_TITLE": e(next_title),
        "NEXT_PLACE": next_place,
        "WHEN": e(datetime.fromisoformat(history[-1]["when"]).strftime("%b %d, %Y at %H:%M")),
        "STATS": stats,
        "ALERT": alert,
        "STEP_PROJECT": step_project,
        "GIT": git_section(),
        "BLOCK_EXAMPLE": block_example,
        "NAV_COMMANDS": '<a href="#commands">Terminal commands</a>' if commands else "",
        "NAV_MODULES": nav_modules,
        "NAV_PROBLEMS": f'<span class="nav-count">{len(problems)}</span>' if problems else "",
        "GRAPH": module_graph(p),
        "TREE": program_flow(p),
        "INTERRUPTS": interrupt_section(p),
        "COMMANDS": commands,
        "API": api_section(p),
        "PINS": pins_section(p),
        "LIMITS": limitations_section(p),
        "HEALTH": health_section(problems, notes),
        "GROWTH": growth_section(history),
        "WHATS_NEW": whats_new(p, history),
    }
    page = PAGE
    for key, value in filled.items():
        page = page.replace(f"%%{key}%%", value)
    data["onboard"] = onboard_prompt(lab_title(p.name), data.get("device"))
    data["source"] = source_text(p)
    page = page.replace("%%FONTS%%", FONT_CSS)
    page = page.replace("%%DATA%%", json.dumps(data).replace("</", "<\\/"))
    return page, problems, notes


def main():
    parser = argparse.ArgumentParser(description="Build a visual guide to a C lab project.")
    parser.add_argument("folder", nargs="?", default=Path(__file__).resolve().parent,
                        help="folder to map (default: the folder this script is in)")
    parser.add_argument("--from", dest="from_folder", metavar="FOLDER",
                        help="earlier lab whose growth history this one continues (only needed once)")
    parser.add_argument("--unlink", action="store_true", help="remove this lab's link and the history it brought in")
    parser.add_argument("--rename", metavar="NAME", help="change the project's name on its page and history")
    args = parser.parse_args()
    if args.from_folder and args.unlink:
        sys.exit("use --from or --unlink, not both")

    folder = Path(args.folder).resolve()
    if not folder.is_dir():
        sys.exit(f"folder not found: {folder}")
    if args.rename is not None:
        rename_project(folder, args.rename)
    project = Project(folder)
    if not project.sources:
        sys.exit(f"no .c or .h files found in {folder}")
    conflicted = [s.name for s in project.sources if re.search(r"^<{7} ", s.raw, re.M)]
    if conflicted:
        sys.exit("Finish the merge conflict in " + ", ".join(conflicted) + " first, then run this again. Nothing was changed.")

    history = update_history(project, args.from_folder, args.unlink)
    if not args.from_folder and not args.unlink and len(history) == 1:
        print("To continue another lab's growth history, run with --from <folder>.")
    page, problems, notes = build_page(project, history)
    output = folder / OUTPUT_NAME
    output.write_text(page, encoding="utf-8")
    print(f"{project.name}: {len(project.modules)} modules, {len(project.funcs)} functions, "
          f"{len(problems)} likely problems, {len(notes)} notes")
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
