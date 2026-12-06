"""Tseitin AIG circuit builder and pure-Python DPLL SAT solver."""

from __future__ import annotations

from dataclasses import dataclass

TRUE_LIT = 1
FALSE_LIT = -1


@dataclass(frozen=True)
class SatResult:
    satisfiable: bool
    model: dict[int, bool]
    decisions: int
    propagations: int


class Circuit:
    """Structurally hashed And-Inverter Graph (AIG) with Tseitin CNF export."""

    def __init__(self) -> None:
        self._next_var = 2  # var 1 is reserved for constant TRUE
        self._and_cache: dict[tuple[int, int], int] = {}
        self._clauses: list[tuple[int, ...]] = [(TRUE_LIT,)]
        self.named_vars: dict[str, list[int]] = {}

    def new_var(self) -> int:
        v = self._next_var
        self._next_var += 1
        return v

    def new_vec(self, name: str, width: int) -> list[int]:
        vec = [self.new_var() for _ in range(width)]
        self.named_vars[name] = vec
        return vec

    def not_gate(self, a: int) -> int:
        return -a

    def and_gate(self, a: int, b: int) -> int:
        if a == FALSE_LIT or b == FALSE_LIT or a == -b:
            return FALSE_LIT
        if a == TRUE_LIT:
            return b
        if b == TRUE_LIT or a == b:
            return a
        key = (a, b) if a <= b else (b, a)
        cached = self._and_cache.get(key)
        if cached is not None:
            return cached
        z = self.new_var()
        self._and_cache[key] = z
        # z <-> (a & b)
        self._clauses.append((-a, -b, z))
        self._clauses.append((a, -z))
        self._clauses.append((b, -z))
        return z

    def or_gate(self, a: int, b: int) -> int:
        return -self.and_gate(-a, -b)

    def xor_gate(self, a: int, b: int) -> int:
        if a == FALSE_LIT:
            return b
        if b == FALSE_LIT:
            return a
        if a == TRUE_LIT:
            return -b
        if b == TRUE_LIT:
            return -a
        if a == b:
            return FALSE_LIT
        if a == -b:
            return TRUE_LIT
        # z = (a & -b) | (-a & b)
        return self.or_gate(self.and_gate(a, -b), self.and_gate(-a, b))

    def mux_gate(self, sel: int, t_val: int, f_val: int) -> int:
        if sel == TRUE_LIT:
            return t_val
        if sel == FALSE_LIT:
            return f_val
        if t_val == f_val:
            return t_val
        return self.or_gate(self.and_gate(sel, t_val), self.and_gate(-sel, f_val))

    def or_reduce(self, bits: list[int]) -> int:
        acc = FALSE_LIT
        for b in bits:
            acc = self.or_gate(acc, b)
        return acc

    def and_reduce(self, bits: list[int]) -> int:
        acc = TRUE_LIT
        for b in bits:
            acc = self.and_gate(acc, b)
        return acc

    def xor_reduce(self, bits: list[int]) -> int:
        acc = FALSE_LIT
        for b in bits:
            acc = self.xor_gate(acc, b)
        return acc

    def eq_vec(self, a: list[int], b: list[int]) -> int:
        w = max(len(a), len(b))
        aa = pad_vec(a, w)
        bb = pad_vec(b, w)
        eq_bits = [-self.xor_gate(aa[i], bb[i]) for i in range(w)]
        return self.and_reduce(eq_bits)

    def add_vec(self, a: list[int], b: list[int], sub: bool = False) -> list[int]:
        w = max(len(a), len(b))
        aa = pad_vec(a, w)
        bb = [-bit for bit in pad_vec(b, w)] if sub else pad_vec(b, w)
        carry = TRUE_LIT if sub else FALSE_LIT
        out: list[int] = []
        for i in range(w):
            axb = self.xor_gate(aa[i], bb[i])
            out.append(self.xor_gate(axb, carry))
            carry = self.or_gate(self.and_gate(aa[i], bb[i]), self.and_gate(axb, carry))
        return out

    def lt_vec(self, a: list[int], b: list[int]) -> int:
        """Unsigned a < b."""
        w = max(len(a), len(b))
        aa = pad_vec(a, w)
        bb = pad_vec(b, w)
        borrow = FALSE_LIT
        for i in range(w):
            # borrow_out = (~a & b) | ((~(a ^ b)) & borrow)
            not_a_and_b = self.and_gate(-aa[i], bb[i])
            eq_bit = -self.xor_gate(aa[i], bb[i])
            borrow = self.or_gate(not_a_and_b, self.and_gate(eq_bit, borrow))
        return borrow

    def mux_vec(self, sel: int, t_vec: list[int], f_vec: list[int]) -> list[int]:
        w = max(len(t_vec), len(f_vec))
        tt = pad_vec(t_vec, w)
        ff = pad_vec(f_vec, w)
        return [self.mux_gate(sel, tt[i], ff[i]) for i in range(w)]

    def shl_const(self, vec: list[int], sh: int) -> list[int]:
        w = len(vec)
        if sh <= 0:
            return list(vec)
        if sh >= w:
            return [FALSE_LIT] * w
        return ([FALSE_LIT] * sh) + vec[: w - sh]

    def shr_const(self, vec: list[int], sh: int) -> list[int]:
        w = len(vec)
        if sh <= 0:
            return list(vec)
        if sh >= w:
            return [FALSE_LIT] * w
        return vec[sh:] + ([FALSE_LIT] * sh)

    def shl_vec(self, vec: list[int], amt: list[int]) -> list[int]:
        cur = list(vec)
        for bit_idx, sbit in enumerate(amt):
            shift = 1 << bit_idx
            if shift >= len(cur):
                shifted = [FALSE_LIT] * len(cur)
            else:
                shifted = self.shl_const(cur, shift)
            cur = self.mux_vec(sbit, shifted, cur)
            if shift >= len(cur):
                break
        return cur

    def shr_vec(self, vec: list[int], amt: list[int]) -> list[int]:
        cur = list(vec)
        for bit_idx, sbit in enumerate(amt):
            shift = 1 << bit_idx
            if shift >= len(cur):
                shifted = [FALSE_LIT] * len(cur)
            else:
                shifted = self.shr_const(cur, shift)
            cur = self.mux_vec(sbit, shifted, cur)
            if shift >= len(cur):
                break
        return cur

    def solve(self, assumptions: list[int] | None = None) -> SatResult:
        clauses = list(self._clauses)
        if assumptions:
            for lit in assumptions:
                clauses.append((lit,))
        return solve_cnf(clauses, num_vars=self._next_var - 1)


