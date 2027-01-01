"""A provider error is a sentence, never a traceback — each agent's own hook, then the plugin — and nothing judges
what was never gathered."""

from __future__ import annotations

import errno
import importlib
import json
import os
import re
import ssl
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import litellm
import pytest
from conftest import (
    BASE,
    CANNED_REVIEW,
    GUIDELINE_NAMES,
    INTAKE,
    POINTER,
    QUOTA_TEXT,
    REVIEW_REQUEST,
    ROOT,
    SECURITY,
    SPACES,
    Chat,
    _cached_copilot_token,
    _committed,
    _cut_reason,
    _device_flow,
    _file_url,
    _git_in,
    _git_shell,
    _github_answers,
    _held_on_windows,
    _no_proxy,
    _pushed_from,
    _script,
    _with_profiles,
    branched,
    chose,
    confirms,
    judge_module,
    load_agent,
    model_check,
    model_key,
    profiles_of,
    quota,
    run_review,
    run_turn,
)
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import BaseModel


def _judged(state: dict) -> set[str]:
    """The judging agents that left an answer in state, each by its own key: every guideline `default` runs, and chat's
    verdict. Spelled by hand, a renamed key would leave a check that nothing was judged passing on nothing."""
    from adk_review.judge.graph import VERDICT

    return {key for key in (*map(model_key, GUIDELINE_NAMES), VERDICT) if key in state}


@pytest.mark.asyncio
async def test_when_every_call_fails_the_answer_names_the_error_and_nothing_raises(monkeypatch, fake_provider):
    """Measured on Gemini's free tier before this: `adk run` printed sixty lines of traceback for a 429."""
    module = load_agent(monkeypatch)
    fake_provider.raises_when("", quota())  # every instruction contains the empty string: every call fails
    final, state = await run_turn(module, REVIEW_REQUEST)
    assert QUOTA_TEXT in final, final
    assert not _judged(state), "the turn ended at the intake's error: nothing judged"
    assert not [k for k in state if k.startswith("temp:")], "the note lives for one invocation, not the session"


@pytest.mark.asyncio
async def test_when_the_intake_fails_the_turn_ends_at_its_error_and_nothing_is_judged(monkeypatch, fake_provider):
    """An intake that fails confirms no scope: a reviewer run over nothing would find nothing, and "did not look" must
    never read as "found nothing". Measured before the gate: the graph went on, each guideline answered that nothing
    was gathered, and the verdict agent called its model to report it; the turn now ends at the intake's error."""
    module = load_agent(monkeypatch)
    fake_provider.raises_when(INTAKE, quota())
    final, state = await run_turn(module, REVIEW_REQUEST)
    assert QUOTA_TEXT in final, final
    assert not _judged(state), "nothing judged, and no verdict on nothing"


def test_a_guideline_with_nothing_gathered_or_a_failure_before_it_is_skipped_and_grounding_says_why() -> None:
    """The guidelines' guard: no change, or a failure earlier in the turn, and the guideline is skipped with a
    `Review` naming no finding, which chat's grounding reads, through `unjudged`, as a check that could not look, and
    why, which the verdict is told never to approve on; with the change and no failure it runs."""
    agents = importlib.import_module(judge_module("agents"))

    def guarded(**state) -> str | None:
        answer = agents.without_evidence(SimpleNamespace(state=state))
        return None if answer is None else answer.parts[0].text

    assert guarded(**{agents.DIFF: "+x = 1"}) is None
    nothing, failed = {agents.DIFF: ""}, {agents.DIFF: "+x = 1", agents.FAILURE: f"intake: {QUOTA_TEXT}"}
    assert guarded(**nothing) == guarded(**failed) == '{"findings":[]}'
    assert agents.unjudged(nothing) == "Nothing was gathered, so nothing was judged against this guideline."
    said = agents.unjudged(failed)
    assert "Nothing was judged" in said and QUOTA_TEXT in said, said


@pytest.mark.asyncio
async def test_when_one_lane_fails_the_others_finish_and_the_verdict_still_answers(
    monkeypatch, fake_provider, demo_repo
):
    """The one agent that runs after a failed guideline must not die on its missing key: the plugin answers nothing
    for a guideline, so the key is a hole the command names — in chat, the verdict reads it as an empty section. The
    checks node gathers the change from the scope the intake confirms, here by the fake intake's own tool call."""
    from adk_review.judge.graph import VERDICT

    module = load_agent(monkeypatch)
    fake_provider.raises_when("tests are honest", quota())
    confirms(fake_provider, demo_repo)
    final, state = await run_turn(module, REVIEW_REQUEST)
    assert final and state[VERDICT], "the verdict agent answered"
    assert state[model_key("security")]["findings"], "the other guidelines finished"
    assert model_key("tests") not in state, "a hole, for the code that decides"


#: Words of chat's verdict agent's instruction alone.
THE_VERDICT = "Rules and guidelines have judged one change"


@pytest.mark.asyncio
async def test_chats_verdict_reads_what_the_diff_bears_out_and_the_verdict_code_decides(
    monkeypatch, fake_provider, asked, demo_repo
):
    """Measured by review: chat's verdict agent read each guideline's answer as its model gave it and decided the
    verdict itself, where the command grounds every finding in the diff and decides in code: a blocker quoting no line
    of the change reached chat's verdict as one. Chat grounds and decides as the command does now, a finding whose
    quote the diff does not bear out named as dropped, and its verdict agent writes up what code decided."""
    module = load_agent(monkeypatch)
    confirms(fake_provider, demo_repo)
    await run_turn(module, REVIEW_REQUEST)
    (read,) = [system for system, _turns in asked if THE_VERDICT in system]
    # The canned finding stands on lint's S602 line and folds into it, as the command's report folds it.
    assert "verdict: REQUEST_CHANGES" in read and "## guideline.security" in read, read
    assert "- dropped," not in read, "every canned quote is a line of the planted diff"
    # Read by review: a check whose findings each folded into another's read "- no findings" to the verdict agent.
    assert "## guideline.security\n- folded into `rule.lint`'s finding on the same lines: " in read, read

    asked.clear()
    planted = CANNED_REVIEW["findings"][0]
    invented = {**CANNED_REVIEW, "findings": [{**planted, "severity": "blocker", "title": "an invented injection"}]}
    invented["findings"][0]["evidence"] = "eval(input())"  # no line of the change
    fake_provider.answers_when(SECURITY, invented)
    await run_turn(module, REVIEW_REQUEST)
    (read,) = [system for system, _turns in asked if THE_VERDICT in system]
    assert "verdict: DEGRADED" in read and "- dropped, the diff does not bear its quote out: blocker" in read, read
    assert "an invented injection" in read


@pytest.mark.asyncio
async def test_chat_sets_aside_valid_code_called_a_syntax_error_as_the_command_does(
    monkeypatch, fake_provider, asked, tmp_path
):
    """Measured live on `gpt-4.1` through the command: `except KeyError, ValueError:`, which Python 3.14 runs, was a
    blocker of every guideline. Chat decides through the same code: the finding is named, and never at the bar."""
    text = (
        "def cents_of(row):\n    try:\n        return int(row[0])\n    except KeyError, ValueError:\n        return 0\n"
    )
    repo = branched(tmp_path, {"README.md": "rows\n"}, {"rows.py": text})
    module = load_agent(monkeypatch)
    confirms(fake_provider, repo, head="change")
    claim = {
        **CANNED_REVIEW["findings"][0],
        "file": "rows.py",
        "severity": "blocker",
        "title": "Syntax error in cents_of",
        "evidence": "    except KeyError, ValueError:",
        "code": "    except (KeyError, ValueError):",
    }
    fake_provider.answers_when("only in your dimension", {"findings": [claim]})
    await run_turn(module, REVIEW_REQUEST)
    (read,) = [system for system, _turns in asked if THE_VERDICT in system]
    assert "verdict: APPROVED" in read, read
    said = "- set aside, valid code called a syntax error: blocker rows.py:4: Syntax error in cents_of"
    assert f"## guideline.security\n{said}\n## guideline.tests" in read, read


@pytest.mark.asyncio
async def test_a_guideline_that_fails_in_a_later_turn_never_reads_as_its_earlier_answer(
    monkeypatch, fake_provider, asked, demo_repo
):
    """Read by review: a guideline's answer stays in the session's state from one turn to the next, and chat's
    grounding read the state whole, so a guideline that failed in a later turn read as its earlier answer, and code
    approved what no guideline judged that turn. Only what this turn wrote is read."""
    module = load_agent(monkeypatch)
    confirms(fake_provider, demo_repo)
    chat = Chat(module)
    await chat.say(REVIEW_REQUEST)
    fake_provider.raises_when(SECURITY, quota())
    asked.clear()
    await chat.say(REVIEW_REQUEST)
    (read,) = [system for system, _turns in asked if THE_VERDICT in system]
    assert "## guideline.security — could not look:" in read and "verdict: DEGRADED" in read, read


@pytest.mark.asyncio
async def test_a_guideline_its_guard_skipped_reads_as_one_that_could_not_look(
    monkeypatch, fake_provider, asked, demo_repo
):
    """Read by review: the intake's call after its tool confirmed the scope failed, the checks gathered the change,
    and every guideline's guard skipped it, its answer a review naming no finding, which code read as nothing found:
    approved, no guideline having judged anything. A guideline its guard skipped could not look."""
    from conftest import FakeModel

    module = load_agent(monkeypatch)
    confirms(fake_provider, demo_repo)
    answer = FakeModel.generate_content_async

    async def fails_after_its_tool(self, llm_request, stream=False):
        last = (llm_request.contents[-1].parts or ()) if llm_request.contents else ()
        if INTAKE in str(llm_request.config.system_instruction or "") and any(p.function_response for p in last):
            raise RuntimeError("upstream connect error: reset before headers")
        async for response in answer(self, llm_request, stream):
            yield response

    monkeypatch.setattr(FakeModel, "generate_content_async", fails_after_its_tool)
    await Chat(module).say(REVIEW_REQUEST)
    (read,) = [system for system, _turns in asked if THE_VERDICT in system]
    assert "## guideline.security — could not look:" in read and "verdict: DEGRADED" in read, read


