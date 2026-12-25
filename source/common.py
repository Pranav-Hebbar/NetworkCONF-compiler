"""Shared helpers used by every phase of the NetConfLang compiler.

* Diag          - one diagnostic message (error or warning) with a line number
* eval_binop    - the single definition of operator semantics, reused by the
                  semantic analyzer (compile-time evaluation), the optimizer
                  (constant folding) and the Network VM (run-time execution)
"""
from dataclasses import dataclass


@dataclass
class Diag:
    phase: str          # "Lexical" | "Syntax" | "Semantic"
    line: int
    col: int
    msg: str
    warning: bool = False

    def __str__(self):
        kind = "Warning" if self.warning else "Error"
        loc = f"line {self.line}" + (f", col {self.col}" if self.col else "")
        return f"[{self.phase} {kind}] {loc}: {self.msg}"


# value of a variable declared without an initialiser:  int a;
DEFAULT_VALUES = {"int": 0, "bool": 0, "string": "", "ip": "0.0.0.0"}

ARITH_OPS = {"+", "-", "*", "/", "%"}
REL_OPS = {"<", "<=", ">", ">="}
EQ_OPS = {"==", "!="}
LOGIC_OPS = {"&&", "||"}
BOOL_RESULT_OPS = REL_OPS | EQ_OPS | LOGIC_OPS


def wrap32(v):
    """int is a 32-bit signed integer: arithmetic wraps around (two's complement)."""
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def c_div(a, b):
    """Integer division truncating toward zero (C semantics)."""
    if b == 0:
        raise ZeroDivisionError("division by zero")
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def eval_binop(op, a, b):
    """Apply a binary operator to two Python values. Booleans are 0/1."""
    if op == "+":
        return wrap32(a + b)
    if op == "-":
        return wrap32(a - b)
    if op == "*":
        return wrap32(a * b)
    if op == "/":
        return wrap32(c_div(a, b))
    if op == "%":
        return wrap32(a - c_div(a, b) * b)
    if op == "<":
        return int(a < b)
    if op == "<=":
        return int(a <= b)
    if op == ">":
        return int(a > b)
    if op == ">=":
        return int(a >= b)
    if op == "==":
        return int(a == b)
    if op == "!=":
        return int(a != b)
    if op == "&&":
        return int(bool(a) and bool(b))
    if op == "||":
        return int(bool(a) or bool(b))
    raise ValueError(f"unknown binary operator {op!r}")


def eval_unop(op, a):
    if op == "-":
        return wrap32(-a)
    if op == "!":
        return int(not a)
    raise ValueError(f"unknown unary operator {op!r}")
