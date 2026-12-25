# NetConfLang - Language Specification

NetConfLang is a small declarative-meets-imperative language for describing router/switch
interfaces, VLANs and firewall rules. Programs are plain text files (`.net`).

## 1. Lexical specification

Whitespace (space, tab, CR, LF) separates tokens. `// ...` comments run to end of line.
Scanning is by longest match; line and column are tracked for every token.

| Token class | Pattern | Examples / notes |
|---|---|---|
| `INT_LIT` | `[0-9]+` | `0`, `4094`; must fit a 32-bit signed int (<= 2147483647) |
| `IP_LIT` | `d.d.d.d`, each `d` is 0-255 | `192.168.1.1`; `192.168.1.999` and `10.0.0` are lexical errors |
| `STRING_LIT` | `"[^"\n]*"` | `"uplink"`; no escapes, no line breaks; unterminated is an error |
| `BOOL_LIT` | `up` \| `down` | `up` = 1, `down` = 0 |
| `IDENT` | `[A-Za-z_][A-Za-z0-9_]*` | `base_vlan`, `eth0` |
| `TYPE` | `int ip string bool` | |
| `PROPERTY` | `ip_addr vlan status mtu description` | only valid inside `interface` blocks |
| `KEYWORD` | `interface firewall if else for allow deny port tcp udp print input` | `allow`/`deny` are firewall actions, not bool values |
| `OPERATOR` | `+ - * / % < <= > >= == != && \|\| ! =` | |
| `SEPARATOR` | `( ) { } ; ,` | `,` is reserved, unused by the grammar |

Lexical errors: illegal character, malformed number (`12ab`), malformed IPv4 address
(wrong octet count), octet out of range, integer too large, unterminated string.

## 2. Types

