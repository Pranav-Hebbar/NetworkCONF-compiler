# Architecture

![Compiler pipeline](architecture.png)

Source: `architecture.mmd` (Mermaid). Control flow of one compiler run (where it halts, what it prints):

![Compiler flowchart](compiler_flowchart.png)

The optimizer's internal structure:

![Optimizer](optimizer_flow.png)

## Modules and data passed between phases

| Module | Consumes | Produces |
|---|---|---|
| `lexer.py` | source text | list of `Token(type, lexeme, line, col)` + lexical diagnostics |
| `parser.py`, `ast_nodes.py` | tokens | AST (`Program`, `VarDecl`, `InterfaceBlock`, `If`, `For`, `Print`, ...) + syntax diagnostics |
| `semantic.py` | AST | symbol table (`Symbol` list), annotated AST (types, constant values, symbol links), semantic diagnostics |
| `tac_gen.py` | annotated AST | list of `Instr` (three-address code) |
| `optimizer.py` | raw TAC | optimized TAC + pass statistics |
| `codegen.py` | optimized TAC | Network VM assembly text |
| `vm.py` | assembly text, input values | device state (interfaces, ACL), print output |
| `common.py` | - | `Diag`, operator semantics (`eval_binop`, 32-bit wrap) shared by semantic analysis, the optimizer and the VM |
| `main.py` | `.net` file | runs all phases, prints each stage, saves artifacts to `outputs/<name>/` |

Design points
* Every phase boundary is a plain data structure that is printed and saved, so each stage can be inspected.
* A phase that reports errors halts the pipeline, but reports *all* of its errors first (parser uses panic-mode recovery).
* Operator semantics are defined once (`common.eval_binop`); constant folding and the VM cannot disagree.
  The test-suite checks this with a randomized differential test (optimized vs unoptimized code).
