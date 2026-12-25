"""Unit, integration and differential tests.   python -m unittest discover -s tests -v"""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

import ast_nodes, codegen, lexer, optimizer, semantic, tac_gen, vm   # noqa: E402
import parser as nparser                                              # noqa: E402
from common import eval_binop                                         # noqa: E402


def front(src):
    toks, d1 = lexer.tokenize(src)
    tree, d2 = nparser.parse(toks) if not d1 else (None, [])
    return toks, tree, d1, d2


def to_tac(src):
    _, tree, d1, d2 = front(src)
    assert not d1 and not d2, (d1, d2)
    syms, d3 = semantic.analyze(tree)
    errs = [d for d in d3 if not d.warning]
    assert not errs, errs
    return tac_gen.generate(tree)


def run_code(code, inputs=()):
    dev, _ = vm.run(codegen.generate_target(code), list(inputs))
    return dev.output, dev.acl, dev.interfaces


class LexerTests(unittest.TestCase):
    def test_token_kinds_and_lines(self):
        toks, _, d, _ = front("// c\nint x = 192.168.1.1;\n")
        self.assertEqual([t.type for t in toks[:-1]],
                         ["TYPE", "IDENT", "OPERATOR", "IP_LIT", "SEPARATOR"])
        self.assertEqual(toks[0].line, 2)

    def test_bad_octet_and_illegal_char(self):
        _, _, d, _ = front("ip a = 1.2.3.256;\nint b = 1 @ 2;")
        self.assertEqual([(x.line, "octet" in x.msg or "illegal" in x.msg) for x in d],
                         [(1, True), (2, True)])

    def test_unterminated_string(self):
        _, _, d, _ = front('string s = "abc;')
        self.assertIn("unterminated", d[0].msg)

    def test_keywords_vs_identifiers(self):
        toks, *_ = front("print input port portx up")
        self.assertEqual([t.type for t in toks[:-1]],
                         ["KEYWORD", "KEYWORD", "KEYWORD", "IDENT", "BOOL_LIT"])


class ParserTests(unittest.TestCase):
    def test_precedence(self):
        _, tree, *_ = front("int x = 1 + 2 * 3;")
        init = tree.body[0].init
        self.assertEqual(init.op, "+")
        self.assertEqual(init.right.op, "*")

    def test_left_associativity(self):
        _, tree, *_ = front("int x = 10 - 3 - 2;")
        init = tree.body[0].init
        self.assertEqual((init.op, init.left.op), ("-", "-"))

    def test_missing_semicolon_reports_previous_line(self):
        *_, d = front("int a = 1\nint b = 2;")
        self.assertEqual(d[0].line, 1)
        self.assertIn("expected ';'", d[0].msg)

    def test_missing_brace(self):
        *_, d = front("interface e0 {\n vlan = 5;\n")
        self.assertTrue(any("expected '}'" in x.msg for x in d))

    def test_recovery_reports_multiple_errors(self):
        *_, d = front("int a = ;\nint b = 2\nint c = 3;")
        self.assertGreaterEqual(len(d), 2)


class SemanticTests(unittest.TestCase):
    def analyze(self, src):
        _, tree, *_ = front(src)
        return semantic.analyze(tree)

    def msgs(self, src):
        return [d.msg for d in self.analyze(src)[1] if not d.warning]

    def test_scopes(self):
        syms, _ = self.analyze("int i = 1; for (int i = 0; i < 2; i = i + 1) { }")
        self.assertEqual([(s.name, s.scope) for s in syms],
                         [("i", "global"), ("i", "for@L1")])
        self.assertNotEqual(syms[0].tac, syms[1].tac)

    def test_ranges(self):
        self.assertTrue(any("VLAN" in m for m in self.msgs("interface e { vlan = 0; }")))
        self.assertTrue(any("VLAN" in m for m in self.msgs("interface e { vlan = 4095; }")))
        self.assertEqual(self.msgs("interface e { vlan = 4094; }"), [])
        self.assertTrue(any("port" in m for m in self.msgs("firewall allow tcp port 0;")))
        self.assertTrue(any("port" in m for m in self.msgs("firewall allow tcp port 65536;")))

    def test_constant_value_tracking_through_loop(self):
        # n changes inside the loop, so the port is NOT a compile-time constant
        self.assertEqual(self.msgs("int n = 70000; for (int i=0;i<1;i=i+1){ n = 5; } firewall allow tcp port n;"), [])

    def test_division_by_zero(self):
        self.assertTrue(any("division" in m for m in self.msgs("int a = 4 / (2 - 2);")))

    def test_input_marks_variable_unknown(self):
        self.assertEqual(self.msgs("int n = 70000; input(n); firewall allow tcp port n;"), [])

    def test_symbol_values(self):
        syms, _ = self.analyze("int a = 2 * 3; interface e { vlan = a + 1; }")
        self.assertEqual([s.value for s in syms], [6, 7])


