"""Unit tests for rtl-prove."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from rtl_prove.cli import main
from rtl_prove.engines import check_equivalence, run_atpg, run_bmc
from rtl_prove.sat import Circuit

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
ALU_GOLD = EXAMPLES / "alu_gold.v"
ALU_OPT = EXAMPLES / "alu_opt.v"
ALU_BUGGY = EXAMPLES / "alu_buggy.v"
ARBITER_BMC = EXAMPLES / "arbiter_bmc.v"


class SatSolverTests(unittest.TestCase):
    def test_sat_and_unsat_proofs(self) -> None:
        c = Circuit()
        a = c.new_var()
        b = c.new_var()
        # (a ^ b) & (a & b) is unsatisfiable!
        bad = c.and_gate(c.xor_gate(a, b), c.and_gate(a, b))
        self.assertFalse(c.solve([bad]).satisfiable)

        # (a ^ b) & a is satisfiable with a=True, b=False
        good = c.and_gate(c.xor_gate(a, b), a)
        res = c.solve([good])
        self.assertTrue(res.satisfiable)
        self.assertTrue(res.model[a])
        self.assertFalse(res.model[b])


class FormalEnginesTests(unittest.TestCase):
    def test_cec_proves_equivalent_and_catches_bug(self) -> None:
        gold = ALU_GOLD.read_text(encoding="utf-8")
        opt = ALU_OPT.read_text(encoding="utf-8")
        buggy = ALU_BUGGY.read_text(encoding="utf-8")

        eq = check_equivalence(gold, opt)
        self.assertTrue(eq.equivalent)
        self.assertEqual(eq.total_input_bits, 10)

        neq = check_equivalence(gold, buggy)
        self.assertFalse(neq.equivalent)
        self.assertEqual(neq.inputs["op"], 1)
        self.assertIn("y", neq.differing_ports)
        self.assertNotEqual(neq.golden_outputs["y"], neq.revised_outputs["y"])

    def test_bmc_proves_early_bound_and_finds_cycle4_violation(self) -> None:
        src = ARBITER_BMC.read_text(encoding="utf-8")

        # Up to cycle 3 (reset at c0, cnt=0..2 at c1..c3) mutex still holds
        safe_res = run_bmc(src, depth=3, reset_cycles=1)
        self.assertTrue(safe_res.safe)

        # At cycle 5 (after cnt==3 at c4 updates FFs), !(gnt0 && gnt1) fails!
        fail_res = run_bmc(src, depth=6, reset_cycles=1)
        self.assertFalse(fail_res.safe)
        self.assertEqual(fail_res.failing_cycle, 5)
        self.assertIsNotNone(fail_res.vcd_text)
        assert fail_res.vcd_text is not None
        self.assertIn("$enddefinitions $end", fail_res.vcd_text)

    def test_atpg_detects_faults_and_redundant_logic(self) -> None:
        src = """
module m(input wire a, input wire b, output wire y);
    wire redundant_zero;
    assign redundant_zero = a & ~a; // SA0 is untestable/redundant!
    assign y = (a & b) | redundant_zero;
endmodule
"""
        res = run_atpg(src)
        self.assertGreater(res.coverage_pct, 50.0)
        self.assertGreaterEqual(res.redundant, 1)
        self.assertTrue(len(res.minimal_vectors) >= 2)


class CliTests(unittest.TestCase):
    def test_cli_equiv_bmc_and_atpg(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_eq = main(["equiv", str(ALU_GOLD), str(ALU_OPT), "--strict"])
            rc_neq = main(["equiv", str(ALU_GOLD), str(ALU_BUGGY), "--strict"])
            rc_bmc_ok = main(["bmc", str(ARBITER_BMC), "--depth", "3", "--strict"])
            rc_atpg = main(["atpg", str(ALU_OPT), "--min-coverage", "90"])
        self.assertEqual(rc_eq, 0)
        self.assertEqual(rc_neq, 1)
        self.assertEqual(rc_bmc_ok, 0)
        self.assertEqual(rc_atpg, 0)

        with tempfile.TemporaryDirectory() as tmp:
            vcd_out = Path(tmp) / "cex.vcd"
            jbuf = io.StringIO()
            with redirect_stdout(jbuf):
                rc_bmc_fail = main(
                    ["bmc", str(ARBITER_BMC), "--depth", "6", "--vcd", str(vcd_out), "--format", "json", "--strict"]
                )
            self.assertEqual(rc_bmc_fail, 1)
            self.assertTrue(vcd_out.is_file())
            self.assertIn("$var wire", vcd_out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
