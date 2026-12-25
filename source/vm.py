"""Network VM - executes target.cli and produces the final device config.

Used by main.py (--run) to prove the generated code is executable and to
show what the virtual router/firewall ends up configured with.
Run-time checks catch values that were not constants at compile time
(e.g. a VLAN or port computed inside a loop).
"""
import re
import sys

from common import eval_binop, eval_unop

MAX_STEPS = 100_000
TOKEN = re.compile(r'"[^"]*"|[^,\s]+')


class VMError(Exception):
    pass


def _strip_comment(line):
    in_str = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_str = not in_str
        elif ch == ";" and not in_str:
            return line[:i]
    return line


def parse(text):
    prog, labels = [], {}
    for raw in text.splitlines():
        line = _strip_comment(raw).strip()
        if not line:
            continue
        if line.endswith(":") and " " not in line:
            labels[line[:-1]] = len(prog)
            continue
        toks = TOKEN.findall(line)
        prog.append((toks[0], toks[1:], raw.strip()))
    return prog, labels


class Device:
    def __init__(self):
        self.interfaces = {}      # name -> {prop: value}
        self.acl = []             # (action, proto, port)
        self.output = []          # lines produced by print(...)


def convert_input(raw, typ):
    raw = str(raw).strip()
    if typ == "int":
        try:
            return int(raw)
        except ValueError:
            raise VMError(f"input '{raw}' is not a valid int")
    if typ == "bool":
        if raw in ("up", "1"):
            return 1
        if raw in ("down", "0"):
            return 0
        raise VMError(f"input '{raw}' is not a valid bool (use up/down)")
    if typ == "ip":
        parts = raw.split(".")
        if len(parts) != 4 or not all(p.isdigit() and int(p) <= 255 for p in parts):
            raise VMError(f"input '{raw}' is not a valid IPv4 address")
        return raw
    return raw


def run(text, inputs=None, ask=None):
    """ask(type) -> str supplies input interactively when no queued value is left."""
    prog, labels = parse(text)
    queue = list(inputs or [])
    regs, dev, cur_if = {}, Device(), None
    pc = steps = 0

    def val(tok):
        if re.fullmatch(r"R\d+", tok):
            if tok not in regs:
                raise VMError(f"read of uninitialised register {tok}")
            return regs[tok]
        if tok == "up":
            return 1
        if tok == "down":
            return 0
        if tok.startswith('"'):
            return tok[1:-1]
        if re.fullmatch(r"-?\d+", tok):
            return int(tok)
        return tok                      # IPv4 literal

    binops = {"ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/", "MOD": "%",
              "LT": "<", "LE": "<=", "GT": ">", "GE": ">=", "EQ": "==", "NE": "!=",
              "AND": "&&", "OR": "||"}

    def alu(op, a, b):
        try:
            return eval_binop(binops[op], a, b)      # same semantics as the compiler
        except ZeroDivisionError:
            raise VMError("division by zero")
    setters = {"SET_IP": "ip_addr", "SET_VLAN": "vlan", "SET_STATUS": "status",
               "SET_MTU": "mtu", "SET_DESC": "description"}

    while pc < len(prog):
        steps += 1
        if steps > MAX_STEPS:
            raise VMError(f"step limit ({MAX_STEPS}) exceeded - possible infinite loop")
        op, args, raw = prog[pc]
        pc += 1
        if op == "HALT":
            break
        elif op == "LOAD":
            regs[args[0]] = val(args[1])
        elif op == "MOV":
            regs[args[0]] = val(args[1])
        elif op in binops:
            regs[args[0]] = alu(op, val(args[1]), val(args[2]))
        elif op == "NEG":
            regs[args[0]] = eval_unop("-", val(args[1]))
        elif op == "NOT":
            regs[args[0]] = eval_unop("!", val(args[1]))
        elif op == "JZ":
            if not val(args[0]):
                pc = labels[args[1]]
        elif op == "JMP":
            pc = labels[args[0]]
        elif op == "PRINT":
            v = val(args[0])
            if len(args) > 1 and args[1] == "bool":
                v = "up" if v else "down"
            dev.output.append(str(v))
        elif op == "INPUT":
            if not queue and ask is not None:
                queue.append(ask(args[1] if len(args) > 1 else "int"))
            if not queue:
                raise VMError("INPUT requested but no value was supplied "
                              "(use --input VALUE, repeated, or --stdin)")
            regs[args[0]] = convert_input(queue.pop(0), args[1] if len(args) > 1 else "int")
        elif op == "CFG_IF":
            cur_if = args[0]
            dev.interfaces.setdefault(cur_if, {})
        elif op in setters:
            if cur_if is None:
                raise VMError(f"{op} outside an interface context")
            v = val(args[0])
            prop = setters[op]
            if prop == "vlan" and not 1 <= v <= 4094:
                raise VMError(f"run-time error: invalid VLAN ID {v} on {cur_if}")
            if prop == "mtu" and not 68 <= v <= 9216:
                raise VMError(f"run-time error: invalid MTU {v} on {cur_if}")
            dev.interfaces[cur_if][prop] = v
        elif op == "ACL_ADD":
            port = val(args[2])
            if not 1 <= port <= 65535:
                raise VMError(f"run-time error: invalid port {port} in ACL rule")
            dev.acl.append((args[0], args[1], port))
        else:
            raise VMError(f"unknown instruction '{raw}'")
    return dev, steps


def render_config(dev):
    out = []
    for name, p in dev.interfaces.items():
        out.append(f"interface {name}")
        if "description" in p:
            out.append(f" description {p['description']}")
        if "ip_addr" in p:
            out.append(f" ip address {p['ip_addr']}")
        if "vlan" in p:
            out.append(f" switchport access vlan {p['vlan']}")
        if "mtu" in p:
            out.append(f" mtu {p['mtu']}")
        if "status" in p:
            out.append(" no shutdown" if p["status"] else " shutdown")
        out.append("!")
    if dev.acl:
        out.append("ip access-list extended NETCONF-ACL")
        for n, (action, proto, port) in enumerate(dev.acl, 1):
            out.append(f" {n * 10} {action.lower()} {proto.lower()} any any eq {port}")
        out.append("!")
    return "\n".join(out) if out else "(no configuration produced)"


if __name__ == "__main__":
    try:
        device, nsteps = run(open(sys.argv[1]).read())
    except VMError as e:
        sys.exit(f"VM error: {e}")
    print(render_config(device))
    print(f"\n[VM] executed {nsteps} instruction(s)")
