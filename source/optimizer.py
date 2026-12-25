"""Phase 5 - TAC optimization: three passes (five techniques), run to a fixed point.

PASS 1  Constant folding & propagation  (+ algebraic simplification, strength reduction)
        Global forward data-flow analysis over basic blocks (meet = keep a
        constant only if every incoming path agrees). Known constants are
        substituted, constant expressions evaluated at compile time, and
        IF_FALSE on a constant condition becomes GOTO or disappears.
        Algebraic identities: x+0, 0+x, x-0, x*1, 1*x, x/1 -> x;  x*0 -> 0;  x-x -> 0.
        Strength reduction: x*2 -> x+x.

PASS 2  Copy propagation & common-subexpression elimination (local, per basic block)
        `b = a; use(b)` -> `use(a)`;  a repeated `a op b` reuses the earlier result.

PASS 3  Dead-code elimination
        a) unreachable basic blocks (e.g. firewall rules in a constant-false
           branch) are removed;
        b) GOTOs to the very next label and unreferenced labels are removed;
        c) dead assignments: mark-and-sweep from side-effecting instructions
           (SET_*, FW_*, PRINT, IF_FALSE); definitions of never-needed variables go.
"""
from collections import deque
from dataclasses import replace
from common import eval_binop, eval_unop, BOOL_RESULT_OPS
from tac_gen import Const, Instr, uses, is_var, format_tac


# ---------------------------------------------------------------------------
# control-flow graph
# ---------------------------------------------------------------------------
def build_cfg(code):
    n = len(code)
    if n == 0:
        return [], [], {}
    leaders = {0}
    for i, ins in enumerate(code):
        if ins.op == "LABEL":
            leaders.add(i)
        if ins.op in ("GOTO", "IFFALSE") and i + 1 < n:
            leaders.add(i + 1)
    starts = sorted(leaders)
    blocks = [(s, starts[k + 1] if k + 1 < len(starts) else n)
              for k, s in enumerate(starts)]
    label_block = {code[s].a: bi for bi, (s, e) in enumerate(blocks)
                   if code[s].op == "LABEL"}
    succ = []
    for bi, (s, e) in enumerate(blocks):
        last = code[e - 1]
        nxt = [bi + 1] if bi + 1 < len(blocks) else []
        if last.op == "GOTO":
            succ.append([label_block[last.a]])
        elif last.op == "IFFALSE":
            succ.append([label_block[last.b]] + nxt)
        else:
            succ.append(nxt)
    return blocks, succ, label_block


def _bump(st, key, k=1):
    if st is not None:
        st[key] = st.get(key, 0) + k


def _sub(x, env, st):
    if is_var(x) and x in env:
        _bump(st, "propagated")
        return env[x]
    return x


def _is_int(x, n):
    return isinstance(x, Const) and x.type == "int" and x.value == n


def _simplify(op, a, b):
    """Algebraic identities on int operands; returns a replacement operand or None."""
    if op == "+":
        if _is_int(b, 0):
            return a
        if _is_int(a, 0):
            return b
    elif op == "-":
        if _is_int(b, 0):
            return a
        if is_var(a) and a == b:
            return Const(0, "int")
    elif op == "*":
        if _is_int(b, 1):
            return a
        if _is_int(a, 1):
            return b
        if _is_int(a, 0) or _is_int(b, 0):
            return Const(0, "int")
    elif op == "/":
        if _is_int(b, 1):
            return a
    return None


