"""Which model, on which arm, and what a request to it looks like: temperature, a deadline, retries, on both arms.

The only file in the reviewer that names a provider. GitHub Copilot is the arm
when none is named; like everything that is not Gemini it goes through
LiteLLM. Gemini, which ADK speaks natively, is a plain model name. Both are
the same `LlmAgent` to the rest of the code; config.toml's `[models] provider`
is the one switch, or `--provider` for one run, read at each call through
`settings.py`, which holds what the command or chat chose.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import re
import ssl
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx
import truststore
from google.adk.models import FallbackModel
from google.adk.models.base_llm import BaseLlm
from google.adk.models.google_llm import Gemini
from google.adk.models.registry import LLMRegistry
from google.adk.utils._schema_utils import validate_schema
from google.adk.utils.content_utils import extract_text_from_content
from google.adk.utils.env_utils import is_enterprise_mode_enabled
from google.auth.exceptions import GoogleAuthError
from google.genai import types
from pydantic import BaseModel, ValidationError

from ..core.guidelines import Models
from ..core.text import cut_at
from .settings import (
    DEFAULTS,
    copilot_key,
    copilot_token,
    fallback_name,
    fallback_pick,
    model_name,
    model_pick,
    own_models,
    pin_copilot_dir,
    provider,
)

# Certificates are verified through the operating system's own store, as a browser does, before any client is
# built. Measured on a company Windows machine: its proxy re-signed HTTPS with a root the machine trusted and
# Python's bundled list did not, so the Copilot login failed, and every token refresh would have. `SSL_CERT_FILE`
# still names a bundle where one is set.
truststore.inject_into_ssl()

#: The Copilot arm's provider, as LiteLLM names it.
COPILOT = "github_copilot"


#: A bearer token in a log line. LiteLLM's debug dump masks a request's headers but prints its body whole, and the
#: Copilot arm carries its token in the body's `extra_headers`.
_BEARER = re.compile(r"(Bearer\s+)[^\s'\",}]+")


class _LogLines(logging.Filter):
    """Every LiteLLM log line with its bearer token hidden. Measured with a fake token: `adk web -v`, which writes its
    log where any account on the machine can read it, printed the Copilot token whole. And why the last request for a
    key got no answer, kept: LiteLLM logs each try's error as it handles it, and raises one that names none. Each try
    writes over the last one's: read by review, an answer that held no key was told by an earlier try's cause."""

    def __init__(self) -> None:
        super().__init__()
        self.unreached = ""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.funcName == "_refresh_api_key":  # LiteLLM's line on each try that bought no key
            tried = sys.exception()
            self.unreached = _unreached(tried) if isinstance(tried, (httpx.HTTPError, httpx.InvalidURL)) else ""
        record.msg, record.args = _BEARER.sub(r"\1[REDACTED]", record.getMessage()), ()
        return True


_LOG_LINES = _LogLines()
#: Attempts per model call on a transient failure — a brief rate limit, a 5xx: the original plus two, a few seconds
#: apart. A call past its deadline is not retried on the Gemini arm (the retry test of the google-genai pinned leaves
#: aiohttp's timeout out), and a quota window outlasts them (Gemini's free tier asked for 39 s) and is named instead.
RETRY_ATTEMPTS = 3
#: Seconds one model call may take; a hung provider call would otherwise hang the run for ever.
REQUEST_TIMEOUT_S = 180.0
#: Seconds one run may take, every guideline or every verifier: a provider answering nothing would otherwise hold it for
#: each call's deadline times its attempts, and on the Copilot arm that measured seven attempts at 180 s each.
RUN_DEADLINE_S = 600.0
#: Model calls in flight at once — the guidelines, or the verifiers: what a free-tier quota tolerates.
CONCURRENCY = 3
#: Seconds one try for the key each Copilot call is sent with may take: LiteLLM asks GitHub for it, and tries again.
KEY_TIMEOUT_S = 10.0
#: Seconds Copilot's model list may take, `--list-models`: a list, no model's answer, comes back at once or not at all.
MODELS_TIMEOUT_S = 30.0
#: Why a review cannot run on a model Copilot lists for the login with a policy not turned on: the model answers
#: `model_not_supported` until a person accepts its terms once, or an organisation's admin turns it on.
OFF = "off: not turned on for your account"
#: The address of Copilot's API a review calls, as Copilot's list names it among those that serve a model.
CHAT_ENDPOINT = "/chat/completions"
#: Why a review cannot run on a model Copilot serves at another address alone, turned on or not. Measured live: a call
#: of `mai-code-2-flash` was answered `model_not_supported`, and one of `gpt-5.4-nano` asked for LiteLLM's proxy.
NOT_CHAT = "refused: Copilot does not serve it on its chat address, the one a review calls"


def serving() -> str:
    """What a run's model calls go to, for the report and the cache's key: the model, its arm, and where the
    environment sends the arm past its own default — Vertex AI for Gemini, a GitHub Enterprise tenant's endpoint for
    Copilot. Every entry point lets the shell's variables win over `.env` — ADK restores what was set before it loads
    the file — so a stale export picked the endpoint unseen, as one once picked the arm and the model."""
    arm = provider()
    if arm == "gemini":
        # Read by ADK's own reader: `GOOGLE_GENAI_USE_ENTERPRISE` where it is set, else `GOOGLE_GENAI_USE_VERTEXAI`,
        # which ADK deprecates. Measured before: with only the new one set, the report named no Vertex AI for calls
        # that went there.
        where = "Vertex AI" if is_enterprise_mode_enabled() else ""
    else:
        address = _copilot_api()
        try:
            host = urlsplit(address).hostname
        except ValueError:  # a bracket with no end
            host = None
        # Read by review, and reproduced: an address with no host to read was named whole, a login typed into it too.
        where = host or (address and "an address that is not a full URL")
        where = "" if where.endswith(".githubcopilot.com") else where  # github.com's own, a person's or a business's
    return f"{model_name()} on {arm}" + (f" through {where}" if where else "")


def _copilot_api() -> str:
    """Where the Copilot arm's calls go, in LiteLLM's own order (`github_copilot/chat/transformation.py`, 1.106.2): the
    endpoint its cached API key was issued for, else `GITHUB_COPILOT_API_BASE`. Traced in its source by review: read
    from the variable alone, the report could name a host the calls never reached, and named none for a tenant whose
    key named its own. Of that file, which holds the key, only `endpoints.api` is read, and nothing else of it kept."""
    issued = copilot_key()
    try:
        endpoint = json.loads(issued.read_text(encoding="utf-8"))["endpoints"]["api"]
    except OSError, ValueError, KeyError, TypeError:  # none issued yet, or of another shape: LiteLLM reads on too
        endpoint = ""
    return str(endpoint or os.environ.get("GITHUB_COPILOT_API_BASE", "")).strip()


def served(roles: tuple[str, ...], presets: Mapping[str, Models]) -> str:
    """`serving()`, with each role whose model is not everyone's named beside it: `gpt-4.1 on copilot (verifier:
    gpt-5)`."""
    return serving() + own_models(roles, presets)


def build_model(*, role: str = "", preset: Models | None = None) -> str | BaseLlm:
    """The model for the arm chosen: a name ADK resolves natively on Gemini, a LiteLLM model otherwise — and, when
    `[models] fallback` or `--fallback-model` names another, ADK's `FallbackModel` over both.

    A fallback moves a call to the next model on a 429, a 5xx or, on the
    Copilot arm, a timeout, each model tried once, the request's own retries
    spent first. Seen live on Gemini's free tier: the quota is per model,
    twenty requests a day, and a run past it was ten named 429s where a second
    model would have answered. A model the key does not serve is a 404, not a
    fallback: the plugin names it. ADK leaves a timeout out, since one may have
    been answered and paid for; a review's call is read, never acted on, and an
    operator who names a fallback has chosen to pay for a second answer. On the
    Gemini arm a call past its deadline is a `TimeoutError` with no status, and
    ADK's fallback moves on from a status alone: measured offline, the second
    model was never asked.
    """
    primary = model_name(role, preset)
    # A fallback the role runs already is not asked again: read by review, a verifier whose model was the fallback fell
    # back to itself, its attempts and its wait doubled.
    names = [primary] + ([fallback] if (fallback := fallback_name()) and fallback != primary else [])
    if provider() == "gemini":
        return names[0] if len(names) == 1 else FallbackModel(models=names, retriable_status_codes=_FALL_BACK_ON)
    litellm = _litellm()

    # The instruction as Copilot's system turn. Measured by review: LiteLLM sent it as an assistant turn unless told
    # not to, so the fences and the reminder after them reached Copilot as words it had said itself; LiteLLM's own
    # note says Copilot now takes a system turn for every model it serves.
    litellm.disable_copilot_system_to_assistant = True

    # Copilot authenticates with a cached device-flow token, not a key: `adk-review-login`, once.
    # Copilot's attempts are the OpenAI SDK's own retries, spaced and waiting out a Retry-After, `RETRY_ATTEMPTS` in
    # all: the reviewer's constant, where LiteLLM's default of two retries made them before, unwritten here.
    # LiteLLM's MCP gateway, which nothing here uses, is skipped: measured offline, from LiteLLM 1.106.0 a call carrying
    # a tool imported it, and it needs `mcp`, a package of LiteLLM's proxy, so chat's intake failed before any call.
    bounded = _bounded()
    models = [
        bounded(model=f"{COPILOT}/{name}", max_retries=RETRY_ATTEMPTS - 1, _skip_mcp_handler=True) for name in names
    ]
    return models[0] if len(models) == 1 else FallbackModel(models=models, retriable_status_codes=_FALL_BACK_ON)


#: What a fallback model moves a call on from: ADK's codes, and a 408, as which the Copilot arm raises a timeout.
_FALL_BACK_ON = FallbackModel.DEFAULT_STATUS_CODES | {408}


class CallTimeoutError(TimeoutError):
    """A call no answer came back to within `REQUEST_TIMEOUT_S`, the client's own retries included: a timeout, 408,
    which a fallback model moves on from."""

    status_code = 408


@functools.cache
def _bounded() -> type[BaseLlm]:
    """Copilot's model under one deadline for a call and every retry the OpenAI SDK makes of it, where each attempt
    had a deadline of its own. Measured offline against a server that never answered: each call was sent three times,
    each waiting out 180 s, nine minutes a guideline, and the fallback never asked. Built where the arm is, as LiteLLM
    is imported."""
    from google.adk.models.lite_llm import LiteLlm

    class Bounded(LiteLlm):
        async def generate_content_async(self, llm_request: Any, stream: bool = False) -> AsyncGenerator[Any]:
            # The answer layer, asked by the owner after three releases each failed on one model's habit: whatever form
            # a model answers in, a review reads one answer, and a reply that misfits is asked for once more.
            clock = asyncio.get_running_loop().time
            began = clock()
            answered = await self._answered(llm_request, stream, REQUEST_TIMEOUT_S)
            schema = _schema_of(llm_request)
            if schema is not None and answered:
                ask = functools.partial(self._answered, stream=stream)
                answered = await _fit(ask, llm_request, schema, answered, took=clock() - began)
            for response in answered:
                yield response

        async def _answered(self, llm_request: Any, stream: bool, within: float) -> list[Any]:
            claude = self.model.startswith(f"{COPILOT}/claude-")
            # The answer is gathered under the deadline and handed on after it: read by review, a deadline held across
            # the yield counted ADK's own time with an answer that came in time, and running out there cancelled
            # ADK's await, the answer lost and no timeout raised for a fallback to move on from.
            asked = super().generate_content_async(_as_one_tool_call(llm_request) if claude else llm_request, stream)
            try:
                async with asyncio.timeout(within):
                    answered = [response async for response in asked]
            except TimeoutError as exc:
                raise CallTimeoutError(f"no answer within {REQUEST_TIMEOUT_S:g} s, the retries included") from exc
            except Exception as exc:
                # Read here, kept as the error's note: ADK raises the error again on the way to the plugin that words
                # it, and its causes are gone there.
                if unreached := _unreached(exc):
                    exc.add_note(unreached)
                raise
            return [_answer_of(response) if claude else response for response in answered]

    return Bounded


#: What aiohttp's words for a failed connection hold that is no cause: its TLS setting, an object's address in it, and
#: the login in a proxy's address, the person's own.
_NO_CAUSE = re.compile(r" ssl:(?:<[^>]*>|\w+)|(?<=//)[^/@\s]*@")


#: LiteLLM's words where the token cached bought no key, and what to do: the token revoked, the seat lost, or GitHub
#: itself down, which those words do not tell apart. Read by an audit against a server answering 401: every guideline
#: failed with these words and no next step.
REFRESH = "Failed to refresh API key"
REFRESH_NEXT = (
    "Try again. If it fails again, run adk-review-login --force with an account that has a Copilot seat, "
    "or let api.github.com through."
)
#: What to do where a request got no answer, which `_unreached` names with the cause: one step for every cause. Read by
#: review, a step meant for one, to let the host through, was given for a call that host had taken and cut. The address
#: can be a company's own, and set with no `https://`.
UNREACHED_NEXT = (
    "Check the network, the firewall, the proxy and any address set in .env. "
    "Where a certificate is the cause, set SSL_CERT_FILE to your proxy's root certificate. Then try again."
)


