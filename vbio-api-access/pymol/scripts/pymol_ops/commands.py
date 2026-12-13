from __future__ import annotations

import contextlib
import io
import re
from typing import Any

MAX_OUTPUT = 16000
TAIL_OUTPUT = 2000
BLOCKED_COMMANDS = {
    "python": "The 'python' command leaves the PyMOL interpreter in Python mode for good. Use 'py' for Python.",
    "quit": "'quit' would end the PyMOL process without cleanup. Use 'stop' to end the session.",
    "reinitialize": "'reinitialize' empties the session, every loaded object included. Use 'stop' and then 'start' for a new session.",
}
CRASHING_COMMANDS = {"rms": 2, "rms_cur": 2, "fit": 2, "pair_fit": 0, "intra_rms": 1, "intra_rms_cur": 1}
_ERROR_RE = re.compile(r"(?m)^\s*\S*Error\b|Traceback \(most recent call last\)")
_LEADING_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_EXIT_CALL_RE = re.compile(r"\.\s*(quit|reinitialize)\s*\(")


def split_statements(text: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    quote = ""
    position = 0
    while position < len(text):
        char = text[position]
        if char == "\\" and text[position + 1:position + 2] == "\n":
            current.append(" ")
            position += 2
        elif quote:
            current.append(char)
            if char == quote:
                quote = ""
            position += 1
        elif char in "\"'":
            quote = char
            current.append(char)
            position += 1
        elif char in ";\n":
            statements.append("".join(current))
            current = []
            position += 1
        else:
            current.append(char)
            position += 1
    statements.append("".join(current))
    return [statement.strip() for statement in statements if statement.strip()]


def leading_word(statement: str) -> str:
    match = _LEADING_WORD_RE.match(statement)
    return match.group(0).lower() if match else ""


def check_command(text: str) -> list[str]:
    statements = split_statements(text)
    if not statements:
        raise ValueError("The command is empty.")
    for statement in statements:
        word = leading_word(statement)
        if word in BLOCKED_COMMANDS:
            raise ValueError(BLOCKED_COMMANDS[word])
    return statements


def crashing_selections(statement: str) -> list[str]:
    word = leading_word(statement)
    if word not in CRASHING_COMMANDS:
        return []
    count = CRASHING_COMMANDS[word]
    parts = statement.split(None, 1)
    arguments = split_arguments(parts[1]) if len(parts) == 2 else []
    return arguments if count == 0 else arguments[:count]


def check_python(code: str) -> None:
    match = _EXIT_CALL_RE.search(code)
    if match:
        raise ValueError(BLOCKED_COMMANDS[match.group(1)] + " Use the client commands instead.")


def split_arguments(statement: str) -> list[str]:
    arguments: list[str] = []
    current: list[str] = []
    depth = 0
    quote = ""
    for char in statement:
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    arguments.append("".join(current).strip())
    return arguments


def check_crashing(count_atoms: Any, statement: str) -> None:
    word = leading_word(statement)
    for selection in crashing_selections(statement):
        try:
            atoms = int(count_atoms(selection))
        except Exception:
            atoms = 0
        if atoms == 0:
            raise ValueError(
                f"PyMOL aborts when '{word}' receives an empty selection. '{selection}' matched 0 atoms. "
                "Read the names with 'inspect', or measure with 'align <mobile> <target> --rmsd-only'."
            )


def cut_output(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    head = MAX_OUTPUT - TAIL_OUTPUT
    return f"{text[:head]}\n… {len(text) - MAX_OUTPUT} characters omitted …\n{text[-TAIL_OUTPUT:]}"


def run_command(cmd: Any, command: str) -> dict[str, Any]:
    statements = check_command(command)
    outputs: list[str] = []
    for position, statement in enumerate(statements):
        check_crashing(cmd.count_atoms, statement)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            cmd.do(statement, echo=0)
        output = buffer.getvalue().strip()
        if _ERROR_RE.search(output):
            message = f"Statement {position + 1} of {len(statements)} failed: {statement}\n{cut_output(output)}"
            if position + 1 < len(statements):
                message += f"\n{len(statements) - position - 1} later statement(s) were not run."
            raise ValueError(message)
        if output:
            outputs.append(output)
    joined = "\n".join(outputs)
    return {"statements": len(statements), "output": cut_output(joined) or "(no output)", "truncated": len(joined) > MAX_OUTPUT}


def run_python(cmd: Any, code: str) -> dict[str, Any]:
    check_python(code)
    try:
        compiled = compile(code, "<pymol_py>", "exec")
    except SyntaxError as exc:
        raise ValueError(f"SyntaxError: {exc.msg} (line {exc.lineno})") from None
    from pymol import stored, util

    buffer = io.StringIO()
    namespace: dict[str, Any] = {"cmd": cmd, "util": util, "stored": stored, "result": None}
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            exec(compiled, namespace, namespace)
        except SystemExit:
            raise ValueError("The code called exit() or sys.exit(). The session keeps running; use 'stop' to end it.") from None
    return {"stdout": buffer.getvalue().strip()[:MAX_OUTPUT], "result": namespace.get("result")}
