# NetConfLang

A small compiler for a domain-specific language that describes network devices: interfaces, VLANs, MTU, and firewall rules, with variables, arithmetic, `if`/`else` and `for` loops.

NetConfLang source goes through a full compiler pipeline (lexer, parser, semantic analysis, three-address code, optimizer, code generator) and ends up as instructions for a small virtual machine. The VM runs them and prints the resulting device configuration in a Cisco-IOS-like format.

Written in pure Python 3. No dependencies.

```
NetConfLang source ─► tokens ─► AST ─► checked AST + symbol table ─► TAC ─► optimized TAC ─► VM code ─► running-config
                      lexer    parser      semantic analysis        tac_gen    optimizer     codegen       vm
```

## Quick start

```bash
git clone https://github.com/<Pranav-Hebbar>/NetworkCONF-compiler.git
cd NetworkCONF-compiler

python3 source/main.py testcases/valid_2_fold.net
```

You need Python 3.8 or newer. To check everything works:

```bash
python3 run_tests.py
```

## Example

A program (`testcases/valid_2_fold.net`):

```
int base_vlan = 10;
int offset = 20 * 2;

interface eth0 {
    ip_addr = 192.168.1.1;
    vlan = base_vlan + 20 * 2;
    mtu = 1400 + offset * 5;
    status = up;
}

firewall allow tcp port 80 + offset;
firewall allow udp port (2 + 3) * 100;
```

The compiler folds all the arithmetic at compile time, shrinking 17 three-address instructions to 7:

```
UNOPTIMIZED TAC (17 instr)               | OPTIMIZED TAC (7 instr)
-----------------------------------------+-----------------------------------------
  1      base_vlan = 10                  |   1      INTERFACE eth0
  2      t1 = 20 * 2                     |   2      SET_IP eth0, 192.168.1.1
  3      offset = t1                     |   3      SET_VLAN eth0, 50
  4      INTERFACE eth0                  |   4      SET_MTU eth0, 1600
  5      SET_IP eth0, 192.168.1.1        |   5      SET_STATUS eth0, up
  6      t2 = 20 * 2                     |   6      FW_ALLOW TCP 120
  ...                                    |   7      FW_ALLOW UDP 500
```

Generated VM code (`target.cli`):

```
    CFG_IF eth0
    LOAD R1, 192.168.1.1
    SET_IP R1
    LOAD R2, 50
    SET_VLAN R2
    LOAD R3, 1600
    SET_MTU R3
    LOAD R4, up
    SET_STATUS R4
    ACL_ADD PERMIT TCP 120
    ACL_ADD PERMIT UDP 500
    HALT
```

And the device configuration the VM produces:

```
interface eth0
 ip address 192.168.1.1
 switchport access vlan 50
 mtu 1600
 no shutdown
!
ip access-list extended NETCONF-ACL
 10 permit tcp any any eq 120
 20 permit udp any any eq 500
!
```

Errors are reported by phase, with line numbers and the offending source line:

```
[Semantic Error] line 5: invalid VLAN ID 5000: must be between 1 and 4094
           5 |     vlan = 5000;
[Semantic Error] line 9: duplicate interface 'eth0' (first defined at line 4)
           9 | interface eth0 {
[Semantic Error] line 10: undeclared variable 'missing'
          10 |     vlan = base + missing;
```

## The language

```
// types: int, ip, string, bool (up / down)
int base = 10;
ip  gateway = 192.168.1.1;
int count;                                   // no initialiser: default value 0

interface eth0 {                             // properties: ip_addr vlan status mtu description
    ip_addr = gateway;
    vlan    = base + 20 * 2;
    status  = up;
}

for (int i = 1; i <= 3; i = i + 1) {
    if (i > 1) {
        firewall allow tcp port (80 + i);
    } else {
        firewall deny tcp port 23;
    }
}

input(count);                                // read a value at run time
print(count * 2);                            // write a value
```

- **Types:** `int` (32-bit signed, wraps), `ip`, `string`, `bool`.
- **Statements:** declarations, assignment, `if` / `else if` / `else`, `for`, `interface` blocks, `firewall allow|deny tcp|udp port <expr>;`, `print(expr);`, `input(var);`
- **Operators:** `+ - * / %`, `< <= > >=`, `== !=`, `&& || !`, with C-style precedence.
- **Comments:** `// to end of line`.
- **Checks:** undeclared variables, redeclaration per scope, duplicate interfaces and properties, type mismatches, VLAN 1–4094, MTU 68–9216, port 1–65535, constant division by zero. Values only known at run time are range-checked by the VM.

The full specification (tokens, grammar, typing and scoping rules) is in [`docs/LANGUAGE_SPEC.md`](docs/LANGUAGE_SPEC.md).

## Command line