@pytest.mark.asyncio
async def test_a_turn_streamed_chunk_by_chunk_judges_as_one_answered_whole(
    monkeypatch, fake_provider, asked, demo_repo
):
    """`adk web`'s Token Streaming runs a turn under SSE, and ADK runs each after-model hook on every partial chunk as
    on the whole answer. Read by review on ADK 2.12.0: the schema check read a guideline's first chunk, a piece of its
    JSON, as a reply that broke its schema, so every guideline answered `SCHEMA_MISMATCH`, and the ledger released
    its reservation and counted the tokens at each chunk. The hooks read the whole answer alone."""
    from conftest import FakeModel
    from google.adk.agents.run_config import RunConfig, StreamingMode

    module = load_agent(monkeypatch)  # first: it imports the package afresh, the ledger's class with it
    from adk_review.judge.plugins import UsageLedger

    confirms(fake_provider, demo_repo)
    answer = FakeModel.generate_content_async

    async def streamed(self, llm_request, stream=False):
        async for whole in answer(self, llm_request, stream):
            text = whole.content.parts[0].text if whole.content and whole.content.parts else None
            if stream and text:  # as Gemini and LiteLLM stream: pieces, each with the usage so far, then the whole
                usage = whole.usage_metadata
                for piece in (text[: len(text) // 2], text[len(text) // 2 :]):
                    yield LlmResponse(content=types.ModelContent(piece), partial=True, usage_metadata=usage)
            yield whole

    monkeypatch.setattr(FakeModel, "generate_content_async", streamed)
    chat = Chat(module, run_config=RunConfig(streaming_mode=StreamingMode.SSE))
    await chat.say(REVIEW_REQUEST)
    assert not [(event.author, event.error_code) for event in chat.events if event.error_code]
    (read,) = [system for system, _turns in asked if THE_VERDICT in system]
    assert "verdict: REQUEST_CHANGES" in read and "— could not look:" not in read, read
    ledger = next(plugin for plugin in module.app.plugins if isinstance(plugin, UsageLedger))
    assert all(ledger.rows[model_key(name)]["calls"] == 1 for name in GUIDELINE_NAMES), ledger.rows


class _RateLimitError(Exception):
    """A provider's refusal for its rate, as LiteLLM's `RateLimitError` and genai's `ClientError` carry it: a 429."""

    status_code = 429


@pytest.mark.asyncio
async def test_after_a_rate_limit_a_call_is_answered_unsent_and_a_chat_turn_asks_again() -> None:
    """A 429 the client's retries and any fallback could not get past ends what the review spends: each later call is
    answered in the model's place, never sent. An error with no 429 stops nothing, and in chat the next turn asks."""
    from adk_review.judge.plugins import StopAtRateLimit

    request = SimpleNamespace(config=SimpleNamespace(response_schema=_Answer), tools_dict={})
    at = SimpleNamespace(agent_name="guideline_security", state={})
    limited = _RateLimitError("429: Sorry, you've exceeded your rate limit for utility models.")
    stop = StopAtRateLimit(per_turn=False)
    assert await stop.before_model_callback(callback_context=at, llm_request=request) is None
    assert await stop.on_model_error_callback(callback_context=at, llm_request=request, error=quota()) is None
    assert await stop.before_model_callback(callback_context=at, llm_request=request) is None, "no 429: no stop"
    assert await stop.on_model_error_callback(callback_context=at, llm_request=request, error=limited) is None
    refused = await stop.before_model_callback(callback_context=at, llm_request=request)
    assert refused.error_code == "RATE_LIMITED" and "exceeded your rate limit" in refused.error_message, refused
    turned = StopAtRateLimit(per_turn=True)
    await turned.on_model_error_callback(callback_context=at, llm_request=request, error=limited)
    await turned.before_run_callback(invocation_context=SimpleNamespace())
    assert await turned.before_model_callback(callback_context=at, llm_request=request) is None, "a new turn asks"


def test_a_review_that_met_a_rate_limit_sends_no_later_call(monkeypatch, fake_provider, asked, cli, demo_repo, capsys):
    """Measured live: Copilot's limit for utility models lasts hours, and each guideline after the first 429 sent three
    requests into it, each a hole all the same. One call at a time here, so later is well defined: the first is sent
    and refused, and every later one is named and never sent, nor counted as attempted."""
    for name in ("adk_review.judge.graph", "adk_review.judge.verify"):
        monkeypatch.setattr(importlib.import_module(name), "CONCURRENCY", 1)
    fake_provider.raises_when("", _RateLimitError("429: Sorry, you've exceeded your rate limit for utility models."))
    assert run_review(cli, demo_repo, "--no-verify") == 3
    out = capsys.readouterr().out
    assert len(asked) == 1, [instruction[:60] for instruction, _turns in asked]
    assert out.count("RATE_LIMITED: not sent") == len(GUIDELINE_NAMES) - 1, out
    assert "0 model call(s) completed of 1 attempted" in out, out


class _Answer(BaseModel):
    """A schema a judging agent answers in, as small as one can be."""

    findings: list[str]


@pytest.mark.asyncio
async def test_a_reply_the_schema_refuses_is_that_agents_own_error() -> None:
    """Read as ADK reads a structured reply: every part that is not a thought, a fence around the whole stripped. A
    cut reply that carries an error code and keeps its text, as ADK's LiteLLM wrapper marks one, is refused too."""
    plugin = importlib.import_module(judge_module("plugins")).ReportProviderErrors()
    judging, prose = SimpleNamespace(agent_name="judging"), SimpleNamespace(agent_name="intake")
    asked = SimpleNamespace(config=SimpleNamespace(response_schema=_Answer), tools_dict={})
    assert await plugin.before_model_callback(callback_context=judging, llm_request=asked) is None

    async def answer(text: str, context=judging, **extra) -> LlmResponse | None:
        reply = LlmResponse(content=types.ModelContent(text), **extra)
        return await plugin.after_model_callback(callback_context=context, llm_response=reply)

    refused = await answer("The change looks fine to me.")
    assert refused.error_code == "SCHEMA_MISMATCH", refused
    assert refused.error_message.startswith("the reply did not match the schema: Invalid JSON"), refused
    cut = await answer('{"findings": ["a', error_code="MAX_TOKENS", finish_reason=types.FinishReason.MAX_TOKENS)
    assert cut.error_message == "the reply did not match the schema: the reply was cut short (MAX_TOKENS)"
    assert await answer('{"findings": []}') is None
    assert await answer('```json\n{"findings": []}\n```') is None, "a fence ADK strips is no mismatch"
    thinking = types.Part(text="Let me think it through.", thought=True)
    thought = LlmResponse(content=types.ModelContent([thinking, types.Part(text='{"findings": []}')]))
    assert await plugin.after_model_callback(callback_context=judging, llm_response=thought) is None, (
        "a thought skipped"
    )
    assert await answer("   ") is None, "nothing ADK would validate"
    assert await answer("Hello.", context=prose) is None, "an agent that answers in prose has no schema to fit"


@pytest.mark.asyncio
async def test_a_reply_that_leaves_out_a_field_names_where() -> None:
    """Read by an outside audit: "Field required" alone named no field, so a guideline failed on Copilot with no word
    of what its model left out. Both places that hold a reply to its schema name where."""
    from adk_review.core.findings import Review

    plugin = importlib.import_module(judge_module("plugins")).ReportProviderErrors()
    agents = importlib.import_module(judge_module("agents"))
    judging = SimpleNamespace(agent_name="judging")
    asked = SimpleNamespace(config=SimpleNamespace(response_schema=Review), tools_dict={})
    assert await plugin.before_model_callback(callback_context=judging, llm_request=asked) is None
    reply = LlmResponse(content=types.ModelContent('{"findings": [{"file": "a.py"}]}'))
    refused = await plugin.after_model_callback(callback_context=judging, llm_response=reply)
    said = "the reply did not match the schema: Field required at findings.0.severity"
    assert refused.error_message == said, refused
    worded = LlmResponse(content=types.ModelContent('I found one. {"findings": [{"file": "a.py"}]} That is all.'))
    refused = await plugin.after_model_callback(callback_context=judging, llm_response=worded)
    assert refused.error_message == said, "words around the answer: the field is named, as the model was told it"
    # Read by review: a second call that failed, an expired login or a 5xx, was named nowhere but in a recording.
    failed = {"asked_again": {"answer": "", "why": "", "failed": "InternalServerError"}}
    unanswered = LlmResponse(content=types.ModelContent('{"findings": [{"file": "a.py"}]}'), custom_metadata=failed)
    refused = await plugin.after_model_callback(callback_context=judging, llm_response=unanswered)
    assert refused.error_message == f"{said}. Asked again, the call failed: InternalServerError", refused
    assert agents.read_back({"k": {"findings": [{"file": "a.py"}]}}, "k", Review, "none") == said


def test_a_reply_the_schema_refuses_fails_that_lane_alone(demo_repo, fake_provider, cli, capsys) -> None:
    """Measured on ADK 2.9.2 before: one guideline that answered prose ended the whole run, and every guideline
    still in flight was named with its error. Now that guideline fails under its own name and the others answer."""
    fake_provider.answers_when("security defects and unsafe patterns", "The change looks fine to me.")
    assert run_review(cli, demo_repo) == 3
    out = capsys.readouterr().out
    failed = f"### {model_check('security')} — FAILED: SCHEMA_MISMATCH: the reply did not match the schema"
    assert failed in out, out
    assert f"### {model_check('tests')}\n" in out and f"### {model_check('complexity')}\n" in out, out


def test_a_guideline_that_calls_a_tool_it_was_not_given_fails_at_once(
    demo_repo, fake_provider, cli, capsys, asked
) -> None:
    """Found by an outside audit and reproduced: a guideline is given no tool, and a model that called one anyway was
    answered "not found" by ADK and asked again, each call billed, up to the run's 500. Now that call is the
    guideline's own error at once, after one call, and the others answer."""
    call = types.FunctionCall(name="read_file", args={"path": "src/payments/charge.py"})
    fake_provider.calls_when("security defects and unsafe patterns", call)
    assert run_review(cli, demo_repo, "--no-verify") == 3
    out = capsys.readouterr().out
    failed = f"### {model_check('security')} — FAILED: SCHEMA_MISMATCH: the reply did not match the schema: the model"
    assert f"{failed} called a tool that it was not given" in out, out
    assert sum("security defects and unsafe patterns" in instruction for instruction, _turns in asked) == 1
    assert f"### {model_check('tests')}\n" in out and f"### {model_check('complexity')}\n" in out, out


@pytest.mark.asyncio
async def test_chat_s_verdict_and_intake_that_call_a_tool_they_were_not_given_fail_at_once(
    monkeypatch, fake_provider, asked, demo_repo
) -> None:
    """Found by an outside audit and reproduced: the check above held an agent asked for a schema alone. Chat's
    verdict, given no tool, and its intake, given two, were answered "not found" and asked again, each call billed, up
    to the run's 500. Now a call of a tool its request did not give is that agent's error, after one call. Found by a
    later one and reproduced: the turn then ended with no word for the person. Each answers why, and what to do."""
    said = "The model did not answer: TOOL_NOT_GIVEN: the model called a tool that it was not given. Ask again"
    stray = types.FunctionCall(name="read_file", args={"path": "src/payments/charge.py"})
    module = load_agent(monkeypatch)
    confirms(fake_provider, demo_repo)
    fake_provider.calls_when(THE_VERDICT, stray)
    final, _state = await Chat(module).say(REVIEW_REQUEST)
    assert final == said, final
    assert sum(THE_VERDICT in system for system, _turns in asked) == 1, "the verdict was asked again"
    asked.clear()
    fake_provider.rules.clear()
    fake_provider.calls_when(INTAKE, stray)
    final, _state = await Chat(load_agent(monkeypatch)).say(REVIEW_REQUEST)
    assert final == said, final
    assert sum(INTAKE in system for system, _turns in asked) == 1, "the intake was asked again"


@pytest.mark.asyncio
async def test_a_refusal_to_an_agent_that_answers_in_prose_holds_the_guidelines_back(monkeypatch) -> None:
    """Found by an outside audit and reproduced: a call of a tool the request did not give, and a scrub that failed,
    left nothing for the guidelines' guard, as every other failed call does, so after an intake that had confirmed its
    scope each guideline still called the model. A guideline's own answer stays an error alone, a hole."""
    from google.adk.models.llm_request import LlmRequest

    from adk_review.core.findings import Review

    plugins = importlib.import_module(judge_module("plugins"))
    failure = importlib.import_module(judge_module("agents")).FAILURE

    def broken(text: str) -> tuple[str, int]:  # noqa: ARG001 -- the scrubber's signature
        raise RuntimeError("regex exploded")

    monkeypatch.setattr(plugins, "scrub", broken)
    usage = types.GenerateContentResponseUsageMetadata(total_token_count=7)
    stray = types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name="read_file"))])
    called = LlmResponse(content=stray, usage_metadata=usage)
    for schema in (None, Review):
        request = LlmRequest(config=types.GenerateContentConfig(system_instruction="x", response_schema=schema))
        for kind in ("TOOL_NOT_GIVEN", "REDACTION_FAILED"):
            agent = SimpleNamespace(agent_name="intake", state={})
            if kind == "REDACTION_FAILED":
                refused = await plugins.RedactSecretsPlugin().before_model_callback(
                    callback_context=agent, llm_request=request
                )
            else:
                reports = plugins.ReportProviderErrors()
                await reports.before_model_callback(callback_context=agent, llm_request=request)
                refused = await reports.after_model_callback(callback_context=agent, llm_response=called)
                assert refused.usage_metadata == usage, "the call was billed, so it is counted"
            if schema is None:
                assert refused.error_code == kind and refused.content.parts[0].text, refused
                assert agent.state[failure].startswith(f"intake: {kind}: "), agent.state
            else:
                assert refused.error_code and refused.content is None and agent.state == {}, refused


def test_litellms_banner_is_turned_off_where_the_copilot_arm_is_built(monkeypatch) -> None:
    """LiteLLM prints a red "Give Feedback" banner on stdout with every error it maps. The arm it serves, and only
    that arm, imports it and turns the banner off as it is imported, its model built after: measured at the top of a
    command, the import cost about a second of every start and fetched a price list."""
    monkeypatch.setattr(litellm, "suppress_debug_info", False)
    chose(monkeypatch, "copilot")
    importlib.import_module(judge_module("config")).build_model()
    assert litellm.suppress_debug_info


def test_litellm_prints_nothing_where_readiness_weighs_a_model_it_cannot_place(monkeypatch, capsys) -> None:
    """LiteLLM prints a red "Provider List" line on stdout for a model it cannot place, `gpt-6.2-sol` among them,
    unless its banner is off. Readiness weighs the model before any is built: measured, the line reached the output of
    a dry run, and would reach the model list's."""
    monkeypatch.setattr(litellm, "suppress_debug_info", False)
    config = importlib.import_module(judge_module("config"))
    assert config._refuses_temperature_zero("gpt-6.2-sol")
    assert capsys.readouterr().out == ""


def test_a_providers_error_is_one_readable_line() -> None:
    """genai's `str` is the whole JSON body; its `.message` is the sentence; LiteLLM's `.message` carries its class as
    a prefix and its code as `.status_code`. The same line from either arm."""
    from google.genai import errors

    from adk_review.judge.plugins import describe

    message = "You exceeded your current quota. Please retry in 19s."
    spent = errors.ClientError(429, {"error": {"code": 429, "message": message, "status": "RESOURCE_EXHAUSTED"}})
    assert describe(spent) == f"429: {message}", "the status is the error code, not the message"
    limited = litellm.exceptions.RateLimitError("Rate limit reached", llm_provider="github_copilot", model="gpt-4.1")
    assert describe(limited) == "429: Rate limit reached", "the class prefix goes, the code stays"
    assert describe(RuntimeError("x\n y")) == "x y", "no code, so the text alone; the caller adds the class"
    assert describe(RuntimeError("z" * 1000)).endswith("[… cut at 400 characters]")


def test_each_arms_error_reads_as_its_reason_not_its_body() -> None:
    """Measured by review: Copilot's error, as LiteLLM's own mapping raises it, read as its raw JSON body behind a
    second class name, where Gemini's reads as its sentence; and a Gemini call past its deadline raised a bare
    `TimeoutError`, named with no reason at all."""
    from litellm.litellm_core_utils.exception_mapping_utils import exception_type
    from litellm.llms.github_copilot.chat.transformation import GithubCopilotConfig

    from adk_review.judge.plugins import describe

    body = '{"error": {"message": "The requested model is not supported.", "code": "model_not_supported"}}'
    raw = GithubCopilotConfig().get_error_class(error_message=body, status_code=400, headers={})
    with pytest.raises(litellm.exceptions.BadRequestError) as mapped:
        exception_type(model="gpt-5", original_exception=raw, custom_llm_provider="github_copilot")
    # Read by review: on this path the code is 400 and Copilot's own code is in the message, so the step goes there too.
    assert describe(mapped.value) == (
        "400: model_not_supported: The requested model is not supported. "
        "Run adk-review --list-models. "
        "Name a model it marks usable, in config.toml's [models] or [models.guidelines], or by its flag."
    )
    assert "deadline" in describe(TimeoutError()), "the one error that says nothing of itself"
    # Measured live, Copilot's rate limit: a body of plain text, read as "RateLimitError: 429: RateLimitError:
    # Github_copilotException - Sorry, …", the class named twice and the provider's own once.
    said = "Sorry, you've exceeded your rate limit."
    raw = GithubCopilotConfig().get_error_class(error_message=said, status_code=429, headers={})
    with pytest.raises(litellm.exceptions.RateLimitError) as limited:
        exception_type(model="gpt-4.1", original_exception=raw, custom_llm_provider="github_copilot")
    assert describe(limited.value) == f"429: {said}"


def test_an_error_nothing_named_is_a_sentence_and_exit_3_never_a_verdict(monkeypatch, capsys) -> None:
    """Python ends an uncaught exception with exit 1, the code for "a blocker was found". Measured before: errors
    found and named one at a time, six recorded in the design record and a seventh by review, each ended in a
    traceback and exit 1. Now any error nothing else named is a review that did not finish: a sentence, exit 3."""
    module = importlib.import_module("adk_review.review")

    def unforeseen(*_args, **_kwargs):
        raise RuntimeError("something nothing named")

    monkeypatch.setattr(module, "build_parser", unforeseen)
    assert module.main(["--head", "x"]) == 3
    err = capsys.readouterr().err
    assert "the review did not finish: RuntimeError: something nothing named" in err and "Traceback" not in err, err


@pytest.mark.parametrize(
    ("raised", "code", "said"),
    [
        (KeyboardInterrupt, 130, "interrupted: the review did not finish"),
        (BrokenPipeError, 3, "the report's reader closed it before its end. It never got the verdict"),
    ],
)
def test_ctrl_c_and_a_closed_pipe_are_one_sentence_each(
    raised: type[BaseException], code: int, said: str, monkeypatch, capsys
) -> None:
    """Measured before: Ctrl-C printed a traceback, and a reader that closed the pipe early, as `| head` does, gave
    exit 3 or Python's own 120. Each is one sentence now: Ctrl-C the shell's own 130, a closed pipe exit 3."""
    module = importlib.import_module("adk_review.review")

    def stopped(*_args, **_kwargs):
        raise raised

    monkeypatch.setattr(module, "_review", stopped)
    assert module.main([]) == code
    err = capsys.readouterr().err
    assert said in err and "Traceback" not in err, err