def _under[E: BaseException](error: BaseException | None, kind: type[E]) -> E | None:
    """The first error of `kind` that `error` stands over, itself among them, or None."""
    while error is not None and not isinstance(error, kind):
        error = error.__cause__ or error.__context__
    return error


def _unreached(error: BaseException) -> str:
    """Where a request that reached no host was going and what stopped it, from the error under LiteLLM's "Connection
    error.", or "" for any other error. Read by an audit, and reproduced: a certificate nobody trusts, an unknown host
    and a closed port all read "500: Connection error.", as an error of Copilot's. A company's proxy is a first run's
    common case. The host asked comes first where the words name another alone, the proxy's. Read by review, and
    reproduced: the key a call is sent with is asked for first, where it has run out, and LiteLLM's error for it names
    no cause, so the one it logged is read. A certificate goes by its error's name: each system has its own words. An
    address set with no `https://` is none to ask, and is not quoted: it can hold a login."""
    request = _under(error, httpx.RequestError)
    if request is None:
        if _under(error, httpx.InvalidURL):
            return "an address set for it is not a full URL"
        return _LOG_LINES.unreached if REFRESH in str(error) else ""
    words, asked = said(request), request.request.url.host
    name = ssl.SSLCertVerificationError.__name__
    if name not in words and _under(request, ssl.SSLCertVerificationError):
        words = f"{name}: {words}"
    return words if asked in words else f"{asked}: {words}"


