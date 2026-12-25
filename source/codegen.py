"""Phase 6 - Target code generation: optimized TAC -> Network VM assembly.

The output (target.cli) is executable by source/vm.py. Variables and temps
are mapped to virtual registers R1, R2, ...; constants become immediates.

    LOAD Rd, imm          MOV Rd, Rs
    ADD|SUB|MUL|DIV|MOD  Rd, a, b          LT|LE|GT|GE|EQ|NE|AND|OR Rd, a, b
    NEG Rd, a             NOT Rd, a
    JZ a, Lk              JMP Lk           Lk:
    CFG_IF eth0           SET_VLAN|SET_IP|SET_STATUS|SET_MTU|SET_DESC R
    ACL_ADD PERMIT|DENY TCP|UDP port       HALT
    PRINT a, type         INPUT Rd, type

VIVA TIP: to add a new device command, extend SET_OPS in tac_gen.py and
the two tables below.
"""
from tac_gen import Const, is_var

BIN_MNEMONIC = {"+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "%": "MOD",
                "<": "LT", "<=": "LE", ">": "GT", ">=": "GE",
                "==": "EQ", "!=": "NE", "&&": "AND", "||": "OR"}
UN_MNEMONIC = {"-": "NEG", "!": "NOT"}
FW_ACTION = {"FW_ALLOW": "PERMIT", "FW_DENY": "DENY"}


def generate_target(code, title="program"):
    regs = {}
    lines = [f"; NetConfLang -> Network VM    source: {title}"]

    def reg(name):
        if name not in regs:
            regs[name] = f"R{len(regs) + 1}"
        return regs[name]

    def scratch():
        r = f"R{len(regs) + 1}"
        regs[f"@scratch{len(regs)}"] = r
        return r

    def operand(x):
        return str(x) if isinstance(x, Const) else reg(x)

    def in_reg(x):
        """Force an operand into a register (LOAD constants)."""
        if isinstance(x, Const):
            r = scratch()
            emit(f"LOAD {r}, {x}")
            return r
        return reg(x)

    def emit(text):
        lines.append("    " + text)

    for ins in code:
        o = ins.op
        if o == "LABEL":
            lines.append(f"{ins.a}:")
        elif o == "GOTO":
            emit(f"JMP {ins.a}")
        elif o == "IFFALSE":
            emit(f"JZ {in_reg(ins.a)}, {ins.b}")
        elif o == "ASSIGN":
            if isinstance(ins.a, Const):
                emit(f"LOAD {reg(ins.dst)}, {ins.a}")
            else:
                emit(f"MOV {reg(ins.dst)}, {reg(ins.a)}")
        elif o == "BIN":
            a, b = operand(ins.a), operand(ins.b)
            emit(f"{BIN_MNEMONIC[ins.opr]} {reg(ins.dst)}, {a}, {b}")
        elif o == "UN":
            emit(f"{UN_MNEMONIC[ins.opr]} {reg(ins.dst)}, {operand(ins.a)}")
        elif o == "PRINT":
            emit(f"PRINT {operand(ins.a)}, {ins.opr}")
        elif o == "INPUT":
            emit(f"INPUT {reg(ins.dst)}, {ins.opr}")
        elif o == "INTERFACE":
            emit(f"CFG_IF {ins.a}")
        elif o.startswith("SET_"):
            emit(f"{o} {in_reg(ins.b)}")
        elif o.startswith("FW_"):
            emit(f"ACL_ADD {FW_ACTION[o]} {ins.a} {operand(ins.b)}")
        else:
            raise AssertionError(f"cannot generate code for {o}")
    emit("HALT")
    return "\n".join(lines) + "\n"
