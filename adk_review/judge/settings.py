"""What a review's settings say, read and nothing built: the arm and each role's model, which config.toml's `[models]`
names and a flag overrides for one run, the fallback behind them, the operator's registries, and where Copilot's token
is kept. Apart from `config.py`, which builds the models and asks readiness with ADK and google-genai imported: a review
of rules alone keys its cache by the fallback's name, and the login writes the token, and neither should pay the engine
for one setting. Measured: a rules-only review with `--cache` took 0.42 s against 0.18 s without, 0.2 s of it this
import; the login started in 0.32 s against 0.05 s.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.guidelines import Models

DEFAULTS = {"gemini": "gemini-3.5-flash-lite", "copilot": "gpt-4.1"}
#: Each setting of config.toml's `[models]`, by its key, and the flag that overrides it for one run.
FLAGS = {
    "provider": "--provider",
    "model": "--model",
    "verifier": "--verifier-model",
    "fallback": "--fallback-model",
}
#: The variables that named the arm and the models before config.toml did. Asked by the owner: `.env` holds the keys
#: and the company's hosts alone, so the reviewer reads none of these, and names each one set, with where it goes now.
_RETIRED = re.compile(r"REVIEW_(?:PROVIDER|MODEL|(?P<role>[A-Z0-9_]+)_MODEL)")
#: A role a variable named that is gone, by the role that does its work now: the verifier writes each fix.
_MOVED = {"fixer": "verifier"}
#: An address a registry is given as: over TLS, a host, its port where it has one, and a path under it. No user's
#: name, which a lookalike host hides behind, no query and no space.
_REGISTRY = re.compile(r"https://[A-Za-z0-9._-]+(?::\d+)?(?:/[^\s?#@]*)?")
#: A domain of the operator's own, `*.example.com`: the domain and every host under it, two names at least, so no
#: setting holds a whole top-level domain. Asked by the owner: a company serves its packages from several hosts.
_DOMAIN = re.compile(r"\*\.((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9])", re.IGNORECASE)
#: The addresses the login asks: for the code, for the token, and for the key, which a review asks for too.
LOGIN_ADDRESSES = ("GITHUB_COPILOT_DEVICE_CODE_URL", "GITHUB_COPILOT_ACCESS_TOKEN_URL", "GITHUB_COPILOT_API_KEY_URL")


@dataclass(frozen=True)
class Choice:
    """The arm a review calls and each role's model, each model with what named it, as a refusal says it: config.toml's
    `[models] model`, or the flag that overrides it for one run, `--model`. `roles` holds the verifier's and each
    guideline's own, by its role; a blank one runs on `model`, and a blank `model` on the arm's
    default."""

    provider: str
    model: tuple[str, str]
    fallback: tuple[str, str]
    roles: Mapping[str, tuple[str, str]] = field(default_factory=dict)


_chosen: Choice | None = None


def choose(choice: Choice) -> None:
    """The choice every function below reads for the rest of the process: the command's, made of config.toml and its
    flags, or chat's, made of config.toml alone."""
    global _chosen
    _chosen = choice


def chosen() -> Choice:
    """The choice made, or config.toml's own where none was: a caller that chose none still runs as the config says."""
    choice = _chosen
    if choice is None:
        from .catalog import CONFIG, load_config  # where first asked: the login reads this module, and no config

        choice = choice_of(load_config(CONFIG)["models"])
        choose(choice)
    return choice


def choice_of(
    models: Mapping[str, Any],
    given: Mapping[str, str | None] | None = None,
    own: Sequence[str] = (),
    ids: Collection[str] | None = None,
) -> Choice:
    """The choice config.toml's `[models]` makes, each flag `given`, by its key, overriding its setting for one run,
    and each of `own`, a `--guideline-model ID=MODEL`, a guideline's own. Where `ids` names the guidelines there are,
    a model for another is a `ValueError`: a misspelt id must never be a setting silently left unread."""
    picked: dict[str, tuple[str, str]] = {}
    for key, flag in FLAGS.items():
        if (value := (given or {}).get(key)) is not None:
            picked[key] = (flag, value.strip())
        else:
            picked[key] = (f"[models] {key}", str(models[key]).strip())
    configured = models.get("guidelines", {})
    guidelines = {one: (f"[models.guidelines] {one}", str(name).strip()) for one, name in configured.items()}
    for pair in own:
        one, _, name = pair.partition("=")
        guidelines[one.strip()] = (f"--guideline-model {one.strip()}", name.strip())
    for one, (named, _name) in guidelines.items():
        if ids is not None and one not in ids:
            where = named.removesuffix(f" {one}")
            raise ValueError(f"{where} names {one}, which is no guideline. Give one of {', '.join(sorted(ids))}")
    return Choice(
        provider=picked["provider"][1],
        model=picked["model"],
        fallback=picked["fallback"],
        # The role's own last: read by review, a guideline key named `verifier`, unchecked where `ids` is None, set it.
        roles={**guidelines, "verifier": picked["verifier"]},
    )