#: The key of `custom_metadata` on an answer the model was asked for again: its first reply, as it was shown again,
#: and why it misfit. The ledger counts the second call by it, and a recording keeps it beside the answer.
ASKED_AGAIN = "asked_again"

#: The most of a model's own reply it is shown again, with the schema's refusal, in characters, the cut named.
AGAIN_MAX_CHARS = 20_000


async def _fit(
    ask: Callable[..., Awaitable[list[Any]]],
    llm_request: Any,
    schema: type[BaseModel],
    answered: list[Any],
    took: float,
) -> list[Any]:
    """`answered` with its answer read into the one form `schema` takes, or the model asked once more, with the
    schema's own refusal, by `ask`. The second call runs in the time the first left of `REQUEST_TIMEOUT_S`, and is
    sent only where that time is at least what the first took: read by review, a deadline of its own let one call take
    twice its time. A second call that fails hands the first reply on, its misfit for the schema's check to name and
    its tokens with it."""
    first = answered[-1]
    why, left = _read(first, schema), REQUEST_TIMEOUT_S - took
    if not why or left < took:
        return answered
    said = cut_at(extract_text_from_content(first.content) or "(no answer)", AGAIN_MAX_CHARS)
    again = [*llm_request.contents, types.ModelContent(said), types.UserContent(_asked_again(why))]
    try:
        second = await ask(llm_request.model_copy(update={"contents": again}), within=left)
    except Exception as exc:  # the first reply is still an answer to name, and a call to count
        if rate_limited(exc):  # read by review: handed on, the 429 reached no plugin, and later calls went into it
            raise
        second, failed = [], type(exc).__name__
    else:
        failed = "no answer"
    if not second:  # the second request was sent, and may be billed: the ledger counts it as attempted
        first.custom_metadata = {
            **(first.custom_metadata or {}),
            ASKED_AGAIN: {"answer": said, "why": why, "failed": failed},
        }
        return answered
    last = second[-1]
    # Both calls are counted where the ledger reads one: it reserved the first alone.
    last.usage_metadata = _summed(first.usage_metadata, last.usage_metadata)
    last.custom_metadata = {**(last.custom_metadata or {}), ASKED_AGAIN: {"answer": said, "why": why}}
    _read(last, schema)
    return second