def test_a_reviewer_that_cannot_load_is_a_sentence_and_exit_3(tmp_path) -> None:
    """Measured before: a package that would not import ended `python -m adk_review.review` in a traceback and
    Python's exit 1, the code for "a blocker was found", before `main` ran. Each repair it names works on every system,
    where Windows has no `make`, and puts back files that are gone, which `uv sync --locked` alone does not."""
    (tmp_path / "dotenv.py").write_text('raise RuntimeError("a broken install")\n', encoding="utf-8", newline="\n")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run(
        [sys.executable, "-m", "adk_review.review", "--list-checks"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == 3, done.stderr
    assert "the reviewer could not load (RuntimeError: a broken install)" in done.stderr, done.stderr
    assert done.stderr.rstrip().endswith(
        "). Install it again as its README says, with `--reinstall`. For `uv run adk-review`, run `uv sync --locked "
        "--reinstall` in its checkout"
    ), f"read by review: half the advice: {done.stderr}"
    assert "Traceback" not in done.stderr


def test_a_dot_env_that_is_not_utf8_is_a_sentence_and_exit_2(monkeypatch, tmp_path, capsys) -> None:
    """Windows PowerShell 5.1's `>` writes UTF-16. Measured before: a `.env` written that way ended the command in a
    `UnicodeDecodeError` traceback and exit 1, the code for "a blocker was found"."""
    (tmp_path / ".env").write_text("REVIEW_PROVIDER=copilot\n", encoding="utf-16")
    module = importlib.import_module("adk_review.review")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    assert module.main(["--head", "x"]) == 2
    err = capsys.readouterr().err
    assert ".env is not UTF-8" in err and "Traceback" not in err, err


def test_a_reviewed_file_python_warns_about_prints_none_of_python_s_own_warnings(tmp_path) -> None:
    """Reproduced: one `"\\d"` in a reviewed file printed `<unknown>:5: SyntaxWarning: "\\d" is an invalid escape
    sequence` three times on the review's stderr, Python's words naming no file, where ruff's W605, which `lint`
    selects, already names it as a finding."""
    repo = tmp_path / "escape"
    repo.mkdir()
    _git_in(repo, "init", "-q", "-b", BASE)
    _committed(repo, "pkg/a.py", "def f():\n    return 1\n")
    _git_in(repo, "checkout", "-q", "-b", "change")
    _committed(repo, "pkg/a.py", 'import re\n\n\ndef f():\n    return re.match("\\d+", "12")\n')
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "adk_review.review",
            str(repo),
            "--head",
            "change",
            "--base",
            BASE,
            "--profile",
            "rules-only",
        ],
        cwd=ROOT,
        env={**os.environ, "LITELLM_LOCAL_MODEL_COST_MAP": "True"},
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert "W605 Invalid escape sequence" in done.stdout, done.stdout[-600:]
    assert "SyntaxWarning" not in done.stderr, done.stderr[-600:]


def test_a_misspelt_provider_is_a_sentence_and_exit_2_from_every_command() -> None:
    """Measured before: a chat graph built at import raised on a provider misspelt `gemni` — a
    traceback and Python's exit 1, the code for "a blocker was found" — before the readiness check could answer."""
    import os
    import subprocess

    env = {**os.environ, "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
    done = subprocess.run(
        [sys.executable, "-m", "adk_review.review", "--head", "x", "--provider", "gemni"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert done.returncode == 2, done.stderr[-400:]
    assert "--provider: invalid choice: 'gemni'" in done.stderr, done.stderr[-400:]
    assert "Traceback" not in done.stderr, done.stderr[-400:]


def test_the_report_names_the_model_that_ran(monkeypatch, tmp_path: Path) -> None:
    """The report names the model and the arm it ran on, and Vertex AI when the environment sends the Gemini arm
    there: every entry point lets the shell's variables win over `.env`, so a stale export picks the endpoint unseen.
    Measured by review: a GitHub Enterprise tenant's own Copilot endpoint went unnamed, in the report and in the cache's
    key, which reads this line, so one tenant's review was served for another's. And traced in LiteLLM's source: the
    calls go where the cached API key's endpoint says before the variable, so the report reads the two in that order."""
    load_agent(monkeypatch)
    config = importlib.import_module(judge_module("config"))
    chose(monkeypatch, "copilot", "fake")
    assert config.serving() == "fake on copilot"
    monkeypatch.setenv("GITHUB_COPILOT_API_BASE", "https://copilot-api.my-company.ghe.com")
    assert config.serving() == "fake on copilot through copilot-api.my-company.ghe.com"
    _cached_copilot_token(monkeypatch, tmp_path)
    issued = tmp_path / "api-key.json"
    for endpoint, said in (
        ("api.individual.githubcopilot.com", "fake on copilot"),  # github.com's own, the variable's tenant passed over
        ("copilot-api.other.ghe.com", "fake on copilot through copilot-api.other.ghe.com"),
    ):
        issued.write_text(json.dumps({"token": "a key", "endpoints": {"api": f"https://{endpoint}"}}), encoding="utf-8")
        assert config.serving() == said, "the cached key's endpoint before the variable, as LiteLLM reads them"
    issued.unlink()
    chose(monkeypatch, "gemini", "fake")
    assert config.serving() == "fake on gemini"
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    assert config.serving() == "fake on gemini through Vertex AI"
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "false")  # the name ADK reads first, deprecating the other
    assert config.serving() == "fake on gemini"
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI")
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "TRUE")
    assert config.serving() == "fake on gemini through Vertex AI"


def test_the_copilot_endpoint_is_read_in_litellms_own_order(monkeypatch, tmp_path: Path) -> None:
    """`_copilot_api` copies LiteLLM's order, and no test held it there: a LiteLLM that read its endpoints in another
    order would send the calls to one host while the report and the cache's key named another. Each state is asked of
    LiteLLM itself, offline: built over a folder of the test's own, its authenticator reads the issued key's file
    there and nothing else."""
    from litellm.llms.github_copilot.chat.transformation import GithubCopilotConfig
    from litellm.llms.github_copilot.common_utils import DEFAULT_GITHUB_COPILOT_API_BASE

    load_agent(monkeypatch)
    config = importlib.import_module(judge_module("config"))
    _cached_copilot_token(monkeypatch, tmp_path)
    issued, other = tmp_path / "api-key.json", "https://copilot-api.other.ghe.com"
    keys = (None, {"token": "a key"}, {"token": "a key", "endpoints": {"api": ""}}, {"endpoints": {"api": other}})
    for key in keys:
        for variable in (None, "https://copilot-api.my-company.ghe.com"):
            issued.unlink(missing_ok=True)
            if key is not None:
                issued.write_text(json.dumps(key), encoding="utf-8")
            if variable is None:
                monkeypatch.delenv("GITHUB_COPILOT_API_BASE", raising=False)
            else:
                monkeypatch.setenv("GITHUB_COPILOT_API_BASE", variable)
            litellms = GithubCopilotConfig().api_base_without_login()
            assert (config._copilot_api() or DEFAULT_GITHUB_COPILOT_API_BASE) == litellms, (key, variable)


def test_vertex_ai_is_ready_wherever_the_sdk_finds_its_project(monkeypatch) -> None:
    """Measured by review: the Gemini arm sent through Vertex AI was refused for want of an API key, and once fixed,
    for want of `GOOGLE_CLOUD_PROJECT`, while google-genai also takes the project Application Default Credentials name —
    a service account's file, gcloud's own project, the metadata server Cloud Run and GKE answer from. Readiness asks
    the SDK rather than a copy of its rules; whether the credentials sign a call, only a call tells."""
    load_agent(monkeypatch)
    config = importlib.import_module(judge_module("config"))
    auth, auth_errors = importlib.import_module("google.auth"), importlib.import_module("google.auth.exceptions")
    monkeypatch.delenv("GOOGLE_API_KEY")  # the key `load_agent` gives the fake
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")

    def signed_in_nowhere(*_args, **_kwargs):
        raise auth_errors.DefaultCredentialsError("no Application Default Credentials were found")

    monkeypatch.setattr(auth, "default", signed_in_nowhere)  # offline, and the same on every machine
    why = config.require_ready()
    assert why and "GOOGLE_CLOUD_PROJECT" in why and "application-default login" in why, why
    monkeypatch.setattr(auth, "default", lambda *_args, **_kwargs: (object(), "named-by-adc"))
    assert config.require_ready() is None, "the project Application Default Credentials name"
    monkeypatch.setattr(auth, "default", signed_in_nowhere)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "a-project")
    assert config.require_ready() is None, "a project named outright, its credentials read at the first call"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arm", "model", "said"),
    [("copilot", "gpt-4.1", "needs a cached token"), ("gemini", "gemini-2.5-flash", "needs GOOGLE_API_KEY")],
)
async def test_chat_on_an_arm_that_cannot_run_says_why_and_calls_no_model(
    arm: str, model: str, said: str, monkeypatch, tmp_path
) -> None:
    """Measured by review: only the command asked whether its arm could run. Chat on Copilot with no token cached let
    LiteLLM start its own device login on the server's console, three minutes of polling no one saw, and keep the
    token it got readable by whoever can read its folder, where the login script keeps it to its owner. Chat asks
    once a turn, on both arms, and every model call of the turn answers the command's sentence in the call's place:
    the intake's, the one the turn makes, since an intake that could not run confirmed nothing to review."""
    from google.adk.models.google_llm import Gemini
    from google.adk.models.lite_llm import LiteLlm

    called: list[str] = []

    async def no_call(self, *_args, **_kwargs):
        called.append(type(self).__name__)
        raise AssertionError("a model was called")
        yield  # an async generator, as each model's own is

    for model_class in (LiteLlm, Gemini):
        monkeypatch.setattr(model_class, "generate_content_async", no_call)
    agent = load_agent(monkeypatch, arm, model)
    _cached_copilot_token(monkeypatch, tmp_path, None)
    monkeypatch.delenv("GOOGLE_API_KEY")  # the key `load_agent` gives the fake
    final, state = await run_turn(agent, "Review /nowhere, feature against main.")
    assert said in final and called == [], (final, called)
    assert not _judged(state), "the turn ended at the intake's answer"


def test_copilot_refuses_a_model_that_cannot_judge_at_temperature_zero(monkeypatch, tmp_path) -> None:
    """Measured by review: LiteLLM refuses temperature 0, at which every judging agent runs, for Copilot's `gpt-5`,
    `gpt-5-mini`, `o3-mini` and `o4-mini`, before any call, so a review on one ended in exit 3, every guideline a
    hole. It is said before anything is spent, exit 2, of each role's model, as LiteLLM itself says it offline."""
    load_agent(monkeypatch, "copilot", "gpt-5-mini")
    _cached_copilot_token(monkeypatch, tmp_path)
    config = importlib.import_module(judge_module("config"))
    why = config.require_ready()
    assert why and why.startswith("[models] model=gpt-5-mini") and "temperature" in why, why
    chose(monkeypatch, "copilot", "gpt-4.1", verifier="o4-mini")
    why = config.require_ready(roles=("verifier",))
    assert why and why.startswith("[models] verifier=o4-mini"), why
    chose(monkeypatch, "copilot", "gpt-4.1", verifier="claude-sonnet-4")  # served by Copilot, and takes it
    assert config.require_ready(roles=("verifier",)) is None


def test_the_copilot_default_judges_at_temperature_zero_as_litellm_says() -> None:
    """Readiness does not ask LiteLLM about the Copilot arm's own default: importing LiteLLM took two seconds of every
    dry run and every usage error. This holds the default to LiteLLM's answer instead, asked as readiness asks every
    other model, so an upgrade that refused it fails here, not in every guideline of every review."""
    config = importlib.import_module(judge_module("config"))
    assert config._refuses_temperature_zero(config.DEFAULTS["copilot"]) is None


def test_the_gemini_arm_runs_no_model_adk_sends_to_another_provider(monkeypatch) -> None:
    """Measured by review: the Gemini arm beside the model `gpt-4.1`, Copilot's default left in a setting, was ready,
    and ADK sends `gpt-*` to its own OpenAI class: the diff would have gone to OpenAI's API under a report naming
    gemini. On the Gemini arm every role's model and the fallback is one ADK sends to Gemini."""
    load_agent(monkeypatch)
    config = importlib.import_module(judge_module("config"))
    chose(monkeypatch, "gemini", "gpt-4.1")
    why = config.require_ready()
    assert why and why.startswith("[models] model=gpt-4.1") and "OpenAILlm" in why, why
    assert why.endswith(". Name a Gemini model in [models] model"), why
    chose(monkeypatch, "gemini", "gemini-2.5-flash", verifier="claude-sonnet-4")
    why = config.require_ready(roles=("verifier",))
    # The reviewer serves Copilot and Gemini only and installs no other provider's package, so ADK has no class for
    # `claude-*` and its error advises an install. The refusal keeps the error's first line, with no such advice.
    assert why and why.startswith("[models] verifier") and "install" not in why, why
    assert why.endswith(". Name a Gemini model in [models] verifier") and ".." not in why, why
    chose(monkeypatch, "gemini", "gemini-2.5-flash", verifier="gemma-3-27b-it")  # Gemma, served by the Gemini API
    assert config.require_ready(roles=("verifier",)) is None

    # Measured by review: a `class:name` prefix makes ADK import that class's package, and an absent one raised
    # through readiness, exit 3, where the name is refused as any other provider's. ADK forgets the class after one
    # failed import, so which error a process meets depends on what it asked before: the import's is made here.
    def absent(_name: str) -> type:
        raise ModuleNotFoundError("No module named 'anthropic'")

    monkeypatch.setattr(config.LLMRegistry, "resolve", absent)
    chose(monkeypatch, "gemini", "claude:claude-sonnet-4")
    assert (
        config.require_ready()
        == "[models] model=claude:claude-sonnet-4 is no Gemini model. Name a Gemini model in [models] model"
    )


def test_an_empty_copilot_token_is_no_token(monkeypatch, tmp_path) -> None:
    """Measured before: an empty token file passed the readiness check, and LiteLLM began its own device login
    inside the first model call, three minutes, its code printed where no one was looking."""
    load_agent(monkeypatch)
    _cached_copilot_token(monkeypatch, tmp_path, "")
    chose(monkeypatch, "copilot")
    why = importlib.import_module(judge_module("config")).require_ready()
    assert why and "needs a cached token" in why, why


def test_the_copilot_token_never_reaches_a_log(monkeypatch, caplog) -> None:
    """LiteLLM's debug dump masks a request's headers and prints its body whole, and the Copilot arm carries its
    token in the body's `extra_headers`. Measured with a fake token: `adk web -v` logged it whole."""
    import logging

    load_agent(monkeypatch)
    chose(monkeypatch, "copilot")
    importlib.import_module(judge_module("config")).build_model()
    with caplog.at_level(logging.DEBUG, logger="LiteLLM"):
        logging.getLogger("LiteLLM").debug("-d '%s'", '{"extra_headers": {"Authorization": "Bearer tid=abc123;exp=9"}}')
    assert "tid=abc123" not in caplog.text and "Bearer [REDACTED]" in caplog.text, caplog.text


def test_the_copilot_login_reads_an_empty_token_file_as_none(tmp_path, monkeypatch, capsys) -> None:
    """The reviewer calls an empty token file no token and says to run the login; found by review, the login then
    answered "already authenticated" and logged no one in."""
    from litellm.llms.github_copilot import authenticator

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, "")

    def began(_self):  # the device flow's first request: no network in the suite
        raise RuntimeError("the login began")

    monkeypatch.setattr(authenticator.Authenticator, "_get_device_code", began)
    with pytest.raises(RuntimeError, match="the login began"):
        copilot_login.main([])
    assert "already authenticated" not in capsys.readouterr().out


def test_a_login_stopped_with_ctrl_c_says_so_in_one_sentence(tmp_path, monkeypatch, capsys) -> None:
    """Ctrl-C while the login waits for the person's approval, up to fifteen minutes, is one sentence and 130, as the
    review and the hooks say it. Read by an audit: it ended in a traceback, and no token is kept."""

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, None)
    _device_flow(monkeypatch)

    def pressed(_seconds):  # Ctrl-C while it waits, before it asks GitHub again
        raise KeyboardInterrupt

    monkeypatch.setattr(copilot_login.time, "sleep", pressed)
    monkeypatch.setattr(sys, "argv", ["adk-review-login"])
    assert copilot_login.run() == 130
    err = capsys.readouterr().err
    assert err == "[copilot] interrupted: no new token was cached. Run this again\n", err
    assert not (tmp_path / "access-token").exists()


def test_a_login_stopped_while_it_trades_the_token_for_a_key_keeps_no_token(tmp_path, monkeypatch, capsys) -> None:
    """GitHub's token is written before Copilot is asked for a key, which can take a while behind a slow proxy. Read by
    review, and reproduced: Ctrl-C there kept a token no key was had for, which the next login and the reviewer read as
    ready. It is removed, as a refused key's is."""
    from litellm.llms.github_copilot import authenticator

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, None)
    _device_flow(monkeypatch)
    _github_answers(monkeypatch, {"access_token": "approved"})

    def pressed(_self):  # Ctrl-C while Copilot is asked for a key
        raise KeyboardInterrupt

    monkeypatch.setattr(authenticator.Authenticator, "get_api_key", pressed)
    monkeypatch.setattr(sys, "argv", ["adk-review-login"])
    assert copilot_login.run() == 130
    assert not (tmp_path / "access-token").exists(), "a token no key was had for"
    assert capsys.readouterr().err == "[copilot] interrupted: no new token was cached. Run this again\n"


def test_a_login_that_cannot_write_its_token_says_where_and_what_to_do(tmp_path, monkeypatch, capsys) -> None:
    """Read by an audit, and reproduced: a token folder this account cannot write ended the login in a traceback,
    after the person had approved it at GitHub. It is one sentence naming the folder and the setting that moves it,
    and exit 1. Here a folder stands where the token's file would, which every system refuses to write."""

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, None)
    (tmp_path / "access-token").mkdir()
    _device_flow(monkeypatch)
    _github_answers(monkeypatch, {"access_token": "approved"})
    monkeypatch.setattr(sys, "argv", ["adk-review-login"])
    assert copilot_login.run() == 1
    err = capsys.readouterr().err
    assert f"[copilot] could not write {tmp_path / 'access-token'}:" in err, err
    assert "GITHUB_COPILOT_TOKEN_DIR" in err and "Traceback" not in err, err


def test_a_login_that_cannot_replace_the_token_keeps_the_old_one_and_says_so(tmp_path, monkeypatch, capsys) -> None:
    """Read by the branch's review, and reproduced: under `--force`, a token file this account cannot write was removed
    after the write failed, a valid token lost; and the key cached beside it, which a folder may refuse to give up,
    ended the login in a traceback after the new token was written, the old account's key kept beside it. The key goes
    first, and a failure on either leaves the files as they were, said in one sentence that names the file."""

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, "the old token")
    _device_flow(monkeypatch)
    _github_answers(monkeypatch, {"access_token": "approved"})
    monkeypatch.setattr(sys, "argv", ["adk-review-login", "--force"])
    token = tmp_path / "access-token"
    write_text = Path.write_text

    # A file this account cannot write: root, in a container, writes any, so the write is refused here.
    def refused(self: Path, *args, **kwargs) -> int:
        if self == token:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", refused)
    assert copilot_login.run() == 1
    assert token.read_text(encoding="utf-8") == "the old token", "a token this account cannot write is kept"
    assert f"[copilot] could not write {token}:" in capsys.readouterr().err
    (tmp_path / "api-key.json").mkdir()  # a key the folder will not give up, as a folder stands where its file would
    (tmp_path / "api-key.json" / "held").write_text("x", encoding="utf-8")
    assert copilot_login.run() == 1
    assert token.read_text(encoding="utf-8") == "the old token", "nothing written once the old key cannot go"
    err = capsys.readouterr().err
    assert f"[copilot] could not write {tmp_path / 'api-key.json'}:" in err and "Traceback" not in err, err


