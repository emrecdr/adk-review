"""The plugins on the App, which no agent can opt out of.

A callback is per agent and is where "this agent's tools are guarded" belongs. A
plugin is registered once on the `App` and applies to every agent, which is
where "we never send a credential to a provider", "we always know what a run
cost", "a run has a budget" and "a provider error is one guideline's answer, not the
graph's death" belong. `@override` marks each hook as one ADK calls by keyword:
a misnamed parameter would build fine and fail on the first live call. The
secret shapes themselves live in `core/secrets.py`, shared with the rule.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from email.utils import parsedate_to_datetime
from functools import partial
from pathlib import Path
from typing import Any, override

from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.utils._schema_utils import validate_schema
from google.adk.utils.content_utils import extract_text_from_content
from google.genai import types
from pydantic import BaseModel, ValidationError

from ..core.guidelines import Models
from ..core.intent import Checklist
from ..core.profiles import guideline_id, state_key
from ..core.secrets import scrub, scrub_value
from ..core.text import REASON_MAX_CHARS, cut_at, squash
from .agents import BOUNDARY, FAILURE, JUDGED_BOUNDARY, VERIFIER, mismatch, without_evidence
from .config import (
    ASKED_AGAIN,
    REFRESH,
    REFRESH_NEXT,
    REQUEST_TIMEOUT_S,
    UNREACHED_NEXT,
    fitted,
    rate_limited,
    require_ready,
    said,
    schema_refusal,
)

#: Room reserved for an answer on top of a request's own size, in tokens: chat's intake and its verdict are well under
#: it.
ANSWER_ALLOWANCE = 1_000
#: The room a guideline's answer has, its findings each with a reason: read by review, a reason of 268 characters, the
#: median of the nine measured, makes a finding about 180 tokens, so the room for 9 held 5; this holds about 10. A
#: minor carries no code: the verifier writes its fix, in its own call.
FINDINGS_ALLOWANCE = 2_000
#: The room a verifier's answer has: a judgement and a fix for up to 12 findings, a few lines each, about 250 tokens.
#: Read by review: reserved an answer's room, three such calls in flight could pass the ceiling by thousands of tokens.
JUDGEMENTS_ALLOWANCE = 3_000
#: The room a checklist's answer has: a label, a note and a quote for each of up to 40 claims, about 75 tokens each,
#: a typical label and no bound, as no allowance here is one: a note may run to `WHY_MAX_CHARS`, and the ceiling counts
#: what each call spent once it answers. Read by review: reserved the room of 10 findings, three calls in flight could
#: pass the ceiling by thousands.
LABELS_ALLOWANCE = 3_000


def _text_parts(llm_request: Any) -> Iterator[Any]:
    """Every part of the request's conversation that carries text; the instruction sits on its config, not here."""
    return (part for content in llm_request.contents or [] for part in content.parts or [] if part.text)


