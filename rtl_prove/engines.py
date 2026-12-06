"""Formal Equivalence Checking (CEC), Bounded Model Checking (BMC), and ATPG."""

from __future__ import annotations

from dataclasses import dataclass

from .sat import FALSE_LIT, TRUE_LIT, Circuit, eval_vec_in_model
from .verilog_ir import (
    CompiledModule,
    CompileError,
    compile_expr,
    parse_rtl_module,
    step_combinational,
    step_sequential,
)


@dataclass(frozen=True)
class EquivResult:
    equivalent: bool
    golden_name: str
    revised_name: str
    total_input_bits: int
    total_output_bits: int
    decisions: int
    propagations: int
    inputs: dict[str, int]
    golden_outputs: dict[str, int]
    revised_outputs: dict[str, int]
    differing_ports: tuple[str, ...]


@dataclass(frozen=True)
class BmcResult:
    safe: bool
    module_name: str
    bound: int
    failing_cycle: int | None
    failing_assert: str | None
    trace: tuple[dict[str, int], ...]
    widths: dict[str, int]
    vcd_text: str | None
    decisions: int
    propagations: int


@dataclass(frozen=True)
class FaultEntry:
    site: str
    stuck_at: int
    status: str  # "DETECTED" | "REDUNDANT"
    test_vector: dict[str, int]


@dataclass(frozen=True)
class AtpgResult:
    module_name: str
    total_faults: int
    detected: int
    redundant: int
    coverage_pct: float
    faults: tuple[FaultEntry, ...]
    minimal_vectors: tuple[dict[str, int], ...]


def check_equivalence(
    golden_src: str,
    revised_src: str,
    param_overrides: dict[str, int] | None = None,
) -> EquivResult:
    """Formally prove combinational equivalence of two Verilog modules using Miter + SAT."""
    gold = parse_rtl_module(golden_src, param_overrides=param_overrides)
    rev = parse_rtl_module(revised_src, param_overrides=param_overrides)

    g_in = {p.name: p.width for p in gold.inputs}
    r_in = {p.name: p.width for p in rev.inputs}
    if g_in != r_in:
        raise CompileError(f"Input port mismatch: golden={g_in} vs revised={r_in}")

    g_out = {p.name: p.width for p in gold.outputs}
    r_out = {p.name: p.width for p in rev.outputs}
    if g_out != r_out:
        raise CompileError(f"Output port mismatch: golden={g_out} vs revised={r_out}")

    circ = Circuit()
    shared_inputs: dict[str, list[int]] = {
        p.name: circ.new_vec(p.name, p.width) for p in gold.inputs
    }

    g_env = step_combinational(gold, shared_inputs, circ)
    r_env = step_combinational(rev, shared_inputs, circ)

    diff_bits: list[int] = []
    port_diff_lits: dict[str, list[int]] = {}
    for p in gold.outputs:
        gv = g_env[p.name]
        rv = r_env[p.name]
        xors = [circ.xor_gate(gv[i], rv[i]) for i in range(p.width)]
        port_diff_lits[p.name] = xors
        diff_bits.extend(xors)

    miter = circ.or_reduce(diff_bits)
    sat = circ.solve([miter])

    total_in = sum(p.width for p in gold.inputs)
    total_out = sum(p.width for p in gold.outputs)

    if not sat.satisfiable:
        return EquivResult(
            equivalent=True,
            golden_name=gold.name,
            revised_name=rev.name,
            total_input_bits=total_in,
            total_output_bits=total_out,
            decisions=sat.decisions,
            propagations=sat.propagations,
            inputs={},
            golden_outputs={},
            revised_outputs={},
            differing_ports=(),
        )

    cex_in = {p.name: eval_vec_in_model(shared_inputs[p.name], sat.model) for p in gold.inputs}
    cex_g = {p.name: eval_vec_in_model(g_env[p.name], sat.model) for p in gold.outputs}
    cex_r = {p.name: eval_vec_in_model(r_env[p.name], sat.model) for p in gold.outputs}
    diff_ports = tuple(p.name for p in gold.outputs if cex_g[p.name] != cex_r[p.name])

    return EquivResult(
        equivalent=False,
        golden_name=gold.name,
        revised_name=rev.name,
        total_input_bits=total_in,
        total_output_bits=total_out,
        decisions=sat.decisions,
        propagations=sat.propagations,
        inputs=cex_in,
        golden_outputs=cex_g,
        revised_outputs=cex_r,
        differing_ports=diff_ports,
    )