| Type | Values | Notes |
|---|---|---|
| `int` | 32-bit signed integers | arithmetic wraps (two's complement); `/` truncates toward zero; `%` keeps the sign of the dividend |
| `ip` | IPv4 literal | only `==`, `!=`, assignment |
| `string` | text | only `==`, `!=`, assignment, `print` |
| `bool` | `up`, `down` (1, 0) | result of comparisons and logical operators |

A variable declared without an initialiser (`int a;`) gets the type's default value: `int` 0, `bool` down, `string` "", `ip` 0.0.0.0. Reading it before any assignment gives a warning.

There are no implicit conversions. `if`/`for` conditions and `&&`, `||`, `!` accept `bool` or `int` (0 = false).

## 3. Grammar (unambiguous, LL(1) - one token of lookahead)

```
program       -> { top_stmt } EOF
top_stmt      -> interface_blk | stmt
interface_blk -> 'interface' IDENT '{' { prop_assign } '}'
prop_assign   -> PROPERTY '=' expr ';'

stmt          -> var_decl | assign ';' | firewall | if_stmt | for_stmt
               | print_stmt | input_stmt
var_decl      -> TYPE IDENT [ '=' expr ] ';'
assign        -> IDENT '=' expr
firewall      -> 'firewall' ( 'allow' | 'deny' ) ( 'tcp' | 'udp' ) 'port' expr ';'
if_stmt       -> 'if' '(' expr ')' block [ 'else' ( if_stmt | block ) ]
for_stmt      -> 'for' '(' ( TYPE IDENT '=' expr | assign ) ';' expr ';' assign ')' block
print_stmt    -> 'print' '(' expr ')' ';'
input_stmt    -> 'input' '(' IDENT ')' ';'
block         -> '{' { stmt } '}'

expr          -> or_expr
or_expr       -> and_expr   { '||' and_expr }
and_expr      -> equality   { '&&' equality }
equality      -> relational { ( '==' | '!=' ) relational }
relational    -> additive   { ( '<' | '<=' | '>' | '>=' ) additive }
additive      -> term       { ( '+' | '-' ) term }
term          -> unary      { ( '*' | '/' | '%' ) unary }
unary         -> ( '-' | '!' ) unary | primary
primary       -> INT_LIT | IP_LIT | STRING_LIT | BOOL_LIT | IDENT | '(' expr ')'
```

Ambiguity is removed by layering the expression rules (one level per precedence class); all
binary operators are left-associative. The dangling `else` binds to the nearest `if`
(it is consumed greedily by `if_stmt`).

| Precedence (low to high) | Operators |
|---|---|
| 1 | `\|\|` |
| 2 | `&&` |
| 3 | `==` `!=` |
| 4 | `<` `<=` `>` `>=` |
| 5 | `+` `-` |
| 6 | `*` `/` `%` |
| 7 | unary `-` `!` |

`interface` blocks may only appear at the top level (not inside `if`/`for`).

## 4. Static semantics

### 4.1 Scopes and the symbol table
Scopes: `global`; `for@Lnn` (loop variable and body); `if@Lnn` / `else@Lnn` (one per branch);
`interface <name>` (holds the interface's properties). Lookup walks from the innermost scope
outwards. A name may be re-declared in an inner scope (shadowing) but not twice in the same scope.
Each symbol records name, type, kind (`variable` / `loop variable` / `property`), scope,
compile-time value (or `<runtime>`), declaration line.

### 4.2 Checks
| Check | Rule |
|---|---|
| Undeclared name | every identifier read, assigned or passed to `input` must be declared |
| Redeclaration | same name twice in one scope |
| Duplicate interface | an interface name may be defined once |
| Duplicate property | a property may be assigned once per interface block |
| Declaration/assignment types | initialiser and assigned value must have the declared type |
| Operator types | `+ - * / %` and `< <= > >=`: int, int. `== !=`: same type on both sides. `&& \|\|`: bool or int |
| Conditions | `if`/`for` condition must be bool or int |
| Property types | `ip_addr`: ip, `vlan`: int, `status`: bool, `mtu`: int, `description`: string |
| Ranges | VLAN 1-4094, MTU 68-9216, firewall port 1-65535 |
| Constant division | `x / 0` or `x % 0` with a constant zero divisor is an error |

Ranges are checked at compile time whenever the value is a compile-time constant (the analyzer
performs flow-sensitive constant tracking; anything changed in a loop, a branch or by `input`
is treated as unknown). Unknown values are checked by the VM at run time.

Warnings (do not stop compilation): variable declared but never used; variable read before it is assigned; condition is always true/false.

## 5. Dynamic semantics
* Statements execute in order. `if`/`else` and `for` behave as in C.
* `print(e);` evaluates `e` and writes it on its own output line; `bool` prints as `up`/`down`.
* `input(x);` reads the next supplied value, converts it to the type of `x`, and stores it in `x`.
  Values come from `--input VALUE` (repeatable) or `--stdin`. Missing or malformed input is a run-time error.
* `interface eth0 { ... }` configures that interface; `firewall allow|deny tcp|udp port N;` appends
  an access-list rule (rules are numbered 10, 20, ... in execution order).
* Run-time errors: invalid VLAN/MTU/port value, division by zero, malformed input, missing input,
  more than 100000 executed instructions (runaway loop).

## 6. Output formats
* Three-address code (`tac_raw.txt`, `tac_opt.txt`):

| Instruction | Meaning |
|---|---|
| `x = a` / `x = a op b` / `x = op a` | copy / binary / unary operation |
| `Lk:`  `GOTO Lk`  `IF_FALSE c GOTO Lk` | label / jump / conditional jump |
| `INTERFACE e`  `SET_VLAN e, v` (also `SET_IP SET_STATUS SET_MTU SET_DESC`) | interface configuration |
| `FW_ALLOW TCP p`  `FW_DENY UDP p` | firewall rule |
| `PRINT a`  `INPUT x` | output / input |

* Network VM assembly (`target.cli`): `LOAD MOV ADD SUB MUL DIV MOD LT LE GT GE EQ NE AND OR NEG NOT
  JZ JMP CFG_IF SET_* ACL_ADD PRINT INPUT HALT`, with virtual registers `R1, R2, ...`.
* Running config (`running_config.txt`) in Cisco-IOS style: `interface eth0`, ` ip address`,
  ` switchport access vlan`, ` mtu`, ` description`, ` no shutdown` / ` shutdown`, and `ip access-list extended`.

## 7. Examples
The example from the assignment brief:
```
int a;
int b;
a = 10;
b = a + 20 * 2;
print(b);          // prints 50
```
A router configuration:
```
int base_vlan = 10;
ip gateway = 192.168.1.1;
interface eth0 { ip_addr = gateway; vlan = base_vlan + 20 * 2; status = up; }   // vlan = 50
for (int i = 1; i <= 3; i = i + 1) {
    if (i > 1) { firewall allow tcp port (80 + i); } else { firewall deny tcp port 23; }
}
print("done");
```
