"""A web API whose replies a page of any site reads with the user's cookies: every origin allowed, and credentials."""

from __future__ import annotations

import ast
import itertools

from ..rule_helpers import ChangedFile, FileRule, calls_in, name_of

#: Starlette's middleware, which FastAPI passes on under the same name. A call sets it up under this name or hands it
#: to the application, `add_middleware(CORSMiddleware, …)` or `Middleware(CORSMiddleware, …)`.
MIDDLEWARE = "CORSMiddleware"


class CorsCredentials(FileRule):
    """A browser takes no `*` in an answer with credentials, so Starlette's `CORSMiddleware`, told to allow both,
    answers with the origin that asks: a page of any site then reads a reply that the user's cookies open. FastAPI's
    guide says the two cannot stand together, and the code takes them: a test asks the installed Starlette of each
    form. Measured on 90 public files that set both, 74 write the star in the call. Major, under the default bar:
    `SameSite` keeps many a cookie out of another site's request, which the call does not show.

    Read from the call as it is written. Not read, as known limits: a list held by a name or a setting, an argument
    given by its place or spread, `allow_origin_regex=".*"`, the class under another name, and another framework's
    setting, which may answer in another way."""

    id = "cors-credentials"
    severity = "major"
    security = True  # a verifier may dispute its finding, never drop it
    title = "CORS allows every origin together with credentials"
    fix = (
        "List each origin you trust in `allow_origins`. If no page needs the user's cookies, drop `allow_credentials`."
    )
    why = "The server then answers with the origin that asks, so any site can read a reply the user's cookies open."
    bad = (
        ("src/api.py", 'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'),
        ("src/api.py", 'app = CORSMiddleware(\n    app,\n    allow_origins="*",\n    allow_credentials=True,\n)\n'),
    )
    good = (
        ("src/api.py", 'app.add_middleware(CORSMiddleware, allow_origins=["*"])\n'),
        (
            "src/api.py",
            'app.add_middleware(CORSMiddleware, allow_origins=["https://a.example"], allow_credentials=True)\n',
        ),
    )

    def check(self, file: ChangedFile) -> list[int]:
        """For each call that allows both, the first line of the two settings that the change added: the report quotes
        that line."""
        found = []
        for call in calls_in(file.module, "*"):
            if all(name_of(part).rpartition(".")[2] != MIDDLEWARE for part in (call.func, *call.args)):
                continue
            given = {keyword.arg: keyword for keyword in call.keywords}
            origins, credentials = given.get("allow_origins"), given.get("allow_credentials")
            if not (origins and credentials and _every_origin(origins.value) and _is_true(credentials.value)):
                continue
            ranges = (range(each.lineno, (each.end_lineno or each.lineno) + 1) for each in (origins, credentials))
            if written := file.added.intersection(itertools.chain(*ranges)):
                found.append(min(written))
        return found


def _every_origin(given: ast.expr) -> bool:
    """Whether a literal allows every origin, asked as the middleware asks: `*` in the list, or anywhere in a string."""
    if isinstance(given, ast.Constant):
        return isinstance(given.value, str) and "*" in given.value
    members = given.elts if isinstance(given, ast.List | ast.Tuple | ast.Set) else ()
    return any(isinstance(member, ast.Constant) and member.value == "*" for member in members)


def _is_true(given: ast.expr) -> bool:
    return isinstance(given, ast.Constant) and given.value is True
