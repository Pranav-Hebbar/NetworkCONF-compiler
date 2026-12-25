#!/usr/bin/env python3
"""Test runner: compiles every testcase and checks the expected behaviour.

    python run_tests.py          # prints a PASS/FAIL table, exit 1 on failure
Writes outputs/test_report.txt.
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(ROOT, "source", "main.py")


def read(case, artifact):
    p = os.path.join(ROOT, "outputs", case, artifact)
    return open(p).read() if os.path.exists(p) else ""


def has(case, artifact, *needles):
    t = read(case, artifact)
    return all(n in t for n in needles)


def lacks(case, artifact, *needles):
    t = read(case, artifact)
    return not any(n in t for n in needles)


def tac_len(case, artifact):
    return len([l for l in read(case, artifact).splitlines() if l.strip()])


# name -> (expected exit code, expected text in stdout, extra check(case) -> bool, description)
CASES = {
    "valid_1_basic": (0, "compiled through all 6 phases",
        lambda c: has(c, "target.cli", "CFG_IF eth0", "SET_VLAN", "SET_IP", "SET_STATUS")
                  and has(c, "running_config.txt", "ip address 192.168.1.1", "access vlan 10", "no shutdown"),
        "scalars + interface -> valid VM code & config"),
    "valid_2_fold": (0, "compiled through all 6 phases",
        lambda c: has(c, "tac_opt.txt", "SET_VLAN eth0, 50", "SET_MTU eth0, 1600", "FW_ALLOW TCP 120", "FW_ALLOW UDP 500")
                  and lacks(c, "tac_opt.txt", " * ", " + ")
                  and tac_len(c, "tac_opt.txt") < tac_len(c, "tac_raw.txt"),
        "10 + 20*2 folded to 50; all arithmetic gone"),
    "valid_3_branch": (0, "compiled through all 6 phases",
        lambda c: has(c, "tac_raw.txt", "IF_FALSE", "GOTO", "L1:") and has(c, "target.cli", "JZ", "JMP")
                  and has(c, "running_config.txt", "permit tcp any any eq 80", "permit udp any any eq 800",
                          "deny tcp any any eq 8000"),
        "IF_FALSE/GOTO/labels in TAC and target; correct policy executed"),
    "valid_4_loop": (0, "compiled through all 6 phases",
        lambda c: has(c, "target.cli", "JMP L1", "L1:") and has(c, "tac_opt.txt", "i = 1", "i = t")
                  and has(c, "running_config.txt", "deny tcp any any eq 23", "permit tcp any any eq 82",
                          "permit tcp any any eq 83") and lacks(c, "running_config.txt", "eq 81"),
        "counter init, test, increment, back-edge; rules 23/82/83"),
    "valid_5_dce": (0, "compiled through all 6 phases",
        lambda c: lacks(c, "tac_opt.txt", "unused_a", "debug_level", "22", "3389", "DENY TCP 443")
                  and has(c, "tac_opt.txt", "FW_ALLOW TCP 443") and tac_len(c, "tac_opt.txt") == 4,
        "unused vars + constant-false branches removed (17 -> 4)"),
    "valid_9_brief_example": (0, "compiled through all 6 phases",
        lambda c: read(c, "program_output.txt").strip() == "50" and read(c, "tac_opt.txt").strip().endswith("PRINT 50")
                  and tac_len(c, "tac_opt.txt") == 1 and tac_len(c, "tac_raw.txt") == 7,
        "brief's example (int a; int b; a = 10; b = a + 20 * 2; print(b);) prints 50; 7 -> 1 TAC"),
    "err_1_lexical": (1, "PHASE 1 FAILED",
        lambda c: has(c, "errors.txt", "line 3", "192.168.1.999", "line 5", "'@'") and not os.path.exists(
            os.path.join(ROOT, "outputs", c, "ast.txt")),
        "halts at phase 1; bad octet, bad literal, illegal chars"),
    "err_2_syntax": (1, "PHASE 2 FAILED",
        lambda c: has(c, "errors.txt", "line 2", "expected ';'", "expected '}'", "interface block 'eth0'")
                  and not os.path.exists(os.path.join(ROOT, "outputs", c, "symtab.txt")),
        "halts at phase 2; missing ';' and '}' with line numbers"),
    "err_3_semantic": (1, "PHASE 3 FAILED",
        lambda c: has(c, "errors.txt", "invalid VLAN ID 5000", "duplicate interface 'eth0'",
                      "undeclared variable 'missing'", "requires int operands", "invalid port number 70000")
                  and not os.path.exists(os.path.join(ROOT, "outputs", c, "tac_raw.txt")),
        "halts at phase 3; range, duplicate, undeclared, type errors"),
    "valid_6_io": (0, "compiled through all 6 phases",
        lambda c: has(c, "program_output.txt", "configuring router", "10.1.1.1", "160", "down", "privileged port - denied")
                  and has(c, "target.cli", "INPUT R", "PRINT") and has(c, "running_config.txt", "deny tcp any any eq 80"),
        "print() and input(): run-time values drive the policy"),
    "valid_7_optimize": (0, "compiled through all 6 phases",
        lambda c: lacks(c, "tac_opt.txt", "*") and has(c, "program_output.txt", "20") and tac_len(c, "tac_opt.txt") * 2 < tac_len(c, "tac_raw.txt") + 1
                  and has(c, "tac_compare.txt", "strength reduction", "common subexpression"),
        "algebraic simplification, strength reduction, copy-prop, CSE (15 -> 6)"),
    "valid_8_scopes": (0, "compiled through all 6 phases",
        lambda c: has(c, "running_config.txt", "eq 1011", "eq 2002", "eq 3002", "eq 1022", "access vlan 100", "description uplink")
                  and has(c, "program_output.txt", "100") and has(c, "symtab.txt", "for@L", "interface uplink0"),
        "else-if, nested loops, shadowing, &&/||/!, string & bool types"),
    "err_4_syntax_paren": (1, "PHASE 2 FAILED",
        lambda c: has(c, "errors.txt", "expected ')' after if-condition", "expected 'allow' or 'deny'",
                      "expected ';' after for-condition") and not os.path.exists(os.path.join(ROOT, "outputs", c, "symtab.txt")),
        "syntax: missing ')', bad firewall action, missing ';' in for"),
    "err_5_types": (1, "PHASE 3 FAILED",
        lambda c: has(c, "errors.txt", "cannot initialise bool", "cannot assign int to ip", "undeclared variable 'missing'",
                      "input() into undeclared", "cannot compare string with int", "expects ip, got int", "expects bool, got int",
                      "assigned more than once", "invalid MTU 99999", "redeclaration of 'count'"),
        "semantic: 11 kinds of type/declaration/property errors"),
    "err_6_lexical_string": (1, "PHASE 1 FAILED",
        lambda c: has(c, "errors.txt", "unterminated string", "malformed numeric literal '12ab'", "octet '300'", "'#'", "found 5"),
        "lexical: unterminated string, bad number, bad IP, stray symbol"),
    "err_7_runtime": (1, "NETWORK VM: execution failed",
        lambda c: has(c, "target.cli", "ACL_ADD") and read(c, "errors.txt") == "",
        "compiles, then VM catches a port that leaves 1-65535 at run time"),
}

# extra command-line arguments per case (values for input(...))
ARGS = {"valid_6_io": ["--input", "80", "--input", "10.1.1.1"],
        "valid_7_optimize": ["--input", "5"]}


def actual_summary(case, out, rc):
    """One-line description of what the compiler really did (for the test report)."""
    if rc == 0:
        parts = []
        m = re.search(r"TAC (\d+) -> (\d+)", out)
        if m:
            parts.append(f"compiled OK, TAC {m.group(1)}->{m.group(2)} instr")
        po = [l for l in read(case, "program_output.txt").splitlines() if l.strip()]
        if po:
            parts.append("output: " + " / ".join(po))
        cfg = [l.strip() for l in read(case, "running_config.txt").splitlines()
               if re.search(r"ip address|access vlan|mtu|shutdown|description| eq ", l)]
        if cfg:
            parts.append("config: " + "; ".join(cfg[:6]) + (" ..." if len(cfg) > 6 else ""))
        return " | ".join(parts)
    errs = [l for l in read(case, "errors.txt").splitlines() if l.startswith("[") and "Error" in l]
    if errs:
        shown = " ; ".join(e.replace("[", "", 1).replace("]", "", 1) for e in errs[:2])
        return f"halted, exit {rc}, {len(errs)} error(s): " + shown + (" ..." if len(errs) > 2 else "")
    tail = [l for l in out.splitlines() if l.strip() and not l.startswith("=")]
    return f"halted, exit {rc}: " + (tail[-1].strip() if tail else "")


def md(x):
    return x.replace("|", "\\|").replace("\n", " ")


def main():
    rows, md_rows, failed = [], [], 0
    for case, (code, text, check, desc) in CASES.items():
        path = os.path.join(ROOT, "testcases", case + ".net")
        args = ARGS.get(case, [])
        r = subprocess.run([sys.executable, MAIN, path, "--quiet"] + args, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL)
        out = r.stdout + r.stderr
        ok = r.returncode == code and text in out
        try:
            ok = ok and check(case)
        except Exception as e:          # noqa: BLE001
            ok, desc = False, f"{desc} (check crashed: {e})"
        failed += not ok
        status = "PASS" if ok else "FAIL"
        rows.append(f"{status}  {case:<22} exit={r.returncode}  {desc}")
        cat = "Valid" if case.startswith("valid_") else "Invalid"
        inp = f"`testcases/{case}.net`" + (f" `{' '.join(args)}`" if args else "")
        md_rows.append(f"| {case} | {cat} | {md(inp)} | {md(desc)} | {md(actual_summary(case, out, r.returncode))} | {status} |")
    nvalid = sum(c.startswith("valid_") for c in CASES)
    rows.append(f"\n{len(CASES) - failed}/{len(CASES)} end-to-end cases passed "
                f"({nvalid} valid + {len(CASES) - nvalid} invalid; the assessment requires at least 5 + 3)")
    u = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", os.path.join(ROOT, "tests")],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    last = [l for l in u.stderr.splitlines() if l.strip()]
    ran = next((l for l in last if l.startswith("Ran ")), "Ran ? tests")
    uok = u.returncode == 0
    failed += not uok
    rows.append(f"{'PASS' if uok else 'FAIL'}  unit + integration + differential tests: {ran} "
                f"({'OK' if uok else 'see: python -m unittest discover -s tests'})")
    report = "\n".join(rows)
    print(report)
    os.makedirs(os.path.join(ROOT, "outputs"), exist_ok=True)
    open(os.path.join(ROOT, "outputs", "test_report.txt"), "w").write(report + "\n")
    with open(os.path.join(ROOT, "outputs", "test_report.md"), "w") as fh:
        fh.write("# NetConfLang test report\n\n"
                 "Generated by `python run_tests.py`. Input = test file (and run-time input values); "
                 "Expected = required behaviour; Actual = what the compiler produced (summarised from `outputs/<test>/`).\n\n"
                 "| Test | Category | Input | Expected | Actual | Status |\n|---|---|---|---|---|---|\n")
        fh.write("\n".join(md_rows) + "\n\n")
        fh.write(f"**End-to-end:** {len(CASES) - (failed - (not uok))}/{len(CASES)} passed "
                 f"({nvalid} valid, {len(CASES) - nvalid} invalid).  \n"
                 f"**Unit/integration/differential:** {ran} - {'OK' if uok else 'FAILED'}.\n")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
