"""Phase 4 - Intermediate code: Three-Address Code (TAC) generation.

Also defines the TAC data model (Const, Instr) shared with the optimizer and
the code generator.

Instruction forms
    dst = a                 ASSIGN          dst = a op b     BIN
    dst = op a              UN              Lk:              LABEL
    GOTO Lk                 GOTO            IF_FALSE c GOTO Lk   IFFALSE
    INTERFACE eth0          INTERFACE       SET_VLAN eth0, t2    SET_*
    FW_ALLOW TCP t5         FW_ALLOW / FW_DENY
    PRINT t1                PRINT (type kept in .opr)    INPUT x   INPUT (type in .opr)
"""
from dataclasses import dataclass
import ast_nodes as A
from common import DEFAULT_VALUES


@dataclass(frozen=True)
class Const:
    value: object
    type: str            # int | ip | string | bool

    def __str__(self):
        if self.type == "string":
            return f'"{self.value}"'
        if self.type == "bool":
            return "up" if self.value else "down"
        return str(self.value)


@dataclass
class Instr:
    op: str
    dst: object = None
    a: object = None
    b: object = None
    opr: str = None      # operator for BIN / UN

    def __str__(self):
        o = self.op
        if o == "ASSIGN":
            return f"{self.dst} = {self.a}"
        if o == "BIN":
            return f"{self.dst} = {self.a} {self.opr} {self.b}"
        if o == "UN":
            return f"{self.dst} = {self.opr}{self.a}"
        if o == "LABEL":
            return f"{self.a}:"
        if o == "GOTO":
            return f"GOTO {self.a}"
        if o == "IFFALSE":
            return f"IF_FALSE {self.a} GOTO {self.b}"
        if o == "INTERFACE":
            return f"INTERFACE {self.a}"
        if o == "PRINT":
            return f"PRINT {self.a}"
        if o == "INPUT":
            return f"INPUT {self.dst}"
        if o.startswith("SET_"):
            return f"{o} {self.a}, {self.b}"
        if o.startswith("FW_"):
            return f"{o} {self.a} {self.b}"
        return o


SET_OPS = {"ip_addr": "SET_IP", "vlan": "SET_VLAN", "status": "SET_STATUS",
           "mtu": "SET_MTU", "description": "SET_DESC"}


def is_var(x):
    return isinstance(x, str)


def uses(ins):
    """Variable names read by an instruction."""
    o = ins.op
    if o in ("ASSIGN", "UN", "IFFALSE", "PRINT"):
        ops = [ins.a]
    elif o == "BIN":
        ops = [ins.a, ins.b]
    elif o.startswith("SET_"):
        ops = [ins.b]
    elif o.startswith("FW_"):
        ops = [ins.b]
    else:
        ops = []
    return [x for x in ops if is_var(x)]


class TACGen:
    def __init__(self):
        self.code = []
        self.ntemp = 0
        self.nlabel = 0

    def temp(self):
        self.ntemp += 1
        return f"t{self.ntemp}"

    def label(self):
        self.nlabel += 1
        return f"L{self.nlabel}"

    def emit(self, op, **kw):
        self.code.append(Instr(op, **kw))

    # ---------------------------- expressions ------------------------------
    def expr(self, n):
        if isinstance(n, A.IntLit):
            return Const(n.value, "int")
        if isinstance(n, A.IpLit):
            return Const(n.value, "ip")
        if isinstance(n, A.StrLit):
            return Const(n.value, "string")
        if isinstance(n, A.BoolLit):
            return Const(n.value, "bool")
        if isinstance(n, A.Ident):
            return n.sym.tac
        if isinstance(n, A.UnaryOp):
            a = self.expr(n.operand)
            t = self.temp()
            self.emit("UN", dst=t, a=a, opr=n.op)
            return t
        if isinstance(n, A.BinOp):
            l = self.expr(n.left)
            r = self.expr(n.right)
            t = self.temp()
            self.emit("BIN", dst=t, a=l, b=r, opr=n.op)
            return t
        raise AssertionError(n)

    # ---------------------------- statements -------------------------------
    def stmts(self, lst):
        for s in lst:
            self.stmt(s)

    def stmt(self, s):
        if isinstance(s, A.VarDecl):
            init = (Const(DEFAULT_VALUES[s.vtype], s.vtype) if s.init is None
                    else self.expr(s.init))
            self.emit("ASSIGN", dst=s.sym.tac, a=init)
        elif isinstance(s, A.Assign):
            self.emit("ASSIGN", dst=s.sym.tac, a=self.expr(s.value))
        elif isinstance(s, A.InterfaceBlock):
            self.emit("INTERFACE", a=s.name)
            for p in s.props:
                self.emit(SET_OPS[p.prop], a=s.name, b=self.expr(p.value))
        elif isinstance(s, A.Firewall):
            port = self.expr(s.port)
            self.emit("FW_" + s.action.upper(), a=s.proto.upper(), b=port)
        elif isinstance(s, A.Print):
            self.emit("PRINT", a=self.expr(s.value), opr=s.value.type)
        elif isinstance(s, A.Input):
            self.emit("INPUT", dst=s.sym.tac, opr=s.sym.type)
        elif isinstance(s, A.If):
            self.if_stmt(s)
        elif isinstance(s, A.For):
            self.for_stmt(s)

    def if_stmt(self, s):
        cond = self.expr(s.cond)
        l_else = self.label()
        self.emit("IFFALSE", a=cond, b=l_else)
        self.stmts(s.then_body)
        if s.else_body is not None:
            l_end = self.label()
            self.emit("GOTO", a=l_end)
            self.emit("LABEL", a=l_else)
            self.stmts(s.else_body)
            self.emit("LABEL", a=l_end)
        else:
            self.emit("LABEL", a=l_else)

    def for_stmt(self, s):
        self.stmt(s.init)
        l_top, l_end = self.label(), self.label()
        self.emit("LABEL", a=l_top)
        cond = self.expr(s.cond)
        self.emit("IFFALSE", a=cond, b=l_end)
        self.stmts(s.body)
        self.stmt(s.step)
        self.emit("GOTO", a=l_top)          # back-edge
        self.emit("LABEL", a=l_end)


def generate(tree):
    g = TACGen()
    g.stmts(tree.body)
    return g.code


def format_tac(code):
    lines = []
    for i, ins in enumerate(code, 1):
        text = str(ins) if ins.op == "LABEL" else "    " + str(ins)
        lines.append(f"{i:>3}  {text}")
    return "\n".join(lines) if lines else "(empty)"
