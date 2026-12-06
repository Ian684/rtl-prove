"""Verilog RTL parser and Bit-Blaster lowering into Circuit AIG."""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass

from .sat import FALSE_LIT, TRUE_LIT, Circuit, int_to_vec, pad_vec

_MOD_RE = re.compile(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)\b(.*?)\bendmodule\b", re.DOTALL)
_PARAM_RE = re.compile(
    r"\b(parameter|localparam)\b(?:\s+(?:integer|int|signed|logic|reg|bit))?(?:\s*\[[^\]]+\])?\s*([^;]+);"
)
_PARAM_KV_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^,;)]+)")
_ANSI_PORT_RE = re.compile(
    r"^(input|output|inout)\s+(?:(?:wire|reg|logic)\s+)?(?:signed\s+)?(\[[^\]]+\])?\s*(.+)$",
    re.DOTALL,
)
_BODY_PORT_RE = re.compile(
    r"\b(input|output|inout)\s+(?:(?:wire|reg|logic)\s+)?(?:signed\s+)?(\[[^\]]+\])?\s*([^;]+);"
)
_SIG_DECL_RE = re.compile(r"\b(wire|reg|logic)\s+(?:signed\s+)?(\[[^\]]+\])?\s*([^;]+);")
_ALWAYS_HEAD_RE = re.compile(
    r"\b(always_ff|always_comb|always)\b(?:\s*@\s*(\*|\((?:[^()]+|\([^()]*\))*\)))?"
)
_WORD_RE = re.compile(r"\b(begin|end|casez|casex|case|endcase)\b")
_ASSIGN_STMT_RE = re.compile(r"\bassign\s+([A-Za-z_][A-Za-z0-9_]*(?:\s*\[[^\]]+\])?)\s*=\s*([^;]+);")
_V_LIT_RE = re.compile(r"\b(\d+)?'([sS]?[bBoOdDhH])([0-9a-fA-FxXzZ_]+)\b")


class CompileError(ValueError):
    """Raised when Verilog RTL cannot be parsed or bit-blasted."""


@dataclass(frozen=True)
class PortInfo:
    name: str
    direction: str
    width: int


@dataclass(frozen=True)
class AlwaysDesc:
    kind: str  # "comb" | "seq"
    clock: str
    body: str


@dataclass(frozen=True)
class CompiledModule:
    name: str
    params: dict[str, int]
    ports: tuple[PortInfo, ...]
    signal_widths: dict[str, int]
    assigns: tuple[tuple[str, str], ...]
    always_blocks: tuple[AlwaysDesc, ...]
    assertions: tuple[str, ...]

    @property
    def inputs(self) -> tuple[PortInfo, ...]:
        return tuple(p for p in self.ports if p.direction == "input")

    @property
    def outputs(self) -> tuple[PortInfo, ...]:
        return tuple(p for p in self.ports if p.direction == "output")


def _strip_comments_and_extract_asserts(source: str) -> tuple[str, list[str]]:
    asserts: list[str] = []
    for raw in source.splitlines():
        m = re.search(r"//\s*rtl-prove:\s*assert\s+(.+)$", raw, re.IGNORECASE)
        if m:
            asserts.append(m.group(1).strip())

    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
        elif ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (source[i] == "*" and i + 1 < n and source[i + 1] == "/"):
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            if i + 1 < n:
                out.append("  ")
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out), asserts


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    dp = db = dc = 0
    for ch in text:
        if ch == "(":
            dp += 1
        elif ch == ")":
            dp = max(0, dp - 1)
        elif ch == "[":
            db += 1
        elif ch == "]":
            db = max(0, db - 1)
        elif ch == "{":
            dc += 1
        elif ch == "}":
            dc = max(0, dc - 1)
        if ch == sep and dp == 0 and db == 0 and dc == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _eval_const_int(expr: str, params: dict[str, int]) -> int:
    txt = expr.strip()
    txt = txt.replace("$clog2", "__clog2__")
    txt = _V_LIT_RE.sub(
        lambda m: str(
            int(
                m.group(3).replace("_", ""),
                {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(2)[-1].lower()],
            )
        ),
        txt,
    )
    txt = txt.replace("/", "//")
    tree = ast.parse(txt, mode="eval")

    def _ev(node: ast.AST) -> int:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return int(node.value)
        if isinstance(node, ast.Name) and node.id in params:
            return int(params[node.id])
        if isinstance(node, ast.BinOp):
            l, r = _ev(node.left), _ev(node.right)
            ops = {
                ast.Add: l + r,
                ast.Sub: l - r,
                ast.Mult: l * r,
                ast.FloorDiv: l // r if r else 0,
                ast.LShift: l << r,
                ast.RShift: l >> r,
            }
            if type(node.op) in ops:
                return int(ops[type(node.op)])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -_ev(node.operand)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "__clog2__":
            v = _ev(node.args[0])
            return 0 if v <= 1 else math.ceil(math.log2(v))
        raise CompileError(f"Cannot evaluate constant expression: {expr!r}")

    return _ev(tree)