def fitted(schema: type[BaseModel], text: str) -> tuple[str | None, str]:
    """The answer `text` holds that `schema` takes, or None and why not: the text whole, as ADK reads it, a fence
    around it stripped, else the largest JSON object in it, where it fits, words before or after it dropped. A field is
    never renamed: a misfit is asked for again, never guessed. Read by review, three ways a smaller object stood for
    the answer: an example `{"findings": []}` before it, or beside an answer that misfit or broke, read as "found
    nothing", and two different objects that fit are no answer either. Why names the largest object, read or broken,
    else the text."""
    try:
        validate_schema(schema, text)
        return text, ""
    except ValidationError as exc:
        whole = schema_refusal(exc)
    fits: dict[str, str] = {}  # each different answer, as data, -> the model's own words for it
    largest: tuple[int, str | None, str] = (0, None, "")  # the largest object, read or broken: its words where it fits
    spent, budget = 0, 10 * len(text)
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError as exc:
            # Each start is tried, so a stray brace before the answer leaves it whole. Past the budget, read on from
            # the break: read by review, each start of nested text read again took 8.5 s at 100 KB, the loop held.
            spent += exc.pos - start
            end = start + 1 if spent <= budget else max(exc.pos, start + 1)
            seen = (exc.pos - start, None, f"Invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}")
        except RecursionError:
            # Read by CI on Windows: nesting deeper than the thread's stack raised out of the read. No answer nests so
            # deep, so the rest of the text is named as the reason, and the scan ends.
            largest = max(
                largest, (len(text) - start, None, "Invalid JSON: nested too deep to read"), key=lambda one: one[0]
            )
            break
        else:
            candidate = text[start:end]  # the model's own words, never written again
            try:
                validate_schema(schema, candidate)
                fits.setdefault(json.dumps(value, sort_keys=True), candidate)
                seen = (end - start, candidate, "")
            except ValidationError as exc:
                seen = (end - start, None, schema_refusal(exc))
        largest = max(largest, seen, key=lambda one: one[0])
        start = text.find("{", end)
    if len(fits) > 1:
        return None, "the reply held more than one answer"
    return (largest[1], "") if largest[1] is not None else (None, largest[2] or whole)


def rate_limited(error: BaseException) -> bool:
    """Whether `error` is a provider's refusal for its rate, a 429, as LiteLLM and ADK name it."""
    return 429 in (getattr(error, "code", None), getattr(error, "status_code", None))


def _schema_of(llm_request: Any) -> type[BaseModel] | None:
    """The pydantic model `llm_request` asks its answer in, or None."""
    config = llm_request.config
    schema = config.response_schema if config is not None else None
    return schema if isinstance(schema, type) and issubclass(schema, BaseModel) else None


def _parts(response: Any) -> list[Any]:
    """The parts of `response`'s answer, none where it has no content."""
    return (response.content.parts if response.content is not None else None) or []


def _read(response: Any, schema: type[BaseModel]) -> str:
    """Puts the answer `response` holds into the one form `schema` takes, and answers why it misfits, or nothing. A
    streamed piece, an error, a reply cut short and a call of an agent's own tool are left as they came: asked again, a
    cut reply is cut again, and the schema's check names it."""
    reason = response.finish_reason
    cut = response.partial or response.error_code or reason not in (None, types.FinishReason.STOP)
    if cut or any(part.function_call for part in _parts(response)):
        return ""
    text = extract_text_from_content(response.content)
    found, why = fitted(schema, text)
    if found is not None and found != text:  # a reply that fits as it came is handed on as it came
        _with_text(response, found)
    return why


