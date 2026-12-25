# NetConfLang Compiler (NetConf_DSL_Compiler)

A six-phase compiler for a small network-configuration DSL (interfaces, VLANs,
firewall rules, `if/else`, `for`). Pure Python 3.8+, **no dependencies**.

## Installation
1. Install Python 3.8 or newer (`python3 --version`). **No third-party packages are needed.**
2. Unzip / clone the project and `cd NetConf_DSL_Compiler`.
3. Optional, only for pictures: Graphviz (`dot -Tpng outputs/<test>/ast.dot -o ast.png`) and
   Mermaid CLI (`mmdc`) to re-render `docs/*.mmd`.
4. Check the install: `python run_tests.py` should end with all cases and the unit tests passing.

## Live demo (suggested 4-minute run)
```bash
python source/main.py testcases/valid_9_brief_example.net      # brief's example: 7 TAC -> 1, prints 50
python source/main.py testcases/valid_2_fold.net               # folding: vlan = 10 + 20*2 -> 50
python source/main.py testcases/valid_6_io.net                 # asks you for input(...) values on the terminal
python source/main.py testcases/err_3_semantic.net             # semantic errors with line numbers
python source/main.py testcases/err_2_syntax.net --quiet      # syntax error recovery
```
Edit any `.net` file (or write a new one) and re-run; every phase is printed and saved to `outputs/<name>/`.

## Usage

```bash
python source/main.py testcases/valid_1_basic.net      # all phases printed, artifacts saved
python source/main.py file.net --quiet                  # status / errors only
python source/main.py file.net --no-run                 # skip Network VM execution
python source/main.py file.net --outdir out/ --no-save
python run_tests.py                                     # 8 valid + 7 invalid cases + unit/differential tests
python -m unittest discover -s tests -v                 # unit + differential tests only
python source/vm.py outputs/valid_4_loop/target.cli     # run generated code directly
```
Exit code: 0 compiled, 1 compile/VM error. Artifacts land in `outputs/<testname>/` (the test summary is `outputs/test_report.md`):
`tokens.txt ast.txt ast.dot symtab.txt tac_raw.txt tac_opt.txt tac_compare.txt target.cli running_config.txt`
(`errors.txt` on failure; `program_output.txt` when the program uses `print`). Graphviz: `dot -Tpng outputs/valid_4_loop/ast.dot -o ast.png`.

## Pipeline

| # | Phase | File | Artifact |
|---|-------|------|----------|
| 1 | Lexical analysis (regex scanner, IPv4 octet check) | `lexer.py` | `tokens.txt` |
| 2 | Syntax analysis (LL(1) CFG, recursive descent, panic-mode recovery) | `parser.py`, `ast_nodes.py` | `ast.txt`, `ast.dot` |
| 3 | Semantic analysis + scoped symbol table | `semantic.py` | `symtab.txt` |
| 4 | Three-address code | `tac_gen.py` | `tac_raw.txt` |
| 5 | Optimization (fixed point): (1) constant folding & propagation (global data-flow) + algebraic simplification + strength reduction, (2) copy propagation + common-subexpression elimination, (3) dead-code elimination | `optimizer.py` | `tac_opt.txt`, `tac_compare.txt` |
| 6 | Target code (Network VM assembly) | `codegen.py` (+ `vm.py` executes it) | `target.cli`, `running_config.txt` |

Errors halt at the phase that finds them, reporting every error of that phase with
line numbers (lexical -> syntax -> semantic).

## Language

```
// types: int, ip, string, bool (up/down)       properties: ip_addr vlan status mtu description
int base = 10;   ip gw = 192.168.1.1;   int count;        // no initialiser -> default 0
interface eth0 { ip_addr = gw; vlan = base + 20 * 2; status = up; }
for (int i = 1; i <= 3; i = i + 1) {
    if (i > 1) { firewall allow tcp port (80 + i); } else { firewall deny tcp port 23; }
}
```
Grammar (full CFG is in the docstring of `source/parser.py`); precedence low->high:
`||`, `&&`, `== !=`, `< <= > >=`, `+ -`, `* / %`, unary `- !`.

Statements also include `print(expr);` and `input(var);` (values via `--input V`, repeatable, or `--stdin`).

Semantic rules: undeclared variables, redeclaration per scope, duplicate interfaces,
duplicate properties, types (int/ip/string/bool), VLAN 1-4094, MTU 68-9216,
port 1-65535, constant division by zero. Warnings: unused variable, constant condition.
Values that are not compile-time constants (e.g. a loop-computed port) are range-checked at run time by the VM.

## Live-modification cheat sheet (viva)

| Change | Edit only |
|--------|-----------|
| New keyword / property (e.g. `mtu`-like) | `lexer.py` `PROPERTIES`; `semantic.py` `PROP_TYPES`/`PROP_RANGES`; `tac_gen.py` `SET_OPS`; `vm.py` `setters` |
| New protocol | `lexer.py` `KEYWORDS` + `parser.py` `firewall()` (`'tcp','udp'`) |
| Block privileged ports (< 1024) | `semantic.py`: `PRIVILEGED_PORT_LIMIT = 1024` |
| Change VLAN / port range | `semantic.py` `PROP_RANGES`, `PORT_RANGE` |
| New operator | `common.py` `eval_binop`, `parser.py` precedence layer, `codegen.py` `BIN_MNEMONIC`, `vm.py` `binops` |

Operator semantics live in one place (`common.eval_binop`) and are shared by the semantic
analyzer, the optimizer and the VM, so folded results always match run-time results.

## Documentation (`docs/`)
* `LANGUAGE_SPEC.md` - lexical spec, types, full CFG with precedence, static/dynamic semantics, output formats
* `ARCHITECTURE.md` + `architecture`, `compiler_flowchart`, `optimizer_flow` (`.png/.svg/.mmd`) - architecture diagram and flowcharts
* `PSEUDOCODE.md` - pseudocode for every phase and the VM

## Notes
* `report.pdf` and `screenshots/` are submission items you produce from the saved artifacts.
* `int` is a 32-bit signed integer with wrap-around. `port`, `print` and `input` are keywords, so it cannot be a variable name.