@pytest.mark.parametrize(
    ("cause", "advised"),
    [
        (ssl.SSLCertVerificationError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"), True),  # Linux
        (ssl.SSLCertVerificationError("“github.com” certificate is not trusted"), True),  # macOS
        (ssl.SSLCertVerificationError("Eine Zertifikatkette endete mit einem Stammzertifikat"), True),  # Windows
        (OSError("Connection refused"), False),
    ],
)
def test_the_copilot_login_names_a_network_it_cannot_reach_and_the_certificate_fix(
    cause: OSError, advised: bool, tmp_path, monkeypatch, capsys
) -> None:
    """Measured on a company Windows machine: the proxy re-signs HTTPS with a root certificate Python's own list does
    not hold, and the login's first request to GitHub ended in a traceback. Now a sentence names GitHub as unreachable
    and, for a certificate error, the one variable that fixes it. Read by review, and reproduced: the error was known
    by OpenSSL's words alone, and Windows and macOS, asked since, each say it in their own, the person's language."""
    import httpx
    from litellm.llms.github_copilot import authenticator
    from litellm.llms.github_copilot.common_utils import GetDeviceCodeError

    from adk_review import login as copilot_login

    monkeypatch.setattr(copilot_login, "token_path", lambda: tmp_path / "none")

    def refused(_self):  # as LiteLLM raises it, over httpx's error and its cause
        try:
            raise httpx.ConnectError(str(cause)) from cause
        except httpx.ConnectError as exc:
            raise GetDeviceCodeError(status_code=500, message=f"Failed to get device code: {exc}")  # noqa: B904

    monkeypatch.setattr(authenticator.Authenticator, "_get_device_code", refused)
    assert copilot_login.main([]) == 1
    err = capsys.readouterr().err
    assert "GitHub could not be reached" in err and ("SSL_CERT_FILE" in err) is advised, err


@pytest.mark.parametrize(
    ("setting", "named"),
    [
        ("GITHUB_COPILOT_DEVICE_CODE_URL", "GITHUB_COPILOT_DEVICE_CODE_URL"),
        ("GITHUB_COPILOT_ACCESS_TOKEN_URL", "GITHUB_COPILOT_ACCESS_TOKEN_URL"),
        ("GITHUB_COPILOT_API_KEY_URL", "GITHUB_COPILOT_API_KEY_URL"),
        ("HTTPS_PROXY", "The proxy's address"),
    ],
)
def test_the_copilot_login_names_a_mistyped_address_before_it_shows_a_code(
    setting: str, named: str, tmp_path, monkeypatch, capfd
) -> None:
    """Read by review, and reproduced: a mistyped address for the token ended the login in a traceback, after the
    person had approved the code at GitHub, and its last line held a part of the login typed into the address."""
    import httpx

    from adk_review import login as copilot_login

    _no_proxy(monkeypatch)
    _cached_copilot_token(monkeypatch, tmp_path, None)
    monkeypatch.setattr(litellm, "request_timeout", litellm.request_timeout)  # another test's again after this one
    monkeypatch.setattr(httpx.Client, "send", lambda *_args, **_kwargs: pytest.fail("a request was sent"))
    monkeypatch.setenv(setting, f"https://jan:{'x' * 12}/rd@copilot.invalid/login")
    assert copilot_login.main([]) == 1
    said = capfd.readouterr()
    assert f"[copilot] {named}" in said.err and not re.search("jan|x{12}", said.out + said.err), said


@pytest.mark.parametrize(
    ("address", "sent"),
    [
        ("https://copilot-api.my-company.ghe.com", True),
        ("http://127.0.0.1:8080/key?a=b", True),
        ("https://[::1]:8443/v1", True),
        ("copilot.example.com", False),
        ("https:/copilot.example.com", False),
        ("ftp://copilot.example.com", False),
        ("https://copilot..example.com", False),
        ("https://copilot.example.com:84x", False),
        ("https://copilot.example.com:99999", False),
        ("https://[copilot.example.com", False),
        ("https://copilot.example.com /key", False),
        ("https://jan:word@copilot.example.com", False),  # it takes the token's place, and the call is refused
        ("https://jan:12/34@copilot.example.com", False),
        ("https://made-up/@copilot.example.com", False),
        ("", True),  # a blank setting is none
    ],
)
def test_an_address_no_request_can_go_to_is_told_from_one_it_can(address: str, sent: bool, monkeypatch) -> None:
    """A proxy's address takes a login, and no scheme: httpx reads a bare host as one over HTTP."""
    from adk_review.judge.settings import wrong_address

    _no_proxy(monkeypatch)
    assert wrong_address({"GITHUB_COPILOT_API_BASE": None}) is None
    assert (wrong_address({"GITHUB_COPILOT_API_BASE": address}) is None) is sent
    for proxy, used in (
        ("127.0.0.1:3128", True),
        ("http://127.0.0.1:3128 ", True),  # as cmd's `set HTTPS_PROXY=http://127.0.0.1:3128 && ...` writes it
        ("http://jan:word@proxy.example.com:3128", True),
        ("http://jan:wo/rd@proxy.example.com:3128", False),
        ("http://jan:12/34@proxy.example.com:3128", False),
        ("htp://proxy.example.com", False),
        ("socks5://127.0.0.1:1080", False),
    ):
        monkeypatch.setenv("HTTPS_PROXY", proxy)
        assert (wrong_address({}) is None) is used, proxy
    monkeypatch.setenv("no_proxy", "localhost, *")  # no request goes through the last one named
    assert wrong_address({}) is None


def test_the_copilot_login_imports_litellm_with_the_price_list_it_ships(tmp_path, monkeypatch) -> None:
    """Read by review, and reproduced: the login imported LiteLLM with no word on its price list, so LiteLLM asked
    raw.githubusercontent.com for it, which the guide says never happens, and behind a proxy two warnings of LiteLLM's
    came before the login's own words. LiteLLM's mode is left alone: told it runs in production, it reads no `.env`,
    and measured, the login then lost the `SSL_CERT_FILE` and the proxy a checkout's `.env` names."""
    from adk_review import login as copilot_login

    found: dict[str, str | None] = {}

    class Import:
        def find_spec(self, name: str, _path=None, _target=None) -> None:
            if name == "litellm":
                found.update({key: os.environ.get(key) for key in ("LITELLM_LOCAL_MODEL_COST_MAP", "LITELLM_MODE")})
                raise ModuleNotFoundError("the test stops here")

    _cached_copilot_token(monkeypatch, tmp_path, None)
    for name in ("LITELLM_LOCAL_MODEL_COST_MAP", "LITELLM_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delitem(sys.modules, "litellm", raising=False)  # imported anew, as in the login's own process
    monkeypatch.setattr(sys, "meta_path", [Import(), *sys.meta_path])
    with pytest.raises(ModuleNotFoundError, match="the test stops here"):
        copilot_login.main([])
    assert found == {"LITELLM_LOCAL_MODEL_COST_MAP": "True", "LITELLM_MODE": None}


def test_a_blank_address_in_env_leaves_the_login_at_github(tmp_path, monkeypatch) -> None:
    """Reproduced: LiteLLM's import reads a checkout's `.env` again, its blank lines too, which the login had left out,
    and the login then asked the empty address for a code."""
    import httpx

    from adk_review import login as copilot_login

    def token_path() -> Path:  # the login's last step before LiteLLM's import, which reads `.env`
        monkeypatch.setenv("GITHUB_COPILOT_DEVICE_CODE_URL", "")
        return tmp_path / "none"

    asked: list[str] = []

    def refused(_client, request, *_args, **_kwargs):
        asked.append(request.url.host)
        raise httpx.ConnectError("refused", request=request)

    _no_proxy(monkeypatch)
    _cached_copilot_token(monkeypatch, tmp_path, None)
    monkeypatch.setattr(litellm, "request_timeout", litellm.request_timeout)  # another test's again after this one
    monkeypatch.setattr(copilot_login, "token_path", token_path)
    monkeypatch.setattr(httpx.Client, "send", refused)
    assert copilot_login.main([]) == 1
    assert asked == ["github.com"]


def test_the_copilot_login_asks_for_a_code_with_a_limit(tmp_path, monkeypatch) -> None:
    """Read by review, and reproduced: LiteLLM asks for the code and for the key with the limit it gives a request that
    names none, 600 s, and the key three times. Behind an address that took the request and never answered, the login
    said nothing for ten minutes."""
    import httpx
    from litellm.caching.llm_caching_handler import LLMClientCache

    from adk_review import login as copilot_login

    monkeypatch.setattr(litellm, "request_timeout", litellm.request_timeout)  # another test's again after this one
    monkeypatch.setattr(litellm, "in_memory_llm_clients_cache", LLMClientCache())  # LiteLLM keeps its first client
    _cached_copilot_token(monkeypatch, tmp_path, None)
    waited: list[float] = []

    def never(_client, request, *_args, **_kwargs):
        waited.append(request.extensions["timeout"]["read"])
        raise httpx.ReadTimeout("timed out", request=request)

    monkeypatch.setattr(httpx.Client, "send", never)
    assert copilot_login.main([]) == 1
    assert waited == [copilot_login.ANSWER_TIMEOUT_S]


def test_the_copilot_login_caches_no_token_for_an_account_without_copilot(tmp_path, monkeypatch, capsys) -> None:
    """GitHub signs the account in; Copilot serves it no key. Measured before: the token was cached first and the
    exchange raised a traceback after it, so the reviewer read the machine as ready and failed at their first call."""
    from litellm.llms.github_copilot import authenticator
    from litellm.llms.github_copilot.common_utils import GetAPIKeyError

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, None)
    _device_flow(monkeypatch)

    def no_seat(_self):
        raise GetAPIKeyError(status_code=403, message="Failed to get API key: 403")

    monkeypatch.setattr(authenticator.Authenticator, "get_api_key", no_seat)
    _github_answers(monkeypatch, {"access_token": "gho_test"})  # once the person has approved the code
    assert copilot_login.main([]) == 1
    assert not (tmp_path / "access-token").exists(), "nothing is cached for an account Copilot does not serve"
    err = capsys.readouterr().err
    assert "no Copilot seat" in err
    # Read by review: LiteLLM says the same where api.github.com is down, and the login blamed the account alone.
    assert "an outage there, reads the same" in err and err.endswith("or once api.github.com answers\n"), err


def test_the_copilot_login_hands_litellm_the_folder_it_writes_and_no_older_key(tmp_path, monkeypatch) -> None:
    """Read by an audit, and reproduced: given `GITHUB_COPILOT_TOKEN_DIR=~/tokens`, as `.env.example` offers it, the
    login wrote the token under the home folder and LiteLLM read a folder named `~`, starting a second device login;
    and `--force` kept the key LiteLLM had cached for the account before, so calls went on billed to that one."""
    from litellm.llms.github_copilot import authenticator

    from adk_review import login as copilot_login

    home = tmp_path / "home"
    (home / "tokens").mkdir(parents=True)
    (home / "tokens" / "access-token").write_text("gho_old", encoding="utf-8")
    (home / "tokens" / "api-key.json").write_text("{}", encoding="utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("GITHUB_COPILOT_TOKEN_DIR", "~/tokens")
    _device_flow(monkeypatch)
    seen: dict = {}

    def exchanged(self):
        seen.update(folder=self.token_dir, older_key=os.path.exists(self.api_key_file))
        return "a key"

    monkeypatch.setattr(authenticator.Authenticator, "get_api_key", exchanged)
    _github_answers(monkeypatch, {"access_token": "gho_new"})
    assert copilot_login.main(["--force"]) == 0
    assert seen == {"folder": str(home / "tokens"), "older_key": False}, seen
    assert (home / "tokens" / "access-token").read_text(encoding="utf-8") == "gho_new"


def test_a_cached_token_in_a_folder_not_ones_own_is_still_authenticated(tmp_path, monkeypatch, capsys) -> None:
    """Read by a review of the loop's change, and reproduced: narrowing the modes of a token already cached raised
    in a folder this account does not own, a traceback where the login said it was done."""
    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path)

    def refused(_token):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(copilot_login, "keep_private", refused)
    assert copilot_login.main([]) == 0
    assert "already authenticated" in capsys.readouterr().out


def test_a_blank_copilot_folder_or_file_reads_as_the_default(tmp_path, monkeypatch) -> None:
    """Read by an audit, and reproduced: `GITHUB_COPILOT_TOKEN_DIR=` in `.env`, blank as each `REVIEW_*` default is,
    read as the current folder, so a review asked for a login and the login said it was already done. LiteLLM reads a
    blank address or client id as set, and asked the empty address, where the guide says a blank one is github.com's."""
    from adk_review.judge.settings import LOGIN_ADDRESSES, copilot_dir, copilot_token, pin_copilot_dir

    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("GITHUB_COPILOT_TOKEN_DIR", "")
    monkeypatch.setenv("GITHUB_COPILOT_ACCESS_TOKEN_FILE", "")
    assert copilot_dir() == tmp_path / ".config" / "litellm" / "github_copilot"
    assert copilot_token() == copilot_dir() / "access-token"
    for name in (blank := (*LOGIN_ADDRESSES, "GITHUB_COPILOT_CLIENT_ID")):
        monkeypatch.setenv(name, "")
    pin_copilot_dir()
    assert not set(blank) & set(os.environ), "LiteLLM then asks github.com"


def test_a_copilot_key_that_cannot_be_refreshed_names_the_login() -> None:
    """Read by an audit, and reproduced against a server answering 401: a revoked token or a lost seat failed every
    guideline with LiteLLM's words alone, `Failed to refresh API key`, and no next step."""
    from adk_review.judge.plugins import describe

    said = describe(Exception("litellm.AuthenticationError: Failed to refresh API key: 401 Bad credentials"))
    assert said.endswith("with an account that has a Copilot seat, or let api.github.com through."), said
    # Read by review: GitHub's own outage reads the same, and a new login ends none.
    assert ". Try again. If it fails again, run adk-review-login --force " in said, said


def test_a_gemini_error_is_named_by_googles_own_status(
    demo_repo: Path, cli, fake_provider, tmp_path: Path, capsys
) -> None:
    """As ADK names one that escapes: google-genai raises one class for every refusal, so its name says nothing."""
    from google.genai import errors

    message = "You exceeded your current quota."
    fake_provider.raises_when(
        "", errors.ClientError(429, {"error": {"code": 429, "message": message, "status": "RESOURCE_EXHAUSTED"}})
    )
    data = tmp_path / "review.json"
    assert run_review(cli, demo_repo, "--check", "guideline.tests", "--no-verify", "--json", str(data)) == 3
    why = json.loads(data.read_text(encoding="utf-8"))["could_not_look"]["guideline.tests"]
    assert why == f"RESOURCE_EXHAUSTED: 429: {message}", capsys.readouterr().out


@pytest.mark.parametrize("failed", ["no answer", "no key", "not served"])
def test_a_next_step_is_whole_in_the_report_however_long_the_cause(
    failed: str, demo_repo: Path, cli, fake_provider, tmp_path: Path, capsys
) -> None:
    """Measured: with a company's host of 30 characters and a certificate nobody trusts, the report's cut fell in the
    step, which ended "set SSL_CERT_FILE to [… cut at 400 characters]". The room kept for the step counted neither the
    error's name before the line nor the cut's own mark. The cause's end goes, never the step's. Read by review: a
    gateway's page cut the step in the text alone, which made the line safe, and so longer, before it cut it."""
    from adk_review.judge import config, plugins

    long = "a cause as long as a proxy's own <html><body> page, for @jan in #12, " * 8
    at = {"llm_provider": "github_copilot", "model": "gpt-4.1"}
    error, step = {
        "no answer": (litellm.InternalServerError("Connection error.", **at), config.UNREACHED_NEXT),
        "no key": (litellm.AuthenticationError(f"{plugins.REFRESH}: 401 {long}", **at), plugins.REFRESH_NEXT),
        "not served": (litellm.BadRequestError(f"{plugins.UNSERVED}: {long}", **at), plugins.UNSERVED_NEXT),
    }[failed]
    if failed == "no answer":
        error.add_note(long)
    fake_provider.raises_when("", error)
    data = tmp_path / "review.json"
    assert run_review(cli, demo_repo, "--check", "guideline.tests", "--no-verify", "--json", str(data)) == 3
    why = json.loads(data.read_text(encoding="utf-8"))["could_not_look"]["guideline.tests"]
    assert why.startswith(f"{type(error).__name__}: ") and why.endswith(f" characters]. {step}"), why
    assert len(why) <= 400, "the cap the report cuts at, so nothing is cut twice"
    assert f" characters]. {step}" in capsys.readouterr().out, "the report's text, as its JSON"


def test_the_copilot_login_waits_as_long_and_as_often_as_github_says(tmp_path, monkeypatch, capsys) -> None:
    """GitHub's device-code reply names how long its code lives and how often to ask, as integers. LiteLLM 1.106.0
    types them `object`, so the login reads each as GitHub sends it; a conversion made for the type checker alone
    could fall back to the defaults unseen."""
    from litellm.llms.github_copilot import authenticator

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, None)
    slept: list[float] = []
    monkeypatch.setattr(copilot_login.time, "sleep", slept.append)
    code = {
        "device_code": "d",
        "user_code": "ABCD-1234",
        "verification_uri": "https://github.com/login/device",
        "expires_in": 600,
        "interval": 7,
    }
    monkeypatch.setattr(authenticator.Authenticator, "_get_device_code", lambda _self: code)
    _github_answers(monkeypatch, {"error": "expired_token"})  # once the code expired unapproved
    assert copilot_login.main([]) == 1
    assert slept == [7]
    assert "about 10 minutes" in capsys.readouterr().out