def _eval_range(rng: str | None, params: dict[str, int]) -> int:
    if not rng:
        return 1
    inner = rng.strip()[1:-1].strip()
    msb_s, lsb_s = inner.split(":", 1)
    return abs(_eval_const_int(msb_s, params) - _eval_const_int(lsb_s, params)) + 1


def _extract_balanced(text: str, open_idx: int) -> tuple[str, int]:
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i], i + 1
        i += 1
    return text[open_idx + 1 :], n


def _find_stmt_end(text: str, pos: int) -> int:
    n = len(text)
    while pos < n and text[pos].isspace():
        pos += 1
    if text.startswith("begin", pos) and (pos + 5 == n or not text[pos + 5].isalnum()):
        depth = 0
        for m in _WORD_RE.finditer(text, pos):
            tok = m.group(1)
            if tok == "begin":
                depth += 1
            elif tok == "end":
                depth -= 1
                if depth == 0:
                    return m.end()
        return n
    i = pos
    while i < n:
        if text[i] == ";":
            return i + 1
        i += 1
    return n


def parse_rtl_module(source: str, param_overrides: dict[str, int] | None = None) -> CompiledModule:
    """Parse a single Verilog module into a CompiledModule specification."""
    clean, asserts = _strip_comments_and_extract_asserts(source)
    m = _MOD_RE.search(clean)
    if not m:
        raise CompileError("No Verilog module found")
    mod_name = m.group(1)
    rest = m.group(2)

    pos = 0
    while pos < len(rest) and rest[pos].isspace():
        pos += 1

    params: dict[str, int] = dict(param_overrides or {})
    if pos < len(rest) and rest[pos] == "#":
        pos += 1
        while pos < len(rest) and rest[pos].isspace():
            pos += 1
        if pos < len(rest) and rest[pos] == "(":
            p_inner, pos = _extract_balanced(rest, pos)
            for item in _split_top_level(p_inner, ","):
                mk = _PARAM_KV_RE.search(item)
                if mk and mk.group(1) not in params:
                    params[mk.group(1)] = _eval_const_int(mk.group(2), params)

    while pos < len(rest) and rest[pos].isspace():
        pos += 1

    raw_ports: list[tuple[str, str, str | None]] = []
    if pos < len(rest) and rest[pos] == "(":
        port_inner, pos = _extract_balanced(rest, pos)
        last_dir = ""
        last_rng: str | None = None
        for entry in _split_top_level(port_inner, ","):
            norm = " ".join(entry.split())
            ma = _ANSI_PORT_RE.match(norm)
            if ma:
                last_dir, last_rng = ma.group(1), ma.group(2)
                for pn in ma.group(3).split(","):
                    if pn.strip():
                        raw_ports.append((pn.strip(), last_dir, last_rng))
            elif last_dir and norm:
                raw_ports.append((norm.strip(), last_dir, last_rng))

    semi = rest.find(";", pos)
    body = rest[semi + 1 :] if semi != -1 else rest[pos:]

    for pm in _PARAM_RE.finditer(body):
        for kv in _PARAM_KV_RE.finditer(pm.group(2)):
            if kv.group(1) not in params:
                params[kv.group(1)] = _eval_const_int(kv.group(2), params)

    if not raw_ports:
        for bm in _BODY_PORT_RE.finditer(body):
            for pn in bm.group(3).split(","):
                if pn.strip():
                    raw_ports.append((pn.strip(), bm.group(1), bm.group(2)))

    ports = tuple(PortInfo(pn, pd, _eval_range(pr, params)) for pn, pd, pr in raw_ports)
    sig_widths: dict[str, int] = {p.name: p.width for p in ports}
    for sm in _SIG_DECL_RE.finditer(body):
        w = _eval_range(sm.group(2), params)
        for sn in sm.group(3).split(","):
            clean_sn = sn.split("=", 1)[0].strip()
            if clean_sn:
                sig_widths.setdefault(clean_sn, w)

    assigns = tuple((am.group(1).strip(), am.group(2).strip()) for am in _ASSIGN_STMT_RE.finditer(body))

    always_blocks: list[AlwaysDesc] = []
    apos = 0
    while True:
        am = _ALWAYS_HEAD_RE.search(body, apos)
        if not am:
            break
        kw = am.group(1)
        sens = am.group(2) or ""
        bstart = am.end()
        while bstart < len(body) and body[bstart].isspace():
            bstart += 1
        bend = _find_stmt_end(body, bstart)
        btxt = body[bstart:bend]
        m_clk = re.search(r"\b(?:posedge|negedge)\s+([A-Za-z_][A-Za-z0-9_]*)", sens)
        if kw == "always_ff" or m_clk:
            clk = m_clk.group(1) if m_clk else "clk"
            always_blocks.append(AlwaysDesc("seq", clk, btxt))
        else:
            always_blocks.append(AlwaysDesc("comb", "", btxt))
        apos = bend

    return CompiledModule(
        name=mod_name,
        params=params,
        ports=ports,
        signal_widths=sig_widths,
        assigns=assigns,
        always_blocks=tuple(always_blocks),
        assertions=tuple(asserts),
    )