def _export_bmc_vcd(
    mod: CompiledModule,
    trace: list[dict[str, int]],
    clk_name: str,
) -> str:
    """Render a standard IEEE 1364 VCD waveform for a BMC counterexample."""
    lines = ["$timescale 1ns $end", f"$scope module {mod.name} $end"]
    vid_map: dict[str, tuple[str, int]] = {}
    vid_idx = 0

    def _next_id() -> str:
        nonlocal vid_idx
        chars = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
        v = chars[vid_idx % len(chars)] + (str(vid_idx // len(chars)) if vid_idx >= len(chars) else "")
        vid_idx += 1
        return v

    has_clk = any(p.name == clk_name for p in mod.ports)
    if has_clk:
        cid = _next_id()
        vid_map[clk_name] = (cid, 1)
        lines.append(f"$var wire 1 {cid} {clk_name} $end")

    for sig, w in sorted(mod.signal_widths.items()):
        if sig == clk_name:
            continue
        vid = _next_id()
        vid_map[sig] = (vid, w)
        lines.append(f"$var wire {w} {vid} {sig} $end")

    lines.extend(["$upscope $end", "$enddefinitions $end"])

    for cyc, state in enumerate(trace):
        t_low = cyc * 10
        t_high = t_low + 5
        lines.append(f"#{t_low}")
        if has_clk:
            lines.append(f"0{vid_map[clk_name][0]}")
        for sig, (vid, w) in vid_map.items():
            if sig == clk_name:
                continue
            val = state.get(sig, 0)
            if w == 1:
                lines.append(f"{val & 1}{vid}")
            else:
                lines.append(f"b{val:0{w}b} {vid}")
        if has_clk:
            lines.append(f"#{t_high}")
            lines.append(f"1{vid_map[clk_name][0]}")

    lines.append(f"#{len(trace) * 10}")
    lines.append(f"0{vid_map[clk_name][0]}" if has_clk else "")
    return "\n".join(ln for ln in lines if ln) + "\n"


def run_bmc(
    source: str,
    assert_exprs: list[str] | None = None,
    depth: int = 10,
    reset_cycles: int = 1,
    param_overrides: dict[str, int] | None = None,
) -> BmcResult:
    """Unroll sequential RTL for 0..depth cycles and check safety assertions via SAT."""
    mod = parse_rtl_module(source, param_overrides=param_overrides)
    props = list(mod.assertions) + list(assert_exprs or [])
    if not props:
        raise CompileError("No assertions provided (use --assert or // rtl-prove: assert <expr>)")

    seq_clks = [b.clock for b in mod.always_blocks if b.kind == "seq" and b.clock]
    clk_name = seq_clks[0] if seq_clks else "clk"

    # Identify reset port if present
    rst_port = next((p.name for p in mod.inputs if p.name in ("rst_n", "reset_n", "aresetn", "rst", "reset")), None)
    rst_active_low = rst_port is not None and rst_port.endswith("_n") or rst_port == "aresetn"

    circ = Circuit()
    # Initial FF state at t=0: unknown (fresh symbolic vars) unless reset holds it
    state_env: dict[str, list[int]] = {
        sig: circ.new_vec(f"init_{sig}", w) for sig, w in mod.signal_widths.items()
    }

    history_envs: list[dict[str, list[int]]] = []
    total_dec = 0
    total_prop = 0

    for t in range(depth + 1):
        step_in: dict[str, list[int]] = dict(state_env)
        for p in mod.inputs:
            if p.name == clk_name:
                step_in[p.name] = [FALSE_LIT]
            elif p.name == rst_port:
                active = t < reset_cycles
                if rst_active_low:
                    step_in[p.name] = [FALSE_LIT if active else TRUE_LIT]
                else:
                    step_in[p.name] = [TRUE_LIT if active else FALSE_LIT]
            else:
                step_in[p.name] = circ.new_vec(f"t{t}_{p.name}", p.width)

        comb_env = step_combinational(mod, step_in, circ)
        history_envs.append(comb_env)

        if t >= reset_cycles:
            for prop in props:
                ok_bit = circ.or_reduce(compile_expr(prop, comb_env, mod.params, circ))
                sat = circ.solve([-ok_bit])
                total_dec += sat.decisions
                total_prop += sat.propagations
                if sat.satisfiable:
                    trace = tuple(
                        {sig: eval_vec_in_model(vec, sat.model) for sig, vec in h_env.items()}
                        for h_env in history_envs
                    )
                    vcd_txt = _export_bmc_vcd(mod, list(trace), clk_name)
                    return BmcResult(
                        safe=False,
                        module_name=mod.name,
                        bound=depth,
                        failing_cycle=t,
                        failing_assert=prop,
                        trace=trace,
                        widths=mod.signal_widths,
                        vcd_text=vcd_txt,
                        decisions=total_dec,
                        propagations=total_prop,
                    )

        next_state = step_sequential(mod, comb_env, circ)
        state_env = next_state

    return BmcResult(
        safe=True,
        module_name=mod.name,
        bound=depth,
        failing_cycle=None,
        failing_assert=None,
        trace=(),
        widths=mod.signal_widths,
        vcd_text=None,
        decisions=total_dec,
        propagations=total_prop,
    )


def _step_combinational_with_fault(
    mod: CompiledModule,
    env: dict[str, list[int]],
    circ: Circuit,
    fault_sig: str,
    fault_bit: int,
    stuck_val: int,
) -> dict[str, list[int]]:
    """Run combinational step while forcing fault_sig[fault_bit] to stuck_val."""
    cur = {k: list(v) for k, v in env.items()}
    for sig, w in mod.signal_widths.items():
        cur.setdefault(sig, [FALSE_LIT] * w)

    forced_lit = TRUE_LIT if stuck_val else FALSE_LIT

    def _inject() -> None:
        if fault_sig in cur and 0 <= fault_bit < len(cur[fault_sig]):
            cur[fault_sig][fault_bit] = forced_lit

    _inject()
    for _ in range(2):
        for lhs, rhs in mod.assigns:
            sig = lhs.split("[", 1)[0].strip()
            w = mod.signal_widths.get(sig, 1)
            cur[sig] = compile_expr(rhs, cur, mod.params, circ, target_width=w)
            _inject()
        for blk in mod.always_blocks:
            if blk.kind == "comb":
                from .verilog_ir import _parse_block_exec
                cur, _ = _parse_block_exec(blk.body, 0, cur, mod.params, mod.signal_widths, circ)
                _inject()
    return cur


def run_atpg(
    source: str,
    param_overrides: dict[str, int] | None = None,
) -> AtpgResult:
    """Generate stuck-at-0 / stuck-at-1 test vectors and fault coverage for combinational RTL."""
    mod = parse_rtl_module(source, param_overrides=param_overrides)
    if not mod.inputs or not mod.outputs:
        raise CompileError("ATPG requires a module with both inputs and outputs")

    in_names = {p.name for p in mod.inputs}
    out_names = {p.name for p in mod.outputs}

    # Fault sites: inputs, internal wires/regs, and output bits
    sites: list[tuple[str, int]] = []
    for sig, w in mod.signal_widths.items():
        for b in range(w):
            sites.append((sig, b))

    faults: list[FaultEntry] = []
    unique_vectors: list[dict[str, int]] = []
    seen_vec_keys: set[tuple[tuple[str, int], ...]] = set()

    for sig, bit_idx in sites:
        for stuck in (0, 1):
            circ = Circuit()
            in_env = {p.name: circ.new_vec(p.name, p.width) for p in mod.inputs}
            good_env = step_combinational(mod, in_env, circ)
            bad_env = _step_combinational_with_fault(mod, in_env, circ, sig, bit_idx, stuck)

            diff_bits: list[int] = []
            for p in mod.outputs:
                gv, bv = good_env[p.name], bad_env[p.name]
                for i in range(p.width):
                    diff_bits.append(circ.xor_gate(gv[i], bv[i]))
            miter = circ.or_reduce(diff_bits)
            sat = circ.solve([miter])

            site_lbl = f"{sig}[{bit_idx}]" if mod.signal_widths[sig] > 1 else sig
            if sat.satisfiable:
                vec = {p.name: eval_vec_in_model(in_env[p.name], sat.model) for p in mod.inputs}
                faults.append(FaultEntry(site_lbl, stuck, "DETECTED", vec))
                vkey = tuple(sorted(vec.items()))
                if vkey not in seen_vec_keys:
                    seen_vec_keys.add(vkey)
                    unique_vectors.append(vec)
            else:
                faults.append(FaultEntry(site_lbl, stuck, "REDUNDANT", {}))

    det = sum(1 for f in faults if f.status == "DETECTED")
    red = len(faults) - det
    cov = (det / len(faults) * 100.0) if faults else 100.0

    return AtpgResult(
        module_name=mod.name,
        total_faults=len(faults),
        detected=det,
        redundant=red,
        coverage_pct=cov,
        faults=tuple(faults),
        minimal_vectors=tuple(unique_vectors),
    )
