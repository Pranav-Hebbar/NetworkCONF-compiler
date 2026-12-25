"""Phase 2 - Syntax analysis: hand-written recursive descent parser.

Unambiguous, LL(1) context-free grammar (one function per non-terminal):

    program      -> { top_stmt } EOF
    top_stmt     -> interface_blk | stmt
    interface_blk-> 'interface' IDENT '{' { prop_assign } '}'
    prop_assign  -> PROPERTY '=' expr ';'
    stmt         -> var_decl | assign ';' | firewall | if_stmt | for_stmt
                  | print_stmt | input_stmt
    print_stmt   -> 'print' '(' expr ')' ';'
    input_stmt   -> 'input' '(' IDENT ')' ';'
    var_decl     -> TYPE IDENT [ '=' expr ] ';'      (no initialiser -> default value)
    assign       -> IDENT '=' expr
    firewall     -> 'firewall' ('allow'|'deny') ('tcp'|'udp') 'port' expr ';'
    if_stmt      -> 'if' '(' expr ')' block [ 'else' ( if_stmt | block ) ]
    for_stmt     -> 'for' '(' (TYPE IDENT '=' expr | assign) ';' expr ';' assign ')' block
    block        -> '{' { stmt } '}'
    TYPE         -> 'int' | 'ip' | 'string' | 'bool'

    expr         -> or_expr
    or_expr      -> and_expr  { '||' and_expr }
    and_expr     -> equality  { '&&' equality }
    equality     -> relational { ('=='|'!=') relational }
    relational   -> additive  { ('<'|'<='|'>'|'>=') additive }
    additive     -> term      { ('+'|'-') term }
    term         -> unary     { ('*'|'/'|'%') unary }
    unary        -> ('-'|'!') unary | primary
    primary      -> INT_LIT | IP_LIT | STRING_LIT | BOOL_LIT | IDENT | '(' expr ')'

Operator precedence is encoded by the layering of the expression rules, which
is what makes the grammar unambiguous. Errors are reported as
"expected X, found Y" with a line number, then panic-mode recovery
re-synchronises at ';' or at the start of the next statement.
"""
from ast_nodes import (Program, VarDecl, Assign, InterfaceBlock, PropAssign,
                       Firewall, If, For, Print, Input, IntLit, IpLit, StrLit, BoolLit,
                       Ident, BinOp, UnaryOp)
from common import Diag
from lexer import TYPES

NICE = {"IDENT": "identifier", "PROPERTY": "property name", "INT_LIT": "integer",
        "IP_LIT": "IPv4 address", "STRING_LIT": "string", "BOOL_LIT": "up/down"}

# tokens at which panic-mode recovery stops
SYNC_STOP = {"}", "interface", "firewall", "if", "for", "print", "input"} | TYPES


class ParseError(Exception):
    pass