def _rewrite_verilog_expr(expr: str) -> str:
    """Rewrite Verilog expression syntax into Python AST-compatible calls."""
    txt = expr.strip()

    # 1. Replace Verilog literals 8'hFF -> __vlit__(8, 255)
    def _lit_sub(m: re.Match[str]) -> str:
        w = int(m.group(1)) if m.group(1) else 32
        base = {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(2)[-1].lower()]
        digits = m.group(3).replace("_", "")
        val = 0 if any(c in digits.lower() for c in ("x", "z")) else int(digits, base)
        return f"__vlit__({w},{val})"

    txt = _V_LIT_RE.sub(_lit_sub, txt)

    # 2. Rewrite replications {N{inner}} and concatenations {a, b}
    def _rewrite_braces(s: str) -> str:
        while "{" in s:
            start = s.rfind("{")
            end = s.find("}", start)
            if end == -1:
                break
            inner = s[start + 1 : end]
            # Check if preceded by another '{' for replication: {count{inner}}
            if start > 0 and s[start - 1] != "{" and "," not in inner and "{" not in inner:
                # Could be `{N{...}}` already handled or single `{a}`
                repl = f"__concat__({inner})"
                s = s[:start] + repl + s[end + 1 :]
                continue
            # Check replication pattern where inner is just one element inside {count __concat__(...)}
            m_rep_inner = re.match(r"^\s*([^,]+?)\s*__concat__\((.+)\)\s*$", inner)
            if m_rep_inner:
                repl = f"__repl__({m_rep_inner.group(1).strip()},{m_rep_inner.group(2).strip()})"
            else:
                repl = f"__concat__({inner})"
            s = s[:start] + repl + s[end + 1 :]
        return s

    txt = _rewrite_braces(txt)

    # 3. Rewrite ternary `c ? a : b` inside any (...) groups and at top level
    def _rewrite_ternary(s: str) -> str:
        # First recursively process parenthesized sub-expressions
        out_chars: list[str] = []
        i = 0
        n_s = len(s)
        while i < n_s:
            if s[i] == "(":
                inner, next_i = _extract_balanced(s, i)
                out_chars.append("(" + _rewrite_ternary(inner) + ")")
                i = next_i
            else:
                out_chars.append(s[i])
                i += 1
        s = "".join(out_chars)

        dp = db = 0
        q_pos = -1
        for idx, ch in enumerate(s):
            if ch == "(":
                dp += 1
            elif ch == ")":
                dp = max(0, dp - 1)
            elif ch == "[":
                db += 1
            elif ch == "]":
                db = max(0, db - 1)
            elif ch == "?" and dp == 0 and db == 0:
                q_pos = idx
                break
        if q_pos == -1:
            return s
        # Find matching ':' at depth 0
        dp = db = q_depth = 0
        c_pos = -1
        for idx in range(q_pos, len(s)):
            ch = s[idx]
            if ch == "(":
                dp += 1
            elif ch == ")":
                dp = max(0, dp - 1)
            elif ch == "[":
                db += 1
            elif ch == "]":
                db = max(0, db - 1)
            elif dp == 0 and db == 0:
                if ch == "?":
                    q_depth += 1
                elif ch == ":":
                    q_depth -= 1
                    if q_depth == 0:
                        c_pos = idx
                        break
        if c_pos == -1:
            return s
        cond_p = _rewrite_ternary(s[:q_pos].strip())
        t_p = _rewrite_ternary(s[q_pos + 1 : c_pos].strip())
        f_p = _rewrite_ternary(s[c_pos + 1 :].strip())
        return f"__mux__({cond_p},{t_p},{f_p})"

    txt = _rewrite_ternary(txt)

    # 4. Unary reduction ops &a, |a, ^a when unary (after start/op/paren/comma)
    txt = re.sub(r"(^|[(,?:=<>!+\-*/&|^~])\s*&(?=[A-Za-z_(])", r"\1 __red_and__ ", txt)
    txt = re.sub(r"(^|[(,?:=<>!+\-*/&|^~])\s*\|(?=[A-Za-z_(])", r"\1 __red_or__ ", txt)
    txt = re.sub(r"(^|[(,?:=<>!+\-*/&|^~])\s*\^(?=[A-Za-z_(])", r"\1 __red_xor__ ", txt)
    txt = re.sub(r"__red_(and|or|xor)__\s+([A-Za-z_][A-Za-z0-9_]*)", r"__red_\1__(\2)", txt)

    # 5. Logical ops -> Python calls/ops
    txt = txt.replace("&&", " and ").replace("||", " or ")
    txt = re.sub(r"!(?!=)", " not ", txt)
    txt = txt.replace("~&", "__nand__")
    return txt.strip()


