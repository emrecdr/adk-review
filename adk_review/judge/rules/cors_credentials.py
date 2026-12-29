"""A web API whose replies a page of any site reads with the user's cookies: every origin allowed, and credentials."""

from __future__ import annotations

import ast
import re

from ..rule_helpers import ChangedFile, FileRule, calls_in, name_of

#: Starlette's middleware, which FastAPI passes on under the same name. A call sets it up under this name or hands it
#: to the application, `add_middleware(CORSMiddleware, …)` or `Middleware(CORSMiddleware, …)`.
MIDDLEWARE = "CORSMiddleware"
#: The patterns that fit every address, as they read with their anchors, groups and `?` taken out.
EVERY_ADDRESS = tuple(
    scheme + rest for scheme in ("", "http://", "https://", "http|https://", "http.*://") for rest in (".*", ".+")
)


class CorsCredentials(FileRule):
    """A browser takes no `*` in an answer with credentials, so Starlette's `CORSMiddleware`, told to allow both,
    answers with the origin that asks: a page of any site then reads a reply that the user's cookies open. FastAPI's
    guide says the two cannot stand together, and the code takes them: a test asks the installed Starlette of each
    form. Measured on 90 public files that set both, 74 write the star in the call. A pattern that fits every address
    opens the same hole, `allow_origin_regex=".*"`: of 200 public files that set one, 21 let a site nobody owns read a
    reply with credentials, and 20 of them are named. Major, under the default bar: `SameSite` keeps many a cookie out
    of another site's request, which the call does not show.

    Read from the call as it is written. Not read, as known limits: a list or a pattern held by a name or a setting, an
    argument given by its place or spread, a pattern that fits every address in another way, the class under another
    name, and another framework's setting, which may answer in another way."""

    id = "cors-credentials"
    severity = "major"
    security = True  # a verifier may dispute its finding, never drop it
    title = "CORS allows every origin together with credentials"
    fix = (
        "Name each origin you trust, in `allow_origins` or in a pattern that fits no other site. If no page needs the "
        "user's cookies, drop `allow_credentials`."
    )
    why = "The server then answers with the origin that asks, so any site can read a reply the user's cookies open."
    bad = (
        ("src/api.py", 'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'),
        ("src/api.py", 'app = CORSMiddleware(\n    app,\n    allow_origins="*",\n    allow_credentials=True,\n)\n'),
        ("src/api.py", 'app = CORSMiddleware(app, allow_origin_regex="https?://.*", allow_credentials=True)\n'),
    )
    good = (
        ("src/api.py", 'app.add_middleware(CORSMiddleware, allow_origins=["*"])\n'),
        (
            "src/api.py",
            'app.add_middleware(CORSMiddleware, allow_origins=["https://a.example"], allow_credentials=True)\n',
        ),
        (
            "src/api.py",
            'app = CORSMiddleware(app, allow_origin_regex=r"https://.*\\.a\\.example", allow_credentials=True)\n',
        ),
    )

    def check(self, file: ChangedFile) -> list[int]:
        """For each call that allows both, the first line of its open settings that the change added: the report quotes
        that line."""
        found, opens = [], {"allow_origins": _every_origin, "allow_origin_regex": _every_address}
        for call in calls_in(file.module, "*"):
            given = {keyword.arg: keyword for keyword in call.keywords}
            named = (call.func, *call.args, *(keyword.value for keyword in call.keywords))
            if all(name_of(part).rpartition(".")[2] != MIDDLEWARE for part in named):
                continue
            opened = [given[name] for name, every in opens.items() if name in given and every(given[name].value)]
            credentials = given.get("allow_credentials")
            if not (opened and credentials and _is_true(credentials.value)):
                continue
            lines = (n for one in (*opened, credentials) for n in range(one.lineno, (one.end_lineno or one.lineno) + 1))
            if written := file.added.intersection(lines):
                found.append(min(written))
        return found


def _every_origin(given: ast.expr) -> bool:
    """Whether a literal allows every origin, asked as the middleware asks: `*` in the list, or anywhere in a string."""
    if isinstance(given, ast.Constant):
        return isinstance(given.value, str) and "*" in given.value
    members = given.elts if isinstance(given, ast.List | ast.Tuple | ast.Set) else ()
    return any(isinstance(member, ast.Constant) and member.value == "*" for member in members)


def _every_address(given: ast.expr) -> bool:
    """Whether a literal pattern fits every address, told by its text: a pattern run here could hold the review."""
    text = given.value if isinstance(given, ast.Constant) and isinstance(given.value, str) else ""
    return re.sub(r"\\(?=/)|[()?]", "", text).removeprefix("^").removesuffix("$") in EVERY_ADDRESS


def _is_true(given: ast.expr) -> bool:
    return isinstance(given, ast.Constant) and given.value is True