def test_the_copilot_login_names_a_reply_that_is_no_json_and_never_raises(tmp_path, monkeypatch, capsys) -> None:
    """Read by review of another tool's report, and reproduced: GitHub's page for an outage, as a proxy's, is HTML, and
    the login read each poll's reply as JSON under a guard for a lost network alone, so one such page ended it in a
    traceback, with any status. A sentence names the status and the next step now, for JSON that is no object too."""
    import httpx

    from adk_review import login as copilot_login

    _cached_copilot_token(monkeypatch, tmp_path, None)
    _device_flow(monkeypatch)
    pages = (httpx.Response(502, text="<html>Bad Gateway</html>"), httpx.Response(200, text="<html>Sign in</html>"))
    for reply in (*pages, httpx.Response(200, text='["no", "object"]')):
        _github_answers(monkeypatch, reply)
        assert copilot_login.main([]) == 1, reply.text
        err = capsys.readouterr().err
        assert f"HTTP {reply.status_code}" in err and "Run this again" in err, err
    assert not (tmp_path / "access-token").exists(), "nothing is cached"


def test_the_copilot_login_reads_copilots_settings_from_the_central_env(tmp_path, monkeypatch, capsys) -> None:
    """The reviewer reads `.env`; an enterprise tenant names Copilot's endpoints there, so the login reads the same
    `GITHUB_COPILOT_*` settings, a variable already set in the shell winning, and nothing else of the file."""
    import os

    from adk_review import login as copilot_login

    (tmp_path / "tokens").mkdir()
    (tmp_path / "tokens" / "access-token").write_text("t", encoding="utf-8")
    (tmp_path / ".env").write_text(
        f"GITHUB_COPILOT_TOKEN_DIR={tmp_path / 'tokens'}\nREVIEW_PROVIDER=gemini\n", encoding="utf-8"
    )
    monkeypatch.setattr(copilot_login, "ROOT", tmp_path)
    monkeypatch.delenv("GITHUB_COPILOT_TOKEN_DIR", raising=False)
    monkeypatch.setenv("REVIEW_PROVIDER", "copilot")
    assert copilot_login.main([]) == 0
    assert str(tmp_path / "tokens") in capsys.readouterr().out, "the token dir came from .env"
    assert os.environ["REVIEW_PROVIDER"] == "copilot", "only GITHUB_COPILOT_* is read, and the shell wins"


@pytest.mark.skipif(sys.platform == "win32", reason="a Windows file has no owner/group/other modes to narrow")
def test_the_copilot_login_makes_its_files_private_from_the_first_byte(monkeypatch) -> None:
    """Measured before: LiteLLM wrote the token with the default umask, readable by every account until the login's
    own `chmod` ran a network exchange later. The login sets its umask before anything is written."""
    from adk_review import login as copilot_login

    masks: list[int] = []
    monkeypatch.setattr(copilot_login.os, "umask", lambda mask: masks.append(mask) or 0o022)
    with pytest.raises(SystemExit):
        copilot_login.main(["--help"])
    assert masks == [0o077]


@pytest.mark.skipif(sys.platform == "win32", reason="a Windows file has no owner/group/other modes to narrow")
def test_the_copilot_login_keeps_its_files_to_their_owner(tmp_path) -> None:
    """Measured before: both token files 0644 in a 0755 directory, readable by every account on the machine."""
    from adk_review import login as copilot_login

    (tmp_path / "access-token").write_text("t", encoding="utf-8")
    (tmp_path / "api-key.json").write_text("{}", encoding="utf-8")
    for path in (tmp_path, *tmp_path.iterdir()):
        path.chmod(0o755 if path.is_dir() else 0o644)
    (tmp_path / "run.sh").write_text("echo", encoding="utf-8")
    (tmp_path / "run.sh").chmod(0o755)
    copilot_login.keep_private(tmp_path / "access-token")
    assert oct(tmp_path.stat().st_mode & 0o777) == "0o700"
    modes = {path.name: oct(path.stat().st_mode & 0o777) for path in tmp_path.iterdir()}
    assert modes == {"access-token": "0o600", "api-key.json": "0o600", "run.sh": "0o755"}, "the token's files alone"


def test_a_folder_not_ones_own_still_leaves_the_tokens_files_to_their_owner(tmp_path, monkeypatch) -> None:
    """Read by an outside audit, and reproduced: in a folder this account does not own, `/tmp` say, narrowing the
    folder's mode was refused before either file's, so after a login that worked a traceback ended it, and the token
    and its key were left as they were, 0644, readable by every account. The files are narrowed first now, and the
    folder keeps the modes its owner set. The refusal is made here, since a test run as root is refused nothing."""
    from adk_review import login as copilot_login

    (tmp_path / "access-token").write_text("t", encoding="utf-8")
    (tmp_path / "api-key.json").write_text("{}", encoding="utf-8")
    for path in tmp_path.iterdir():
        path.chmod(0o644)
    narrow = Path.chmod

    def refused_for_the_folder(path: Path, mode: int, **options: bool) -> None:
        if path == tmp_path:
            raise PermissionError(1, "Operation not permitted")
        narrow(path, mode, **options)

    monkeypatch.setattr(Path, "chmod", refused_for_the_folder)
    copilot_login.keep_private(tmp_path / "access-token")
    if sys.platform != "win32":  # a Windows file has no owner, group and other modes to narrow
        modes = {path.name: oct(path.stat().st_mode & 0o777) for path in tmp_path.iterdir()}
        assert modes == {"access-token": "0o600", "api-key.json": "0o600"}, modes


@pytest.mark.parametrize(("arm", "said"), [("gemini", "needs GOOGLE_API_KEY"), ("copilot", "needs a cached token")])
def test_an_arm_that_cannot_run_is_a_sentence(arm: str, said: str, monkeypatch, tmp_path) -> None:
    """Measured by coverage: neither refusal ran in a test. A key missing, or no token cached, is named before
    anything is spent."""
    load_agent(monkeypatch)
    chose(monkeypatch, arm)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    _cached_copilot_token(monkeypatch, tmp_path, None)
    why = importlib.import_module(judge_module("config")).require_ready()
    assert why and said in why, why


def test_a_push_that_only_moves_a_submodule_git_is_told_to_ignore_is_reviewed(tmp_path) -> None:
    """Reproduced: with `ignore = all` on the submodule, git saw no difference between what the remote holds and what
    the push sends, and the hook read that as nothing to review, where the same push without the setting stops."""
    from adk_review.collect.history import push_scope

    _remote, work = _pushed_from(tmp_path)
    first = _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "update-index", "--add", "--cacheinfo", f"160000,{first},lib")
    _git_in(work, "commit", "-qm", "a submodule")
    _git_in(work, "config", "-f", str(work / ".gitmodules"), "submodule.lib.path", "lib")
    _git_in(work, "config", "-f", str(work / ".gitmodules"), "submodule.lib.ignore", "all")
    moved = _git_in(work, "rev-parse", "HEAD")
    assert push_scope(str(work), "origin", moved, None) == (moved, [first])


def test_what_a_push_sends_is_read_from_git(tmp_path) -> None:
    """`push_scope` against a real remote: the commits neither the ref nor any of the remote's branches hold, reviewed
    against the commits they grow from on the remote's side, or as a whole project where the remote holds none of the
    history. Measured by review: an empty first commit, a common start, was reviewed as a project holding no file and
    stopped its push; and of a merge's bases one was reviewed alone, whichever git listed first, so a merge of the
    remote's newer `main` into a branch it held was reviewed with `main`'s own changes, and a clean push stopped.
    `sent` reads each of those commits as it was made, and what it says; `tag_message`, what a pushed tag says."""
    from adk_review.collect.git import GitError
    from adk_review.collect.history import push_scope, sent, tag_messages

    _remote, work = _pushed_from(tmp_path)

    def git(*args: str) -> str:  # with none of the developer's config, an identity of its own
        return _git_in(work, *args)

    git("commit", "-q", "--allow-empty", "-m", "start")
    repo, start = str(work), git("rev-parse", "HEAD")
    assert push_scope(repo, "origin", start, None) is None, "a first commit holding no file: nothing to review"
    first = _committed(work, "a.py")
    assert push_scope(repo, "origin", first, None) == (first, []), "a first push: the remote holds none of it"
    git("push", "-q", "origin", "main")
    assert push_scope(repo, "origin", first, first) is None, "nothing the remote lacks"
    git("checkout", "-q", "-b", "feature")
    own = _committed(work, "f.py")
    git("checkout", "-q", "main")
    _committed(work, "m1.py")
    newer = _committed(work, "m2.py")
    git("push", "-q", "origin", "main")
    git("checkout", "-q", "feature")
    git("merge", "-q", "--no-edit", "main")
    merged = git("rev-parse", "HEAD")
    assert push_scope(repo, "origin", merged, None) == (merged, [newer]), "a base another one holds is none"
    git("push", "-q", "origin", "feature")
    git("checkout", "-q", "main")
    newest = _committed(work, "m3.py")
    git("push", "-q", "origin", "main")
    git("checkout", "-q", "feature")
    _committed(work, "f2.py")
    git("merge", "-q", "--no-edit", "main")
    again = git("rev-parse", "HEAD")
    pushed, bases = push_scope(repo, "origin", again, merged) or ("", [])
    assert pushed == again and sorted(bases) == sorted([merged, newest]), "each base a merge brings, reviewed apart"
    assert push_scope(repo, None, own, first) == (own, [first]), "a range a person named: as named"
    assert push_scope(repo, None, merged, None) == (merged, []), "none named: the whole project"
    for name in ("c" * 40, git("rev-parse", "HEAD^{tree}")):
        with pytest.raises(GitError, match="names no commit in this repository"):
            push_scope(repo, "origin", name, None)

    # Each commit as it was made: what one adds and the next takes out, what each says, a name git quotes.
    git("push", "-q", "origin", "feature")
    git("checkout", "-q", "-b", "undone", "main")
    added = _committed(work, "sp é.py", 'KEY = "x"\nTOKEN = 1\n', "add the key")
    removed = _committed(work, "sp é.py", "TOKEN = 1\n", "take it out\n\nas a review asked")
    git("merge", "-q", "--no-ff", "--no-edit", "feature")
    joined = git("rev-parse", "HEAD")
    said = {commit: (message, files) for commit, message, files in sent(repo, "origin", joined, None)}
    assert set(said) == {joined, removed, added}, "what the remote's branches hold is not sent"
    assert said[added] == ("add the key", [{"path": "sp é.py", "added": [(1, 'KEY = "x"'), (2, "TOKEN = 1")]}])
    assert said[removed] == ("take it out\n\nas a review asked", []), "a commit that only takes lines out adds none"
    assert said[joined][0].startswith("Merge") and said[joined][1] == [], "a merge says what it says, and adds nothing"
    assert {commit for commit, _, _ in sent(repo, None, removed, added)} == {removed}, "a range a person named"
    git("tag", "-a", "v1", "-m", "release notes", joined)
    git("tag", "light", joined)
    assert tag_messages(repo, "v1") == [("v1", "release notes")], "a tag by the name a person gave it"
    assert tag_messages(repo, "light") == tag_messages(repo, joined) == [], "only a tag object says anything"


def test_the_pre_push_hook_reviews_what_a_push_sends_and_stops_it_at_the_bar(
    tmp_path, monkeypatch, capsys, cli
) -> None:
    """One command is git's hook and pre-commit's. Git runs its hook with the remote's name and URL and a line a ref,
    the local side spelt as the push spelt it, spaces and all; pre-commit reads those lines itself and names the ref a
    push sends in its environment, and run by a person, the range as named. Measured before: a line split at every
    space was passed over and its commit went unreviewed; pre-commit's hook, which reviewed the branch checked out,
    stopped every push from `main` and approved a token pushed while a clean branch was checked out; and a variable
    left in a shell outranked git's own lines. Measured by review: arguments a pre-commit config gave the hook were
    read as git's, and a push holding a token passed unreviewed; and a range left in a shell stood in for the ref a
    pre-commit push names. At the bar, a hole or any other exit, the push stops and the report is printed; a clean
    push, or one that sends nothing new, says nothing."""
    import io

    push = importlib.import_module("adk_review.push")
    sha, held, zero = "a" * 40, "b" * 40, "0" * 40
    lines = [f"refs/heads/x {sha} refs/heads/x {held}", f"main^{{/add the key}} {sha} refs/heads/n {zero}", ""]
    expected = [(sha, held, "refs/heads/x"), (sha, None, "refs/heads/n")]
    assert push.refs([*lines, f"refs/heads/d {zero} refs/heads/d {held}"]) == expected
    for space in SPACES:  # in a ref's name, where `str.split` breaks: once read as `main`
        named = f"refs/heads/main{space}x"
        assert push.refs([f"{named} {sha} {named} {zero}"]) == [(sha, None, named)], repr(space)
    with pytest.raises(ValueError, match="names no ref"):
        push.refs(["noise"])
    assert push.command("r", sha, None) == ["r", "--head", sha, "--all", "--profile", "default-rules"]

    remote, work = _pushed_from(tmp_path)

    def git(*args: str) -> str:  # with none of the developer's config, an identity of its own
        return _git_in(work, *args)

    first = _committed(work, "a.py")
    git("push", "-q", "origin", "main")
    second = _committed(work, "b.py")  # on main, never pushed
    git("checkout", "-q", "-b", "feature")
    tip = _committed(work, "c.py")

    ran: list[list[str]] = []
    codes: list[int] = []

    def reviewed(argv: list[str]) -> int:
        ran.append(argv)
        print("## Verdict: REQUEST_CHANGES")
        if (code := codes.pop(0)) == 3:  # the one line that says why: kept
            cli._say(f"could not write the JSON report to {argv[-1]}: No space left on device")
        else:
            cli._say(f"wrote the JSON report to {argv[-1]}")
        return code

    def pushing(*refs: str) -> None:  # git's lines, as bytes in UTF-8 whatever a console's code page
        data = "".join(f"{ref} {ref_sha} {ref} {zero}\n" for ref, ref_sha in zip(refs[::2], refs[1::2], strict=True))
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode()), encoding="cp1252"))

    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", reviewed)
    for returned, expected in ((1, 1), (3, 1), (2, 1), (0, 0)):
        codes[:] = [returned]
        pushing("refs/heads/feature", tip)
        assert push.main(["origin", str(remote)]) == expected
    against_first, whole = push.command("", tip, first)[1:], push.command("", tip, None)[1:]
    assert ran[0][1:-2] == against_first
    assert ran[0][-2] == "--json", "each review says what stopped it, for a merge's reviews to be weighed together"
    said = capsys.readouterr().out
    assert said.count("## Verdict: REQUEST_CHANGES") == 3, "the report is printed where the push stops, only there"
    # Read by an audit: the hook's last line named --no-verify alone, which skips the credential rules too.
    assert "exit 1. Do what it says above. Then push again. To skip every check, push with --no-verify" in said
    assert "wrote the JSON report" not in said, "read by review: it named the hook's own JSON, in a folder gone"
    assert said.count("could not write the JSON report to") == 1, "read by review: the why went with it"

    # Git's own lines decide whatever a shell holds; pre-commit's environment, where pre-commit runs the hook.
    monkeypatch.setenv("PRE_COMMIT_TO_REF", first)
    codes[:] = [0]
    pushing("refs/heads/feature", tip)
    assert push.main(["origin", str(remote)]) == 0 and ran[-1][2] == tip
    # A pre-commit push: the ref it names, and what is new is what the remote's branches lack. A range left in a shell
    # is no part of it: this one would have read as nothing new.
    monkeypatch.setenv("PRE_COMMIT", "1")
    monkeypatch.setenv("PRE_COMMIT_REMOTE_NAME", "origin")
    monkeypatch.setenv("PRE_COMMIT_LOCAL_BRANCH", "refs/heads/feature")
    monkeypatch.setenv("PRE_COMMIT_FROM_REF", tip)
    codes[:] = [0]
    assert push.main([]) == 0 and ran[-1][1:-2] == against_first
    # A push to a remote this clone knows no branch of: the whole project is new.
    monkeypatch.setenv("PRE_COMMIT_REMOTE_NAME", "elsewhere")
    codes[:] = [0]
    assert push.main([]) == 0 and ran[-1][1:-2] == whole
    # Arguments a config gives the hook, where pre-commit passes none of git's lines on: refused, never approved.
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert push.main(["--profile", "rules-only"]) == 1 and "takes none of" in capsys.readouterr().out
    # Run by a person: the range as named, though the remote holds its base; with none named, the whole project.
    monkeypatch.delenv("PRE_COMMIT_LOCAL_BRANCH")
    monkeypatch.delenv("PRE_COMMIT_REMOTE_NAME")
    monkeypatch.setenv("PRE_COMMIT_FROM_REF", first)
    monkeypatch.setenv("PRE_COMMIT_TO_REF", tip)
    codes[:] = [0]
    assert push.main([]) == 0 and ran[-1][1:-2] == against_first
    for name in ("PRE_COMMIT_FROM_REF", "PRE_COMMIT_TO_REF"):
        monkeypatch.delenv(name)
    codes[:] = [0]
    assert push.main([]) == 0 and ran[-1][1:-2] == whole
    monkeypatch.delenv("PRE_COMMIT")

    git("checkout", "-q", "-b", "undo", first)
    _committed(work, "d.py")
    git("revert", "--no-edit", "HEAD")
    ran.clear()
    pushing("refs/heads/undo-Á", git("rev-parse", "HEAD"))  # a branch named in any script
    assert push.main(["origin"]) == 0 and not ran, "commits that change nothing between them: nothing to review"
    pushing("refs/heads/gone", "c" * 40)
    assert push.main(["origin"]) == 1 and "could not list" in capsys.readouterr().out, "a hole never approves"
    monkeypatch.setattr(sys, "stdin", io.StringIO("noise\n"))
    assert push.main(["origin"]) == 1 and "names no ref" in capsys.readouterr().out, "nor does a line it cannot read"
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    assert push.main(["origin"]) == 2 and "a pre-push hook" in capsys.readouterr().out, "never a wait at a terminal"
    assert push.main([]) == 2, "neither git nor pre-commit runs it"

    # The review itself, in this process: the token stops the push, and a clean push says nothing.
    git("checkout", "-q", "feature")
    leak = _committed(work, "t.py", 'TOKEN = "ghp_' + "a1B2" * 9 + '"\n')
    monkeypatch.setattr(push, "review", cli.main)
    pushing("refs/heads/feature", leak)
    assert push.main(["origin"]) == 1
    said = capsys.readouterr().out
    assert "rule.secrets" in said and "ended in exit 1" in said
    assert "wrote the JSON report" not in said, "the review's own words, which the hook's `ANNOUNCED` must match"
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {second} refs/heads/main {first}\n"))
    assert push.main(["origin"]) == 0
    assert capsys.readouterr() == ("", ""), "a clean push says nothing"
    monkeypatch.setattr(push, "settle", lambda: None)
    monkeypatch.setattr(push, "main", lambda: 1)
    assert push.run() == 1, "the installed hook ends as its main does"