def describe(error: Exception) -> str:
    """The provider's error as one readable line: its code and its own sentence where it has them, else its text.

    genai raises a `ClientError` whose `str` is the whole JSON body and whose
    `.message` is the sentence a person wants — "You exceeded your current
    quota … Please retry in 19s"; LiteLLM's errors carry `.status_code` and a
    `.message` that wraps the provider's own; `config.said` reads both, the one
    place that knows a provider's format. One line, cut at `REASON_MAX_CHARS`,
    the cut named. A rate limit says when to try again, where the provider names it, a model Copilot does not
    serve says to name another, and a request to Copilot that got no answer, or bought no key, what to do.
    """
    code = getattr(error, "code", None) or getattr(error, "status_code", None)
    message = said(error)
    if not message.strip() and isinstance(error, TimeoutError):  # Gemini's past its deadline says nothing of itself
        message = f"no answer within the call's deadline, {REQUEST_TIMEOUT_S:.0f} s"
    if notes := getattr(error, "__notes__", None):  # the host and the cause, where a call to Copilot reached no host
        # LiteLLM's own words where the key's request failed: four errors, one inside the next, none naming the cause.
        message = f"{REFRESH}: Connection error" if REFRESH in message else message.rstrip(".")
        message = f"{message}: {' '.join(notes)}"
    unreached = notes or message == "Connection error."  # LiteLLM's words for a call with no answer, whatever its cause
    wait = _wait_of(error) if rate_limited(error) else None
    said_so = squash(f"{code}: {message}" if code else message)
    # Copilot's code is the error's own, or in its message where LiteLLM's mapping made the code 400.
    steps = ((UNSERVED in said_so, UNSERVED_NEXT), (unreached, UNREACHED_NEXT), (REFRESH in said_so, REFRESH_NEXT))
    after = wait or next((step for holds, step in steps if holds), None)
    if after is None:
        return cut_at(said_so, REASON_MAX_CHARS)
    # The next step is kept whole, so the cause is cut for it: the report cuts the whole line at the cap, with the
    # error's name before it. Measured: with that name and the cut's own mark not counted, a host's name cut the step.
    limit = room = REASON_MAX_CHARS - len(f"{_kind(error)}: . {after}")
    while len(line := cut_at(said_so, limit)) > room:
        limit -= len(line) - room
    return f"{line.removesuffix('.')}. {after}"


def _kind(error: Exception) -> str:
    """The name an error is answered under, before its line: Google's status, or its class, as ADK names one that
    escapes."""
    status = getattr(error, "status", None)
    return status if isinstance(status, str) else type(error).__name__


#: Copilot's code for a model it does not serve the seat, and what to do. Measured live: `gemini-3.8-flash`, which
#: GitHub's pricing lists, was refused so, and the report said only to check each guideline by hand. GitHub has
#: retired `gpt-4.1`, the arm's default: a review meets this the day Copilot stops serving it.
UNSERVED = "model_not_supported"
UNSERVED_NEXT = (
    "Run adk-review --list-models. "
    "Name a model it marks usable, in config.toml's [models] or [models.guidelines], or by its flag."
)


#: The longest wait a rate limit's header is read as naming, a week, the longest limit GitHub's documents name. Past it,
#: or not a number, the header names no wait a person can use: read by review, `float` took "nan", "inf" and "1e12",
#: and the date they made raised inside the error's own callback, so a 429 read as a crash.
WAIT_MAX_S = 7 * 24 * 60 * 60


def _wait_of(error: Exception) -> str | None:
    """When a rate limit clears, as a sentence: from `retry-after`, seconds or an HTTP date, or a reset header's
    second, as `_waits` reads them; None where the provider named no time to come. Asked by the owner: a
    429 said only "Sorry, you've exceeded your rate limit". Measured offline, LiteLLM keeps the provider's headers on
    its error as `litellm_response_headers`, and its `response` holds none. Gemini names its wait in its own words."""
    headers = {name.lower(): value.strip() for name, value in _headers(error).items()}
    now = time.time()
    for seconds in _waits(headers, now):
        if 0 < seconds <= WAIT_MAX_S:  # NaN, too, is no wait: every comparison with it is false
            return f"Try again after {_span(seconds)}, at {datetime.fromtimestamp(now + seconds):%H:%M}."
    return None


def _waits(headers: Mapping[str, str], now: float) -> list[float]:
    """Each wait the headers name, in seconds from `now`: `retry-after`, a number or an HTTP date, then a reset's
    second. One that reads as neither is left out, and the caller passes over one past use: read by review, a
    `retry-after` of 0 hid the reset header beside it."""
    waits: list[float] = []
    after = headers.get("retry-after", "")
    with contextlib.suppress(ValueError):
        waits.append(float(after))
    if after and not waits:
        with contextlib.suppress(TypeError, ValueError, OverflowError, OSError):  # Windows: a date before 1970
            waits.append(parsedate_to_datetime(after).timestamp() - now)
    for key in ("x-ratelimit-reset", "x-ratelimit-user-reset"):
        with contextlib.suppress(ValueError):
            waits.append(float(headers.get(key, "")) - now)
    return waits


