"""A web route's own client error, a 404 say, that the route's own broad `except` turns into a server error."""

from __future__ import annotations

import ast
import itertools
import re

from ..rule_helpers import ChangedFile, FileRule, argument, name_of, nodes_in

#: What FastAPI and Starlette raise to answer with a status, and the classes that catch it with every other error.
ERRORS = frozenset({"HTTPException", "StarletteHTTPException"})
BROAD = frozenset({"Exception", "BaseException"})
#: A 4xx or a 5xx as code writes it out: the number, or Starlette's name for it, `status.HTTP_404_NOT_FOUND`.
STATUS = re.compile(r"(?:^|\bHTTP_)([45])\d\d(?:$|_)")


class ClientErrorAs500(FileRule):
    """`HTTPException` is an `Exception`, so a route that raises a 404 in a `try` and answers every `Exception` with a
    500 answers its own 404 with a 500. The client is told that the server failed, a monitor counts an outage, and a
    client that retries after a 5xx sends the request again. A test asks the installed Starlette of each form. Measured
    on 330 public files that name FastAPI: 10 such errors in 9 projects, each read, and each real.

    Read where both statuses are written out, a 4xx and a 5xx, and the 5xx is the handler's one way out. Not read, as
    known limits: a status a variable holds, an error an inner `try` catches and raises again, which none of the 456
    public and installed files measured holds, a handler that may `return` an answer or raise another error, a class
    under another name, and another framework's error, Flask's `abort(404)` among them."""

    id = "client-error-as-500"
    severity = "major"
    title = "a route's own 4xx error comes out as a 5xx"
    fix = "Add `except HTTPException: raise` above the broad `except`."
    why = "The broad `except` catches the route's own `HTTPException`. The client is told that the server failed."
    bad = (
        (
            "src/api.py",
            "def read(key):\n    try:\n        if key not in ROWS:\n            raise HTTPException(404)\n"
            "        return ROWS[key]\n    except Exception as e:\n        raise HTTPException(500, str(e))\n",
        ),
    )
    good = (
        (
            "src/api.py",
            "def read(key):\n    try:\n        if key not in ROWS:\n            raise HTTPException(404)\n"
            "        return ROWS[key]\n    except HTTPException:\n        raise\n    except Exception as e:\n"
            "        raise HTTPException(500, str(e))\n",
        ),
    )

    def check(self, file: ChangedFile) -> list[int]:
        """For each `try` that hides one, the first line the change added of a 4xx, the broad `except` or its 5xx: the
        report quotes that line."""
        found = []
        for tried in nodes_in(file.module, ast.Try):
            if not ((handler := _catcher(tried)) and (answers := _server_errors(handler))):
                continue
            hidden = [one for one in _raised(tried) if _status(one) == "4"]
            ranges = (range(each.lineno, (each.end_lineno or each.lineno) + 1) for each in (*hidden, *answers))
            written = file.added.intersection(itertools.chain([handler.lineno], *ranges))
            if hidden and written:
                found.append(min(written))
        return found


def _catcher(tried: ast.Try) -> ast.ExceptHandler | None:
    """The first handler of `tried` that catches an `HTTPException`, by its name or with every other error."""
    return next((each for each in tried.handlers if _caught(each) & (ERRORS | BROAD)), None)


def _caught(handler: ast.ExceptHandler) -> set[str]:
    """The classes `handler` names, each by its last name; every error where it names none."""
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return {name_of(kind).rpartition(".")[2] if kind else "BaseException" for kind in kinds}


def _server_errors(handler: ast.ExceptHandler) -> list[ast.Raise]:
    """What a broad `handler` raises, where each is a 5xx written out and it returns nothing: its one way out."""
    raised = nodes_in(handler, ast.Raise)
    other = _caught(handler) & ERRORS or nodes_in(handler, ast.Return) or any(_status(one) != "5" for one in raised)
    return [] if other else raised


def _raised(tried: ast.Try) -> list[ast.Raise]:
    """Each `raise` in the body of `tried` that its handlers see: none in a function defined there, which runs later,
    and none that a `try` inside it catches first."""
    found: list[ast.Raise] = []
    left: list[ast.AST] = [*tried.body]
    while left:
        node = left.pop()
        if isinstance(node, ast.Raise):
            found.append(node)
        elif isinstance(node, ast.Try) and _catcher(node):
            left += [*node.handlers, *node.orelse, *node.finalbody]
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            left += ast.iter_child_nodes(node)
    return found


def _status(thrown: ast.Raise) -> str:
    """The first digit of the status an `HTTPException` is raised with, where it is a 4xx or a 5xx written out."""
    call = thrown.exc
    if not isinstance(call, ast.Call) or name_of(call.func).rpartition(".")[2] not in ERRORS:
        return ""
    given = argument(call, "status_code", 0)
    written = str(given.value) if isinstance(given, ast.Constant) else name_of(given) if given else ""
    named = STATUS.search(written)
    return named[1] if named else ""