def test_each_hook_ends_in_one_sentence_whatever_stops_it(tmp_path, monkeypatch, capsys) -> None:
    """As the command does: a sentence, never a traceback nor Python's own exit 1, which would read as a blocker;
    Ctrl-C the shell's 130, a job's SIGTERM 143, any other error 3. Read by review: each hook caught Ctrl-C alone,
    and only around its review, so one while git listed the index, or any error there, ended in a traceback."""
    commit = importlib.import_module("adk_review.commit")
    push = importlib.import_module("adk_review.push")
    review = importlib.import_module("adk_review.review")
    monkeypatch.chdir(tmp_path)
    for raised, code in ((KeyboardInterrupt(), 130), (review.Terminated(), 143), (RuntimeError("git said no"), 3)):

        def stopped(*_args, raised=raised):
            raise raised

        monkeypatch.setattr(commit, "preflight_staged", stopped)
        monkeypatch.setattr(push, "requested", stopped)
        for hook, run, lead in (
            (commit, lambda: commit.main([]), "pre-commit: "),
            (push, lambda: push.main(["o"]), "pre-push: "),
        ):
            assert run() == code, (hook.__name__, raised)
            said = capsys.readouterr()
            assert said.out.startswith(lead) and said.out.count("\n") == 1 and not said.err, (hook.__name__, said)


def test_a_hook_whose_review_is_stopped_ends_as_the_review_does(tmp_path, monkeypatch, capsys) -> None:
    """Ctrl-C or a job's SIGTERM while the review runs, where the time goes, ends each hook as one before it does:
    130 or 143 and one sentence. Read by review: the review answered 130, which each hook read as a refusal, exit 1,
    and its advice to skip the review with --no-verify followed a Ctrl-C the person pressed."""
    commit = importlib.import_module("adk_review.commit")
    push = importlib.import_module("adk_review.push")
    review = importlib.import_module("adk_review.review")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(commit, "preflight_staged", lambda _repo: {"status": "success"})
    monkeypatch.setattr(commit, "list_changed", lambda _resolved: ["a change"])
    monkeypatch.setattr(push, "requested", lambda *_args: (None, [("feature", None, None)]))
    monkeypatch.setattr(push, "push_scope", lambda *_args: ("feature", ["main"]))
    for raised, code in ((KeyboardInterrupt(), 130), (review.Terminated(), 143)):

        def stopped(*_args, raised=raised):
            raise raised

        monkeypatch.setattr(review, "_review", stopped)
        for run, lead in ((lambda: commit.main([]), "pre-commit: "), (lambda: push.main(["o"]), "pre-push: ")):
            assert run() == code, (lead, raised)
            said = capsys.readouterr()
            assert said.out.startswith(lead) and said.out.count("\n") == 1 and not said.err, (lead, said)
            assert "--no-verify" not in said.out, said.out


def test_the_pre_commit_hook_reviews_the_index_each_way_git_commits(tmp_path, monkeypatch, capsys, cli) -> None:
    """Measured before, a hook running `adk-review --staged`: `git commit -a` and `git commit <paths>` hand the hook an
    index of their own in `GIT_INDEX_FILE`, which the review left out with every inherited `GIT_*` variable, so it read
    the index as it was before the commit, and a message-only `--amend`, adding nothing, ended in exit 2. A commit stops
    on what it holds, and one that adds nothing passes, as a clean one does, saying nothing."""
    commit = importlib.import_module("adk_review.commit")
    monkeypatch.setattr(commit, "review", cli.main)
    key = 'AWS = "AKIA' + "Q" * 16 + '"\n'
    work = tmp_path / "work"
    work.mkdir()
    _git_in(work, "init", "-q", "-b", "main")
    monkeypatch.chdir(work)
    (work / "app.py").write_text(key, encoding="utf-8", newline="\n")
    _git_in(work, "add", "app.py")
    assert commit.main([]) == 1, "a first commit, no HEAD yet, holding a key"
    said = capsys.readouterr().out
    assert "rule.secrets" in said
    assert "exit 1. Do what it says above. Then commit again. To skip every check, commit with --no-verify" in said
    _git_in(work, "reset", "-q")
    _committed(work, "app.py", "x = 1\n")

    (work / "app.py").write_text("x = 1\n" + key, encoding="utf-8", newline="\n")
    for ahead in ("-a", "<paths>"):  # git's own index for the commit, the one it hands its hook
        index = tmp_path / f"next-index-{len(ahead)}.lock"
        index.write_bytes((work / ".git" / "index").read_bytes())
        monkeypatch.setenv("GIT_INDEX_FILE", str(index))
        _git_in(work, "add", "app.py")  # into that index alone: `_git_in` hands git the variable
        monkeypatch.setenv("GIT_INDEX_FILE", str(index))
        assert commit.main([]) == 1, f"git commit {ahead}: the key is in what the commit holds"
        assert "rule.secrets" in capsys.readouterr().out
    monkeypatch.delenv("GIT_INDEX_FILE")
    assert commit.main([]) == 0, "a message-only --amend: the index adds nothing to HEAD"
    assert capsys.readouterr() == ("", ""), "a commit that adds nothing says nothing"
    (work / "app.py").write_text("x = 2\n", encoding="utf-8", newline="\n")
    _git_in(work, "add", "app.py")
    assert commit.main([]) == 0 and capsys.readouterr() == ("", ""), "a clean commit says nothing"
    monkeypatch.setattr(commit, "settle", lambda: None)
    monkeypatch.setattr(commit, "main", lambda: 1)
    assert commit.run() == 1, "the installed hook ends as its main does"


def test_the_pre_push_hook_reads_the_lines_a_merges_own_resolution_wrote(tmp_path, monkeypatch, capsys, cli) -> None:
    """Read by an outside audit, and reproduced: a token a merge's own resolution wrote, in neither side, and a later
    commit took out reached the remote with the hook passing, where the same token added and taken out by two plain
    commits stopped it, since git prints no patch for a merge unless asked for its combined one. A merge's own lines
    are read now, those in no side; a line it took from a side is that side's commit's, read there."""
    import io

    push = importlib.import_module("adk_review.push")
    remote, work = _pushed_from(tmp_path)
    token = "ghp_" + "a1B2" * 9

    def pushed(ref: str) -> int:  # git's line, then the hook
        local = _git_in(work, "rev-parse", ref)
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/x {local} refs/heads/x {'0' * 40}\n"))
        return push.main(["origin", str(remote)])

    _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", cli.main)
    _git_in(work, "checkout", "-q", "-b", "side")
    _committed(work, "s.py", "s = 1\n", "on the side")
    _git_in(work, "checkout", "-q", "-b", "merged", "main")
    _committed(work, "m.py", "m = 1\n", "on this branch")
    _git_in(work, "merge", "-q", "--no-ff", "--no-commit", "side")
    (work / "s.py").write_text(f's = 1\nTOKEN = "{token}"\n', encoding="utf-8", newline="\n")
    _git_in(work, "add", "s.py")
    _git_in(work, "commit", "-q", "-m", "merge the side")
    merge = _git_in(work, "rev-parse", "HEAD")
    _committed(work, "s.py", "s = 1\n", "take it out")
    assert pushed("merged") == 1, "the change is clean; its merge is not"
    assert f"{merge[:9]}, s.py:2: a hard-coded credential (rule.secrets)" in capsys.readouterr().out


def test_a_merges_own_lines_are_read_whatever_its_parents_and_a_binary_file_it_wrote_is_named(tmp_path) -> None:
    """Probed with the fix above: a merge's combined diff gives each parent a column, so an octopus merge's own line is
    marked in three; and it prints a binary file the merge wrote anew as `Binary files differ`, naming no path, which
    read as no file. Each is read as a commit of one parent reads it: the line added, the binary file a hole."""
    from adk_review.collect.history import sent

    repo = tmp_path / "repo"
    repo.mkdir()
    _git_in(repo, "init", "-q", "-b", "main")
    for name in "fgh":
        _committed(repo, f"{name}.py", f"{name} = 1\n")
    _committed(repo, " data.bin", bytes(range(256)))  # a leading space, which git keeps: read by review
    for side, name in (("x", "f"), ("y", "g"), ("z", "h")):
        _git_in(repo, "checkout", "-q", "-b", side, "main")
        _committed(repo, f"{name}.py", f"{name} = 2\n")
    _git_in(repo, "checkout", "-q", "-b", "octopus", "main")
    _git_in(repo, "merge", "-q", "--no-commit", "x", "y", "z")
    (repo / "f.py").write_text("f = 2\nown = 1\n", encoding="utf-8", newline="\n")
    (repo / " data.bin").write_bytes(bytes(2))
    _git_in(repo, "add", "f.py", " data.bin")
    _git_in(repo, "commit", "-q", "-m", "merge three")
    merge = _git_in(repo, "rev-parse", "HEAD")
    assert len(_git_in(repo, "rev-list", "--parents", "-1", merge).split()) == 4, "three parents"
    files = {commit: found for commit, _said, found in sent(str(repo), None, "octopus", "main")}[merge]
    assert files == [
        {"path": " data.bin", "added": [], "binary": True},
        {"path": "f.py", "added": [(2, "own = 1")]},
    ], files


def test_a_binary_file_a_merge_deletes_is_no_hole(tmp_path) -> None:
    """Read by review of the fix above, and reproduced: a combined diff prints `Binary files differ` for a binary file
    the merge deleted too, and it was named as one the merge wrote, a hole that stopped a clean push."""
    from adk_review.collect.history import sent

    repo = tmp_path / "repo"
    repo.mkdir()
    _git_in(repo, "init", "-q", "-b", "main")
    _committed(repo, "store.p12", bytes(range(256)))
    for side in ("x", "y"):
        _git_in(repo, "checkout", "-q", "-b", side, "main")
        _committed(repo, "store.p12", bytes(range(256)) + side.encode())
    _git_in(repo, "merge", "-q", "-s", "ours", "--no-commit", "x")
    _git_in(repo, "rm", "-q", "store.p12")
    _git_in(repo, "commit", "-q", "-m", "neither side's: deleted")
    merge = _git_in(repo, "rev-parse", "HEAD")
    assert {commit: found for commit, _said, found in sent(str(repo), None, "y", "main")}[merge] == []


def test_a_merge_is_read_for_what_its_resolution_wrote_and_nothing_a_side_brought(tmp_path) -> None:
    """Read by review of the merge reading, and reproduced: a file named as a combined hunk header hid the merge's own
    lines in it; a side's line in a file this side renamed read as the merge's own, so a key the remote held stopped a
    clean push; and a binary file whose bytes a side wrote, only its mode this side's, was named as the merge's."""
    from adk_review.collect.history import sent

    def merged(repo: Path, branch: str) -> list[dict]:
        merge = _git_in(repo, "rev-parse", branch)
        return {commit: found for commit, _said, found in sent(str(repo), None, branch, "main")}[merge]

    shaped = tmp_path / "shaped"
    shaped.mkdir()
    _git_in(shaped, "init", "-q", "-b", "main")
    _committed(shaped, "a.py")
    _git_in(shaped, "checkout", "-q", "-b", "side")
    _committed(shaped, "s.py", "s = 1\n")
    _git_in(shaped, "checkout", "-q", "-b", "merged", "main")
    _committed(shaped, "m.py", "m = 1\n")
    _git_in(shaped, "merge", "-q", "--no-ff", "--no-commit", "side")
    name = "@@@ -1 -1 +1 @@@.py"
    (shaped / name).write_text("own = 1\n", encoding="utf-8", newline="\n")
    _git_in(shaped, "add", "--", name)
    _git_in(shaped, "commit", "-q", "-m", "merge, and a file of its own")
    assert merged(shaped, "merged") == [{"path": name, "added": [(1, "own = 1")]}]

    moved = tmp_path / "moved"
    moved.mkdir()
    _git_in(moved, "init", "-q", "-b", "main")
    _committed(moved, "f.py", "a = 1\nb = 2\nc = 3\n")
    _git_in(moved, "checkout", "-q", "-b", "mate")
    _committed(moved, "f.py", "a = 1\nb = 2\nc = 3\nk = 4\n", "a side's line")
    _git_in(moved, "checkout", "-q", "-b", "mine", "main")
    _git_in(moved, "mv", "f.py", "g.py")
    _git_in(moved, "commit", "-q", "-m", "this side moves it")
    _git_in(moved, "merge", "-q", "--no-edit", "mate")
    assert merged(moved, "mine") == [], "the line is the side's, read in its own commit"

    mode = tmp_path / "mode"
    mode.mkdir()
    _git_in(mode, "init", "-q", "-b", "main")
    old, new = (_git_in(mode, "hash-object", "-w", "--stdin", stdin=chr(0) + text) for text in ("old", "new"))

    def tree(blob: str, kind: str) -> str:
        return _git_in(mode, "mktree", stdin=f"{kind} blob {blob}\tstore.p12\n")

    def made(of: str, *parents: str) -> str:
        return _git_in(mode, "commit-tree", of, *(arg for parent in parents for arg in ("-p", parent)), "-m", "x")

    base = made(tree(old, "100644"))
    ours, side = made(tree(old, "100755"), base), made(tree(new, "100644"), base)
    _git_in(mode, "update-ref", "refs/heads/main", base)
    _git_in(mode, "update-ref", "refs/heads/joined", made(tree(new, "100755"), ours, side))
    assert merged(mode, "joined") == [], "the bytes are the side's, the mode this side's"