def _headers(error: Exception) -> Mapping[str, str]:
    """The headers of the answer an error stands for, as LiteLLM keeps them; none for any other error."""
    return getattr(error, "litellm_response_headers", None) or {}


def _span(seconds: float) -> str:
    """A wait as a person reads it: seconds under a minute, else whole minutes, and hours past an hour."""
    if seconds < 60:
        return f"{math.ceil(seconds)} s"
    hours, minutes = divmod(math.ceil(seconds / 60), 60)
    return " ".join(part for part in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "") if part)


class RedactSecretsPlugin(BasePlugin):
    """Scrubs known secret shapes from every tool result and every outgoing request. Fail-closed."""

    def __init__(self, name: str = "redact_secrets") -> None:
        super().__init__(name=name)
        self.redacted = 0

    @override
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> LlmResponse | None:
        """Returning a response SKIPS the model call: if scrubbing fails, nothing unscrubbed is sent."""
        try:
            for part in _text_parts(llm_request):
                part.text, count = scrub(part.text)
                self.redacted += count
            instruction = llm_request.config.system_instruction
            if isinstance(instruction, str):
                llm_request.config.system_instruction, count = scrub(instruction)
                self.redacted += count
            elif instruction is not None:  # ADK writes a string: any other shape is refused, never sent unread
                raise TypeError(
                    f"the system instruction is a {type(instruction).__name__}. The scrub reads only a string"
                )
        except Exception as exc:  # noqa: BLE001 -- a broken scrubber must not send unscrubbed text
            why = f"refusing to call the model: {exc}"
            return _failed(callback_context, llm_request.config.response_schema, "REDACTION_FAILED", why)
        return None

    @override
    async def after_tool_callback(
        self, *, tool: Any, tool_args: Any, tool_context: Any, result: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Returning a dict REPLACES the tool's result before the model sees it."""
        scrubbed, count = scrub_value(result)
        self.redacted += count
        return scrubbed if count else None


class ReportProviderErrors(BasePlugin):
    """A provider error is the guideline's own answer, not the graph's death.

    Measured on ADK 2.9.2 without this: an exception a guideline let escape tore
    the whole `Workflow` down and the runner re-raised it, so a sibling still
    in flight was lost with it. ADK's model-error hook runs when a call
    raises; returning a response yields it in the exception's place — the
    path the redaction plugin's refusal already takes — so the guideline ends with
    an error event under its own name, its `output_key` stays unwritten, and
    every other guideline finishes by construction. An agent's own
    `on_model_error_callback` answers for that agent alone; this is the same
    hook, once, on the App, so no agent can opt out. A call past the request
    deadline (`config.REQUEST_TIMEOUT_S`) arrives here the same way, after
    the client's own retries are spent.
    """

    def __init__(self, name: str = "provider_errors") -> None:
        super().__init__(name=name)
        self.schemas: dict[str, type[BaseModel]] = {}  # agent name -> the schema its request asked for
        self.tools: dict[str, frozenset[str]] = {}  # agent name -> the tools its request gave

    @override
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> LlmResponse | None:
        schema = llm_request.config.response_schema
        if isinstance(schema, type) and issubclass(schema, BaseModel):
            self.schemas[callback_context.agent_name] = schema
        self.tools[callback_context.agent_name] = frozenset(llm_request.tools_dict)
        return None

    @override
    async def after_model_callback(self, *, callback_context: Any, llm_response: Any) -> LlmResponse | None:
        """A reply that does not fit the schema its request asked for is the guideline's own error, as a provider's
        is. Measured on ADK 2.9.2 without this: ADK validated the reply and raised, the run ended, every guideline
        still in flight was lost, and each was named with the first one's error. A cut reply counts too: ADK's LiteLLM
        wrapper marks one with an error code and keeps its text, and ADK validates that text all the same. The text is
        read and validated by ADK's own two functions, the ones its agent and its workflow node use: every part that
        is not a thought, a code fence around the whole of it stripped. `_schema_utils` is marked as ADK's own; the
        pinned ADK holds it, and an upgrade that moved it would fail this module's import, and the suite, at once."""
        if llm_response.partial:  # a streamed piece, under `adk web`'s Token Streaming: the whole answer follows it
            return None
        schema = self.schemas.get(callback_context.agent_name)
        parts = (llm_response.content.parts if llm_response.content is not None else None) or []
        given = self.tools.get(callback_context.agent_name, frozenset())
        if any(part.function_call and part.function_call.name not in given for part in parts):
            # A call of a tool the request did not give. Read by two outside audits and reproduced: ADK answered it
            # "not found" and asked again, each call billed, up to the run's 500, and chat's turn then raised.
            said = "the model called a tool that it was not given"
            kind, why = ("SCHEMA_MISMATCH", mismatch(said)) if schema else ("TOOL_NOT_GIVEN", f"{said}. Ask again")
            failed = _failed(callback_context, schema, kind, why, lead="The model did not answer")
            failed.usage_metadata = llm_response.usage_metadata  # the call was billed
            return failed
        text = extract_text_from_content(llm_response.content) if schema is not None else ""
        if schema is None or not text.strip():
            return None  # nothing ADK would validate
        try:
            validate_schema(schema, text)
        except ValidationError as exc:
            reason = llm_response.finish_reason
            cut = reason not in (None, types.FinishReason.STOP)
            # Named as the layer told the model: the largest object's refusal, or two answers, where words came around.
            why = f"the reply was cut short ({getattr(reason, 'name', reason)})" if cut else fitted(schema, text)[1]
            why = why or schema_refusal(exc)
            if again := ((llm_response.custom_metadata or {}).get(ASKED_AGAIN) or {}).get("failed"):
                why = f"{why}. Asked again, the call failed: {again}"  # read by review: named nowhere but a recording
            return LlmResponse(
                error_code="SCHEMA_MISMATCH",
                error_message=mismatch(why),
                usage_metadata=llm_response.usage_metadata,
            )
        return None

    @override
    async def on_model_error_callback(
        self, *, callback_context: Any, llm_request: Any, error: Exception
    ) -> LlmResponse | None:
        return _failed(callback_context, llm_request.config.response_schema, _kind(error), describe(error))


def _failed(
    callback_context: Any, schema: Any, kind: str, why: str, lead: str = "I could not reach the model"
) -> LlmResponse:
    """A call that failed, that a plugin refused to send, or that called a tool it was not given, answered in the
    model's place. Measured before: a chat turn whose intake the ceiling refused ended with no answer at all, and by an
    outside audit, so did one whose verdict called such a tool. Two answers. An agent that answers in a `schema` — a
    guideline — answers nothing: its key stays unwritten, a hole the code that decides names and never approves over,
    where a review with no findings would read as an approval. An agent that answers in prose — the intake or the
    verdict, in chat — answers the sentence, opened by `lead`, as an agent's own hook did before, and leaves it under
    `temp:failure` for the guidelines' guard: ADK's invocation lifetime, so a later turn starts clean. The schema is
    the request's own; an agent given tools beside an `output_schema` gets a tool instead of a response schema on some
    models, and would count as prose."""
    if schema is not None:
        return LlmResponse(error_code=kind, error_message=why)
    reason = f"{kind}: {why}"
    callback_context.state[FAILURE] = f"{callback_context.agent_name}: {reason}"
    return LlmResponse(content=types.ModelContent(f"{lead}: {reason}"), error_code=kind, error_message=why)


class StopAtRateLimit(BasePlugin):
    """After a provider refuses a call for its rate, a 429 the client's own retries, and a fallback model where one is
    named, could not get past, no later call of the review is sent: each is answered in the model's place,
    `RATE_LIMITED`, with the provider's words. Measured live: Copilot's limit for utility models lasts hours, and each
    guideline and verifier after the first 429 sent three requests into it, measuring nothing, each a hole all the
    same, and a review with a hole is never kept, so it is run again whatever they found. The verifiers share the
    review's plugins, so they are stopped too; chat's next turn asks again, as the ledger counts again. First among
    the plugins that read a call, so one it answers is neither logged nor counted."""

    def __init__(self, *, per_turn: bool, name: str = "stop_at_rate_limit") -> None:
        super().__init__(name=name)
        self.per_turn = per_turn
        self.limited: str | None = None  # the provider's words for the first 429

    @override
    async def before_run_callback(self, *, invocation_context: Any) -> types.Content | None:
        if self.per_turn:
            self.limited = None
        return None

    @override
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> LlmResponse | None:
        if self.limited is None:
            return None
        why = f"not sent: an earlier call of this review met the provider's rate limit, {self.limited}"
        return _failed(callback_context, llm_request.config.response_schema, "RATE_LIMITED", why)

    @override
    async def on_model_error_callback(
        self, *, callback_context: Any, llm_request: Any, error: Exception
    ) -> LlmResponse | None:
        if rate_limited(error):
            self.limited = self.limited or describe(error)
        return None  # the call that met it is `ReportProviderErrors`' to answer, in the provider's own words


class RefuseUnready(BasePlugin):
    """Chat's readiness check, the one the command makes before it builds anything: while the arm cannot run, the turn
    is answered with `require_ready`'s sentence before any agent runs. ADK asks `before_run_callback` once a turn,
    and a Content it returns ends the turn as its answer.

    Measured by review: only the command asked. Chat on Copilot with no token
    cached let LiteLLM start its own device login on the server's console —
    three minutes of polling no one saw — and keep the token it got readable
    by whoever can read its folder, where the login script keeps it to its
    owner. Asked once a turn, so a login made meanwhile counts at the next, and
    in a thread: the Gemini arm's answer can run gcloud or ask a metadata
    server, and a client google-genai could not build, let go of where a loop
    runs, schedules a close that fails on what it never made.
    """

    def __init__(
        self,
        name: str = "refuse_unready",
        roles: tuple[str, ...] = (),
        presets: Mapping[str, Models] | None = None,
    ) -> None:
        super().__init__(name=name)
        self.roles, self.presets = roles, dict(presets or {})

    @override
    async def before_run_callback(self, *, invocation_context: Any) -> types.Content | None:
        why = await asyncio.to_thread(partial(require_ready, roles=self.roles, presets=self.presets))
        return types.ModelContent(f"I could not reach the model: NOT_READY: {why}") if why else None


#: The one turn a judging agent reads beside its instruction: the command's own, which starts its run.
ONE_TURN = "review"


class OneTurn(BasePlugin):
    """Chat's judging agents read their instruction and one fixed turn, as the command's do: every untrusted text they
    judge or report sits inside the instruction's fences, never in a turn of its own.

    Measured before: ADK hands a node in a workflow its predecessor's output as
    a user turn, and keeps the turn's other agents' replies as context, so
    chat's verdict read every guideline's findings as raw JSON, the branch's
    quoted lines among them, outside the fences its instruction holds them in,
    and each guideline read the intake's reply. Set before the redaction, the
    debug log and the recorder, so each records the request as it is sent.
    """

    def __init__(self, agents: frozenset[str], name: str = "one_turn") -> None:
        super().__init__(name=name)
        self.agents = agents

    @override
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> LlmResponse | None:
        if callback_context.agent_name in self.agents:
            llm_request.contents = [types.UserContent(ONE_TURN)]
        return None


def request_hash(llm_request: Any) -> str:
    """A request as the model read it, secrets redacted, as one hash: its instruction, with the fences' two nonces,
    each drawn once a process, read as placeholders, and the text of every turn. What a recorded answer is kept under
    and a replay finds it by. Read by review: with the second nonce, a verifier's, read as it was drawn, a recording of
    a `--verify` run was kept under hashes no later process could ask by."""
    instruction = str(llm_request.config.system_instruction or "")
    instruction = instruction.replace(BOUNDARY, "<boundary>").replace(JUDGED_BOUNDARY, "<judged boundary>")
    turns = [[part.text for part in (content.parts or []) if part.text] for content in (llm_request.contents or [])]
    said = json.dumps({"instruction": instruction, "turns": turns}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(said.encode("utf-8", "surrogatepass")).hexdigest()


class Recorder(BasePlugin):
    """Each model answer kept in `folder`, under the hash of the request that asked for it, with the model and the
    agent: a guideline's or a verifier's answer from a live run, which a fake replays by that hash, so a change to an
    instruction is measured offline against what a model said. After the redaction, so a request is hashed as the
    model read it, and before any plugin that answers in the model's place, so the answer kept is the model's own."""

    def __init__(self, folder: Path, name: str = "recorder") -> None:
        super().__init__(name=name)
        self.folder = folder
        self.asked: dict[str, tuple[str, str]] = {}  # agent -> its call in flight: the request's hash and the model

    @override
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> LlmResponse | None:
        self.asked[callback_context.agent_name] = (request_hash(llm_request), str(llm_request.model or ""))
        return None

    @override
    async def after_model_callback(self, *, callback_context: Any, llm_response: Any) -> LlmResponse | None:
        asked = self.asked.pop(callback_context.agent_name, None)
        content = getattr(llm_response, "content", None)
        if asked is None or content is None:  # an error, or a refusal before the call: no answer to keep
            return None
        answer = extract_text_from_content(content)  # what ADK reads of the reply, so a replay serves it
        kept = {"request": asked[0], "model": asked[1], "agent": callback_context.agent_name, "answer": answer}
        if (again := (llm_response.custom_metadata or {}).get(ASKED_AGAIN)) is not None:
            kept[ASKED_AGAIN] = again  # the first reply, which misfit, and why: the answer is the second call's
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)  # the operator's alone: answers quote the code
        (self.folder / f"{asked[0][:24]}.json").write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        return None


class Progress(BasePlugin):
    """How long each agent took, and, given `say`, a line as each one the run names starts and finishes: a person at a
    terminal sees the review move. Measured before: nothing printed until the end, the first byte at 3.4 to 4.1 s of
    runs lasting 3.6 to 4.3 s. `named` maps an agent's name to the check id a line and the JSON use; an agent it
    leaves out, a verifier or the graph itself, is timed and never announced."""

    def __init__(
        self, name: str = "progress", named: Mapping[str, str] | None = None, say: Callable[[str], None] | None = None
    ) -> None:
        super().__init__(name=name)
        self.named = dict(named or {})
        self.say = say
        self.started: dict[str, float] = {}
        self.seconds: dict[str, float] = {}

    @override
    async def before_agent_callback(self, *, agent: Any, callback_context: Any) -> types.Content | None:
        # A guideline its own guard skips never starts: ADK runs the guard after this hook, and no after-agent hook for
        # an agent it skips, so a line here would never end and the heartbeat would name it until the run did.
        if agent.name in self.named and without_evidence(callback_context) is not None:
            return None
        self.started[agent.name] = time.monotonic()
        if self.say is not None and agent.name in self.named:
            self.say(f"{self.named[agent.name]} started")
        return None

    @override
    async def after_agent_callback(self, *, agent: Any, callback_context: Any) -> types.Content | None:
        # Cut short with the run: ADK awaits this hook inside its `except asyncio.CancelledError` too, and the exception
        # handled says so. A task's cancel count would not: a pending count, true too of an agent that finished as the
        # cancel landed, which would lose its line and its seconds.
        if isinstance(sys.exception(), asyncio.CancelledError):
            return None
        took = time.monotonic() - self.started.pop(agent.name, time.monotonic())
        self.seconds[agent.name] = round(took, 2)
        if self.say is not None and agent.name in self.named:
            self.say(f"{self.named[agent.name]} done in {took:.1f} s")
        return None

    def running(self) -> list[str]:
        """The check ids of the named agents started and not yet finished: what a person waits on."""
        return [self.named[name] for name in list(self.started) if name in self.named]

    def summary(self) -> dict[str, float]:
        """Each agent's seconds, for the JSON report, by the name the report uses."""
        return {self.named.get(name, name): seconds for name, seconds in sorted(self.seconds.items())}


class UsageLedger(BasePlugin):
    """Counts model calls and tokens per agent — and, given a ceiling, refuses the call that would pass it.

    Three guidelines call at once, so a ceiling checked against tokens already
    spent would let all three through and be passed by all three. Every call
    therefore reserves its own cost first — its request in characters over
    four, room for an answer and the thinking its budget allows — and releases
    it when its response comes back, an error's included: ADK hands the
    after-hook what the error hook substituted for an exception. A call cut
    short, cancelled or ended by an exception that escaped its agent, never
    comes back, but it ends its run, so each run starts with nothing reserved.
    A response carrying no usage was never billed — substituted, or refused before the
    call — and is attempted, not completed; a blocked answer carries the usage
    the provider charged, and counts. The refusal is the redaction plugin's shape: an error
    response the guideline ends with, under its own name, so the run degrades and
    reports what was found. A ceiling ends the spending, never the report.
    """

    def __init__(
        self,
        name: str = "usage_ledger",
        ceiling: int | None = None,
        named: Mapping[str, str] | None = None,
        per_turn: bool = False,
    ) -> None:
        super().__init__(name=name)
        self.ceiling = ceiling
        #: Chat's: a turn is chat's one review, so its count starts afresh each turn, as each command's run does.
        self.per_turn = per_turn
        #: An agent's name to the check id a row and the JSON use, as `Progress` holds it; a verifier keeps its own.
        self.named = dict(named or {})
        self.rows: dict[str, dict[str, int]] = {}
        self.reserved: dict[str, int] = {}  # agent name -> tokens reserved for the call it has in flight

    def _row(self, context: Any) -> dict[str, int]:
        return self.rows.setdefault(context.agent_name, {"attempted": 0, "calls": 0, "tokens": 0, "cached_tokens": 0})

    @override
    async def before_run_callback(self, *, invocation_context: Any) -> None:
        """A run starts with nothing in flight: a call cut short never reaches the after-model hook, but it ends its
        run, so what it reserved goes here, before the verifiers' run or chat's next turn is checked against it. In
        chat, each turn counted afresh too. Measured by review: built once for the server's life, the ledger refused
        every turn past the ceiling's worth, in any session, until a restart. The command's ledger holds its run and
        its verifiers' together, under the one `--max-tokens`."""
        self.reserved.clear()
        if self.per_turn:
            self.rows.clear()

    @property
    def spent(self) -> int:
        return sum(r["tokens"] for r in self.rows.values())

    @staticmethod
    def _estimate(llm_request: Any, agent: str) -> int:
        """What a request will cost, before it is sent: its text over four, an answer's worth, and the thinking its
        budget allows, which Gemini bills and the provider's total counts. Measured by review: without it, `default`'s
        three guidelines in flight could pass the ceiling by about 7,000 tokens. A budget left to the model, -1, is
        no number to reserve. A guideline, the `agent` named, answers with findings, and has their room."""
        chars = len(str(llm_request.config.system_instruction or ""))
        chars += sum(len(part.text) for part in _text_parts(llm_request))
        thinking = getattr(llm_request.config.thinking_config, "thinking_budget", None) or 0
        answer = ANSWER_ALLOWANCE
        if llm_request.config.response_schema is Checklist:  # ADK sets the agent's output schema here
            answer = LABELS_ALLOWANCE
        elif agent.startswith(state_key(guideline_id(""))):
            answer = FINDINGS_ALLOWANCE
        elif agent.startswith(f"{VERIFIER}_"):  # each verifier, named after its role and number
            answer = JUDGEMENTS_ALLOWANCE
        return chars // 4 + answer + max(thinking, 0)

    @override
    async def before_model_callback(self, *, callback_context: Any, llm_request: Any) -> LlmResponse | None:
        self._row(callback_context)["attempted"] += 1  # a call that never returns is attempted, not billed
        if self.ceiling is None:
            return None
        estimate = self._estimate(llm_request, callback_context.agent_name)
        in_flight = sum(self.reserved.values())
        if self.spent + in_flight + estimate > self.ceiling:
            why = (
                f"this call would pass the ceiling of {self.ceiling:,} tokens: {self.spent:,} spent, "
                f"{in_flight:,} in flight, this call about {estimate:,}. The review ends with what it found"
            )
            return _failed(callback_context, llm_request.config.response_schema, "TOKEN_CEILING", why)
        self.reserved[callback_context.agent_name] = estimate
        return None

    @override
    async def after_model_callback(self, *, callback_context: Any, llm_response: Any) -> LlmResponse | None:
        if llm_response.partial:  # a streamed piece: its call is still in flight, and the whole answer bills it once
            return None
        self.reserved.pop(callback_context.agent_name, None)
        if (again := (llm_response.custom_metadata or {}).get(ASKED_AGAIN)) is not None:
            # A second call the answer layer made, below the plugins: attempted, and completed unless it failed.
            row = self._row(callback_context)
            row["attempted"] += 1
            row["calls"] += "failed" not in again
        usage = llm_response.usage_metadata
        if usage is None:  # substituted for an exception, or refused before the call: over, never billed
            return None
        row = self._row(callback_context)
        row["calls"] += 1
        # The provider's own total when it reports one; the parts this code knows to read otherwise.
        prompt, candidates = usage.prompt_token_count or 0, usage.candidates_token_count or 0
        row["tokens"] += usage.total_token_count or (prompt + candidates)
        # The prompt's part the provider served from its cache, as ADK reports it on both arms: Gemini's own count, and
        # on Copilot the `cached_tokens` LiteLLM reads from an answer that carries one. Counted so a report shows
        # whether a cache served a review.
        row["cached_tokens"] += usage.cached_content_token_count or 0
        return None

    def summary(self) -> dict:
        """The spend as data, for both reports: the totals, each agent's row and the ceiling, if any, each row under
        the name the report uses, a check's id for its agent, since ADK names an agent by an identifier and the report
        by an id."""
        return {
            "calls": sum(r["calls"] for r in self.rows.values()),
            "attempted": sum(r["attempted"] for r in self.rows.values()),
            "tokens": self.spent,
            "cached_tokens": sum(r["cached_tokens"] for r in self.rows.values()),
            "ceiling": self.ceiling,
            "by_agent": {self.named.get(name, name): dict(row) for name, row in sorted(self.rows.items())},
        }


def held[P: BasePlugin](plugins: Iterable[BasePlugin], kind: type[P]) -> P:
    """The one plugin of `kind` among `plugins`, as the command's app holds one of each."""
    return next(plugin for plugin in plugins if isinstance(plugin, kind))


def accounted(plugins: Sequence[BasePlugin]) -> tuple[int, dict, dict[str, float]]:
    """What the run's plugins counted, for the reports: the requests redaction touched, the spend, and each agent's
    seconds. Read once the run and its second opinion are over, whose calls the same plugins scrub and count."""
    return (
        held(plugins, RedactSecretsPlugin).redacted,
        held(plugins, UsageLedger).summary(),
        held(plugins, Progress).summary(),
    )