```bash
python3 source/main.py FILE.net                 # run every phase, print each stage, save artifacts
python3 source/main.py FILE.net --quiet         # only the final status or errors
python3 source/main.py FILE.net --no-run        # compile, but don't execute on the VM
python3 source/main.py FILE.net --no-save       # don't write files to outputs/
python3 source/main.py FILE.net --outdir DIR    # write artifacts somewhere else
python3 source/main.py FILE.net --input 80 --input 10.1.1.1   # values for input(...), repeatable
python3 source/main.py FILE.net --stdin         # read input(...) values from stdin, one per line
python3 source/vm.py outputs/NAME/target.cli    # run generated VM code directly
```

When run in a terminal, `input(...)` prompts for its values. The exit code is `0` on success and `1` on a compile or run-time error.

Each run saves its stages to `outputs/<program name>/`:

| File | Contents |
|---|---|
| `tokens.txt` | token table (type, lexeme, line, column) |
| `ast.txt`, `ast.dot` | syntax tree as text and as Graphviz |
| `symtab.txt` | symbol table (name, type, kind, scope, value, line) |
| `tac_raw.txt`, `tac_opt.txt` | three-address code before and after optimization |
| `tac_compare.txt` | optimizer log and a side-by-side comparison |
| `target.cli` | generated VM code |
| `running_config.txt`, `program_output.txt` | what the VM produced |
| `errors.txt` | diagnostics, when there are any |

Render an AST picture with Graphviz: `dot -Tpng outputs/valid_4_loop/ast.dot -o ast.png`.

## How it works

| Phase | Module | What it does |
|---|---|---|
| 1. Lexical analysis | `lexer.py` | Regex scanner. Classifies keywords, identifiers, literals, operators; validates IPv4 octets; reports illegal characters and malformed literals. |
| 2. Syntax analysis | `parser.py`, `ast_nodes.py` | Hand-written recursive descent parser for an unambiguous LL(1) grammar. Panic-mode recovery reports several syntax errors per run. |
| 3. Semantic analysis | `semantic.py` | Scoped symbol table, type checking, range checks, and compile-time constant tracking. |
| 4. Intermediate code | `tac_gen.py` | Three-address code with temporaries, labels and jumps. |
| 5. Optimization | `optimizer.py` | Runs to a fixed point: constant folding and propagation (data-flow analysis over basic blocks) with algebraic simplification and strength reduction; copy propagation and common-subexpression elimination; dead-code elimination (unreachable blocks, dead assignments, redundant jumps). |
| 6. Code generation | `codegen.py` | Maps TAC to virtual-register VM instructions. |
| Execution | `vm.py` | Runs the VM code and renders the device configuration. |

Operator semantics are defined once, in `common.eval_binop`, and shared by the semantic analyzer, the optimizer and the VM, so a value folded at compile time always matches what the VM would compute.

Architecture diagrams and flowcharts are in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Pseudocode for every phase is in [`docs/PSEUDOCODE.md`](docs/PSEUDOCODE.md).

## Project layout

```
source/         the compiler (lexer, parser, semantic, tac_gen, optimizer, codegen, vm, main)
testcases/      9 valid and 7 invalid .net programs
tests/          unit, integration and differential tests
outputs/        saved artifacts for every test program, plus test_report.md
docs/           language spec, architecture, flowcharts, pseudocode
run_tests.py    runs every test program and the unit tests
```

## Testing

```bash
python3 run_tests.py                        # all programs + unit tests, writes outputs/test_report.md
python3 -m unittest discover -s tests -v    # unit and differential tests only
```

- `testcases/valid_*.net` must compile and give the expected configuration or output.
- `testcases/err_*.net` must stop at the right phase with the right messages.
- A randomized differential test generates 300 programs and checks that optimized and unoptimized code behave identically.

## Extending the language

| Change | Where |
|---|---|
| New interface property | `lexer.py` `PROPERTIES`, `semantic.py` `PROP_TYPES` / `PROP_RANGES`, `tac_gen.py` `SET_OPS`, `vm.py` `setters` |
| New protocol | `lexer.py` `KEYWORDS`, `parser.py` `firewall()` |
| New operator | `common.py` `eval_binop`, `parser.py` (precedence layer), `codegen.py` `BIN_MNEMONIC`, `vm.py` `binops` |
| Reject privileged ports (< 1024) | `semantic.py`: set `PRIVILEGED_PORT_LIMIT = 1024` |
| Change VLAN, MTU or port ranges | `semantic.py` `PROP_RANGES`, `PORT_RANGE` |

## Limitations

- `interface` blocks are only allowed at the top level, and their properties can't be read back (no `eth0.vlan`).
- No functions, floating point, or `while` loops.
- `int` is 32-bit and wraps on overflow.
- The VM models a single device and only the commands listed above.
