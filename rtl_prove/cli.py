"""Command-line interface for rtl-prove."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .engines import check_equivalence, run_atpg, run_bmc
from .render import render_atpg, render_bmc, render_equiv
from .verilog_ir import CompileError


def _parse_params(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in items:
        if "=" not in item:
            raise CompileError(f"Expected PARAM=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = int(v.strip(), 0)
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rtl-prove",
        description="Zero-dependency Verilog formal equivalence (CEC), bounded model checking (BMC), and ATPG engine.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_eq = sub.add_parser("equiv", help="Formally verify equivalence of golden vs revised Verilog")
    p_eq.add_argument("golden", type=Path, help="Golden reference .v file")
    p_eq.add_argument("revised", type=Path, help="Revised implementation .v file")
    p_eq.add_argument("-P", "--param", nargs="*", default=[], help="Parameter overrides e.g. WIDTH=8")
    p_eq.add_argument("--format", dest="fmt", choices=("text", "json"), default="text")
    p_eq.add_argument("--strict", action="store_true", help="Exit 1 if non-equivalent")

    p_bmc = sub.add_parser("bmc", help="Run Bounded Model Checking on sequential Verilog")
    p_bmc.add_argument("file", type=Path, help="Sequential Verilog .v file")
    p_bmc.add_argument("--assert", dest="asserts", action="append", default=[], help="Safety invariant expression")
    p_bmc.add_argument("--depth", type=int, default=10, help="Unroll bound in clock cycles (default: 10)")
    p_bmc.add_argument("--reset-cycles", type=int, default=1, help="Cycles to hold reset active (default: 1)")
    p_bmc.add_argument("--vcd", type=Path, default=None, help="Write counterexample VCD waveform if violated")
    p_bmc.add_argument("-P", "--param", nargs="*", default=[], help="Parameter overrides")
    p_bmc.add_argument("--format", dest="fmt", choices=("text", "json"), default="text")
    p_bmc.add_argument("--strict", action="store_true", help="Exit 1 if assertion is violated")

    p_atpg = sub.add_parser("atpg", help="Generate stuck-at-0/1 fault test vectors via SAT")
    p_atpg.add_argument("file", type=Path, help="Combinational Verilog .v file")
    p_atpg.add_argument("-P", "--param", nargs="*", default=[], help="Parameter overrides")
    p_atpg.add_argument("--format", dest="fmt", choices=("text", "json"), default="text")
    p_atpg.add_argument("--min-coverage", type=float, default=0.0, help="Fail if fault coverage < threshold")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        params = _parse_params(args.param)

        if args.command == "equiv":
            g_src = args.golden.read_text(encoding="utf-8")
            r_src = args.revised.read_text(encoding="utf-8")
            res = check_equivalence(g_src, r_src, param_overrides=params)
            print(render_equiv(res, fmt=args.fmt))
            if args.strict and not res.equivalent:
                return 1
            return 0

        if args.command == "bmc":
            src = args.file.read_text(encoding="utf-8")
            res = run_bmc(
                src,
                assert_exprs=args.asserts,
                depth=args.depth,
                reset_cycles=args.reset_cycles,
                param_overrides=params,
            )
            print(render_bmc(res, fmt=args.fmt))
            if not res.safe and res.vcd_text and args.vcd:
                args.vcd.parent.mkdir(parents=True, exist_ok=True)
                args.vcd.write_text(res.vcd_text, encoding="utf-8")
                print(f"Counterexample VCD written: {args.vcd}")
            if args.strict and not res.safe:
                return 1
            return 0

        if args.command == "atpg":
            src = args.file.read_text(encoding="utf-8")
            res = run_atpg(src, param_overrides=params)
            print(render_atpg(res, fmt=args.fmt))
            if res.coverage_pct < args.min_coverage:
                return 1
            return 0
    except (OSError, UnicodeDecodeError, CompileError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0
