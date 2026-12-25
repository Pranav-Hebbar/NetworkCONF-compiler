"""AST node classes for NetConfLang, plus text and Graphviz dumpers."""


class Node:
    line = 0

    def label(self):
        return type(self).__name__

    def children(self):
        """List of (role, child_node)."""
        return []


class Stmt(Node):
    pass


# ----------------------------- program / blocks ----------------------------
class Program(Node):
    def __init__(self, body):
        self.body = body

    def children(self):
        return [("", s) for s in self.body]


class Block(Node):
    """Helper node that groups a statement list under a role name."""

    def __init__(self, role, stmts):
        self.role, self.stmts = role, stmts

    def label(self):
        return self.role

    def children(self):
        return [("", s) for s in self.stmts]


# ------------------------------- statements --------------------------------
class VarDecl(Stmt):
    def __init__(self, vtype, name, init, line):
        self.vtype, self.name, self.init, self.line = vtype, name, init, line
        self.sym = None

    def label(self):
        return f"VarDecl [{self.vtype} {self.name}]"

    def children(self):
        return [("init", self.init)] if self.init is not None else []


class Assign(Stmt):
    def __init__(self, name, value, line):
        self.name, self.value, self.line = name, value, line
        self.sym = None

    def label(self):
        return f"Assign [{self.name}]"

    def children(self):
        return [("value", self.value)]


class InterfaceBlock(Stmt):
    def __init__(self, name, props, line):
        self.name, self.props, self.line = name, props, line

    def label(self):
        return f"InterfaceBlock [{self.name}]"

    def children(self):
        return [("", p) for p in self.props]


class PropAssign(Stmt):
    def __init__(self, prop, value, line):
        self.prop, self.value, self.line = prop, value, line
        self.sym = None

    def label(self):
        return f"PropAssign [{self.prop}]"

    def children(self):
        return [("value", self.value)]


class Print(Stmt):
    def __init__(self, value, line):
        self.value, self.line = value, line

    def children(self):
        return [("value", self.value)]


class Input(Stmt):
    def __init__(self, name, line):
        self.name, self.line = name, line
        self.sym = None

    def label(self):
        return f"Input [{self.name}]"


class Firewall(Stmt):
    def __init__(self, action, proto, port, line):
        self.action, self.proto, self.port, self.line = action, proto, port, line

    def label(self):
        return f"Firewall [{self.action} {self.proto}]"

    def children(self):
        return [("port", self.port)]


class If(Stmt):
    def __init__(self, cond, then_body, else_body, line):
        self.cond, self.then_body, self.else_body, self.line = cond, then_body, else_body, line

    def children(self):
        kids = [("cond", self.cond), ("", Block("Then", self.then_body))]
        if self.else_body is not None:
            kids.append(("", Block("Else", self.else_body)))
        return kids


class For(Stmt):
    def __init__(self, init, cond, step, body, line):
        self.init, self.cond, self.step, self.body, self.line = init, cond, step, body, line

    def children(self):
        return [("init", self.init), ("cond", self.cond), ("step", self.step),
                ("", Block("Body", self.body))]


# ------------------------------- expressions -------------------------------
class IntLit(Node):
    def __init__(self, value, line):
        self.value, self.line = value, line

    def label(self):
        return f"IntLit {self.value}"


class IpLit(Node):
    def __init__(self, value, line):
        self.value, self.line = value, line

    def label(self):
        return f"IpLit {self.value}"


class StrLit(Node):
    def __init__(self, value, line):
        self.value, self.line = value, line

    def label(self):
        return f'StrLit "{self.value}"'


class BoolLit(Node):
    def __init__(self, value, line):
        self.value, self.line = value, line

    def label(self):
        return f"BoolLit {'up' if self.value else 'down'}"


class Ident(Node):
    def __init__(self, name, line):
        self.name, self.line = name, line
        self.sym = None

    def label(self):
        return f"Ident {self.name}"


class BinOp(Node):
    def __init__(self, op, left, right, line):
        self.op, self.left, self.right, self.line = op, left, right, line

    def label(self):
        return f"BinOp '{self.op}'"

    def children(self):
        return [("left", self.left), ("right", self.right)]


class UnaryOp(Node):
    def __init__(self, op, operand, line):
        self.op, self.operand, self.line = op, operand, line

    def label(self):
        return f"UnaryOp '{self.op}'"

    def children(self):
        return [("operand", self.operand)]


# --------------------------------- dumpers ---------------------------------
def dump(node, depth=0, role=""):
    """Indented text rendering of the AST."""
    tag = f"{role}: " if role else ""
    line_info = f"   (line {node.line})" if isinstance(node, Stmt) and node.line else ""
    out = ["  " * depth + tag + node.label() + line_info]
    for r, c in node.children():
        out.extend(dump(c, depth + 1, r))
    return out


def to_dot(root):
    """Graphviz DOT rendering of the AST."""
    out = ["digraph AST {", '  node [shape=box, fontname="Helvetica"];']
    counter = [0]

    def esc(s):
        return s.replace("\\", "\\\\").replace('"', '\\"')

    def walk(n):
        me = counter[0]
        counter[0] += 1
        out.append(f'  n{me} [label="{esc(n.label())}"];')
        for role, c in n.children():
            cid = walk(c)
            lab = f' [label="{esc(role)}"]' if role else ""
            out.append(f"  n{me} -> n{cid}{lab};")
        return me

    walk(root)
    out.append("}")
    return "\n".join(out)