def test_the_pre_push_hook_reads_each_commit_a_push_sends_for_credentials(tmp_path, monkeypatch, capsys, cli) -> None:
    """The change as a whole is reviewed, and each commit it is made of is read by the credential rules, what it says
    too: the history the remote receives holds what one commit adds and a later one takes out. Measured by review: a
    token added and taken out within one push, a token in a commit's message and one in a tag's each reached the
    remote with the hook passing; and a merge brought a teammate's token, already on the remote, into the review
    against the wrong base, and a clean push stopped, merged into a branch the remote held or into `main`."""
    import io

    push = importlib.import_module("adk_review.push")
    (remote, work), mate = _pushed_from(tmp_path), tmp_path / "mate"
    token = "ghp_" + "a1B2" * 9

    def pushed(ref: str, held: str | None = None, name: str = "refs/heads/x") -> int:  # git's line, then the hook
        local = _git_in(work, "rev-parse", ref)
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"{name} {local} {name} {held or '0' * 40}\n"))
        return push.main(["origin", str(remote)])

    first = _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", cli.main)

    _git_in(work, "checkout", "-q", "-b", "undone")
    added = _committed(work, "t.py", f'TOKEN = "{token}"\n', "add a token")
    _committed(work, "t.py", "x = 2\n", "take it out")
    assert pushed("undone") == 1, "the change is clean; its history is not"
    said = capsys.readouterr().out
    assert f"{added[:9]}, t.py:1: a hard-coded credential (rule.secrets)" in said and "git rebase -i" in said
    # Read by review: a fork's branch grown from its upstream's newer commits sends those too, which no rebase of the
    # person's can change, and the advice named none but --no-verify.
    assert "If another remote holds these commits, sync this remote with it, then git fetch" in said
    _git_in(work, "checkout", "-q", "-b", "said", "main")
    told = _committed(work, "s.py", "x = 3\n", f"deploy with {token}")
    assert pushed("said") == 1 and f"{told[:9]}, its message, line 1" in capsys.readouterr().out
    _git_in(work, "tag", "-a", "v1", "-m", f"notes\n\n{token}", first)
    assert pushed("v1", name="refs/tags/v1") == 1, "a tag's words are in no commit"
    said = capsys.readouterr().out  # read by review: named by its object's id, which no log shows, and rebase -i alone
    assert "tag v1, its message, line 3" in said and "or a tag with git tag -f" in said, said

    # A teammate's token reaches `main` from a clone with no hook, and is merged on: the push sends none of it.
    _git_in(work, "checkout", "-q", "-b", "feature", "main")
    _committed(work, "f.py")
    _git_in(work, "push", "-q", "origin", "feature")
    _git_in(tmp_path, "clone", "-q", str(remote), str(mate))
    _committed(mate, "old.py", f'TOKEN = "{token}"\n', "a teammate's token")
    _git_in(mate, "push", "-q", "origin", "main")
    _git_in(work, "fetch", "-q", "origin")
    _committed(work, "f2.py")  # a commit before the merge: git listed the branch's old tip first
    _git_in(work, "merge", "-q", "--no-edit", "origin/main")
    assert pushed("feature", _git_in(work, "rev-parse", "origin/feature")) == 0, "merged into a branch it held"
    _git_in(work, "checkout", "-q", "-b", "f3", "origin/feature")
    _committed(work, "f3.py")
    _git_in(work, "push", "-q", "origin", "f3")
    _git_in(work, "checkout", "-q", "-B", "main", "origin/main")
    _git_in(work, "merge", "-q", "--no-ff", "--no-edit", "f3")
    assert pushed("main", _git_in(work, "rev-parse", "origin/main")) == 0, "a branch it held, merged into main"
    assert capsys.readouterr() == ("", "")


def test_a_binary_file_one_commit_adds_and_a_later_takes_out_stops_the_push(tmp_path) -> None:
    """Measured by review: a key store one commit added and the next took out passed the hook unnamed, where the same
    file in the change was a hole. An image the skip list names passes, as it does in a review of the change."""
    push = importlib.import_module("adk_review.push")
    _remote, work = _pushed_from(tmp_path)
    _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "checkout", "-q", "-b", "undone")
    stored = _committed(work, "prod.p12", b"\x00\x01keystore\x00" * 64, "add a key store")
    _committed(work, "logo.png", b"\x89PNG\x00" * 64, "add a logo")
    _git_in(work, "rm", "-q", "prod.p12", "logo.png")
    _git_in(work, "commit", "-qm", "take them out")
    found = push.in_history(str(work), "origin", "HEAD", None, [])
    assert found == [f"{push._named(stored)}, prod.p12: a binary file, which no rule can read"], found


def test_a_push_the_clone_misreads_the_remote_for_stops_and_says_to_fetch(tmp_path, monkeypatch, capsys) -> None:
    """Read by review: what a remote holds was read off this clone's last fetch of it, so after `git remote set-url` to
    another server the old server's branches counted as held, and a token one commit added and the next took out
    reached the new server unread. Where git says the remote holds no branch this clone saw there, its picture of the
    remote is wrong, and the push stops, saying to fetch it with `--prune` first."""
    import io

    push = importlib.import_module("adk_review.push")
    (_old, work), token = _pushed_from(tmp_path), "ghp_" + "a1B2" * 9
    _committed(work, "settings.py", f'TOKEN = "{token}"\n', "add settings")
    _committed(work, "settings.py", "TOKEN = None\n", "take the token out")
    _git_in(work, "push", "-q", "origin", "main")  # from a clone with no hook: the old server holds it all
    new = tmp_path / "new.git"
    _git_in(tmp_path, "init", "-q", "--bare", "-b", "main", str(new))
    _git_in(work, "remote", "set-url", "origin", str(new))
    monkeypatch.chdir(work)
    local = _git_in(work, "rev-parse", "main")
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {local} refs/heads/main {'0' * 40}\n"))
    assert push.main(["origin", str(new)]) == 1
    said = capsys.readouterr().out
    assert "git fetch --prune origin" in said and "main" in said, said


def test_a_large_file_stores_pointer_one_commit_adds_and_a_later_takes_out_stops_the_push(tmp_path) -> None:
    """Read by review: a key store tracked by Git LFS, one commit adding its pointer and the next taking it out, passed
    the hook unnamed, and Git LFS's own hook uploaded the stored file it names; a binary file so added was a hole."""
    push = importlib.import_module("adk_review.push")
    _remote, work = _pushed_from(tmp_path)
    _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "checkout", "-q", "-b", "undone")
    stored = _committed(work, "prod.p12", POINTER, "add a key store")
    _git_in(work, "rm", "-q", "prod.p12")
    _git_in(work, "commit", "-qm", "take it out")
    found = push.in_history(str(work), "origin", "HEAD", None, [])
    assert found == [f"{push._named(stored)}, prod.p12: a Git LFS pointer, whose file no rule can read"], found


def test_what_a_tag_of_a_tag_and_a_merged_signed_tag_say_is_read(tmp_path, monkeypatch, capsys, cli) -> None:
    """Read by review: a tag made of another tag sends both, and only the outer one's message was read, the inner's
    token reaching the remote; and a merge of a signed tag carries the tag's message in its own header, `mergetag`,
    which was not read, a token in it reaching the remote with the tag itself never pushed. Each tag a chain names is
    read, and each tag a merge carries."""
    import io

    push = importlib.import_module("adk_review.push")
    (remote, work), token = _pushed_from(tmp_path), "ghp_" + "a1B2" * 9
    first = _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", cli.main)

    def pushed(ref: str, held: str | None, name: str) -> int:
        local = _git_in(work, "rev-parse", ref)
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"{name} {local} {name} {held or '0' * 40}\n"))
        return push.main(["origin", str(remote)])

    _git_in(work, "tag", "-a", "v1.0-rc1", "-m", f"rc1: deploy with {token}", first)
    _git_in(work, "tag", "-a", "v1.0", "v1.0-rc1", "-m", "release 1.0")
    assert pushed("v1.0", None, "refs/tags/v1.0") == 1
    assert "tag v1.0-rc1, its message, line 1" in capsys.readouterr().out, "the inner tag, by its own name"

    _git_in(work, "checkout", "-q", "-b", "side")
    side = _committed(work, "s.py", "x = 2\n", "a side")
    _git_in(work, "checkout", "-q", "main")
    signed = f"object {side}\ntype commit\ntag v1-rc\ntagger t <t@t> 1700000000 +0000\n\ndeploy with {token}\n"
    signed += "-----BEGIN PGP SIGNATURE-----\nabc\n-----END PGP SIGNATURE-----\n"
    _git_in(work, "update-ref", "refs/tags/v1-rc", _git_in(work, "mktag", stdin=signed))
    _git_in(work, "merge", "-q", "--no-ff", "-m", "Merge the release", "v1-rc")
    _git_in(work, "tag", "-d", "v1-rc")
    merge = _git_in(work, "rev-parse", "HEAD")
    assert pushed("main", first, "refs/heads/main") == 1
    assert f"{merge[:9]}, the tag it merges, line " in capsys.readouterr().out


def test_a_byte_order_mark_hides_no_password_from_the_pre_push_hook(tmp_path, monkeypatch, capsys, cli) -> None:
    """Reproduced: a message an editor saves with a byte-order mark keeps it in git, and a password with no quotes right
    after the mark opened no line a credential's shape reads, so the push went through: in a commit's message, a tag's
    and the tag's a merge carries, and on the first line of a file a merge itself wrote, two columns before it."""
    import io

    push = importlib.import_module("adk_review.push")
    remote, work = _pushed_from(tmp_path)
    leak = f"{chr(0xFEFF)}db.password={'Summer2024' + '!x9Qz'}"
    first = _committed(work, "a.properties", "region=eu\n")
    _git_in(work, "push", "-q", "origin", "main")
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", cli.main)

    def places(ref: str, held: str = first) -> list[str]:
        """Where the hook finds a credential in a push of `ref`, each place without its commit."""
        name = f"refs/tags/{ref}" if ref.startswith("v") else f"refs/heads/{ref}"
        local = _git_in(work, "rev-parse", ref)
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"{name} {local} {name} {held}\n"))
        code, said = push.main(["origin", str(remote)]), capsys.readouterr().out
        found = [line.split(", ", 1)[1].split(": ")[0] for line in said.splitlines() if "(rule.named-secrets)" in line]
        assert code == bool(found), said
        return found

    _git_in(work, "checkout", "-q", "-b", "said")
    _committed(work, "b.py", "b = 1\n", leak)
    assert places("said") == ["its message, line 1"]
    _git_in(work, "tag", "-a", "v1", "-m", leak, first)
    assert places("v1", "0" * 40) == ["its message, line 1"]

    # Read by review, and reproduced: the mark's own line stays, and the text below it is made to open as a Git LFS
    # pointer. Git LFS reads none behind a mark, and the hook, which passes a pointer by, passed the password.
    _git_in(work, "checkout", "-q", "-b", "padded", "main")
    _committed(work, "run.sh", f"{chr(0xFEFF)}\necho hi\n")
    _committed(work, "run.sh", f"{chr(0xFEFF)}\n{POINTER}{' ' * 1_024}\n{leak[1:]}\n", "a pointer, by its first lines")
    _committed(work, "run.sh", f"{chr(0xFEFF)}\necho hi\n", "take it out")
    assert places("padded") == ["run.sh:6"]

    _git_in(work, "checkout", "-q", "-b", "side", "main")
    side = _committed(work, "a.properties", "region=us\n", "on the side")
    _git_in(work, "checkout", "-q", "-b", "merged", "main")
    _committed(work, "a.properties", "region=uk\n", "on this branch")
    signed = f"object {side}\ntype commit\ntag v2\ntagger t <t@t> 1700000000 +0000\n\n{leak}\n"
    signed += "-----BEGIN PGP SIGNATURE-----\nabc\n-----END PGP SIGNATURE-----\n"
    _git_in(work, "update-ref", "refs/tags/v2", _git_in(work, "mktag", stdin=signed))
    _git_in(work, "merge", "-q", "--no-commit", "-X", "ours", "v2")
    (work / "a.properties").write_text(f"{leak}\n", encoding="utf-8", newline="\n")
    _git_in(work, "add", "a.properties")
    _git_in(work, "commit", "-q", "-m", "merge the side")
    _committed(work, "a.properties", "region=eu\n", "take it out")
    assert places("merged") == ["the tag it merges, line 6", "a.properties:1"]


def test_a_merge_of_what_the_remote_holds_stops_only_on_what_is_new_to_it(tmp_path, monkeypatch, capsys, cli) -> None:
    """Read by review: a merge was reviewed against each base it grows from, and passed when one review did, so a
    merge of two branches the remote held, each with a file no rule can read, stopped though it added nothing: each
    review read the other side's own file. What stops a merge is what every base's review found."""
    import io

    push = importlib.import_module("adk_review.push")
    remote, work = _pushed_from(tmp_path)
    _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "checkout", "-q", "-b", "release")
    _committed(work, "notes.p12", b"%PDF\x00" * 64, "release notes")
    _git_in(work, "push", "-q", "origin", "release")
    _git_in(work, "checkout", "-q", "main")
    _committed(work, "manual.p12", b"%PDF\x00" * 64, "a manual")
    _git_in(work, "push", "-q", "origin", "main")  # from a clone with no hook: the remote holds both sides
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", cli.main)

    def pushed() -> int:
        local, held = _git_in(work, "rev-parse", "main"), _git_in(work, "rev-parse", "origin/main")
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {local} refs/heads/main {held}\n"))
        return push.main(["origin", str(remote)])

    _git_in(work, "merge", "-q", "--no-edit", "release")
    assert pushed() == 0, capsys.readouterr().out
    _git_in(work, "reset", "-q", "--hard", "origin/main")
    _git_in(work, "merge", "-q", "--no-commit", "release")
    (work / "deck.p12").write_bytes(b"%PDF\x00" * 64)  # new in the merge itself, to every base
    _git_in(work, "add", "deck.p12")
    _git_in(work, "commit", "-qm", "merge, with a deck")
    assert pushed() == 1
    # Read by review: the report printed is one side's, and lists what the other side brings, which the remote holds;
    # the hook says apart what every side's review found, the reasons it stops on.
    said = capsys.readouterr().out
    shared = said.partition("pre-push: what stops this merge, found against every side it grows from:")[2]
    assert "deck.p12" in shared and "notes.p12" not in shared and "manual.p12" not in shared, said


def test_a_push_to_this_repository_itself_sends_nothing_off_the_machine(tmp_path, monkeypatch, capsys) -> None:
    """Read by review: `git push . origin/main:main`, which moves a branch here and sends nothing anywhere, was reviewed
    as a push to a remote holding nothing, and stopped on a teammate's file."""
    import io

    push = importlib.import_module("adk_review.push")
    _remote, work = _pushed_from(tmp_path)
    local = _committed(work, "manual.pdf", b"%PDF\x00" * 64, "a manual")
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", lambda argv: pytest.fail(f"reviewed {argv}"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {local} refs/heads/copy {'0' * 40}\n"))
    assert push.main([".", "."]) == 0 and capsys.readouterr() == ("", "")


def test_the_install_recipe_keeps_the_hook_it_finds_and_hands_both_gits_lines(tmp_path) -> None:
    """Read by review: the recipe in the guide replaced any pre-push hook already there, Git LFS's among them, so a
    pushed image's file was never uploaded and a fresh clone could not fetch it. The recipe keeps the hook it finds
    and runs it after the review passes, each given git's own lines."""
    import re

    guide = ROOT.joinpath("GUIDE.md").read_text(encoding="utf-8")
    sh = _git_shell()
    recipe = re.search(r"\n\n((?:    [^\n]*\n|\n)+)", guide[guide.index("To install it, run these lines") :])
    assert recipe, "the guide's recipe"
    script = "\n".join(line.removeprefix("    ") for line in recipe.group(1).strip("\n").splitlines())
    work, bin_, at = tmp_path / "work", tmp_path / "bin", tmp_path.as_posix()
    work.mkdir()
    bin_.mkdir()
    _git_in(work, "init", "-q", "-b", "main")
    hooks = work / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    _script(hooks / "pre-push", f'cat > "{at}/before.in"\necho "$@" > "{at}/before.args"\n')
    _script(bin_ / "adk-review-push", f'cat > "{at}/review.in"\nexit "${{REVIEW_EXIT:-0}}"\n')
    env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run([sh, "-c", script], cwd=work, env=env, check=True)
    lines = f"refs/heads/main {'a' * 40} refs/heads/main {'0' * 40}\n"
    hook = [sh, (hooks / "pre-push").as_posix(), "origin", "https://example.com/r.git"]  # as git runs a hook
    done = subprocess.run(hook, cwd=work, env=env, input=lines, text=True, check=False)
    assert done.returncode == 0
    assert (tmp_path / "review.in").read_text() == lines == (tmp_path / "before.in").read_text()
    assert (tmp_path / "before.args").read_text().split() == hook[2:]
    (tmp_path / "before.in").unlink()
    stopped = subprocess.run(hook, cwd=work, env={**env, "REVIEW_EXIT": "1"}, input=lines, text=True, check=False)
    assert stopped.returncode == 1 and not (tmp_path / "before.in").exists(), "a stopped push runs nothing after"


