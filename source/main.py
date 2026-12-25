#!/usr/bin/env python3
"""NetConfLang compiler driver - runs all six phases and saves every artifact.

    python source/main.py testcases/valid_1_basic.net
    python source/main.py file.net --no-run --outdir out/ --quiet
    python source/main.py prog.net --input 5 --input 10.0.0.1   # values for input(...)

Exit status: 0 = compiled, 1 = lexical/syntax/semantic error, 2 = usage/IO.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lexer, parser as nparser, ast_nodes, semantic, tac_gen, optimizer, codegen, vm  # noqa: E402


def banner(title):
    return f"\n{'=' * 72}\n {title}\n{'=' * 72}"


class Run:
    def __init__(self, outdir, save, quiet):
        self.outdir, self.save, self.quiet = outdir, save, quiet
        if save:
            os.makedirs(outdir, exist_ok=True)
            for f in os.listdir(outdir):          # drop artifacts of a previous run
                os.remove(os.path.join(outdir, f))

    def show(self, title, text):
        if not self.quiet:
            print(banner(title))
            print(text)

    def artifact(self, filename, text):
        if self.save:
            with open(os.path.join(self.outdir, filename), "w") as fh:
                fh.write(text.rstrip("\n") + "\n")


def report_errors(run, phase_no, phase, diags, src_lines):
    errors = [d for d in diags if not d.warning]
    text = []
    for d in diags:
        text.append(str(d))
        if 1 <= d.line <= len(src_lines):
            text.append(f"        {d.line:>4} | {src_lines[d.line - 1].rstrip()}")
    body = "\n".join(text)
    run.artifact("errors.txt", body)
    return errors, body


def compile_file(path, outdir, save=True, quiet=False, execute=True, inputs=None, ask=None):
    try:
        with open(path) as fh:
            src = fh.read()
    except OSError as e:
        print(f"cannot read {path}: {e}", file=sys.stderr)
        return 2
    src_lines = src.splitlines()
    run = Run(outdir, save, quiet)
    name = os.path.basename(path)
    if not quiet:
        print(f"NetConfLang compiler  -  {name}")
        print(banner("SOURCE") + "\n" + "\n".join(f"{i:>4} | {l}" for i, l in enumerate(src_lines, 1)))

    # ---- Phase 1: lexical analysis --------------------------------------
    tokens, diags = lexer.tokenize(src)
    table = lexer.format_token_table(tokens)
    run.artifact("tokens.txt", table)
    run.show("PHASE 1: LEXICAL ANALYSIS  (token stream)", table)
    if diags:
        _, body = report_errors(run, 1, "Lexical", diags, src_lines)
        print(banner("PHASE 1 FAILED - compilation halted") + "\n" + body)
        return 1

    # ---- Phase 2: syntax analysis ---------------------------------------
    tree, diags = nparser.parse(tokens)
    if diags:
        _, body = report_errors(run, 2, "Syntax", diags, src_lines)
        print(banner("PHASE 2 FAILED - compilation halted") + "\n" + body)
        return 1
    ast_text = "\n".join(ast_nodes.dump(tree))
    run.artifact("ast.txt", ast_text)
    run.artifact("ast.dot", ast_nodes.to_dot(tree))
    run.show("PHASE 2: SYNTAX ANALYSIS  (AST)", ast_text)
    run.show("PHASE 2: parser result",
             f"PARSE OK - no syntax errors; {len(tree.body)} top-level statement(s) in the AST")

    # ---- Phase 3: semantic analysis -------------------------------------
    symbols, diags = semantic.analyze(tree)
    symtab = semantic.format_symtab(symbols)
    run.artifact("symtab.txt", symtab)
    run.show("PHASE 3: SEMANTIC ANALYSIS  (symbol table)", symtab)
    if diags:
        errors, body = report_errors(run, 3, "Semantic", diags, src_lines)
        if errors:
            print(banner("PHASE 3 FAILED - compilation halted") + "\n" + body)
            return 1
        run.show("PHASE 3: warnings", body)
    nwarn = len([d for d in diags if d.warning])
    run.show("PHASE 3: semantic validation",
             f"VALID - declarations, scopes, types and ranges are consistent "
             f"({len(symbols)} symbol(s), {nwarn} warning(s))")

    # ---- Phase 4: intermediate code -------------------------------------
    raw = tac_gen.generate(tree)
    raw_text = tac_gen.format_tac(raw)
    run.artifact("tac_raw.txt", raw_text)
    run.show(f"PHASE 4: INTERMEDIATE CODE  (raw TAC, {len(raw)} instructions)", raw_text)

    # ---- Phase 5: optimization ------------------------------------------
    opt, log, _ = optimizer.optimize(raw)
    opt_text = tac_gen.format_tac(opt)
    cmp_text = optimizer.side_by_side(raw, opt)
    run.artifact("tac_opt.txt", opt_text)
    run.artifact("tac_compare.txt", log + "\n\n" + cmp_text)
    run.show("PHASE 5: OPTIMIZATION  (passes)", log)
    run.show("PHASE 5: unoptimized vs optimized TAC", cmp_text)

    # ---- Phase 6: target code -------------------------------------------
    target = codegen.generate_target(opt, name)
    run.artifact("target.cli", target)
    run.show("PHASE 6: TARGET CODE  (Network VM assembly, target.cli)", target)

    # ---- execute on the Network VM --------------------------------------
    if execute:
        try:
            dev, steps = vm.run(target, inputs, ask)
        except vm.VMError as e:
            print(banner("NETWORK VM: execution failed") + f"\n{e}")
            return 1
        if dev.output:
            out_text = "\n".join(dev.output)
            run.artifact("program_output.txt", out_text)
            run.show("PROGRAM OUTPUT  (print statements)", out_text)
        cfg = vm.render_config(dev)
        run.artifact("running_config.txt", cfg)
        run.show(f"NETWORK VM: running-config ({steps} VM steps)", cfg)

    print(f"\n[OK] {name}: compiled through all 6 phases "
          f"(TAC {len(raw)} -> {len(opt)} instructions)"
          + (f"; artifacts in {outdir}" if save else ""))
    return 0


def main():
    ap = argparse.ArgumentParser(description="NetConfLang compiler")
    ap.add_argument("source", help=".net source file")
    ap.add_argument("--outdir", help="artifact directory (default: outputs/<name>/)")
    ap.add_argument("--no-save", action="store_true", help="do not write artifact files")
    ap.add_argument("--no-run", action="store_true", help="do not execute target on the VM")
    ap.add_argument("--input", action="append", default=[], metavar="VALUE",
                    help="value for an input(...) statement (repeat for several, use --input=-5 for negatives)")
    ap.add_argument("--stdin", action="store_true", help="read input(...) values from stdin, one per line")
    ap.add_argument("--quiet", action="store_true", help="only print the final status/errors")
    a = ap.parse_args()
    stem = os.path.splitext(os.path.basename(a.source))[0]
    outdir = a.outdir or os.path.join(os.path.dirname(HERE), "outputs", stem)
    values = list(a.input)
    if a.stdin:
        values += [l for l in sys.stdin.read().splitlines() if l.strip()]
    ask = None
    if not values and not a.stdin and sys.stdin.isatty():      # live demo: prompt on the terminal
        ask = lambda typ: input(f"  input({typ}) > ")
    sys.exit(compile_file(a.source, outdir, not a.no_save, a.quiet, not a.no_run, values, ask))


if __name__ == "__main__":
    main()