def compile_expr(
    expr: str,
    env: dict[str, list[int]],
    params: dict[str, int],
    circ: Circuit,
    target_width: int | None = None,
) -> list[int]:
    """Bit-blast a Verilog expression into a list of AIG literals (LSB-first)."""
    rewritten = _rewrite_verilog_expr(expr)
    try:
        tree = ast.parse(rewritten, mode="eval")
    except SyntaxError as exc:
        raise CompileError(f"Unsupported Verilog expression {expr!r}: {exc}") from exc

    def _c(node: ast.AST) -> list[int]:
        if isinstance(node, ast.Expression):
            return _c(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            w = target_width or 32
            return int_to_vec(int(node.value), w)
        if isinstance(node, ast.Name):
            if node.id in env:
                return list(env[node.id])
            if node.id in params:
                return int_to_vec(params[node.id], target_width or 32)
            raise CompileError(f"Unknown signal or parameter {node.id!r} in {expr!r}")
        if isinstance(node, ast.Subscript):
            base = _c(node.value)
            sl = node.slice
            if isinstance(sl, ast.Slice):
                msb = _eval_const_int(ast.unparse(sl.lower), params) if sl.lower is not None else len(base) - 1
                lsb = _eval_const_int(ast.unparse(sl.upper), params) if sl.upper is not None else 0
                lo, hi = min(msb, lsb), max(msb, lsb)
                return [base[i] if i < len(base) else FALSE_LIT for i in range(lo, hi + 1)]
            idx = _eval_const_int(ast.unparse(sl), params)
            return [base[idx] if 0 <= idx < len(base) else FALSE_LIT]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = node.func.id
            if fn == "__vlit__":
                w = int(ast.literal_eval(node.args[0]))
                val = int(ast.literal_eval(node.args[1]))
                return int_to_vec(val, w)
            if fn == "__concat__":
                # Verilog {msb_part, lsb_part} -> LSB-first reverses argument order
                out: list[int] = []
                for arg in reversed(node.args):
                    out.extend(_c(arg))
                return out
            if fn == "__repl__":
                cnt = _eval_const_int(ast.unparse(node.args[0]), params)
                inner = _c(node.args[1])
                return inner * max(0, cnt)
            if fn == "__mux__":
                sel = circ.or_reduce(_c(node.args[0]))
                return circ.mux_vec(sel, _c(node.args[1]), _c(node.args[2]))
            if fn == "__red_and__":
                return [circ.and_reduce(_c(node.args[0]))]
            if fn == "__red_or__":
                return [circ.or_reduce(_c(node.args[0]))]
            if fn == "__red_xor__":
                return [circ.xor_reduce(_c(node.args[0]))]
        if isinstance(node, ast.UnaryOp):
            opv = _c(node.operand)
            if isinstance(node.op, ast.Invert):
                return [-b for b in opv]
            if isinstance(node.op, ast.Not):
                return [-circ.or_reduce(opv)]
            if isinstance(node.op, ast.USub):
                return circ.add_vec([FALSE_LIT] * len(opv), opv, sub=True)
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                acc = TRUE_LIT
                for v in node.values:
                    acc = circ.and_gate(acc, circ.or_reduce(_c(v)))
                return [acc]
            if isinstance(node.op, ast.Or):
                acc = FALSE_LIT
                for v in node.values:
                    acc = circ.or_gate(acc, circ.or_reduce(_c(v)))
                return [acc]
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            lv = _c(node.left)
            rv = _c(node.comparators[0])
            op = node.ops[0]
            if isinstance(op, ast.Eq):
                return [circ.eq_vec(lv, rv)]
            if isinstance(op, ast.NotEq):
                return [-circ.eq_vec(lv, rv)]
            if isinstance(op, ast.Lt):
                return [circ.lt_vec(lv, rv)]
            if isinstance(op, ast.Gt):
                return [circ.lt_vec(rv, lv)]
            if isinstance(op, ast.LtE):
                return [-circ.lt_vec(rv, lv)]
            if isinstance(op, ast.GtE):
                return [-circ.lt_vec(lv, rv)]
        if isinstance(node, ast.BinOp):
            lv = _c(node.left)
            rv = _c(node.right)
            w = max(len(lv), len(rv), target_width or 0)
            if isinstance(node.op, ast.Add):
                return circ.add_vec(pad_vec(lv, w), pad_vec(rv, w), sub=False)
            if isinstance(node.op, ast.Sub):
                return circ.add_vec(pad_vec(lv, w), pad_vec(rv, w), sub=True)
            if isinstance(node.op, ast.BitAnd):
                return [circ.and_gate(a, b) for a, b in zip(pad_vec(lv, w), pad_vec(rv, w))]
            if isinstance(node.op, ast.BitOr):
                return [circ.or_gate(a, b) for a, b in zip(pad_vec(lv, w), pad_vec(rv, w))]
            if isinstance(node.op, ast.BitXor):
                return [circ.xor_gate(a, b) for a, b in zip(pad_vec(lv, w), pad_vec(rv, w))]
            if isinstance(node.op, ast.LShift):
                return circ.shl_vec(pad_vec(lv, target_width or len(lv)), rv)
            if isinstance(node.op, ast.RShift):
                return circ.shr_vec(pad_vec(lv, target_width or len(lv)), rv)
        raise CompileError(f"Unsupported AST in expression {expr!r}: {ast.dump(node)}")

    vec = _c(tree)
    if target_width is not None:
        return pad_vec(vec, target_width)
    return vec


# ---------------- Statement Block Compiler (if/else + case) ---------------- #

def _tokenize_stmts(body: str) -> list[str]:
    """Split block text into structured tokens for statement parsing."""
    txt = body.strip()
    if txt.startswith("begin") and txt.endswith("end"):
        txt = txt[5:-3].strip()
    return txt.splitlines()


def _parse_block_exec(
    text: str,
    pos: int,
    env: dict[str, list[int]],
    params: dict[str, int],
    widths: dict[str, int],
    circ: Circuit,
    single_stmt: bool = False,
    read_env: dict[str, list[int]] | None = None,
) -> tuple[dict[str, list[int]], int]:
    """Symbolically execute statements in an always block and return updated env."""
    cur_env = {k: list(v) for k, v in env.items()}
    eval_env = read_env if read_env is not None else cur_env
    n = len(text)

    while pos < n:
        while pos < n and text[pos].isspace():
            pos += 1
        if pos >= n:
            break

        if text.startswith("endcase", pos) and (pos + 7 == n or not text[pos + 7].isalnum()):
            return cur_env, pos if single_stmt else pos + 7
        if text.startswith("end", pos) and (pos + 3 == n or not text[pos + 3].isalnum()):
            return cur_env, pos if single_stmt else pos + 3

        if text.startswith("begin", pos) and (pos + 5 == n or not text[pos + 5].isalnum()):
            pos += 5
            while pos < n:
                while pos < n and text[pos].isspace():
                    pos += 1
                if text.startswith("end", pos) and (pos + 3 == n or not text[pos + 3].isalnum()):
                    pos += 3
                    break
                cur_env, pos = _parse_block_exec(
                    text, pos, cur_env, params, widths, circ, single_stmt=True, read_env=read_env
                )
            if single_stmt:
                return cur_env, pos
            continue

        if text.startswith("if", pos) and (pos + 2 < n and not text[pos + 2].isalnum()):
            p_open = text.find("(", pos + 2)
            cond_txt, pos = _extract_balanced(text, p_open)
            cond_bit = circ.or_reduce(compile_expr(cond_txt, eval_env, params, circ))
            t_env, pos = _parse_block_exec(
                text, pos, cur_env, params, widths, circ, single_stmt=True, read_env=read_env
            )

            while pos < n and text[pos].isspace():
                pos += 1
            if text.startswith("else", pos) and (pos + 4 == n or not text[pos + 4].isalnum()):
                pos += 4
                f_env, pos = _parse_block_exec(
                    text, pos, cur_env, params, widths, circ, single_stmt=True, read_env=read_env
                )
            else:
                f_env = {k: list(v) for k, v in cur_env.items()}

            for sig in set(t_env) | set(f_env):
                if sig in cur_env and (t_env.get(sig) != cur_env[sig] or f_env.get(sig) != cur_env[sig]):
                    cur_env[sig] = circ.mux_vec(cond_bit, t_env.get(sig, cur_env[sig]), f_env.get(sig, cur_env[sig]))
            if single_stmt:
                return cur_env, pos
            continue

        m_case = re.match(r"(casez|casex|case)\s*\(", text[pos:])
        if m_case:
            p_open = pos + len(m_case.group(1))
            while p_open < n and text[p_open] != "(":
                p_open += 1
            sel_txt, pos = _extract_balanced(text, p_open)
            sel_vec = compile_expr(sel_txt, eval_env, params, circ)

            branches: list[tuple[str | None, dict[str, list[int]]]] = []
            while pos < n:
                while pos < n and text[pos].isspace():
                    pos += 1
                if text.startswith("endcase", pos) and (pos + 7 == n or not text[pos + 7].isalnum()):
                    pos += 7
                    break
                colon = text.find(":", pos)
                if colon == -1:
                    break
                lbl = text[pos:colon].strip()
                pos = colon + 1
                b_env, pos = _parse_block_exec(
                    text, pos, cur_env, params, widths, circ, single_stmt=True, read_env=read_env
                )
                branches.append((None if lbl == "default" else lbl, b_env))

            default_env = next((b for lbl, b in branches if lbl is None), {k: list(v) for k, v in cur_env.items()})
            merged = {k: list(v) for k, v in default_env.items()}
            for lbl, b_env in reversed([(l, b) for l, b in branches if l is not None]):
                match_bit = FALSE_LIT
                for pat in _split_top_level(lbl, ","):
                    pat_vec = compile_expr(pat, eval_env, params, circ, target_width=len(sel_vec))
                    match_bit = circ.or_gate(match_bit, circ.eq_vec(sel_vec, pat_vec))
                for sig in set(merged) | set(b_env):
                    if sig in cur_env:
                        merged[sig] = circ.mux_vec(match_bit, b_env.get(sig, cur_env[sig]), merged.get(sig, cur_env[sig]))
            cur_env = merged
            if single_stmt:
                return cur_env, pos
            continue

        semi = text.find(";", pos)
        if semi == -1:
            break
        stmt = text[pos:semi].strip()
        pos = semi + 1
        m_asg = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\s*\[([^\]]+)\])?\s*(<=|=)\s*(.+)$", stmt, re.DOTALL)
        if m_asg:
            lhs = m_asg.group(1)
            slice_txt = m_asg.group(2)
            rhs_txt = m_asg.group(4)
            w = widths.get(lhs, 1)
            if slice_txt is None:
                cur_env[lhs] = compile_expr(rhs_txt, eval_env, params, circ, target_width=w)
            else:
                base_vec = list(cur_env.get(lhs, [FALSE_LIT] * w))
                if ":" in slice_txt:
                    msb_s, lsb_s = slice_txt.split(":", 1)
                    lo = _eval_const_int(lsb_s, params)
                    hi = _eval_const_int(msb_s, params)
                    rvec = compile_expr(rhs_txt, eval_env, params, circ, target_width=abs(hi - lo) + 1)
                    for offset, bidx in enumerate(range(min(lo, hi), max(lo, hi) + 1)):
                        if 0 <= bidx < len(base_vec):
                            base_vec[bidx] = rvec[offset]
                else:
                    bidx = _eval_const_int(slice_txt, params)
                    rvec = compile_expr(rhs_txt, eval_env, params, circ, target_width=1)
                    if 0 <= bidx < len(base_vec):
                        base_vec[bidx] = rvec[0]
                cur_env[lhs] = base_vec
        if single_stmt:
            return cur_env, pos

    return cur_env, pos