class ArithmeticTests(unittest.TestCase):
    def test_c_style_division(self):
        self.assertEqual(eval_binop("/", -7, 2), -3)
        self.assertEqual(eval_binop("%", -7, 2), -1)
        self.assertEqual(eval_binop("/", 7, -2), -3)


class OptimizerTests(unittest.TestCase):
    def opt(self, src):
        raw = to_tac(src)
        return raw, optimizer.optimize(raw)[0]

    def texts(self, code):
        return [str(i) for i in code]

    def test_constant_folding_and_propagation(self):
        _, o = self.opt("int b = 10; interface e { vlan = b + 20 * 2; }")
        self.assertIn("SET_VLAN e, 50", self.texts(o))

    def test_unreachable_branch_removed(self):
        _, o = self.opt("if (0) { firewall deny tcp port 22; } firewall allow tcp port 80;")
        self.assertEqual(self.texts(o), ["FW_ALLOW TCP 80"])

    def test_dead_assignment_removed(self):
        _, o = self.opt("int unused = 5; print(1);")
        self.assertEqual(self.texts(o), ["PRINT 1"])

    def test_loop_is_not_folded(self):
        _, o = self.opt("for (int i = 0; i < 3; i = i + 1) { print(i); }")
        t = " ".join(self.texts(o))
        self.assertIn("IF_FALSE", t)
        self.assertIn("GOTO L1", t)

    def test_input_blocks_folding(self):
        _, o = self.opt("int n = 3; input(n); print(n + 1);")
        self.assertTrue(any("+" in x for x in self.texts(o)))

    def test_cse_strength_algebra(self):
        raw, o = self.opt("int n = 1; input(n); int a = n * 2; int b = n * 2; "
                          "int c = (a + 0) * 1; int d = n - n; print(b + c); print(d);")
        t = self.texts(o)
        self.assertEqual(sum(x.endswith("= n + n") for x in t), 1)     # n*2 computed once (CSE)
        self.assertFalse(any("*" in x for x in t))
        self.assertIn("PRINT 0", t)
        self.assertLess(len(o), len(raw))

    def test_copy_propagation_respects_redefinition(self):
        _, o = self.opt("int a = 1; input(a); int b = a; a = a + 5; print(b); print(a);")
        out, _, _ = run_code(o, [10])
        self.assertEqual(out, ["10", "15"])


class VMTests(unittest.TestCase):
    def test_missing_input(self):
        with self.assertRaises(vm.VMError):
            vm.run("INPUT R1, int\nHALT\n", [])

    def test_bad_input_type(self):
        with self.assertRaises(vm.VMError):
            vm.run("INPUT R1, int\nHALT\n", ["abc"])
        with self.assertRaises(vm.VMError):
            vm.run("INPUT R1, ip\nHALT\n", ["1.2.3.999"])

    def test_infinite_loop_guard(self):
        with self.assertRaises(vm.VMError):
            vm.run("L1:\n    JMP L1\n")

    def test_runtime_range_checks(self):
        with self.assertRaises(vm.VMError):
            vm.run("CFG_IF e\nLOAD R1, 5000\nSET_VLAN R1\nHALT\n")
        with self.assertRaises(vm.VMError):
            vm.run("ACL_ADD PERMIT TCP 70000\nHALT\n")

    def test_bool_print_and_input(self):
        out, _, _ = run_code(to_tac("bool b = up; input(b); print(b); print(!b);"), ["down"])
        self.assertEqual(out, ["down", "up"])


