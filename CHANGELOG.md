# Changelog

All notable changes to `rtl-prove` will be documented in this file.

## [Unreleased]

### Added
- `Scope & Limitations` section in `README.md` clarifying the supported single-module Verilog subset, unsupported constructs (`generate`, multi-file hierarchies, multi-clock domains, async reset sensitivity lists), and pure-Python DPLL SAT solver scale boundaries.

### Verified
- Local unit test suite (`python -m unittest discover -s tests -v`): 5/5 passing.

## [0.1.0] - 2026-12-06

### Added
- Initial zero-dependency Python 3.10+ formal verification and ATPG engine.
- Structurally hashed Tseitin AIG + pure-Python DPLL SAT solver (`sat.py`).
- Verilog Bit-Blaster (`verilog_ir.py`) and CEC (`equiv`), BMC (`bmc` + `.vcd`), and Stuck-At-0/1 ATPG (`atpg`) engines (`engines.py`).