def test_the_commit_hooks_install_recipe_keeps_the_hook_it_finds(tmp_path) -> None:
    """The guide's lines for the commit hook keep a pre-commit hook already there, as the push hook's keep Git LFS's,
    and run it first, the review last: read by review, a hook that formats and stages files ran after the review, and
    what it staged was committed unreviewed. A hook that fails stops the commit before the review runs."""
    import re

    guide = ROOT.joinpath("GUIDE.md").read_text(encoding="utf-8")
    start = re.search(r"To install\s+the commit hook, run these", guide)
    assert start, "the guide's sentence"
    recipe = re.search(r"\n\n((?:    [^\n]*\n|\n)+)", guide[start.start() :])
    assert recipe, "the guide's recipe"
    script = "\n".join(line.removeprefix("    ") for line in recipe.group(1).strip("\n").splitlines())
    sh, at = _git_shell(), tmp_path.as_posix()
    work, bin_ = tmp_path / "work", tmp_path / "bin"
    work.mkdir()
    bin_.mkdir()
    _git_in(work, "init", "-q", "-b", "main")
    hooks = work / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    before = (
        f'[ -e "{at}/review.ran" ] && touch "{at}/review.first"\ntouch "{at}/before.ran"\nexit "${{BEFORE_EXIT:-0}}"\n'
    )
    _script(hooks / "pre-commit", before)
    _script(bin_ / "adk-review-commit", f'touch "{at}/review.ran"\nexit "${{REVIEW_EXIT:-0}}"\n')
    env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run([sh, "-c", script], cwd=work, env=env, check=True)
    hook = [sh, (hooks / "pre-commit").as_posix()]  # as git runs a hook
    assert subprocess.run(hook, cwd=work, env=env, check=False).returncode == 0
    assert (tmp_path / "review.ran").exists() and (tmp_path / "before.ran").exists()
    assert not (tmp_path / "review.first").exists(), "the hook already there runs first, the review last"
    for ran in ("review.ran", "before.ran"):
        (tmp_path / ran).unlink()
    stopped = subprocess.run(hook, cwd=work, env={**env, "REVIEW_EXIT": "1"}, check=False)
    assert stopped.returncode == 1, "the review stops the commit"
    (tmp_path / "review.ran").unlink()
    failed = subprocess.run(hook, cwd=work, env={**env, "BEFORE_EXIT": "1"}, check=False)
    assert failed.returncode == 1 and not (tmp_path / "review.ran").exists(), "a hook that fails stops it first"
    subprocess.run([sh, "-c", script], cwd=work, env=env, check=True)
    assert not (hooks / "pre-commit.before-adk-review").read_text().count("adk-review-commit"), "run again, it keeps"


def test_the_history_a_push_sends_reads_no_third_party_code(tmp_path) -> None:
    """Asked by the owner: never scan a third-party library's code, in the pre-push hook's reading of each commit too.
    A vendored package's key, binary and pointer are another project's: none is read or named. The credential rules
    read the project's own page, as in a review. A binary of its kind is no hole."""
    push = importlib.import_module("adk_review.push")
    _remote, work = _pushed_from(tmp_path)
    _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "checkout", "-q", "-b", "bump")
    _committed(work, "vendor/lib/keys.py", 'TOKEN = "ghp_' + "a1B2" * 9 + '"\n', "vendor a library")
    _committed(work, "vendor/lib/data.bin", b"\x00\x01" * 64, "and its data")
    _committed(work, "docs/manual.pdf", b"%PDF\x00\x01" * 32, "a manual")
    _committed(work, "notes.md", 'TOKEN = "ghp_' + "a1B2" * 9 + '"\n', "a page")
    found = push.in_history(str(work), "origin", "HEAD", None, [])
    assert found and all("notes.md:1" in place for place in found), found


def test_a_file_every_review_of_a_merge_could_not_read_stops_it_and_each_sides_own_does_not() -> None:
    """Read by review: a merge's reviews were weighed by each hole's whole sentence, which names every file the check
    could not read, so a new file too large to read, named beside the other side's in one review and alone in the
    other, matched nowhere, and the merge pushed it unread. Each file a hole names is weighed alone: one every review
    names stops the merge, while each side's own, which the remote holds, stops none, as 4442883 found."""
    push = importlib.import_module("adk_review.push")

    def stops(*unread: str) -> frozenset:
        why = "; ".join(f"{path} was not read whole" for path in unread)
        return push._stops({"could_not_look": {"rule.lint": f"rule lint could not look: {why}"}}) or frozenset()

    assert stops("new.py", "theirs.py") & stops("new.py"), "the new file goes unread in every review"
    assert not stops("theirs.py") & stops("ours.py"), "each review reads the other side's file, which the remote holds"
    # Read by the next review: the JSON cuts a reason at its cap, so a file named past the cut was weighed by none.
    said = _cut_reason("lint", "_pb2.py was not read whole")
    assert push._stops({"could_not_look": {"rule.lint": said}}) is None, "what stopped it is not known whole"


def test_a_merge_one_review_passes_is_pushed_though_another_stopped_on_a_reason_the_json_cut(monkeypatch) -> None:
    """Read by review: a review of a merge whose reason the JSON cut stopped the push at once, before the merge was
    reviewed against its other base, though a line the remote holds nowhere is new to every base: links not followed,
    on the side the remote held, stopped a merge the other review passed. Every base is reviewed, and one review that
    passes clears the merge; where none does, a reason not known whole still stops it."""
    push = importlib.import_module("adk_review.push")
    said = _cut_reason("secrets", ".yaml was not followed")

    def merged(passes: str) -> tuple[int, str] | None:
        def review(argv: list[str]) -> int:
            base = argv[argv.index("--base") + 1]
            report = {} if base == passes else {"could_not_look": {"rule.secrets": said}}
            Path(argv[argv.index("--json") + 1]).write_text(json.dumps(report), encoding="utf-8")
            return 0 if base == passes else 3

        monkeypatch.setattr(push, "review", review)
        return push.reviewed("repo", "merge", ["theirs", "ours"])

    assert merged(passes="ours") is None, "the review against `ours` passes: nothing is new to the remote"
    assert merged(passes="neither") is not None, "no review passes, and what stopped one is not known whole"


def test_a_report_windows_holds_after_its_review_still_lets_the_review_decide(monkeypatch, tmp_path: Path) -> None:
    """Measured on CI's Windows runner, for ruff's copies: another process held a file open after it was read, and the
    temporary folder's removal raised. The hook's own report is such a file: read by review, a review that passed
    raised there, and the push stopped on a traceback. Here the report refuses to go, as Windows refused ruff's copies;
    the review decides, whether it passed or stopped."""
    push = importlib.import_module("adk_review.push")

    def ending(code: int):
        def review(argv: list[str]) -> int:
            Path(argv[argv.index("--json") + 1]).write_text("{}", encoding="utf-8")
            return code

        return review

    _held_on_windows(monkeypatch, tmp_path, "review.json")
    monkeypatch.setattr(push, "review", ending(0))
    assert push.reviewed("repo", "HEAD", ["main"]) is None, "the review passed"
    monkeypatch.setattr(push, "review", ending(1))
    assert push.reviewed("repo", "HEAD", ["main"]) == (1, ""), "the review stopped it"


def test_a_merge_review_interrupted_or_ending_with_no_report_stops_the_push_at_once(monkeypatch) -> None:
    """Read by review: once each base of a merge was reviewed, a review cut short, Ctrl-C's 130 or a job's SIGTERM,
    143, wrote no report, which read as a reason not known, and the next base's review ran and, passing, let the push
    through; one interrupted a moment after its report was written did so too. A review interrupted, or that ends
    with no report, stops the push at once."""
    push = importlib.import_module("adk_review.push")

    def merged(code: int, *, reported: bool) -> tuple[tuple[int, str] | None, list[str]]:
        ran = []

        def review(argv: list[str]) -> int:
            base = argv[argv.index("--base") + 1]
            ran.append(base)
            if base == "ours" or reported:
                Path(argv[argv.index("--json") + 1]).write_text("{}", encoding="utf-8")
            return 0 if base == "ours" else code

        monkeypatch.setattr(push, "review", review)
        return push.reviewed("repo", "merge", ["theirs", "ours"]), ran

    assert merged(130, reported=False) == ((130, ""), ["theirs"]), "no review runs after one cut short"
    # Read by the next review: a Ctrl-C after the report was written, a moment before the command returned.
    assert merged(130, reported=True) == ((130, ""), ["theirs"]), "an interrupted review stops it, report or not"
    assert merged(143, reported=True) == ((143, ""), ["theirs"]), "and so does a job's SIGTERM"


def test_a_file_a_push_moves_out_of_an_ignored_one_is_read_in_its_commit(tmp_path) -> None:
    """Read by review: the history read paired a renamed file with its old path. A vendored module's token, moved into
    the project's `app.py` and taken out, passed the hook unread: no commit added a line of `app.py`. Each commit is
    read with no rename found, so a moved file is added whole."""
    push = importlib.import_module("adk_review.push")
    _remote, work = _pushed_from(tmp_path)
    _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "checkout", "-q", "-b", "moved")
    _committed(work, "vendor/lib/creds.py", 'TOKEN = "ghp_' + "a1B2" * 9 + '"\n', "vendor a library")
    _git_in(work, "mv", "vendor/lib/creds.py", "app.py")
    _git_in(work, "commit", "-qm", "move it in")
    _git_in(work, "rm", "-q", "app.py")
    _git_in(work, "commit", "-qm", "take it out")
    found = push.in_history(str(work), "origin", "HEAD", None, [])
    assert found and all("app.py:1" in place for place in found), found


def test_the_check_for_a_misread_remote_is_exact_quiet_where_a_push_address_is_set_and_never_a_traceback(
    tmp_path, monkeypatch, capsys
) -> None:
    """Read by review: a branch the remote holds as `Feature/login` was found for `feature/login` on a disk blind to
    case, and the push stopped for good; with a push address apart from the fetch address, the stop could never be
    cleared by a fetch; and a git that failed there ended the hook in a traceback."""
    import io

    from adk_review.collect.git import GitError
    from adk_review.collect.history import unseen

    push = importlib.import_module("adk_review.push")
    remote, work = _pushed_from(tmp_path)
    first = _committed(work, "a.py")
    _git_in(work, "push", "-q", "origin", "main")
    _git_in(work, "update-ref", "refs/remotes/origin/Feature/login", first)
    assert unseen(str(work), "origin", ["feature/login", "Feature/login"]) == ["Feature/login"]
    _git_in(work, "update-ref", "refs/remotes/origin/gone", first)
    monkeypatch.chdir(work)
    monkeypatch.setattr(push, "review", lambda _argv: 0)

    def pushed() -> int:
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/gone {first} refs/heads/gone {'0' * 40}\n"))
        return push.main(["origin", str(remote)])

    assert pushed() == 1 and "fetch --prune" in capsys.readouterr().out
    _git_in(work, "config", "remote.origin.pushurl", str(tmp_path / "elsewhere.git"))
    assert pushed() == 0, "a fetch could not clear it: the branches here are the fetch address's"
    _git_in(work, "config", "--unset", "remote.origin.pushurl")

    def fails(*_args):
        raise GitError("git could not start")

    monkeypatch.setattr(push, "unseen", fails)
    assert pushed() == 1 and "could not list" in capsys.readouterr().out


def test_the_history_a_push_sends_is_read_with_the_push_history_profile(tmp_path, monkeypatch) -> None:
    """`push-history` in `config.toml` names the rules each commit a push sends is read with: a profile like any other,
    where a project's own credential rule joins it, never ids written into the hook. A commit is read line by line, by
    code alone: a profile naming a file rule or a guideline is refused, so the push waits, never read short."""
    push = importlib.import_module("adk_review.push")
    assert [rule.check_id for rule in push.history_rules()] == ["rule.secrets", "rule.named-secrets"]
    for named in (["rule.secrets", "rule.lint"], ["guideline.security"]):
        _with_profiles(push, monkeypatch, {**profiles_of(), push.HISTORY: named})
        with pytest.raises(ValueError, match=f"push-history names {named[-1]}: a commit is read line by line"):
            push.in_history(str(tmp_path), "origin", "HEAD", None, [])  # no repository: refused before git is asked


def test_a_push_from_a_shallow_clone_is_reviewed(tmp_path, monkeypatch, capsys, cli) -> None:
    """Measured by review: every push from a shallow clone was stopped, a review there refusing any merge base. The
    base of a push is one of the head's own commits, and so the merge base, whatever lies past the cut; a base that is
    not stays refused, as a merge base found in such a clone can be the wrong one."""
    import io

    from adk_review.collect.git import preflight

    push = importlib.import_module("adk_review.push")
    remote, work = _pushed_from(tmp_path)
    for name in ("a.py", "b.py", "c.py"):
        _committed(work, name)
    _git_in(work, "push", "-q", _file_url(remote), "main")
    _git_in(tmp_path, "clone", "-q", "--depth", "1", _file_url(remote), "shallow")
    shallow = tmp_path / "shallow"
    assert _git_in(shallow, "rev-parse", "--is-shallow-repository") == "true", "the clone is whole, this proves nothing"
    held = _git_in(shallow, "rev-parse", "HEAD")
    monkeypatch.chdir(shallow)
    monkeypatch.setattr(push, "review", cli.main)
    for name, text, expected in (("d.py", "x = 2\n", 0), ("t.py", 'TOKEN = "ghp_' + "a1B2" * 9 + '"\n', 1)):
        local = _committed(shallow, name, text)
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"refs/heads/main {local} refs/heads/main {held}\n"))
        assert push.main(["origin", _file_url(remote)]) == expected, capsys.readouterr().out
    assert "rule.secrets" in capsys.readouterr().out
    _git_in(shallow, "checkout", "-q", "-b", "other", held)
    _committed(shallow, "o.py", "x = 3\n", "other")
    refused = preflight(str(shallow), "main", "other")
    assert refused["status"] == "error" and "shallow clone" in refused["error_message"], "not one of its commits"


def test_an_installed_copy_names_its_version_alone_and_a_checkout_its_commit_too(monkeypatch, tmp_path) -> None:
    """An installed copy holds no `.git` beside its code, so it names no commit, where a checkout names the one it runs
    from: the number alone is all a wheel knows."""
    from adk_review.collect import release
    from adk_review.deliver.report import released

    checkout = release.commit()
    assert checkout and released((release.version(), checkout)) == f"{release.version()} ({checkout[:7]})"
    monkeypatch.setattr(release, "ROOT", tmp_path)
    assert release.commit() is None and released((release.version(), None)) == release.version()


def test_the_reviewer_installs_as_one_command_that_runs_from_any_folder() -> None:
    """`uv build` failed on the flat layout, and the command needed the clone and the right folder. The wheel holds
    the reviewer alone, its config beside it; `adk-review` runs `run`, the process boundary `python -m` runs too, and
    `adk-review-push`, the pre-push hook pre-commit's hook runs as well, its own, and `adk-review-login`, the Copilot
    arm's one-time login, which a script of the checkout once was; and the lint rule finds the ruff
    installed beside the reviewer's interpreter, whose folder no installed tool puts on PATH. Tried end to end: built,
    installed with `uv tool install`, and run from outside the clone."""
    import re
    import tomllib

    from adk_review import review
    from adk_review.collect import ruff

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["scripts"] == {
        "adk-review": "adk_review.review:run",
        "adk-review-push": "adk_review.push:run",
        "adk-review-commit": "adk_review.commit:run",
        "adk-review-login": "adk_review.login:run",
    }
    hooks = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    assert "\n  entry: adk-review-push\n" in hooks and "\n  stages: [pre-push]\n" in hooks
    assert "\n  entry: adk-review-commit\n" in hooks and "\n  stages: [pre-commit]\n" in hooks
    assert project["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["adk_review"]
    assert any(need.startswith("ruff") for need in project["project"]["dependencies"]), "lint needs ruff installed"
    assert callable(review.run) and review.version() == project["project"]["version"]
    # Asked by the owner: one version, released with each merge to main. The front end is released with the reviewer,
    # and the lock holds both at it, so `uv version --bump` run on one alone fails here.
    front = tomllib.loads((ROOT / "tui" / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    pinned = {p["name"]: p["version"] for p in locked if p["name"] in ("adk-review", "adk-review-tui")}
    assert front == project["project"]["version"] and set(pinned.values()) == {front}, (front, pinned)
    assert re.fullmatch(r"[1-9]\d*\.\d+\.\d+", front), "SemVer, MAJOR.MINOR.PATCH, from 1.0.0 on"
    found = ruff.beside()
    assert found is not None and Path(found).parent == Path(sys.executable).parent
