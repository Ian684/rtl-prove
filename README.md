<!-- banner:start -->
<p align="center"><img src="docs/images/banner.png" alt="rtl-prove" width="100%"></p>
<!-- banner:end -->

# rtl-prove

`rtl-prove` is a zero-dependency formal verification and ATPG engine for Verilog RTL written in pure Python. Using an internal structurally hashed **Tseitin AIG + DPLL SAT solver** and a **Verilog Bit-Blaster**, it performs Combinational Equivalence Checking (CEC), Bounded Model Checking (BMC) with IEEE 1364 `.vcd` counterexample export, and Stuck-At-0/1 ATPG fault coverage analysis—without installing Z3, SymbiYosys, or Yosys.

## At a glance

![rtl-prove terminal demo](docs/images/demo.gif)

### Quick start

```sh
git clone https://github.com/Ian684/rtl-prove.git
cd rtl-prove

# 1. Formally prove equivalence across all 2^N input combinations (Q.E.D.)
python -m rtl_prove equiv examples/alu_gold.v examples/alu_opt.v --strict

# 2. Catch subtle subtraction off-by-one bug with exact SAT counterexample
python -m rtl_prove equiv examples/alu_gold.v examples/alu_buggy.v

# 3. Unroll sequential RTL for K cycles, catch latent cycle-5 bug, and dump VCD
python -m rtl_prove bmc examples/arbiter_bmc.v --depth 6 --vcd cex.vcd --strict

# 4. Generate stuck-at-0/1 ATPG test vectors and compute fault coverage
python -m rtl_prove atpg examples/alu_opt.v --min-coverage 95
```

## Architecture & Capabilities

- **Tseitin AIG & Pure-Python DPLL SAT Solver (`sat.py`)**
  - Structural hashing, constant folding, occurrence-indexed unit propagation, and iterative MOM-guided conflict backtracking.
- **Verilog Bit-Blaster (`verilog_ir.py`)**
  - Lowers parameterized modules (`#(...)`), `assign`, combinational `always @(*)`, and sequential `always @(posedge clk)` (`if`/`else`, `case`, `+`/`-`, comparators, shifts, slices, concatenations, reductions) into bit-accurate AIG circuits with proper non-blocking `<=` pre-edge semantics.
- **Three Formal & Test Engines (`engines.py`)**
  - `equiv`: Builds an XOR-OR Miter circuit across all output bits; proves `UNSAT` (`Q.E.D.`) or returns a concrete counterexample.
  - `bmc`: Unrolls sequential FFs across `0..depth` cycles with automatic reset gating, checks `--assert` or inline `// rtl-prove: assert <expr>`, and exports `.vcd` waveforms on failure.
  - `atpg`: Injects Stuck-At-0 / Stuck-At-1 faults on every net/port bit, solves fault-miters via SAT, classifies `DETECTED` vs `REDUNDANT`, and outputs minimal test vectors.

## Scope & Limitations

- **Supported Verilog subset**: Regex-based parser targeting single-module combinational and sequential RTL (`input`/`output`/`inout`, `wire`/`reg`/`logic`, `parameter`/`localparam`, `assign`, `always @(*)` / `always_comb`, `always @(posedge clk)` / `always_ff`, `if`/`else`, `case`/`casez`/`casex`).
- **Not supported**: Multi-file module instantiation hierarchies (use `rtl-link` first for hierarchy checks), `generate` blocks, `inout` tri-state semantics, multi-clock domains, asynchronous resets inside sensitivity lists, and full SystemVerilog constructs/SVA properties beyond inline `// rtl-prove: assert <expr>`.
- **Solver scale**: The pure-Python DPLL SAT solver (with Tseitin AIG structural hashing) is designed for small-to-medium RTL blocks, unit-level equivalence proofs, and lightweight CI checks—not full-chip industrial netlists or high-depth BMC runs. For large designs, cross-check with Yosys / SymbiYosys / Z3.

## Development

Requires Python 3.10 or later; the implementation uses only the Python standard library.

```sh
python -m unittest discover -s tests -v
python -m compileall -q rtl_prove tests
```

## License

Copyright © 2026 Ian684. Licensed under the MIT License; see [LICENSE](LICENSE).