def _asked_again(why: str) -> str:
    """The turn that asks a model for its answer once more, with the schema's own refusal."""
    return (
        f"Your answer did not fit the schema: {why}. Give your whole answer again, in the form you were asked for. "
        "Use the field names the schema gives."
    )


def _with_text(response: Any, text: str) -> Any:
    """`response` with `text` as its answer, a thought kept and every other part dropped."""
    kept = [part for part in _parts(response) if part.thought]
    response.content = types.ModelContent([*kept, types.Part.from_text(text=text)])
    return response


def _summed(first: Any, second: Any) -> Any:
    """`second`'s usage with `first`'s added, each count the ledger reads, so a call asked twice is counted twice."""
    if first is None or second is None:
        return second or first
    counts = (
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
        "thoughts_token_count",
        "cached_content_token_count",
    )
    added = {name: (getattr(first, name) or 0) + (getattr(second, name) or 0) for name in counts}
    return second.model_copy(update=added)


def schema_refusal(exc: ValidationError) -> str:
    """What a schema refused first in a reply, and where: `Field required at findings.0.severity`. Read by an outside
    audit, "Field required" alone named no field a model left out. The place holds the schema's own names and list
    places alone, since no schema here takes a key a model names."""
    error = exc.errors()[0]
    where = ".".join(map(str, error["loc"]))
    return f"{error['msg']} at {where}" if where else error["msg"]


#: The one tool a Claude model on Copilot gives its answer through, named as ADK's own Anthropic model names it.
ANSWER_TOOL = "structured_output"
#: The sentence a Claude model's instruction ends with: offered the tool, Opus answered in prose, read by the owner.
ANSWER_TOLD = f"Give your whole answer as one call of the {ANSWER_TOOL} tool."


def inlined(schema: dict) -> dict:
    """`schema` with each `$ref` into its `$defs` replaced by the part it names, and `$defs` dropped. Reported by the
    owner on 2.1.3: each finding came back without `file`. The request left here with its `$defs`; whether Copilot's
    translation to Claude keeps them is not known, VS Code's own client having once dropped them. Written out whole, no
    `$ref` can point nowhere. A part that holds itself has no whole form, and is refused by name."""
    parts = schema.get("$defs", {})

    def whole(node: Any, within: tuple[str, ...]) -> Any:
        if isinstance(node, list):
            return [whole(item, within) for item in node]
        if not isinstance(node, dict):
            return node
        if (ref := node.get("$ref")) is not None:
            name = ref.removeprefix("#/$defs/")
            if name in within:
                raise ValueError(f"the schema part {name} holds itself, so it cannot be sent whole")
            rest = {key: value for key, value in node.items() if key != "$ref"}
            return {**whole(parts[name], (*within, name)), **whole(rest, within)}
        return {key: whole(value, within) for key, value in node.items() if key != "$defs"}

    return whole(schema, ())


def _as_one_tool_call(llm_request: Any) -> Any:
    """`llm_request` offering its schema as the one tool the model answers through, where it asked through OpenAI's
    `response_format`. Reported by the owner: on Copilot, every guideline on Claude failed its schema, since Claude
    takes no `response_format` and Copilot passed it on unenforced, so Claude wrote a shape of its own. The tool is
    offered, never forced: reported in 2.1.2, a forced tool failed every call with a 400, since Copilot's Claude models
    think, and Claude refuses a forced tool while it thinks. ADK's own Anthropic model offers it so to a thinking
    Claude. Its schema is sent `inlined`, and its instruction ends with `ANSWER_TOLD`. A request with no schema, or with
    tools of its own as chat's intake has, is left as it is; the agent's own request is never changed."""
    config, schema = llm_request.config, _schema_of(llm_request)
    if schema is None or config.tools:
        return llm_request
    tool = types.FunctionDeclaration(
        name=ANSWER_TOOL,
        description="Give your answer. Call this tool once, with your whole answer in the structure it describes.",
        parameters_json_schema=inlined(schema.model_json_schema()),
    )
    # No tool_config: ADK then sends no tool_choice, and Copilot's default is "auto".
    update: dict[str, Any] = {
        "response_schema": None,
        "response_mime_type": None,
        "tools": [types.Tool(function_declarations=[tool])],
        "tool_config": None,
    }
    said = config.system_instruction
    if said is None or isinstance(said, str):  # ADK joins an agent's instructions as text
        update["system_instruction"] = "\n\n".join(filter(None, (said, ANSWER_TOLD)))
    return llm_request.model_copy(update={"config": config.model_copy(update=update)})


def _answer_of(response: Any) -> Any:
    """`response` with its call of `ANSWER_TOOL` read back as the answer's text, the JSON its schema checks, any prose
    beside it dropped and a thought kept. A response with no such call, an error or a reply in prose, is left as it
    is, and the schema's check refuses it as before. Each call is read back, one a line, so two different answers
    are two, asked for again as in words, and the same answer twice is one: read by an outside audit, the first call
    alone stood for the answer, and `{"findings": []}` before a blocker read as "found nothing"."""
    parts = _parts(response)
    calls = [part.function_call for part in parts if part.function_call and part.function_call.name == ANSWER_TOOL]
    answers = "\n".join(json.dumps(call.args or {}, ensure_ascii=False) for call in calls)
    return _with_text(response, answers) if calls else response