def step_combinational(
    mod: CompiledModule,
    env: dict[str, list[int]],
    circ: Circuit,
) -> dict[str, list[int]]:
    """Evaluate all assign statements and combinational always blocks into env."""
    cur = {k: list(v) for k, v in env.items()}
    for sig, w in mod.signal_widths.items():
        cur.setdefault(sig, [FALSE_LIT] * w)

    # Iteratively propagate assign + comb always (2 passes handles forward wire dependencies)
    for _ in range(2):
        for lhs, rhs in mod.assigns:
            sig = lhs.split("[", 1)[0].strip()
            w = mod.signal_widths.get(sig, 1)
            cur[sig] = compile_expr(rhs, cur, mod.params, circ, target_width=w)
        for blk in mod.always_blocks:
            if blk.kind == "comb":
                cur, _ = _parse_block_exec(blk.body, 0, cur, mod.params, mod.signal_widths, circ)
    return cur


def step_sequential(
    mod: CompiledModule,
    comb_env: dict[str, list[int]],
    circ: Circuit,
) -> dict[str, list[int]]:
    """Compute next-cycle flip-flop values from sequential always blocks."""
    next_env = {k: list(v) for k, v in comb_env.items()}
    for blk in mod.always_blocks:
        if blk.kind != "seq":
            continue
        # Evaluate RHS against pre-edge comb_env, collecting updated FFs
        updated, _ = _parse_block_exec(
            blk.body, 0, comb_env, mod.params, mod.signal_widths, circ, read_env=comb_env
        )
        for sig, vec in updated.items():
            if vec != comb_env.get(sig):
                next_env[sig] = vec
    return next_env