def retired() -> list[str]:
    """A sentence for each variable set that named the arm or a model before config.toml did, with the setting and the
    flag that name it now. A blank one changes nothing, so nothing is said of it."""
    said = []
    for var in sorted(os.environ):
        if not (match := _RETIRED.fullmatch(var)) or not os.environ[var].strip():
            continue
        key = (match["role"] or var.removeprefix("REVIEW_")).lower().replace("_", "-")  # a hyphen in an id
        key = _MOVED.get(key, key)
        keyed = key in FLAGS
        table, flag = ("[models]", FLAGS[key]) if keyed else ("[models.guidelines]", f"--guideline-model {key}=MODEL")
        said.append(
            f"{var} is set, but the reviewer no longer reads it. Set {key} under {table} in config.toml, or give {flag}"
        )
    return said


def provider() -> str:
    """The arm the choice names: config.toml checks it as it reads it, and argparse the flag's."""
    return chosen().provider


def model_pick(role: str = "", preset: Models | None = None) -> tuple[str, str]:
    """What names a role's model, and the model, the most specific choice first: the role's own, in config.toml or by
    its flag; a guideline's own `models` for the arm, from its file; everyone's `model`; the arm's default. The
    verifier's role is `verifier`, a guideline's its id: `security`."""
    choice = chosen()
    arm = choice.provider
    if role and (own := choice.roles.get(role)) and own[1]:
        return own
    if preset is not None and (name := getattr(preset, arm, "").strip()):
        return f"guideline.{role} models.{arm}", name
    named, name = choice.model
    return named, name or DEFAULTS[arm]


def model_name(role: str = "", preset: Models | None = None) -> str:
    """The model a role runs on. The model is chosen per agent, so a role may run on a stricter or a cheaper one."""
    return model_pick(role, preset)[1]


def own_models(roles: Sequence[str], presets: Mapping[str, Models]) -> str:
    """Each of `roles` whose model is not everyone's, as the report and the front end name it after everyone's:
    ` (verifier: gpt-5)`, or nothing. `presets` holds each guideline's own `models`, by its id."""
    own = [f"{role}: {name}" for role in roles if (name := model_name(role, presets.get(role))) != model_name()]
    return f" ({'; '.join(own)})" if own else ""


def fallback_pick() -> tuple[str, str]:
    """What names the model that stands behind every role's model, and the model; blank means none."""
    return chosen().fallback


def fallback_name() -> str:
    """The model that stands behind every role's model; blank means none."""
    return fallback_pick()[1]


def registries() -> tuple[str, ...]:
    """The operator's own package registries, `REVIEW_REGISTRIES`, a comma between two, each known to
    `lockfile-sources` for every lockfile it reads: an address over TLS, by its scheme, host and port and the path
    under it, or a domain, `*.example.com`, the domain and every host under it over TLS, its case folded. Set in the
    shell or the central `.env`, never in a file of the repository: read by review, a company's host stood in the
    rule's own source, in a public repository. `ValueError` for one that is neither: a registry misspelt is said,
    never one more or one fewer taken in silence, and a bare host, which could mean either, is one."""
    given = [one.strip() for one in os.environ.get("REVIEW_REGISTRIES", "").split(",")]
    known = []
    for one in filter(None, given):
        if _REGISTRY.fullmatch(one):
            known.append(one)
        elif domain := _DOMAIN.fullmatch(one):
            known.append(f"*.{domain[1].lower()}")
        else:
            raise ValueError(
                f"REVIEW_REGISTRIES names {one!r}, which is no https address and no domain. Give each as "
                "https://host:port/, or *.example.com for a domain and every host under it, with a comma between two"
            )
    return tuple(known)