class UninitialisedDeclTests(unittest.TestCase):
    def test_brief_example(self):
        src = "int a;\nint b;\na = 10;\nb = a + 20 * 2;\nprint(b);"
        raw = to_tac(src)
        self.assertEqual(run_code(raw)[0], ["50"])
        opt = optimizer.optimize(raw)[0]
        self.assertEqual([str(i) for i in opt], ["PRINT 50"])

    def test_defaults(self):
        out, _, _ = run_code(to_tac('int i; bool b; string s; ip p; print(i); print(b); print(s); print(p);'))
        self.assertEqual(out, ["0", "down", "", "0.0.0.0"])

    def test_use_before_assign_warning(self):
        _, tree, *_ = front("int a; print(a); a = 1; print(a);")
        _, diags = semantic.analyze(tree)
        w = [d for d in diags if d.warning and "before it is assigned" in d.msg]
        self.assertEqual(len(w), 1)                      # reported once per variable
        _, tree, *_ = front("int a; a = 1; print(a);")
        self.assertFalse([d for d in semantic.analyze(tree)[1] if "before" in d.msg])

    def test_loop_assigned_value_not_folded(self):
        raw = to_tac("int a; for (int i = 0; i < 3; i = i + 1) { a = a + 1; } print(a);")
        self.assertEqual(run_code(optimizer.optimize(raw)[0])[0], ["3"])


# ---------------------------------------------------------------------------
# Differential test: optimized code must behave exactly like unoptimized code
# ---------------------------------------------------------------------------
class Gen:
    def __init__(self, rnd):
        self.r = rnd
        self.vars = ["a", "b", "c", "d"]

    def num(self):
        return self.r.choice(["0", "1", "2", "3", "5", "7", "10", "100"])

    def iexpr(self, depth=0):
        if depth > 2 or self.r.random() < 0.3:
            return self.r.choice(self.vars) if self.r.random() < 0.6 else self.num()
        op = self.r.choice(["+", "-", "*", "*", "+"])
        return f"({self.iexpr(depth + 1)} {op} {self.iexpr(depth + 1)})"

    def bexpr(self):
        c = f"({self.iexpr()} {self.r.choice(['<', '<=', '>', '>=', '==', '!='])} {self.iexpr()})"
        if self.r.random() < 0.3:
            return f"({c} {self.r.choice(['&&', '||'])} {self.bexpr()})"
        return c if self.r.random() > 0.15 else f"!{c}"

    def stmts(self, depth, n):
        return "\n".join(self.stmt(depth) for _ in range(n))

    def stmt(self, depth):
        k = self.r.random()
        if k < 0.30:
            rhs = self.r.choice(self.vars) if self.r.random() < 0.4 else self.iexpr()   # 40% pure copies
            return f"{self.r.choice(self.vars)} = {rhs};"
        if k < 0.50:
            return f"print({self.iexpr()});"
        if k < 0.58:
            return f"firewall {self.r.choice(['allow', 'deny'])} tcp port {self.r.randint(1, 60000)};"
        if k < 0.64:
            return f"print({self.bexpr()});"
        if depth < 2 and k < 0.82:
            e = f" else {{\n{self.stmts(depth + 1, 2)}\n}}" if self.r.random() < 0.6 else ""
            return f"if ({self.bexpr()}) {{\n{self.stmts(depth + 1, 2)}\n}}{e}"
        if depth < 2 and k < 0.92:
            v = f"k{depth}"
            return (f"for (int {v} = 0; {v} < {self.r.randint(0, 3)}; {v} = {v} + 1) {{\n"
                    f"{self.stmts(depth + 1, 2)}\nprint({v});\n}}")
        return f"print({self.r.choice(self.vars)});"

    def program(self):
        head = "\n".join(f"int {v} = {self.num()};" for v in self.vars) + "\ninput(a);\ninput(c);\n"
        return head + self.stmts(0, self.r.randint(4, 9))


class DifferentialTests(unittest.TestCase):
    def test_optimizer_preserves_behaviour(self):
        rnd = random.Random(20260101)
        shrunk = 0
        for n in range(300):
            src = Gen(rnd).program()
            try:
                raw = to_tac(src)
            except AssertionError as e:
                self.fail(f"generator produced invalid program #{n}: {e}\n{src}")
            opt = optimizer.optimize(raw)[0]
            ins = [str(rnd.randint(-20, 20)), str(rnd.randint(-20, 20))]
            want = run_code(raw, ins)[:2]
            got = run_code(opt, ins)[:2]
            self.assertEqual(want, got, f"program #{n} differs\n{src}\nraw:\n{tac_gen.format_tac(raw)}"
                                        f"\nopt:\n{tac_gen.format_tac(opt)}")
            shrunk += len(opt) < len(raw)
        self.assertGreater(shrunk, 150)


if __name__ == "__main__":
    unittest.main()
