# NetConfLang compiler - pseudocode

Notation: `<-` assignment, `emit(...)` appends to the output list, `error(...)` records a diagnostic.

## Phase 1 - Lexical analysis (`lexer.py`)
```
tokenize(src):
    pos <- 0 ; line <- 1 ; tokens <- [] ; errors <- []
    while pos < len(src):
        m <- first alternative of MASTER_REGEX matching at pos     // comment | newline | ws | string
        case m.kind of                                              // | number | ident | operator | separator | any-char
          NEWLINE            : line++ ; reset column origin
          WS, COMMENT        : skip
          STRING             : emit(STRING_LIT)
          UNTERMINATED STRING: error("unterminated string literal")
          NUMBER             : extend the lexeme over trailing letters/digits/dots
                               if it ends in a letter or '_'   : error("malformed numeric literal")
                               else split on '.':
                                    1 part  -> if > 2^31-1 error else emit(INT_LIT)
                                    4 parts -> if any octet > 255 error else emit(IP_LIT)
                                    other   -> error("malformed IPv4 address")
          IDENT              : classify via KEYWORDS / TYPES / PROPERTIES / BOOL tables, else IDENT
          OPERATOR, SEPARATOR: emit
          ANY OTHER CHAR     : error("illegal character")
        pos <- m.end
    emit(EOF) ; return tokens, errors
```

## Phase 2 - Recursive descent parser (`parser.py`)
```
parse_program():  while not EOF:
                      if cur == '}' and errors exist: skip it ; continue        // no cascade
                      try  body.append(top_statement())
                      catch ParseError: synchronize()

top_statement():  if cur == 'interface' return interface_block() else return statement()

statement():      switch cur.kind:
                    TYPE      -> var_decl()               IDENT  -> assignment() ; expect(';')
                    'firewall'-> firewall()               'if'   -> if_stmt()
                    'for'     -> for_stmt()               'print'-> print_stmt()   'input' -> input_stmt()
                    else      -> fail("unexpected X at the start of a statement")

expect(kind):     if cur.kind == kind: advance ; else fail("expected K, found X")
                  // a missing ';' ')' '}' is reported at the END of the previous token's line

block():          expect('{') ; while cur not in {'}', EOF}: try statements.append(statement())
                                                           catch ParseError: synchronize()
                  expect_close('}')   // message names the line of the matching '{'

synchronize():    // panic-mode recovery
                  while cur != EOF: if previous token was ';' return
                                    if cur in {'}', 'interface', 'firewall', 'if', 'for', 'print', 'input', TYPE} return
                                    advance

binary(sub, ops): left <- sub() ; while cur in ops: op <- advance() ; left <- BinOp(op, left, sub()) ; return left
expression()  =  binary over the layers  ||  &&  ==,!=  <,<=,>,>=  +,-  *,/,%   then unary(), primary()
```

## Phase 3 - Semantic analysis (`semantic.py`)
```
analyze(program):
    scope <- Scope("global")
    for each statement s: check(s)
    for each symbol x (not a property) with x.used == false: warn("declared but never used")

declare(name, type, kind, line, value):
    if name in scope.symbols: error("redeclaration ... first declared at line N") ; return
    sym.tac <- name, or name_2, name_3, ... if already used by another scope      // unique TAC names
    scope.symbols[name] <- sym ; allSymbols.append(sym)

typeOf(e):  returns (type, constantValueOrUnknown)
    literal            -> (its type, its value)
    identifier         -> lookup outward through scopes ; undeclared -> error ; mark used ; (sym.type, sym.currentValue)
    unary / binary     -> check operand types by the operator table ; report mismatches ;
                          if both operands have known values: value <- eval(op, ...)   // shared with VM
                          division by a constant 0 -> error

check(VarDecl):    if no initialiser: declare(...) with the type's default value, mark 'not yet assigned'
                   else (t, v) <- typeOf(init) ; require t == declared type ; declare(...)
                   // reading a 'not yet assigned' variable warns once; Assign/Input clear the mark
check(Assign):     lookup ; require same type ; sym.current <- v ; sym.mutable <- true
check(Input):      lookup ; sym.current <- unknown ; sym.mutable <- true
check(Firewall):   (t, v) <- typeOf(port) ; require int ; if v known: require 1 <= v <= 65535
check(Interface):  duplicate-interface test ; push scope "interface name" ;
                   for each property: type must match table ; no repeat ; range-check if value known ; declare ; pop
check(If):         cond must be bool/int ; warn if constant ; snapshot values ;
                   push scope, check then-body, pop, restore snapshot ; same for else ;
                   afterwards mark every variable assigned in either branch as unknown
check(For):        push scope ; check init ; mark loop variable and every variable assigned in body/step unknown ;
                   check cond ; check body ; check step ; pop ; mark assigned variables unknown
```

