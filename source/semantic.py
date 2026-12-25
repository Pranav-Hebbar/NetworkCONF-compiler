"""Phase 3 - Semantic analysis and scoped Symbol Table.

Walks the AST once and checks
  * undeclared variables / assignments to undeclared variables
  * redeclaration inside one scope, duplicate `interface` blocks,
    duplicate properties inside one interface block
  * type compatibility (int / ip / string / bool) for declarations,
    assignments, operators, conditions and interface properties
  * domain ranges: VLAN 1-4094, port 1-65535, MTU 68-9216
    (checked whenever the value is a compile-time constant)
  * constant division / modulo by zero
Warnings: unused variables, conditions that are always true/false.

Scopes:  global  ->  for@Lnn / if@Lnn / else@Lnn (nested blocks)
                 ->  interface <name>   (properties live here)

VIVA TIP: all domain rules are in the tables just below - edit and re-run.
"""
from dataclasses import dataclass
import ast_nodes as A
from common import (Diag, eval_binop, eval_unop, ARITH_OPS, REL_OPS, EQ_OPS,
                    LOGIC_OPS, DEFAULT_VALUES)

INT, IP, STR, BOOL, ERR = "int", "ip", "string", "bool", "<error>"

# ---------------------------------------------------------------------------
# DOMAIN RULES  (edit here)
# ---------------------------------------------------------------------------
PROP_TYPES = {"ip_addr": IP, "vlan": INT, "status": BOOL,
              "mtu": INT, "description": STR}
PROP_RANGES = {                      # property -> (low, high, human name)
    "vlan": (1, 4094, "VLAN ID"),
    "mtu": (68, 9216, "MTU"),
}
PORT_RANGE = (1, 65535)
# Set to e.g. 1024 to make privileged ports (< 1024) an error:
PRIVILEGED_PORT_LIMIT = None


@dataclass(eq=False)
class Symbol:
    name: str
    type: str
    kind: str            # variable | loop variable | property
    scope: str
    value: object        # compile-time value at declaration (None = runtime)
    line: int
    tac: str             # unique name used in TAC / target code
    cur: object = None   # flow-sensitive constant value while analysing
    mutable: bool = False
    used: bool = False
    assigned: bool = True      # False for `int a;` until the first assignment/input
    warned: bool = False


class Scope:
    def __init__(self, name, parent=None):
        self.name, self.parent, self.syms = name, parent, {}

    def lookup(self, name):
        s = self
        while s:
            if name in s.syms:
                return s.syms[name]
            s = s.parent
        return None


def assigned_names(stmts):
    """Names that may be re-assigned anywhere inside `stmts`."""
    for s in stmts:
        if isinstance(s, (A.Assign, A.Input)):
            yield s.name
        elif isinstance(s, A.If):
            yield from assigned_names(s.then_body)
            if s.else_body:
                yield from assigned_names(s.else_body)
        elif isinstance(s, A.For):
            yield from assigned_names([s.init, s.step])
            yield from assigned_names(s.body)


