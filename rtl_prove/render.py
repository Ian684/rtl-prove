"""Output formatters (text, json, md) for rtl-prove."""

from __future__ import annotations

import json

from .engines import AtpgResult, BmcResult, EquivResult


def render_equiv(res: EquivResult, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(
            {
                "equivalent": res.equivalent,
                "golden": res.golden_name,
                "revised": res.revised_name,
                "input_bits": res.total_input_bits,
                "output_bits": res.total_output_bits,
                "sat_stats": {"decisions": res.decisions, "propagations": res.propagations},
                "differing_ports": list(res.differing_ports),
                "counterexample": (
                    {
                        "inputs": res.inputs,
                        "golden_outputs": res.golden_outputs,
                        "revised_outputs": res.revised_outputs,
                    }
                    if not res.equivalent
                    else None
                ),
            },
            indent=2,
        )

    if res.equivalent:
        return "\n".join(
            [
                f"CEC [{res.golden_name} == {res.revised_name}] — Verdict: FORMALLY EQUIVALENT (Q.E.D.)",
                f"Space Proven: 2^{res.total_input_bits} input combinations | Outputs: {res.total_output_bits} bits",
                f"SAT Solver: UNSAT (decisions={res.decisions}, propagations={res.propagations})",
            ]
        )

    lines = [
        f"CEC [{res.golden_name} != {res.revised_name}] — Verdict: NON-EQUIVALENT (COUNTEREXAMPLE FOUND)",
        f"Differing Output(s): {', '.join(res.differing_ports)}",
        f"SAT Solver: SAT (decisions={res.decisions}, propagations={res.propagations})",
        "",
        "  Failing Input Vector:",
    ]
    for k, v in res.inputs.items():
        lines.append(f"    {k:<12} = 0x{v:X} ({v})")
    lines.append("  Output Comparison:")
    for k in res.golden_outputs:
        mark = "  <-- MISMATCH" if k in res.differing_ports else ""
        lines.append(
            f"    {k:<12} : golden=0x{res.golden_outputs[k]:X} vs revised=0x{res.revised_outputs[k]:X}{mark}"
        )
    return "\n".join(lines)


def render_bmc(res: BmcResult, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(
            {
                "module": res.module_name,
                "safe": res.safe,
                "bound": res.bound,
                "failing_cycle": res.failing_cycle,
                "failing_assert": res.failing_assert,
                "sat_stats": {"decisions": res.decisions, "propagations": res.propagations},
                "trace": list(res.trace),
            },
            indent=2,
        )

    if res.safe:
        return "\n".join(
            [
                f"BMC [{res.module_name}] — Verdict: SAFE (proven for cycles 0..{res.bound})",
                f"SAT Solver: UNSAT across all bounds (decisions={res.decisions}, propagations={res.propagations})",
            ]
        )

    lines = [
        f"BMC [{res.module_name}] — Verdict: VIOLATION AT CYCLE {res.failing_cycle}",
        f"Failed Assertion: {res.failing_assert}",
        "",
    ]
    sigs = sorted(res.widths.keys())
    hdr = "  " + f"{'SIG':<14}" + "".join(f"{'c' + str(i):>7}" for i in range(len(res.trace)))
    lines.append(hdr)
    lines.append("  " + "-" * (len(hdr) - 2))
    for sig in sigs:
        row = f"  {sig[:14]:<14}" + "".join(
            f"{('0x' + format(cyc.get(sig, 0), 'X')):>7}" for cyc in res.trace
        )
        lines.append(row)
    return "\n".join(lines)


def render_atpg(res: AtpgResult, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(
            {
                "module": res.module_name,
                "total_faults": res.total_faults,
                "detected": res.detected,
                "redundant": res.redundant,
                "coverage_pct": round(res.coverage_pct, 2),
                "minimal_vectors": list(res.minimal_vectors),
                "faults": [
                    {
                        "site": f.site,
                        "stuck_at": f.stuck_at,
                        "status": f.status,
                        "test_vector": f.test_vector,
                    }
                    for f in res.faults
                ],
            },
            indent=2,
        )

    lines = [
        f"ATPG [{res.module_name}] — Fault Coverage: {res.coverage_pct:.1f}% "
        f"({res.detected}/{res.total_faults} detected, {res.redundant} redundant)",
        f"Minimal Distinct Test Vectors: {len(res.minimal_vectors)}",
        "",
        f"  {'FAULT SITE':<16} {'SA':>3}  {'STATUS':<10}  {'TEST VECTOR'}",
        "  " + "-" * 56,
    ]
    for f in res.faults[:14]:
        vec_s = ", ".join(f"{k}=0x{v:X}" for k, v in f.test_vector.items()) if f.test_vector else "-"
        lines.append(f"  {f.site:<16} {f.stuck_at:>3}  {f.status:<10}  {vec_s}")
    if len(res.faults) > 14:
        lines.append(f"  ... ({len(res.faults) - 14} more faults)")
    return "\n".join(lines)
