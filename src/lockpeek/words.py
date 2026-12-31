"""Cut SQL text into words and statements."""
import re
from dataclasses import dataclass

TOKEN = re.compile(r"""
  (?P<space>\s+|--[^\n]*)
 |(?P<note>/\*)
 |(?P<text>[eEbBxXnN]?'(?:[^'\\]|''|\\.)*'|[uU]&'(?:[^']|'')*')
 |(?P<name>(?:[uU]&)?"(?:[^"]|"")*")
 |(?P<dollar>\$(?:[A-Za-z_\x80-\uffff][\w\x80-\uffff]*)?\$)
 |(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)
 |(?P<word>[A-Za-z_\x80-\uffff][\w$\x80-\uffff]*)
 |(?P<sign>::|:=|[-+*/<>=~!@\#%^&|`?]+|.)
""", re.X | re.S)
PLAIN = re.compile(r"'(?:[^']|'')*'")  # without an E in front, a backslash is an ordinary character


@dataclass
class Word:
    kind: str  # word, name, text, number, sign
    text: str  # as written; words in lower case, names without their quotes
    at: int

    def __eq__(self, other):
        return self.text == other and self.kind in ("word", "sign", "number") if isinstance(other, str) else self is other

    __hash__ = object.__hash__


@dataclass
class Statement:
    text: str
    line: int
    words: list


def cut(sql):
    """All words of the text. Comments and spaces are dropped."""
    out, i = [], 0
    while i < len(sql):
        m = TOKEN.match(sql, i)
        kind, s, start = m.lastgroup, m.group(), i
        if kind == "text" and s[0] == "'":
            m = PLAIN.match(sql, i)
            s = m.group() if m else sql[i:]
        i += len(s)
        if kind == "note":
            deep = 1
            while deep and i < len(sql):
                n = re.compile(r"/\*|\*/").search(sql, i)
                if not n:
                    i = len(sql)
                    break
                deep += 1 if n.group() == "/*" else -1
                i = n.end()
        elif kind == "dollar":
            end = sql.find(s, i)
            i = len(sql) if end < 0 else end + len(s)
            out.append(Word("text", sql[start:i], start))
        elif kind == "sign" and s == "'":
            i = len(sql)  # a string that never ends
            out.append(Word("text", sql[start:], start))
        elif kind == "sign" and "--" in s or kind == "sign" and "/*" in s:
            keep = re.split(r"--|/\*", s)[0]
            if keep:
                out.append(Word("sign", keep, start))
            i = start + len(keep)
        elif kind == "name":
            out.append(Word("name", s[s.index('"') + 1:-1].replace('""', '"'), start))
        elif kind != "space":
            out.append(Word(kind, s.lower() if kind == "word" else s, start))
    return out


def statements(sql):
    """Cut at each semicolon that ends a statement."""
    out, cur, deep, body = [], [], 0, 0
    lines, done = 1, 0

    def close(end):
        nonlocal cur, lines, done
        if cur:
            lines += sql.count("\n", done, cur[0].at)
            done = cur[0].at
            out.append(Statement(sql[cur[0].at:end].rstrip(), lines, cur))
        cur = []

    for w in cut(sql):
        if w == ";" and deep <= 0 and not body:
            close(w.at)
            deep = 0
            continue
        cur.append(w)
        if w == "(":
            deep += 1
        elif w == ")":
            deep -= 1
        elif w == "atomic" and len(cur) > 1 and cur[-2] == "begin":
            body = 1
        elif body and w == "case":
            body += 1
        elif body and w == "end":
            body -= 1
    close(len(sql))
    return out