def rewrite(ins, env, st):
    """Propagate + fold one instruction, updating `env`. Returns a list."""
    o = ins.op
    if o == "ASSIGN":
        a = _sub(ins.a, env, st)
        if isinstance(a, Const):
            env[ins.dst] = a
        else:
            env.pop(ins.dst, None)
        return [replace(ins, a=a)]
    if o == "BIN":
        a, b = _sub(ins.a, env, st), _sub(ins.b, env, st)
        if isinstance(a, Const) and isinstance(b, Const):
            try:
                res = eval_binop(ins.opr, a.value, b.value)
            except ZeroDivisionError:
                env.pop(ins.dst, None)
                return [replace(ins, a=a, b=b)]
            c = Const(res, "bool" if ins.opr in BOOL_RESULT_OPS else "int")
            env[ins.dst] = c
            _bump(st, "folded")
            return [Instr("ASSIGN", dst=ins.dst, a=c)]
        simp = _simplify(ins.opr, a, b)
        if simp is not None:
            _bump(st, "simplified")
            if isinstance(simp, Const):
                env[ins.dst] = simp
            else:
                env.pop(ins.dst, None)
            return [Instr("ASSIGN", dst=ins.dst, a=simp)]
        env.pop(ins.dst, None)
        if ins.opr == "*" and is_var(a) and _is_int(b, 2):
            _bump(st, "strength")
            return [Instr("BIN", dst=ins.dst, a=a, b=a, opr="+")]
        if ins.opr == "*" and is_var(b) and _is_int(a, 2):
            _bump(st, "strength")
            return [Instr("BIN", dst=ins.dst, a=b, b=b, opr="+")]
        return [replace(ins, a=a, b=b)]
    if o == "UN":
        a = _sub(ins.a, env, st)
        if isinstance(a, Const):
            c = Const(eval_unop(ins.opr, a.value), "bool" if ins.opr == "!" else "int")
            env[ins.dst] = c
            _bump(st, "folded")
            return [Instr("ASSIGN", dst=ins.dst, a=c)]
        env.pop(ins.dst, None)
        return [replace(ins, a=a)]
    if o == "IFFALSE":
        a = _sub(ins.a, env, st)
        if isinstance(a, Const):
            _bump(st, "branches")
            return [] if a.value else [Instr("GOTO", a=ins.b)]
        return [replace(ins, a=a)]
    if o == "PRINT":
        return [replace(ins, a=_sub(ins.a, env, st))]
    if o == "INPUT":
        env.pop(ins.dst, None)          # value only known at run time
        return [ins]
    if o.startswith("SET_") or o.startswith("FW_"):
        return [replace(ins, b=_sub(ins.b, env, st))]
    return [ins]


def _meet(envs):
    if not envs:
        return {}
    out = {}
    for k, v in envs[0].items():
        if all(e.get(k) == v for e in envs[1:]):
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# PASS 1
# ---------------------------------------------------------------------------
def constant_fold_propagate(code, st):
    blocks, succ, _ = build_cfg(code)
    if not blocks:
        return code
    preds = [[] for _ in blocks]
    for b, ss in enumerate(succ):
        for s in ss:
            preds[s].append(b)
    IN, OUT = [None] * len(blocks), [None] * len(blocks)
    work, queued = deque([0]), {0}
    while work:
        b = work.popleft()
        queued.discard(b)
        envs = [OUT[p] for p in preds[b] if OUT[p] is not None]
        if b == 0:
            envs.append({})
        if not envs:
            continue
        IN[b] = _meet(envs)
        env = dict(IN[b])
        s, e = blocks[b]
        for ins in code[s:e]:
            rewrite(ins, env, None)
        if OUT[b] != env:
            OUT[b] = env
            for nx in succ[b]:
                if nx not in queued:
                    work.append(nx)
                    queued.add(nx)
    new = []
    for b, (s, e) in enumerate(blocks):
        env = dict(IN[b] or {})
        for ins in code[s:e]:
            new.extend(rewrite(ins, env, st))
    return new


# ---------------------------------------------------------------------------
# PASS 2 - copy propagation + common-subexpression elimination (block-local)
# ---------------------------------------------------------------------------
COMMUTATIVE = {"+", "*", "==", "!=", "&&", "||"}


def _defined(ins):
    return ins.dst if ins.op in ("ASSIGN", "BIN", "UN", "INPUT") else None


def _expr_key(ins):
    if ins.op == "UN":
        return ("UN", ins.opr, ins.a)
    a, b = ins.a, ins.b
    if ins.opr in COMMUTATIVE and repr(a) > repr(b):
        a, b = b, a
    return ("BIN", ins.opr, a, b)


def _subst_copies(ins, copies, st):
    def sub(x):
        if is_var(x) and x in copies:
            _bump(st, "copies")
            return copies[x]
        return x
    o = ins.op
    if o in ("ASSIGN", "UN", "IFFALSE", "PRINT"):
        return replace(ins, a=sub(ins.a))
    if o == "BIN":
        return replace(ins, a=sub(ins.a), b=sub(ins.b))
    if o.startswith("SET_") or o.startswith("FW_"):
        return replace(ins, b=sub(ins.b))
    return ins


def copy_prop_cse(code, st):
    blocks, _, _ = build_cfg(code)
    out = []
    for s, e in blocks:
        copies, exprs = {}, {}              # var -> var ;  expr key -> var holding it
        for ins in code[s:e]:
            ins = _subst_copies(ins, copies, st)
            key = _expr_key(ins) if ins.op in ("BIN", "UN") else None
            if key is not None and key in exprs and exprs[key] != ins.dst:
                _bump(st, "cse")
                ins = Instr("ASSIGN", dst=ins.dst, a=exprs[key])
                key = None
            d = _defined(ins)
            if d is not None:                # kill facts invalidated by this definition
                copies = {k: v for k, v in copies.items() if k != d and v != d}
                exprs = {k: v for k, v in exprs.items() if v != d and d not in k[2:]}
                if ins.op == "ASSIGN" and is_var(ins.a) and ins.a != d:
                    copies[d] = ins.a
                elif key is not None and d not in key[2:]:
                    exprs[key] = d
            out.append(ins)
    return out