def _litellm():  # unannotated: a checker then knows the module and its typed flags, where `ModuleType` names none
    """LiteLLM, imported where the Copilot arm needs it and nowhere else. At the top of the command it cost about a
    second of every start, `--help` included, and on its own import it read `.env` unless told it runs in production,
    as ADK tells it, and fetched a price list unless `LITELLM_LOCAL_MODEL_COST_MAP` is set: set here, where before
    `.env.example` alone set it, and an installed command reads no `.env`. It reads `GITHUB_COPILOT_TOKEN_DIR` as
    written, so it is handed the folder readiness and the login read: read by review, `~/tokens` read ready, and
    LiteLLM, finding no token under a folder named `~`, would have started its own device login mid-review."""
    os.environ.setdefault("LITELLM_MODE", "PRODUCTION")
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # the pinned version's own price list
    pin_copilot_dir()
    import litellm

    logging.getLogger("LiteLLM").addFilter(_LOG_LINES)  # once: a filter already there is not added again
    # Else a red "Give Feedback" banner on stdout with every error, and a "Provider List" line for a model it cannot
    # place, which readiness weighs before any model is built: measured, the line reached a dry run's output.
    litellm.suppress_debug_info = True
    # LiteLLM's limit for each request that names none, which is the key's alone: every model call names its own. That
    # request blocks the event loop, out of reach of every deadline here, and without this it waits 600 s a try.
    litellm.request_timeout = KEY_TIMEOUT_S
    return litellm


def available_models() -> tuple[str, list[tuple[str, str]], list[str]]:
    """The arm's name, the chat models it serves by name, each with what a review can do on it, and what to know of
    them: asked of the arm itself, with the login or the key a review uses. `require_login` comes first, so no login
    starts here: LiteLLM starts GitHub's device login where it finds no token. `ValueError` names what failed and what
    to do."""
    arm = provider()
    try:
        rows = _copilot_models() if arm == "copilot" else _gemini_models()
    except httpx.HTTPStatusError as exc:  # a redirect too: httpx follows none, which would send the key again
        status = exc.response.status_code
        login = "Run `adk-review-login --force`" if status == 401 else "Run --list-models again later"
        raise ValueError(f"Copilot answered the model list with HTTP {status}. {login}") from exc
    except Exception as exc:  # the network, the key's refresh, the project or the answer: one sentence each
        again = "Check the network, then run --list-models again"
        if unreached := _unreached(exc):
            again = UNREACHED_NEXT
        elif REFRESH in str(exc):
            again = REFRESH_NEXT
        why = f"{arm.capitalize()}'s model list did not come: {unreached or said(exc)}"
        raise ValueError(f"{why.removesuffix('.')}. {again.removesuffix('.')}") from exc
    if arm == "gemini":
        return "Gemini", rows, ["Google says its Gemini 3 models may loop below temperature 1.0. A review runs at 0."]
    off = any(word == OFF for _name, word in rows)
    return "Copilot", rows, ["To use a model marked off, turn it on in Copilot Chat, or ask your admin."] if off else []


def _copilot_models() -> list[tuple[str, str]]:
    """Copilot's `/models`, asked as LiteLLM asks for a chat, at the address and with the headers it uses, each model
    with its `_standing`."""
    _litellm()
    from litellm.llms.github_copilot.chat.transformation import GithubCopilotConfig
    from litellm.llms.github_copilot.common_utils import get_copilot_default_headers

    copilot = GithubCopilotConfig()
    headers = get_copilot_default_headers(copilot.authenticator.get_api_key())
    answer = httpx.get(
        f"{copilot.api_base_without_login().rstrip('/')}/models", headers=headers, timeout=MODELS_TIMEOUT_S
    )
    answer.raise_for_status()
    data = answer.json().get("data", [])
    chat = {model["id"]: model for model in data if model.get("capabilities", {}).get("type") == "chat"}
    return [(name, _standing(name, model)) for name, model in sorted(chat.items())]


def _standing(name: str, listed: Mapping[str, Any]) -> str:
    """Whether a review can run on Copilot's `name`, as its entry in the list says: `NOT_CHAT` where the addresses it
    names leave out the chat one, `OFF` where its policy is not turned on, as VS Code reads it, why LiteLLM refuses it
    temperature zero, or `usable`."""
    if (served := listed.get("supported_endpoints")) and CHAT_ENDPOINT not in served:
        return NOT_CHAT
    if (policy := listed.get("policy")) and policy.get("state") != "enabled":
        return OFF
    return f"refused: {why}" if (why := _refuses_temperature_zero(name)) is not None else "usable"


def _gemini_models() -> list[tuple[str, str]]:
    """The models Gemini's client lists for the key or the project, as ADK builds it, that write text: no word on
    each, since Google's list says nothing of how a model judges at temperature zero."""
    with Gemini(model=model_name()).api_client as client:
        listed = {
            model.name.rsplit("/", 1)[-1]
            for model in client.models.list()
            if model.name and (model.supported_actions is None or "generateContent" in model.supported_actions)
        }
    return [(name, "") for name in sorted(listed)]