class Analyzer:
    def __init__(self):
        self.diags = []
        self.symbols = []                 # every symbol, in declaration order
        self.global_scope = Scope("global")
        self.scope = self.global_scope
        self.tac_names = set()
        self.interfaces = {}              # name -> line of first definition

    # ----------------------------- utilities -------------------------------
    def error(self, line, msg):
        self.diags.append(Diag("Semantic", line, 0, msg))

    def warn(self, line, msg):
        self.diags.append(Diag("Semantic", line, 0, msg, warning=True))

    def push(self, name):
        self.scope = Scope(name, self.scope)

    def pop(self):
        self.scope = self.scope.parent

    def declare(self, name, typ, kind, line, value):
        if name in self.scope.syms:
            first = self.scope.syms[name]
            self.error(line, f"redeclaration of '{name}' in scope '{self.scope.name}' "
                             f"(first declared at line {first.line})")
            return None
        tac, n = name, 1
        while tac in self.tac_names:
            n += 1
            tac = f"{name}_{n}"
        self.tac_names.add(tac)
        sym = Symbol(name, typ, kind, self.scope.name, value, line, tac, cur=value)
        self.scope.syms[name] = sym
        self.symbols.append(sym)
        return sym

    def invalidate(self, names):
        for n in names:
            sym = self.scope.lookup(n)
            if sym:
                sym.cur = None

    def check_range(self, line, what, value, lo, hi):
        if value is not None and not (lo <= value <= hi):
            self.error(line, f"invalid {what} {value}: must be between {lo} and {hi}")

    # ----------------------------- expressions -----------------------------
    def expr(self, n):
        """Return (type, compile-time value or None); annotates the node."""
        t, v = self._expr(n)
        n.type, n.cval = t, v
        return t, v

    def _expr(self, n):
        if isinstance(n, A.IntLit):
            return INT, n.value
        if isinstance(n, A.IpLit):
            return IP, n.value
        if isinstance(n, A.StrLit):
            return STR, n.value
        if isinstance(n, A.BoolLit):
            return BOOL, n.value
        if isinstance(n, A.Ident):
            sym = self.scope.lookup(n.name)
            if sym is None:
                self.error(n.line, f"undeclared variable '{n.name}'")
                return ERR, None
            sym.used = True
            n.sym = sym
            if not sym.assigned and not sym.warned:
                sym.warned = True
                self.warn(n.line, f"variable '{n.name}' is used before it is assigned "
                                  f"(default value {DEFAULT_VALUES[sym.type]!r} is used)")
            return sym.type, sym.cur
        if isinstance(n, A.UnaryOp):
            t, v = self.expr(n.operand)
            if n.op == "-":
                if t not in (INT, ERR):
                    self.error(n.line, f"unary '-' requires an int operand, got {t}")
                return INT, (eval_unop("-", v) if t == INT and v is not None else None)
            if t not in (BOOL, INT, ERR):
                self.error(n.line, f"unary '!' requires a bool or int operand, got {t}")
            return BOOL, (eval_unop("!", v) if t in (BOOL, INT) and v is not None else None)
        if isinstance(n, A.BinOp):
            return self.binop(n)
        raise AssertionError(f"unknown expression node {n!r}")

    def binop(self, n):
        lt, lv = self.expr(n.left)
        rt, rv = self.expr(n.right)
        op, bad = n.op, False
        if ERR in (lt, rt):
            bad = True                      # already reported, avoid cascades
        elif op in ARITH_OPS | REL_OPS:
            if lt != INT or rt != INT:
                bad = True
                self.error(n.line, f"operator '{op}' requires int operands, got {lt} and {rt}")
        elif op in EQ_OPS:
            if lt != rt:
                bad = True
                self.error(n.line, f"cannot compare {lt} with {rt} using '{op}'")
        elif op in LOGIC_OPS:
            if lt not in (BOOL, INT) or rt not in (BOOL, INT):
                bad = True
                self.error(n.line, f"operator '{op}' requires bool or int operands, got {lt} and {rt}")
        rtype = INT if op in ARITH_OPS else BOOL
        if op in ("/", "%") and not bad and rv == 0:
            self.error(n.line, f"constant division by zero in '{op}' expression")
            return rtype, None
        if bad or lv is None or rv is None:
            return rtype, None
        return rtype, eval_binop(op, lv, rv)

    def check_cond(self, node, what):
        t, v = self.expr(node)
        if t not in (BOOL, INT, ERR):
            self.error(node.line, f"condition of '{what}' must be bool or int, got {t}")
            return None
        return v

    # ----------------------------- statements ------------------------------
    def body(self, stmts):
        for s in stmts:
            self.stmt(s)

    def stmt(self, s):
        if isinstance(s, A.VarDecl):
            self.var_decl(s)
        elif isinstance(s, A.Assign):
            self.assign(s)
        elif isinstance(s, A.InterfaceBlock):
            self.interface(s)
        elif isinstance(s, A.Firewall):
            self.firewall(s)
        elif isinstance(s, A.Print):
            self.expr(s.value)
        elif isinstance(s, A.Input):
            self.input_stmt(s)
        elif isinstance(s, A.If):
            self.if_stmt(s)
        elif isinstance(s, A.For):
            self.for_stmt(s)

    def var_decl(self, s, kind="variable"):
        if s.init is None:                       # `int a;`  -> default value
            s.sym = self.declare(s.name, s.vtype, kind, s.line, DEFAULT_VALUES[s.vtype])
            if s.sym:
                s.sym.assigned = False
            return
        t, v = self.expr(s.init)
        ok = t in (s.vtype, ERR)
        if not ok:
            self.error(s.line, f"type mismatch: cannot initialise {s.vtype} '{s.name}' "
                               f"with a {t} value")
        s.sym = self.declare(s.name, s.vtype, kind, s.line, v if t == s.vtype else None)

    def assign(self, s):
        t, v = self.expr(s.value)
        sym = self.scope.lookup(s.name)
        if sym is None:
            self.error(s.line, f"assignment to undeclared variable '{s.name}'")
            return
        s.sym = sym
        sym.mutable = True
        sym.assigned = True
        if t not in (sym.type, ERR):
            self.error(s.line, f"type mismatch: cannot assign {t} to {sym.type} "
                               f"variable '{s.name}'")
            sym.cur = None
        else:
            sym.cur = v

    def interface(self, s):
        if s.name in self.interfaces:
            self.error(s.line, f"duplicate interface '{s.name}' "
                               f"(first defined at line {self.interfaces[s.name]})")
        else:
            self.interfaces[s.name] = s.line
        self.push(f"interface {s.name}")
        seen = {}
        for p in s.props:
            t, v = self.expr(p.value)
            want = PROP_TYPES[p.prop]
            if t not in (want, ERR):
                self.error(p.line, f"type mismatch: property '{p.prop}' expects {want}, got {t}")
                v = None
            if p.prop in seen:
                self.error(p.line, f"property '{p.prop}' assigned more than once in "
                                   f"interface '{s.name}' (first at line {seen[p.prop]})")
            else:
                seen[p.prop] = p.line
            if p.prop in PROP_RANGES and t == INT:
                lo, hi, human = PROP_RANGES[p.prop]
                self.check_range(p.line, human, v, lo, hi)
            if p.prop not in self.scope.syms:
                p.sym = self.declare(p.prop, want, "property", p.line, v)
        self.pop()

    def firewall(self, s):
        t, v = self.expr(s.port)
        if t not in (INT, ERR):
            self.error(s.line, f"firewall port must be int, got {t}")
            return
        lo, hi = PORT_RANGE
        self.check_range(s.line, "port number", v, lo, hi)
        if PRIVILEGED_PORT_LIMIT and v is not None and v < PRIVILEGED_PORT_LIMIT:
            self.error(s.line, f"port {v} is privileged (< {PRIVILEGED_PORT_LIMIT})")

    def input_stmt(self, s):
        sym = self.scope.lookup(s.name)
        if sym is None:
            self.error(s.line, f"input() into undeclared variable '{s.name}'")
            return
        s.sym = sym
        sym.mutable = True
        sym.assigned = True
        sym.cur = None                 # value is only known at run time

    def snapshot(self):
        return {sym: sym.cur for sym in self.symbols}

    @staticmethod
    def restore(snap):
        for sym, val in snap.items():
            sym.cur = val

    def if_stmt(self, s):
        cv = self.check_cond(s.cond, "if")
        if cv is not None:
            if cv:
                self.warn(s.line, "condition is always true" +
                          ("; the else branch is unreachable" if s.else_body else ""))
            else:
                self.warn(s.line, "condition is always false; the then branch is unreachable")
        snap = self.snapshot()
        self.push(f"if@L{s.line}")
        self.body(s.then_body)
        self.pop()
        self.restore(snap)
        if s.else_body is not None:
            self.push(f"else@L{s.line}")
            self.body(s.else_body)
            self.pop()
            self.restore(snap)
        self.invalidate(list(assigned_names(s.then_body)) +
                        list(assigned_names(s.else_body or [])))

    def for_stmt(self, s):
        self.push(f"for@L{s.line}")
        if isinstance(s.init, A.VarDecl):
            self.var_decl(s.init, kind="loop variable")
            loop_vars = [s.init.name]
        else:
            self.assign(s.init)
            loop_vars = [s.init.name]
        # anything modified in the loop is unknown at the loop header
        self.invalidate(loop_vars + list(assigned_names(s.body)) +
                        list(assigned_names([s.step])))
        self.check_cond(s.cond, "for")
        self.body(s.body)
        self.assign(s.step)
        self.pop()
        self.invalidate(list(assigned_names(s.body)) + list(assigned_names([s.init, s.step])))

    # ------------------------------ driver ---------------------------------
    def run(self, tree):
        self.body(tree.body)
        for sym in self.symbols:
            if sym.kind != "property" and not sym.used:
                self.warn(sym.line, f"variable '{sym.name}' is declared but never used")
        return self.symbols, self.diags


def analyze(tree):
    return Analyzer().run(tree)


def fmt_value(sym):
    if sym.mutable:
        return "<runtime>" if sym.kind == "loop variable" else f"{sym.value} (mutable)"
    if sym.value is None:
        return "<runtime>"
    if sym.type == BOOL:
        return "up" if sym.value else "down"
    if sym.type == STR:
        return f'"{sym.value}"'
    return str(sym.value)


def format_symtab(symbols):
    hdr = f"{'Name':<14}{'Type':<8}{'Kind':<15}{'Scope':<18}{'Value':<22}{'Line':>4}"
    rows = [hdr, "-" * len(hdr)]
    for s in symbols:
        rows.append(f"{s.name:<14}{s.type:<8}{s.kind:<15}{s.scope:<18}{fmt_value(s):<22}{s.line:>4}")
    if not symbols:
        rows.append("(empty)")
    return "\n".join(rows)