def int_to_vec(value: int, width: int) -> list[int]:
    return [TRUE_LIT if ((value >> i) & 1) else FALSE_LIT for i in range(width)]


def pad_vec(vec: list[int], width: int) -> list[int]:
    if len(vec) == width:
        return vec
    if len(vec) > width:
        return vec[:width]
    return list(vec) + ([FALSE_LIT] * (width - len(vec)))


def eval_vec_in_model(vec: list[int], model: dict[int, bool]) -> int:
    val = 0
    for i, lit in enumerate(vec):
        v = abs(lit)
        b = model.get(v, False)
        if lit < 0:
            b = not b
        if b:
            val |= 1 << i
    return val


def solve_cnf(clauses: list[tuple[int, ...]], num_vars: int) -> SatResult:
    """Iterative DPLL SAT solver with unit propagation and occurrence-weighted branching."""
    # Pre-index clause occurrences for fast unit propagation & branching
    pos_occ: dict[int, list[int]] = {v: [] for v in range(1, num_vars + 1)}
    neg_occ: dict[int, list[int]] = {v: [] for v in range(1, num_vars + 1)}
    for cid, cl in enumerate(clauses):
        for lit in cl:
            if lit > 0:
                pos_occ.setdefault(lit, []).append(cid)
            else:
                neg_occ.setdefault(-lit, []).append(cid)

    # Occurrence score for branching heuristic
    var_scores = {
        v: len(pos_occ.get(v, ())) + len(neg_occ.get(v, ()))
        for v in range(1, num_vars + 1)
    }
    ordered_vars = sorted(range(1, num_vars + 1), key=lambda v: var_scores[v], reverse=True)

    assignment: dict[int, bool] = {}
    trail: list[tuple[int, bool]] = []
    # Stack frames: (trail_mark, branch_var, tried_second_polarity)
    frames: list[tuple[int, int, bool]] = []

    decisions = 0
    propagations = 0

    def _unit_propagate(seed_vars: list[int] | None = None) -> bool:
        nonlocal propagations
        if seed_vars is None:
            candidate_cids = list(range(len(clauses)))
        else:
            seen_c: set[int] = set()
            candidate_cids = []
            for sv in seed_vars:
                for cid in pos_occ.get(sv, ()):
                    if cid not in seen_c:
                        seen_c.add(cid)
                        candidate_cids.append(cid)
                for cid in neg_occ.get(sv, ()):
                    if cid not in seen_c:
                        seen_c.add(cid)
                        candidate_cids.append(cid)

        queue = candidate_cids
        while queue:
            next_queue: list[int] = []
            queued_set: set[int] = set()
            for cid in queue:
                cl = clauses[cid]
                sat = False
                unassigned_lit = 0
                unassigned_cnt = 0
                for lit in cl:
                    v = abs(lit)
                    val = assignment.get(v)
                    if val is None:
                        unassigned_lit = lit
                        unassigned_cnt += 1
                        if unassigned_cnt > 1:
                            break
                    elif (lit > 0 and val) or (lit < 0 and not val):
                        sat = True
                        break
                if sat:
                    continue
                if unassigned_cnt == 0:
                    return False
                if unassigned_cnt == 1:
                    v = abs(unassigned_lit)
                    b = unassigned_lit > 0
                    assignment[v] = b
                    trail.append((v, b))
                    propagations += 1
                    occ_list = neg_occ.get(v, ()) if b else pos_occ.get(v, ())
                    for ncid in occ_list:
                        if ncid not in queued_set:
                            queued_set.add(ncid)
                            next_queue.append(ncid)
            queue = next_queue
        return True

    def _pick_branch_var() -> int | None:
        # Prefer variables appearing in shortest unsatisfied clauses (MOM-like)
        best_len = 10**9
        best_var: int | None = None
        for cl in clauses:
            sat = False
            unassigned: list[int] = []
            for lit in cl:
                v = abs(lit)
                val = assignment.get(v)
                if val is None:
                    unassigned.append(v)
                elif (lit > 0 and val) or (lit < 0 and not val):
                    sat = True
                    break
            if not sat and unassigned:
                if len(unassigned) < best_len:
                    best_len = len(unassigned)
                    best_var = max(unassigned, key=lambda x: var_scores.get(x, 0))
                    if best_len == 2:
                        return best_var
        if best_var is not None:
            return best_var
        for v in ordered_vars:
            if v not in assignment:
                return v
        return None

    seed: list[int] | None = None
    while True:
        ok = _unit_propagate(seed)
        if ok:
            nxt = _pick_branch_var()
            if nxt is None:
                return SatResult(True, dict(assignment), decisions, propagations)
            decisions += 1
            mark = len(trail)
            pol = len(pos_occ.get(nxt, ())) >= len(neg_occ.get(nxt, ()))
            frames.append((mark, nxt, False))
            assignment[nxt] = pol
            trail.append((nxt, pol))
            seed = [nxt]
        else:
            # Backtrack
            while frames:
                mark, bvar, tried_alt = frames.pop()
                while len(trail) > mark:
                    v, _ = trail.pop()
                    assignment.pop(v, None)
                if not tried_alt:
                    alt_pol = len(pos_occ.get(bvar, ())) < len(neg_occ.get(bvar, ()))
                    frames.append((mark, bvar, True))
                    assignment[bvar] = alt_pol
                    trail.append((bvar, alt_pol))
                    seed = [bvar]
                    break
            else:
                return SatResult(False, {}, decisions, propagations)