def _gemini_retried() -> list[int]:
    """The statuses genai retries: a 408 and each 5xx, and a 429 only through Vertex AI, whose shared quota throws
    429s that a moment's wait passes. AI Studio's names a quota spent for most of a minute or the day: measured
    offline, genai retried it after 1.3 s and 2.7 s, each retry a request more against the quota and none able to pass
    it, where unretried it ends what the review spends at once (`StopAtRateLimit`)."""
    return [408, *([429] if is_enterprise_mode_enabled() else []), 500, 502, 503, 504]


def _stored() -> bool | None:
    """`store` for every request: a new paid Gemini API project stores each request unless it says not to, since
    2026-10-26. Vertex AI keeps its project's own setting: genai refuses the field there before sending. Copilot is sent
    none."""
    return False if provider() == "gemini" and not is_enterprise_mode_enabled() else None


def unstored_config() -> types.GenerateContentConfig:
    """What an agent that judges nothing carries, chat's intake: the request to store nothing and the call's deadline,
    as every judging call asks them. Read by review: the intake sent the person's words, the path and the branches
    without the first. Measured: without the second, LiteLLM's limit for the key cut its answer."""
    return types.GenerateContentConfig(
        store=_stored(), http_options=types.HttpOptions(timeout=int(REQUEST_TIMEOUT_S * 1000))
    )


def request_config(thinking_budget: int | None = None) -> types.GenerateContentConfig:
    """What every judging call carries, on both arms: temperature zero and a deadline; on Gemini its retries, which
    Copilot's OpenAI SDK makes itself (`build_model`), and on its API key path a request to store nothing; and a
    guideline's thinking budget, where the provider has one.

    A severity is a decision, and a demo that gives a different verdict on every run
    teaches the wrong lesson. The deadline is one number, on the request, and both
    arms read it there, as genai reads its retries: genai takes
    `HttpOptions.timeout` in milliseconds and retries the request `attempts` times
    on the status codes it deems transient, with backoff; ADK's LiteLLM wrapper
    converts the timeout to LiteLLM's seconds and forwards the attempts as
    `num_retries` (`lite_llm.py`, 2.17.1). Measured against a server that never
    answered, LiteLLM hands those to the OpenAI SDK as its retries and retries
    around it too: three became seven. So the Copilot arm asks for none, and the
    SDK's own retries, `RETRY_ATTEMPTS` in all, make its three, backing off and
    waiting out the server's Retry-After: measured against a local server answering
    429, asking for one added LiteLLM's own retry twenty milliseconds after the
    SDK's last, its Retry-After unread, where asking for none spaced the same three.
    A call past its deadline or its retries is a model error like any other, which
    `ReportProviderErrors` turns into that guideline's own answer.

    The budget is configuration, not a plan: ADK's `BuiltInPlanner` only copied
    it onto the request's config, which the request carries itself, and the
    ledger reads it there to reserve the thinking a call allows. Only Gemini
    honours it; LiteLLM, the Copilot arm, never forwards it, so none is set
    there, and the reviewer states plainly that the reasoning lever is absent on
    Copilot.
    """
    gemini = provider() == "gemini"
    return types.GenerateContentConfig(
        temperature=0.0,
        thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget) if thinking_budget and gemini else None,
        store=_stored(),
        http_options=types.HttpOptions(
            timeout=int(REQUEST_TIMEOUT_S * 1000),
            retry_options=types.HttpRetryOptions(
                attempts=RETRY_ATTEMPTS, initial_delay=1.0, http_status_codes=_gemini_retried()
            )
            if gemini
            else None,
        ),
    )


def require_ready(*, roles: tuple[str, ...] = (), presets: Mapping[str, Models] | None = None) -> str | None:
    """Why the chosen arm cannot run, or None. Called by the driver before anything is spent, never at import.

    The guidelines' model is always checked; `roles` names the agents with a model
    of their own the run will build — the verifier's under `--verify` — so a
    model name no class claims is a sentence here, not a traceback from inside
    the run.
    """
    if (why := require_login()) is not None:
        return why
    named = [model_pick(role, (presets or {}).get(role)) for role in ("", *roles)]
    if (fallback := fallback_pick())[1]:
        named.append(fallback)
    return _copilot_refused(named) if provider() == "copilot" else _not_gemini(named)


def require_login() -> str | None:
    """Why the chosen arm cannot be asked anything, its models aside: no Copilot token, or no Gemini client, or None.
    `--list-models` asks this alone: read by review, a review's readiness refused `gpt-5` with "Name another model",
    the very moment the list was needed."""
    try:
        arm = provider()
    except ValueError as exc:
        return str(exc)
    if arm == "gemini":
        return _gemini_refused()
    if (token := copilot_token()).is_file() and token.stat().st_size:  # an empty file is no token
        return None
    return (
        f"The Copilot arm needs a cached token at {token}. "
        "Run `adk-review-login` once: `uv run adk-review-login` in the checkout"
    )