# ---------------------------------------------------------------------------
# PASS 3 - dead-code elimination
# ---------------------------------------------------------------------------
def dead_code_eliminate(code, st):
    # (a) unreachable basic blocks
    blocks, succ, _ = build_cfg(code)
    if blocks:
        seen, stack = {0}, [0]
        while stack:
            for nx in succ[stack.pop()]:
                if nx not in seen:
                    seen.add(nx)
                    stack.append(nx)
        kept = []
        for bi, (s, e) in enumerate(blocks):
            if bi in seen:
                kept.extend(code[s:e])
            else:
                for ins in code[s:e]:
                    _bump(st, "unreachable")
                    if ins.op.startswith("FW_"):
                        _bump(st, "unreachable_fw")
        code = kept
    # (b) redundant GOTO-to-next-label, then unreferenced labels
    out = []
    for i, ins in enumerate(code):
        if ins.op == "GOTO":
            j, redundant = i + 1, False
            while j < len(code) and code[j].op == "LABEL":
                if code[j].a == ins.a:
                    redundant = True
                j += 1
            if redundant:
                _bump(st, "jumps")
                continue
        out.append(ins)
    code = out
    refs = {i.a for i in code if i.op == "GOTO"} | {i.b for i in code if i.op == "IFFALSE"}
    out = []
    for ins in code:
        if ins.op == "LABEL" and ins.a not in refs:
            _bump(st, "labels")
            continue
        out.append(ins)
    code = out
    # (c) dead assignments (mark & sweep)
    needed, changed = set(), True
    while changed:
        changed = False
        for ins in code:
            if ins.op in ("ASSIGN", "BIN", "UN") and ins.dst not in needed:
                continue
            for u in uses(ins):
                if u not in needed:
                    needed.add(u)
                    changed = True
    out = []
    for ins in code:
        if ins.op in ("ASSIGN", "BIN", "UN") and ins.dst not in needed:
            _bump(st, "dead_assign")
            continue
        out.append(ins)
    return out


# ---------------------------------------------------------------------------
# driver + reporting
# ---------------------------------------------------------------------------
def optimize(code):
    log, total, cur = [], {}, list(code)
    for it in range(1, 11):
        s1, s2, s3 = {}, {}, {}
        a1 = constant_fold_propagate(cur, s1)
        a2 = copy_prop_cse(a1, s2)
        a3 = dead_code_eliminate(a2, s3)
        log.append(
            f"Iteration {it}\n"
            f"  Pass 1 constant folding & propagation : "
            f"{s1.get('folded', 0)} folded, {s1.get('propagated', 0)} operand(s) propagated, "
            f"{s1.get('branches', 0)} constant branch(es) resolved, "
            f"{s1.get('simplified', 0)} algebraic simplification(s), "
            f"{s1.get('strength', 0)} strength reduction(s)\n"
            f"  Pass 2 copy propagation & CSE         : "
            f"{s2.get('copies', 0)} copy use(s) replaced, {s2.get('cse', 0)} common subexpression(s) eliminated\n"
            f"  Pass 3 dead-code elimination          : "
            f"{s3.get('unreachable', 0)} unreachable instr(s) removed "
            f"({s3.get('unreachable_fw', 0)} firewall rule(s)), "
            f"{s3.get('dead_assign', 0)} dead assignment(s), "
            f"{s3.get('jumps', 0)} redundant jump(s), {s3.get('labels', 0)} unused label(s)")
        for d in (s1, s2, s3):
            for key, v in d.items():
                total[key] = total.get(key, 0) + v
        if a3 == cur:
            break
        cur = a3
    log.append(f"Fixed point reached. TAC size: {len(code)} -> {len(cur)} instructions "
               f"({len(code) - len(cur)} removed)")
    return cur, "\n".join(log), total


def side_by_side(raw, opt, width=40):
    l = format_tac(raw).split("\n") if raw else []
    r = format_tac(opt).split("\n") if opt else []
    head = f"{'UNOPTIMIZED TAC (' + str(len(raw)) + ' instr)':<{width}} | OPTIMIZED TAC ({len(opt)} instr)"
    rows = [head, "-" * width + "-+-" + "-" * width]
    for i in range(max(len(l), len(r))):
        a = l[i] if i < len(l) else ""
        b = r[i] if i < len(r) else ""
        rows.append(f"{a:<{width}} | {b}")
    return "\n".join(rows)
