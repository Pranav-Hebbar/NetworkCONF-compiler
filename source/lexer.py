"""Phase 1 - Lexical analysis for NetConfLang.

Turns source text into a list of Token(type, lexeme, line, col) and reports
lexical errors (illegal characters, malformed / out-of-range IPv4 literals,
unterminated strings) with line numbers.

VIVA TIP: to add a keyword (e.g. `icmp`, `mtu`), edit ONLY the tables below.
"""
import re
from dataclasses import dataclass
from common import Diag

# ---------------------------------------------------------------------------
# KEYWORD TABLES  (edit here)
# ---------------------------------------------------------------------------
KEYWORDS = {
    "interface", "firewall", "if", "else", "for",
    "allow", "deny", "port",
    "print", "input",                   # output / input directives
    "tcp", "udp",                       # protocols
}
TYPES = {"int", "ip", "string", "bool"}
PROPERTIES = {"ip_addr", "vlan", "status", "mtu", "description"}
BOOL_LITERALS = {"up": 1, "down": 0}    # status keywords


@dataclass
class Token:
    type: str        # display category: KEYWORD, TYPE, PROPERTY, IDENT, ...
    lexeme: str
    line: int
    col: int
    kind: str        # key the parser matches on
    value: object = None


TOKEN_RE = re.compile(r"""
    (?P<COMMENT>//[^\n]*)
  | (?P<NEWLINE>\n)
  | (?P<WS>[ \t\r]+)
  | (?P<STRING>"[^"\n]*")
  | (?P<BADSTRING>"[^"\n]*)
  | (?P<NUMBER>\d+(?:\.\d+)*)
  | (?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<OP>==|!=|<=|>=|&&|\|\||[+\-*/%<>=!])
  | (?P<SEP>[(){};,])
  | (?P<BAD>.)
""", re.VERBOSE)


def tokenize(src):
    """Return (tokens, diagnostics). The token list always ends with EOF."""
    tokens, diags = [], []
    line, line_start, pos, n = 1, 0, 0, len(src)

    while pos < n:
        m = TOKEN_RE.match(src, pos)
        group, text = m.lastgroup, m.group()
        col = pos - line_start + 1
        end = m.end()

        if group == "NEWLINE":
            line += 1
            line_start = end
        elif group in ("WS", "COMMENT"):
            pass
        elif group == "STRING":
            tokens.append(Token("STRING_LIT", text, line, col, "STRING_LIT", text[1:-1]))
        elif group == "BADSTRING":
            diags.append(Diag("Lexical", line, col, "unterminated string literal"))
        elif group == "NUMBER":
            if end < n and (src[end].isalpha() or src[end] in "_."):
                while end < n and (src[end].isalnum() or src[end] in "_."):
                    end += 1
                diags.append(Diag("Lexical", line, col,
                                  f"malformed numeric literal '{src[pos:end]}'"))
            else:
                parts = text.split(".")
                if len(parts) == 1:
                    if int(text) > 2**31 - 1:
                        diags.append(Diag("Lexical", line, col,
                                          f"integer literal {text} does not fit in a 32-bit int"))
                    else:
                        tokens.append(Token("INT_LIT", text, line, col, "INT_LIT", int(text)))
                elif len(parts) == 4:
                    bad = [p for p in parts if int(p) > 255]
                    if bad:
                        diags.append(Diag(
                            "Lexical", line, col,
                            f"invalid IPv4 octet '{bad[0]}' in '{text}' (each octet must be 0-255)"))
                    else:
                        tokens.append(Token("IP_LIT", text, line, col, "IP_LIT", text))
                else:
                    diags.append(Diag(
                        "Lexical", line, col,
                        f"malformed IPv4 address '{text}' (expected 4 octets, found {len(parts)})"))
        elif group == "IDENT":
            if text in KEYWORDS:
                tokens.append(Token("KEYWORD", text, line, col, text))
            elif text in TYPES:
                tokens.append(Token("TYPE", text, line, col, text))
            elif text in PROPERTIES:
                tokens.append(Token("PROPERTY", text, line, col, "PROPERTY"))
            elif text in BOOL_LITERALS:
                tokens.append(Token("BOOL_LIT", text, line, col, "BOOL_LIT", BOOL_LITERALS[text]))
            else:
                tokens.append(Token("IDENT", text, line, col, "IDENT"))
        elif group == "OP":
            tokens.append(Token("OPERATOR", text, line, col, text))
        elif group == "SEP":
            tokens.append(Token("SEPARATOR", text, line, col, text))
        else:  # BAD
            diags.append(Diag("Lexical", line, col, f"illegal character '{text}'"))
        pos = end

    tokens.append(Token("EOF", "", line, pos - line_start + 1, "EOF"))
    return tokens, diags


def format_token_table(tokens):
    rows = [f"{'#':>4}  {'Token_Type':<12} {'Lexeme':<22} {'Line':>4} {'Col':>4}",
            "-" * 52]
    for i, t in enumerate(tokens, 1):
        lex = t.lexeme if t.kind != "EOF" else "<EOF>"
        rows.append(f"{i:>4}  {t.type:<12} {lex:<22} {t.line:>4} {t.col:>4}")
    return "\n".join(rows)