def wrong_address(addresses: Mapping[str, str | None]) -> str | None:
    """Why no request could be sent, or None: one of Copilot's `addresses`, each by the setting that holds it, or a
    proxy's is no address a request can go to. Asked before anything is sent, and no address is quoted. Read by three
    rounds of review, and reproduced: each way to mistype one failed in a place of its own, some told the person to log
    in again, and httpx's words, LiteLLM's log and the report's line on the model each held a part of a login typed
    into it. A login in Copilot's own address takes the token's place, so none is taken there."""
    from urllib.request import getproxies

    for name, address in addresses.items():
        if address and ("@" in address or not _can_be_asked(address)):
            return (
                f"{name} holds no address a request can go to. "
                "Write it as https://host/path with no login in it, or remove it"
            )
    proxies = getproxies()
    if "*" in (host.strip() for host in proxies.get("no", "").split(",")):  # no request goes through a proxy
        return None
    for address in filter(None, map(proxies.get, ("http", "https", "all"))):
        if not _can_be_asked(address if "://" in address else f"http://{address}"):
            return (
                "The proxy's address, HTTPS_PROXY, HTTP_PROXY, ALL_PROXY or your system's, cannot be used. "
                "Write it as http://host:port. Write a / in its login as %2F"
            )
    return None


def _can_be_asked(address: str) -> bool:
    """Whether httpx can send a request to `address`, a whole one over HTTP. An `@` behind the host is a login's, cut
    at a `/`, a `?` or a `#` in it: the host read would be the login's first word."""
    import httpx

    try:
        asked = httpx.URL(address)
        asked.host.encode("idna")  # as Python looks a host up: one with an empty part raises
    except httpx.InvalidURL, ValueError:
        return False
    whole = bool(asked.host) and "%" not in asked.host and (asked.port or 0) < 65536  # `%20`: a blank in the host
    return asked.scheme in ("http", "https") and whole and "@" not in f"{asked.raw_path!r}{asked.fragment}"


def copilot_token() -> Path:
    """Where LiteLLM caches the Copilot device-flow token: one spelling of the path, which `config.py` asks for
    readiness and the login, `login.py` at the package root, writes to."""
    return copilot_dir() / (os.environ.get("GITHUB_COPILOT_ACCESS_TOKEN_FILE") or "access-token")


def copilot_key() -> Path:
    """Where LiteLLM caches the API key it buys with the token: one spelling, for readiness and the login."""
    return copilot_dir() / (os.environ.get("GITHUB_COPILOT_API_KEY_FILE") or "api-key.json")


def copilot_dir() -> Path:
    """LiteLLM's Copilot folder, where the login keeps its token and LiteLLM the API key it is issued. A blank value
    reads as unset, as a blank `REVIEW_*` does: read by an audit, one read as the current folder had a review ask for
    a login and the login say it was already done."""
    return Path(os.environ.get("GITHUB_COPILOT_TOKEN_DIR") or "~/.config/litellm/github_copilot").expanduser()


def pin_copilot_dir() -> None:
    """The Copilot folder and its files written for LiteLLM, which reads them as written, as this module reads them:
    `GITHUB_COPILOT_TOKEN_DIR` with its `~` expanded, and each other setting of its own dropped where it is blank,
    as the guide reads a blank one: LiteLLM asked the empty address. Read by review and by an audit:
    `~/tokens` read ready, and the login wrote under the home folder, where LiteLLM looked in a folder named `~` and
    started a device login of its own."""
    if "GITHUB_COPILOT_TOKEN_DIR" in os.environ:
        os.environ["GITHUB_COPILOT_TOKEN_DIR"] = str(copilot_dir())
    files = ("GITHUB_COPILOT_ACCESS_TOKEN_FILE", "GITHUB_COPILOT_API_KEY_FILE")
    for name in (*files, *LOGIN_ADDRESSES, "GITHUB_COPILOT_CLIENT_ID"):
        if os.environ.get(name) == "":
            del os.environ[name]