class Parser:
    def __init__(self, tokens):
        self.toks = tokens
        self.pos = 0
        self.diags = []

    # ------------------------------ helpers --------------------------------
    @property
    def cur(self):
        return self.toks[self.pos]

    @property
    def prev(self):
        return self.toks[max(self.pos - 1, 0)]

    def advance(self):
        t = self.cur
        if t.kind != "EOF":
            self.pos += 1
        return t

    def check(self, *kinds):
        return self.cur.kind in kinds

    def match(self, *kinds):
        return self.advance() if self.check(*kinds) else None

    @staticmethod
    def describe(tok):
        return "end of file" if tok.kind == "EOF" else f"'{tok.lexeme}'"

    def fail(self, msg, use_prev=False):
        """Record a syntax error and abort the current production."""
        t = self.prev if use_prev else self.cur
        col = t.col + len(t.lexeme) if use_prev else t.col
        self.diags.append(Diag("Syntax", t.line, col, msg))
        raise ParseError()

    def expect(self, kind, context=""):
        if self.check(kind):
            return self.advance()
        want = NICE.get(kind, f"'{kind}'")
        msg = f"expected {want}" + (f" {context}" if context else "")
        msg += f", found {self.describe(self.cur)}"
        # a missing ';' ')' '}' is best reported on the line where it belongs
        use_prev = kind in (";", ")", "}") and (
            self.cur.kind == "EOF" or self.cur.line > self.prev.line)
        self.fail(msg, use_prev)

    def expect_close(self, open_tok, what):
        if self.check("}"):
            return self.advance()
        self.fail(f"expected '}}' to close {what} opened at line {open_tok.line}, "
                  f"found {self.describe(self.cur)}", use_prev=True)

    def synchronize(self):
        while not self.check("EOF"):
            if self.pos > 0 and self.prev.kind == ";":
                return
            if self.cur.kind in SYNC_STOP:
                return
            self.advance()

    # ------------------------------ program --------------------------------
    def parse_program(self):
        body = []
        while not self.check("EOF"):
            if self.check("}") and self.diags:
                self.advance()          # stray '}' left over after an earlier error: no cascade
                continue
            start = self.pos
            try:
                body.append(self.top_statement())
            except ParseError:
                self.synchronize()
                if self.pos == start:
                    self.advance()
        return Program(body)

    def top_statement(self):
        if self.check("interface"):
            return self.interface_block()
        return self.statement()

    # ----------------------------- statements ------------------------------
    def interface_block(self):
        kw = self.advance()
        name = self.expect("IDENT", "after 'interface'")
        open_tok = self.expect("{", "after interface name")
        props = []
        while not self.check("}", "EOF") and self.cur.kind not in SYNC_STOP:
            start = self.pos
            try:
                props.append(self.prop_assign())
            except ParseError:
                self.synchronize()
                if self.pos == start:
                    self.advance()
        self.expect_close(open_tok, f"interface block '{name.lexeme}'")
        return InterfaceBlock(name.lexeme, props, kw.line)

    def prop_assign(self):
        if not self.check("PROPERTY"):
            self.fail(f"expected property name (ip_addr, vlan, status, mtu, description) "
                      f"or '}}', found {self.describe(self.cur)}")
        p = self.advance()
        self.expect("=", f"after property '{p.lexeme}'")
        value = self.expression()
        self.expect(";", f"after value of '{p.lexeme}'")
        return PropAssign(p.lexeme, value, p.line)

    def statement(self):
        k = self.cur.kind
        if k in TYPES:
            return self.var_decl()
        if k == "IDENT":
            a = self.assignment()
            self.expect(";", "after assignment")
            return a
        if k == "firewall":
            return self.firewall()
        if k == "if":
            return self.if_stmt()
        if k == "for":
            return self.for_stmt()
        if k == "print":
            return self.print_stmt()
        if k == "input":
            return self.input_stmt()
        if k == "interface":
            self.fail("interface blocks are only allowed at the top level")
        self.fail(f"unexpected {self.describe(self.cur)} at the start of a statement")

    def block(self, what):
        open_tok = self.expect("{", f"to open {what}")
        stmts = []
        while not self.check("}", "EOF"):
            start = self.pos
            try:
                stmts.append(self.statement())
            except ParseError:
                self.synchronize()
                if self.pos == start:
                    self.advance()
        self.expect_close(open_tok, what)
        return stmts

    def var_decl(self, need_semi=True):
        t = self.advance()
        name = self.expect("IDENT", f"after type '{t.lexeme}'")
        init = self.expression() if self.match("=") else None
        if need_semi:
            self.expect(";", "after variable declaration")
        return VarDecl(t.lexeme, name.lexeme, init, t.line)

    def assignment(self):
        name = self.expect("IDENT")
        self.expect("=", f"after '{name.lexeme}'")
        return Assign(name.lexeme, self.expression(), name.line)

    def firewall(self):
        kw = self.advance()
        if not self.check("allow", "deny"):
            self.fail(f"expected 'allow' or 'deny' after 'firewall', found {self.describe(self.cur)}")
        action = self.advance().lexeme
        if not self.check("tcp", "udp"):
            self.fail(f"expected protocol 'tcp' or 'udp', found {self.describe(self.cur)}")
        proto = self.advance().lexeme
        self.expect("port", "after protocol")
        port = self.expression()
        self.expect(";", "after firewall rule")
        return Firewall(action, proto, port, kw.line)

    def print_stmt(self):
        kw = self.advance()
        self.expect("(", "after 'print'")
        value = self.expression()
        self.expect(")", "after print argument")
        self.expect(";", "after print statement")
        return Print(value, kw.line)

    def input_stmt(self):
        kw = self.advance()
        self.expect("(", "after 'input'")
        name = self.expect("IDENT", "(a declared variable) inside input(...)")
        self.expect(")", "after input variable")
        self.expect(";", "after input statement")
        return Input(name.lexeme, kw.line)

    def if_stmt(self):
        kw = self.advance()
        self.expect("(", "after 'if'")
        cond = self.expression()
        self.expect(")", "after if-condition")
        then_body = self.block("'if' body")
        else_body = None
        if self.match("else"):
            if self.check("if"):
                else_body = [self.if_stmt()]
            else:
                else_body = self.block("'else' body")
        return If(cond, then_body, else_body, kw.line)

    def for_stmt(self):
        kw = self.advance()
        self.expect("(", "after 'for'")
        if self.check(*TYPES):
            init = self.var_decl(need_semi=False)
        elif self.check("IDENT"):
            init = self.assignment()
        else:
            self.fail(f"expected loop initialiser, found {self.describe(self.cur)}")
        self.expect(";", "after for-initialiser")
        cond = self.expression()
        self.expect(";", "after for-condition")
        if not self.check("IDENT"):
            self.fail(f"expected loop step assignment, found {self.describe(self.cur)}")
        step = self.assignment()
        self.expect(")", "after for-step")
        body = self.block("'for' body")
        return For(init, cond, step, body, kw.line)

    # ----------------------------- expressions -----------------------------
    def expression(self):
        return self.or_expr()

    def _binary(self, sub, *ops):
        left = sub()
        while self.check(*ops):
            op = self.advance()
            left = BinOp(op.lexeme, left, sub(), op.line)
        return left

    def or_expr(self):
        return self._binary(self.and_expr, "||")

    def and_expr(self):
        return self._binary(self.equality, "&&")

    def equality(self):
        return self._binary(self.relational, "==", "!=")

    def relational(self):
        return self._binary(self.additive, "<", "<=", ">", ">=")

    def additive(self):
        return self._binary(self.term, "+", "-")

    def term(self):
        return self._binary(self.unary, "*", "/", "%")

    def unary(self):
        if self.check("-", "!"):
            op = self.advance()
            return UnaryOp(op.lexeme, self.unary(), op.line)
        return self.primary()

    def primary(self):
        t = self.cur
        if t.kind == "INT_LIT":
            self.advance()
            return IntLit(t.value, t.line)
        if t.kind == "IP_LIT":
            self.advance()
            return IpLit(t.value, t.line)
        if t.kind == "STRING_LIT":
            self.advance()
            return StrLit(t.value, t.line)
        if t.kind == "BOOL_LIT":
            self.advance()
            return BoolLit(t.value, t.line)
        if t.kind == "IDENT":
            self.advance()
            return Ident(t.lexeme, t.line)
        if t.kind == "(":
            self.advance()
            e = self.expression()
            self.expect(")", "to close parenthesised expression")
            return e
        self.fail(f"expected an expression, found {self.describe(t)}")


def parse(tokens):
    p = Parser(tokens)
    tree = p.parse_program()
    return tree, p.diags