## Phase 4 - TAC generation (`tac_gen.py`)
```
expr(n):  literal -> constant operand ; identifier -> its unique TAC name
          binary  -> l <- expr(left) ; r <- expr(right) ; t <- newTemp() ; emit(t = l op r) ; return t
stmt:     VarDecl/Assign : emit(name = expr(value))      // VarDecl without initialiser: name = default constant
          Interface      : emit(INTERFACE e) ; for each property: emit(SET_<PROP> e, expr(value))
          Firewall       : emit(FW_<ACTION> PROTO expr(port))
          Print / Input  : emit(PRINT expr(v)) / emit(INPUT x)
          If             : c <- expr(cond) ; Lelse <- newLabel() ; emit(IF_FALSE c GOTO Lelse)
                           stmts(then)
                           if else exists: Lend <- newLabel() ; emit(GOTO Lend) ; emit(Lelse:) ; stmts(else) ; emit(Lend:)
                           else:           emit(Lelse:)
          For            : stmt(init) ; Ltop, Lend <- newLabels() ; emit(Ltop:)
                           c <- expr(cond) ; emit(IF_FALSE c GOTO Lend) ; stmts(body) ; stmt(step)
                           emit(GOTO Ltop)            // back-edge
                           emit(Lend:)
```

## Phase 5 - Optimization (`optimizer.py`)
```
optimize(code):
    repeat up to 10 times:
        code1 <- constantFoldPropagate(code)          // pass 1
        code2 <- copyPropAndCSE(code1)                // pass 2
        code3 <- deadCodeEliminate(code2)             // pass 3
        if code3 == code: break ; code <- code3

blocks(code):  leaders = {first instr} U {every label} U {instr after GOTO / IF_FALSE}
               successors: GOTO -> target ; IF_FALSE -> target and fall-through ; other -> fall-through

constantFoldPropagate(code):                          // forward data-flow, meet = intersection
    IN[b] <- unknown for all blocks ; IN[entry] <- {}
    worklist <- {entry}
    while worklist not empty:
        b <- pop ; env <- IN[b] ; for each instr in b: rewrite(instr, env) ; OUT[b] <- env
        for each successor s: new <- intersect(OUT[p] for processed predecessors p)    // keep x=c only if all agree
                              if new != IN[s]: IN[s] <- new ; push s
    final pass: for each block, rewrite every instruction with its IN[b]

rewrite(instr, env):
    replace operands that are known constants (propagation)
    x = c1 op c2           -> x = (c1 op c2)                     env[x] <- result       // folding
    x = a+0, 0+a, a-0, a*1, 1*a, a/1 -> x = a ;  a*0 -> 0 ; a-a -> 0                     // algebra
    x = a * 2              -> x = a + a                                                  // strength reduction
    IF_FALSE c GOTO L      -> removed (c true)  |  GOTO L (c false)  when c is constant
    otherwise env.remove(x) for the defined variable ;   INPUT x makes x unknown

copyPropAndCSE(code):   for each basic block, with tables copies{} and exprs{}:
    for each instr:  replace used variables v by copies[v] ;
                     if instr is "x = a op b" and (op,a,b) in exprs: turn it into x = exprs[(op,a,b)]
                     kill every fact mentioning the variable this instr defines
                     record  x = y  in copies  /  (op,a,b) -> x  in exprs

deadCodeEliminate(code):
    (a) reachable <- blocks reachable from the entry via successors ; delete all other blocks
    (b) delete "GOTO L" when L labels the next instruction ; delete labels that nothing jumps to
    (c) needed <- {} ; repeat until stable:
            for each instr: if it has side effects (SET_*, FW_*, PRINT, INPUT, IF_FALSE)
                            or defines a variable in needed:  needed <- needed U uses(instr)
        delete every "x = ..." whose x is not in needed
```

## Phase 6 - Target code generation (`codegen.py`) and the Network VM (`vm.py`)
```
generate(code):   reg(name) <- next free virtual register (R1, R2, ...) on first use
    ASSIGN x = const -> LOAD Rx, const        ASSIGN x = y  -> MOV Rx, Ry
    BIN / UN         -> ADD|SUB|... Rx, a, b  /  NEG|NOT Rx, a            (operands: register or immediate)
    LABEL / GOTO     -> Lk:  /  JMP Lk        IF_FALSE c L -> JZ Rc, L
    INTERFACE e      -> CFG_IF e              SET_P e, v   -> LOAD Rt, v ; SET_P Rt
    FW_A PROTO p     -> ACL_ADD PERMIT|DENY PROTO p
    PRINT a / INPUT x-> PRINT a, type  /  INPUT Rx, type
    finally HALT

run(program, inputs):
    pc <- 0 ; steps <- 0
    while pc < len(program):
        steps++ ; if steps > 100000: error("possible infinite loop")
        fetch program[pc] ; pc++
        execute: ALU ops via the compiler's own eval_binop (identical semantics) ; JZ/JMP change pc ;
                 CFG_IF selects the interface ; SET_* / ACL_ADD range-check then update the device ;
                 PRINT appends to the output ; INPUT pops and converts the next input value ; HALT stops
```