def _copilot_refused(named: list[tuple[str, str]]) -> str | None:
    """Why the Copilot arm cannot run with the models `named`, each by the setting or the flag that names it, or
    None."""
    # LiteLLM takes any model name and fails at the call, which is that guideline's own answer; but a model it
    # knows cannot judge at temperature zero it refuses before any call, so that is said here, as LiteLLM says it.
    # The arm's own default is not asked: LiteLLM took two seconds to import, which every dry run and every usage
    # error then waited out, and a test holds the default to LiteLLM's answer.
    for var, name in named:
        if name != DEFAULTS["copilot"] and (why := _refuses_temperature_zero(name)) is not None:
            return (
                f"{var}={name} cannot judge at temperature 0, at which every review runs: {why.rstrip('.')}. "
                "Name another model"
            )
    return None


def _not_gemini(named: list[tuple[str, str]]) -> str | None:
    """Why a model `named` on the Gemini arm is one ADK would send elsewhere, or no class claims, or None."""
    for var, name in named:
        try:
            model = LLMRegistry.resolve(name)
        except ValueError as exc:
            # Said up front, as only this arm resolves names up front: ADK's first line, since the rest may advise
            # installing another provider's package, and the reviewer serves Copilot and Gemini only.
            first, _, _ = str(exc).partition("\n")
            why = f"{var}: {first.rstrip('.')}"
        except ImportError:  # a `class:name` prefix whose class needs a package the reviewer does not install
            why = f"{var}={name} is no Gemini model"
        else:
            if issubclass(model, Gemini):
                continue
            # Measured by review: `gpt-4.1`, Copilot's default left in `.env`, was ready here, and ADK sends `gpt-*`
            # to OpenAI's API. ADK resolves a name to the class that will serve it: on this arm, a Gemini model's.
            why = f"{var}={name} is no Gemini model: ADK sends it to {model.__name__}, another provider's class"
        return f"{why}. Name a Gemini model in {var}"
    return None


def _refuses_temperature_zero(name: str) -> str | None:
    """Why LiteLLM will not send Copilot's `name` the temperature every judging agent runs at, or None; it decides
    offline, before any call. Measured by review: it refused `gpt-5`, `gpt-5-mini`, `o3-mini` and `o4-mini`, so a
    review on one failed every guideline, exit 3, where readiness had said nothing."""
    litellm = _litellm()
    from litellm.utils import get_optional_params

    try:
        get_optional_params(model=name, custom_llm_provider=COPILOT, temperature=request_config().temperature)
    except litellm.UnsupportedParamsError as exc:
        return said(exc).split(". ")[0]
    return None


#: LiteLLM's wrapping of a provider's error body: its own class again, then the provider's, as Copilot's comes —
#: `RateLimitError: Github_copilotException - Sorry, …`, or a JSON body, `Github_copilotException - {"error": {…}}`.
_WRAPPED = re.compile(r"(?:\w+Error: )?\w+Exception - (.*)", re.DOTALL)


def said(error: Exception) -> str:
    """A provider's error in its own words: genai's `.message`, the sentence its `str` wraps in JSON; LiteLLM's with
    the class it puts before them gone and the provider's body unwrapped, a JSON body read as its code and the
    sentence it holds; and aiohttp's, which both arms call through, with no `_NO_CAUSE` in them. Measured by review on
    Copilot: a JSON body read raw, and live, a rate limit read "RateLimitError: 429: RateLimitError:
    Github_copilotException - Sorry, …"."""
    message = _NO_CAUSE.sub("", str(getattr(error, "message", None) or error))
    message = message.removeprefix(f"litellm.{type(error).__name__}: ")
    wrapped = _WRAPPED.fullmatch(message)
    if wrapped is None:
        return message
    try:
        body = json.loads(wrapped[1])["error"]
    except ValueError, KeyError, TypeError:
        return wrapped[1]
    if not isinstance(body, dict) or not body.get("message"):
        return wrapped[1]
    kind = body.get("code") or body.get("type")
    return f"{kind}: {body['message']}" if kind else str(body["message"])


def _gemini_refused() -> str | None:
    """Why google-genai will not build the Gemini arm's client as ADK builds it for each call, or None.

    Asked of the SDK, which reads a key, a project, a region and Application
    Default Credentials its own way. Measured by review: a copy of those rules
    here refused, twice, what the SDK accepts — Vertex AI by a project, then
    by the project the credentials name, as on Cloud Run and GKE. With neither
    a key nor a project set, the SDK asks the credentials, which can run gcloud
    or ask a metadata server; with one, nothing is read until the first call,
    which alone tells whether the credentials sign it.
    """
    try:
        Gemini(model=model_name()).api_client.close()  # built for what building it refuses, and let go
    except (ValueError, GoogleAuthError) as exc:
        if not is_enterprise_mode_enabled():
            return (
                "The Gemini arm needs GOOGLE_API_KEY, set in the shell or in .env at the checkout's root, or Vertex "
                "AI and its project"
            )
        return (
            "The Gemini arm through Vertex AI finds no project: set GOOGLE_CLOUD_PROJECT, or sign in with "
            f"Application Default Credentials that name one (`gcloud auth application-default login`) ({exc})"
        )
    return None
