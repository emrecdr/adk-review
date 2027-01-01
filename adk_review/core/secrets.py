"""Known credential shapes: scrubbed from everything a model sees, and the shapes the secrets rule finds.

Redaction is a plugin no profile turns off: every model call, in every review, is scrubbed with `scrub`. The rule
`judge/rules/secrets.py` is the other half, and asks `vendor_shape`. Measured on the Copilot arm: with the plugin
scrubbing every prompt, no guideline reported the hard-coded AWS key, because no guideline ever saw it. A secret
must therefore be found by code, from the diff itself, before the guidelines run — and that is why the guidelines
judge evidence rather than hunt for it. Shape-based: the rule reads added lines one at a time, so a private key is
found by its header, and the redaction, reading whole text, hides its block. Measured before this table: 6 of 20
common shapes found, and `token = get_token(request)` a hard-coded-credential blocker; a value is a secret when it is
quoted, or when a `.env` or YAML line holds it with a digit, never when code names, reads or calls it. What only
shows a credential's shape, an example, `without_examples` blanks for the rules; redaction still hides it.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

#: The words that say a value is a secret, and that a value holds where it only names one, `"OPENAI_API_KEY"` or
#: `"Show password"`.
_SAID_WORDS = r"passw(?:or)?d|pwd|api[_-]?key|secret|token"
#: A passphrase, which a person chooses as a password is.
_PASSPHRASE = r"pass[_-]?phrase"
#: Credentials, and each key past the API key by its kind. Read by adk-spec's audit, and reproduced: a value under one
#: reached the model and was named by no rule, AWS's own `"SecretAccessKey": "..."` among them. Such a name says as
#: often what a key is for, so `is_credential` asks a key's own shape of its value.
_KIND_WORDS = (
    r"credentials?|secret[_-]?key|private[_-]?key|signing[_-]?key|encryption[_-]?key|master[_-]?key|client[_-]?key"
    r"|access[_-]?key"
)
#: The words a secret goes by: what the name of a named value holds.
SECRET_WORDS = f"{_SAID_WORDS}|{_PASSPHRASE}|{_KIND_WORDS}"
#: A run each spelling of a word above holds, casefolded, none with the `i` a shape also reads in U+0130 and U+0131:
#: a line holding none is not searched, `named-secrets` over 1.61 million lines taking 2.9 s where it took 5.6. The
#: last is the header's, `Authorization`, whose token no word above names.
_WORD_CORES = ("key", "secret", "token", "passw", "pwd", "phrase", "credent", "author")


def _name(words: str) -> str:
    """The name a secret goes by, `words` the patterns of the words that say so, prefixed and suffixed as code spells it
    (`DB_PASSWORD`, `client_secret`, `SECRET_KEY`), never inside a longer word: `tokenizer` names none. Its suffix is
    possessive: what follows a name in every shape, a quote, a space, `:` or `=`, is no character of the suffix, so
    giving one back never finds a match. Read by a Windows runner: given back, `token_` repeated over 200,000
    characters took 2.3 s there, 141 ms here, where it now takes 25 ms; scrubbed alike over 2.4 million lines of the
    installed packages and 200,000 random strings. The words' first letters are asked before the words, as most
    characters open none: measured over 3 million characters of the installed packages, 350 ms where it took 510,
    every match the same."""
    first = "".join(sorted({word[0] for word in words.split("|")}))
    return f"(?=[{first}])(?:{words})" + r"(?:[_.-][\w.-]{0,80}+)?+"


_NAMED = _name(SECRET_WORDS)
#: A quote around a name or a value, a backslash before it or not: a notebook is JSON, which writes each double quote of
#: its code so, and so does JSON inside a string. Reproduced: `db_password = "..."` in a notebook's cell was named by no
#: rule and reached each model call, where the same line of a script was a blocker and hidden.
_QUOTE = r"\\?[\"']"
#: Not a value but a stand-in for one: a template, a placeholder, or what an earlier shape already hid.
_STAND_IN = r"(?![$%{<]|\[REDACTED)"
#: Every run a shape scans is bounded: a name to 80 characters past its keyword, a scheme to 40, a token's segment to
#: 2,000. Measured with open runs: 9 s over one added line of 40,000 characters, four times as long for each doubling,
#: and no deadline stops a rule. A key block's body holds key-like lines only — a diff's marker, then base64, an armour
#: header, or nothing — so a header where no rule reads, a file's name or an unchanged line, cannot reach a footer
#: further on: measured with any text allowed between them, the change in between was hidden from every model call.
_KEY_HEADER = r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
_KEY_FOOTER = r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
#: A private key's header in base64: `-----BEGIN`, then `PRIVATE KEY` within forty characters, at any of its offsets.
_KEY_BASE64 = r"LS0tLS1CRUdJTi[A-Za-z0-9+/]{0,40}?(?:UFJJVkFURSBLRV|BSSVZBVEUgS0VZ|QUklWQVRFIEtFW)"
#: Each run read once and kept: measured by review, a line's blanks split every way between the two runs, a header and
#: 8,000 spaces took 0.6 s to scrub, four times as long for each doubling, and every request of a review is scrubbed.
_KEY_LINE = (
    r"[+\- ]?[ \t]*+(?:[A-Za-z0-9+/=]++|(?:Proc-Type|DEK-Info|Version|Comment|Hash|Charset): [^\n]*+)?[ \t]*+\r?"
)
#: A URL's scheme and user, and its password: up to the last `@` before the host, since a password may hold one,
#: `P@ssw0rd`. Measured before, the password ended at its first `@`: the rule read `P` as a placeholder, and redaction
#: sent the rest of the password to the model. The user may be none, as Redis takes a password, `redis://:secret@host`:
#: read by review of another tool's report, with one character of a user asked for, that form was hidden before no
#: model call and named by no rule.
_URL_LEAD = r"\b([a-z][a-z0-9+.-]{0,40}://[^\s:/@\"']*:)"
_URL_PASSWORD = r"[^\s/\"']+"
#: AWS Bedrock's API key: a long-term one, base64 after its prefix, or a short-term one, a signed request in base64
#: whose host, `bedrock.amazonaws.com`, opens it, its query hundreds of characters on. Measured: with none required
#: past the host, the shape matched its own source here, which a review of this file would name a blocker.
_BEDROCK = r"\b(?:ABSK[A-Za-z0-9+/]{109,269}={0,2}|bedrock-api-key-YmVkcm9jay5hbWF6b25hd3MuY29t[A-Za-z0-9+/=]{40,})"
#: A PuTTY key file: its header, then its own lines alone — a diff's marker, then a field PuTTY writes or base64 —
#: to its MAC, so a header where no rule reads cannot reach a MAC further on, as a private key's block cannot.
_PUTTY_LINE = (
    r"[+\- ]?[ \t]*+(?:[A-Za-z0-9+/=]++|(?:Encryption|Comment|Public-Lines|Private-Lines|Key-Derivation"
    r"|Argon2-Memory|Argon2-Passes|Argon2-Parallelism|Argon2-Salt): [^\n]*+)?[ \t]*+\r?"
)
_PUTTY = (
    r"\bPuTTY-User-Key-File-[23]: [^\n]*(?:\n(?:(?>"
    + _PUTTY_LINE
    + r"\n)){0,80}?[+\- ]?[ \t]*+Private-MAC: [0-9a-fA-F]+)?"
)
#: The shapes a vendor's credential takes, or a URL's or a key file's: what the secrets rule finds.
_VENDOR = (
    ("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED:aws_access_key_id]"),
    (
        "aws_secret_access_key",
        re.compile(rf"(?i)(aws_secret_access_key(?:{_QUOTE})?\s*[:=]\s*(?:{_QUOTE})?)[A-Za-z0-9/+=]{{40}}"),
        r"\1[REDACTED:aws_secret_access_key]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{80,})\b"),
        "[REDACTED:github_token]",
    ),
    # GitLab's every token, Slack's app-level and refresh tokens and its workflows' webhooks, each by its prefix.
    (
        "gitlab_token",
        re.compile(
            r"\b(?:gl(?:pat|dt|rt|cbt|ptt|ft|imt|soat|ffct)-[A-Za-z0-9_-]{20,}|glagent-[A-Za-z0-9_-]{50,}"
            r"|gloas-[A-Za-z0-9_-]{64,}|GR1348941[A-Za-z0-9_-]{20,})"
        ),
        "[REDACTED:gitlab_token]",
    ),
    (
        "slack_token",
        re.compile(
            r"\b(?:xox[abposr]-[A-Za-z0-9-]{10,}|xoxe(?:\.xox[bp])?-\d-[A-Za-z0-9]{140,}"
            r"|xapp-\d-[A-Za-z0-9]+-\d+-[A-Za-z0-9]{20,})"
        ),
        "[REDACTED:slack_token]",
    ),
    (
        "slack_webhook",
        re.compile(r"https://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9_/]+"),
        "[REDACTED:slack_webhook]",
    ),
    ("stripe_key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{16,}"), "[REDACTED:stripe_key]"),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), "[REDACTED:google_api_key]"),
    # Measured by review: a key of each vendor below, held by a name that says no secret, was found by no rule and
    # reached the model unredacted. Each is known by its vendor's own prefix: measured over 7.6 million lines of this
    # repository and its installed packages, the OpenAI, Anthropic and LiteLLM SDKs among them, none matched.
    ("anthropic_api_key", re.compile(r"\bsk-ant-[a-z]{2,10}\d{2}-[A-Za-z0-9_-]{80,}"), "[REDACTED:anthropic_api_key]"),
    (
        "openai_api_key",
        re.compile(r"\bsk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{40,}|[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}\b)"),
        "[REDACTED:openai_api_key]",
    ),
    (
        "huggingface_token",
        re.compile(r"\b(?:hf_[A-Za-z0-9]{34}|api_org_[A-Za-z]{34})\b"),
        "[REDACTED:huggingface_token]",
    ),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"), "[REDACTED:npm_token]"),
    ("pypi_token", re.compile(r"\bpypi-AgE[A-Za-z0-9_-]{50,}"), "[REDACTED:pypi_token]"),
    # Its last segment may end in `-`, after which `\b` finds no edge before a quote.
    (
        "sendgrid_api_key",
        re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}(?![\w-])"),
        "[REDACTED:sendgrid_api_key]",
    ),
    # As each vendor documents its prefix: Shopify's access tokens and shared secret, 32 hex digits on; Stripe's
    # webhook signing secret, of more than one length; Tailscale's keys, a kind, an id and the secret. Measured over
    # the same 7.6 million lines, none matched.
    ("shopify_token", re.compile(r"\bshp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}\b"), "[REDACTED:shopify_token]"),
    ("stripe_webhook_secret", re.compile(r"\bwhsec_[A-Za-z0-9]{32,}"), "[REDACTED:stripe_webhook_secret]"),
    (
        "tailscale_key",
        re.compile(r"\btskey-(?:auth|api|client|scim|webhook)-[A-Za-z0-9]{6,}-[A-Za-z0-9]{16,}"),
        "[REDACTED:tailscale_key]",
    ),
    # Measured by review: a key of each vendor below, held by a name that says no secret, was found by no rule and
    # reached the model unredacted. Each is the vendor's shape as gitleaks or trufflehog knows it, and over 12.4
    # million lines in 41,992 files of installed packages none matched. One that may end in `-` or `_` ends where no
    # such character follows, since `\b` finds no edge there before a quote.
    ("aws_bedrock_key", re.compile(_BEDROCK), "[REDACTED:aws_bedrock_key]"),
    ("atlassian_api_token", re.compile(r"\bATATT3[A-Za-z0-9_\-=]{186}"), "[REDACTED:atlassian_api_token]"),
    ("xai_api_key", re.compile(r"\bxai-[A-Za-z0-9]{80}\b"), "[REDACTED:xai_api_key]"),
    ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{52}\b"), "[REDACTED:groq_api_key]"),
    ("perplexity_api_key", re.compile(r"\bpplx-[A-Za-z0-9]{48}\b"), "[REDACTED:perplexity_api_key]"),
    ("docker_hub_token", re.compile(r"\bdckr_(?:pat|oat)_[A-Za-z0-9_-]{27,}"), "[REDACTED:docker_hub_token]"),
    (
        "google_oauth_client_secret",
        re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{28}(?![\w-])"),
        "[REDACTED:google_oauth_client_secret]",
    ),
    ("google_oauth_token", re.compile(r"\bya29\.[A-Za-z0-9_-]{50,}"), "[REDACTED:google_oauth_token]"),
    ("digitalocean_token", re.compile(r"\bdo[por]_v1_[a-f0-9]{64}\b"), "[REDACTED:digitalocean_token]"),
    ("databricks_token", re.compile(r"\bdapi[a-f0-9]{32}(?:-\d)?\b"), "[REDACTED:databricks_token]"),
    ("vault_token", re.compile(r"\bhvs\.[A-Za-z0-9_-]{90,120}(?![\w-])"), "[REDACTED:vault_token]"),
    (
        "terraform_token",
        re.compile(r"\b[a-z0-9]{14}\.atlasv1\.[a-z0-9_=-]{60,70}(?![\w=-])"),
        "[REDACTED:terraform_token]",
    ),
    (
        "grafana_token",
        re.compile(r"\b(?:glc_[A-Za-z0-9+/]{32,400}={0,3}|glsa_[A-Za-z0-9]{32}_[A-Fa-f0-9]{8}\b)"),
        "[REDACTED:grafana_token]",
    ),
    (
        "sentry_token",
        re.compile(r"\b(?:sntryu_[a-f0-9]{64}\b|sntrys_eyJ[A-Za-z0-9+/=_]{40,})"),
        "[REDACTED:sentry_token]",
    ),
    ("postman_api_key", re.compile(r"\bPMAK-[a-f0-9]{24}-[a-f0-9]{34}\b"), "[REDACTED:postman_api_key]"),
    ("linear_api_key", re.compile(r"\blin_api_[A-Za-z0-9]{40}\b"), "[REDACTED:linear_api_key]"),
    ("notion_token", re.compile(r"\bntn_[0-9]{11}[A-Za-z0-9]{35}\b"), "[REDACTED:notion_token]"),
    ("heroku_api_key", re.compile(r"\bHRKU-AA[0-9A-Za-z_-]{58}(?![\w-])"), "[REDACTED:heroku_api_key]"),
    (
        "age_secret_key",
        re.compile(r"\bAGE-SECRET-KEY-1[QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L]{58}\b"),
        "[REDACTED:age_secret_key]",
    ),
    ("onepassword_token", re.compile(r"\bops_eyJ[A-Za-z0-9+/]{250,}={0,3}"), "[REDACTED:onepassword_token]"),
    ("twilio_api_key", re.compile(r"\bSK[0-9a-fA-F]{32}\b"), "[REDACTED:twilio_api_key]"),
    ("telegram_bot_token", re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{33}(?![\w-])"), "[REDACTED:telegram_bot_token]"),
    (
        "private_key_base64",  # `-----BEGIN`, then `PRIVATE KEY` within forty characters, at any of base64's offsets
        re.compile(r"\b" + _KEY_BASE64 + r"[A-Za-z0-9+/=]*"),
        "[REDACTED:private_key_base64]",
    ),
    # Its whole block as a private key's is, its header where a line is all there is: a key file's own lines only,
    # each read once.
    ("putty_private_key", re.compile(_PUTTY), "[REDACTED:putty_private_key]"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,2000}\.eyJ[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{8,}"), "[REDACTED:jwt]"),
    (
        "url_credentials",
        re.compile(r"(?i)" + _URL_LEAD + _STAND_IN + _URL_PASSWORD + r"(@)"),
        r"\1[REDACTED]\2",
    ),
    ("azure_account_key", re.compile(r"(?i)(AccountKey=)" + _STAND_IN + r"[A-Za-z0-9+/=]{20,}"), r"\1[REDACTED]"),
    (
        "azure_shared_access_key",
        re.compile(r"(?i)(SharedAccessKey=)" + _STAND_IN + r"[A-Za-z0-9+/=]{20,}"),
        r"\1[REDACTED]",
    ),
    ("azure_sas_signature", re.compile(r"([?&]sig=)" + _STAND_IN + r"[A-Za-z0-9%+/]{40,}={0,2}"), r"\1[REDACTED]"),
    (
        "azure_client_secret",  # three characters, a digit, `Q~`, and the rest: none of them may stand beside it
        re.compile(r"(?<![\w~.-])[A-Za-z0-9_~.]{3}\dQ~[A-Za-z0-9_~.-]{31,34}(?![\w~.-])"),
        "[REDACTED:azure_client_secret]",
    ),
    # Azure DevOps' personal access token, as Microsoft publishes its shape: 84 characters, `AZDO` after the 76th. Read
    # by an audit, and reproduced: such a token in `pat = "…"`, a URL or Azure CLI's own `AZURE_DEVOPS_EXT_PAT` passed.
    ("azure_devops_pat", re.compile(r"\b[A-Za-z0-9]{76}AZDO[A-Za-z0-9]{4}\b"), "[REDACTED:azure_devops_pat]"),
    (
        "discord_webhook",
        re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d{17,20}/[A-Za-z0-9_-]{60,}"),
        "[REDACTED:discord_webhook]",
    ),
    (
        # The whole block where the text holds it, its header where a line is all there is. Each key line is matched
        # once, atomic, and no run reads past another header: measured by review, a header with 25 key lines and no
        # footer took over 45 s to scrub, each line matched two ways or three, and 8,000 headers on one line 5.7 s.
        "private_key",
        re.compile(
            _KEY_HEADER
            + r"(?:(?:(?!-----BEGIN )[^\n])*?"
            + _KEY_FOOTER
            + r"|(?:(?!-----BEGIN )[^\n])*\n(?:(?>"
            + _KEY_LINE
            + r"\n)){0,400}?[^\n]*?"
            + _KEY_FOOTER
            + r")?"
        ),
        "[REDACTED:private_key]",
    ),
)
#: A value in quotes: no quote of either kind, or no white space and no quote of its own kind, so `"P@ss'w0rd99!"` is
#: one. Measured over 3.31 million lines of the installed packages and eight projects: a value that could also hold
#: white space reached across the strings of a line of code 17 times, `'TOKEN = "ghp_' + ...`; with none, two lines
#: more matched, each a real value of a test. A password of words holding the other quote is still missed. A quote of
#: its own kind ends it, a backslash before it or not: in code that joins JSON with no space, `"\":\""+pw+"\""`, the
#: value was else `"+pw+"`.
_QUOTED_VALUE = r"([^\"'\n]{6,}|(?:(?!\3)\S){6,})"
#: A type annotation between a name and its value, `token: str = ...`, `KEY: Final[str] = ...` or a parameter's
#: default: read by a replay audit, and reproduced, it hid a credential from both rules and from the redaction.
#: Measured over 2.4 million lines of the installed packages and this repository: every line the shape matched
#: before it matches still, and 66 more, each a constant naming a variable, a URL or a header, none a finding. It
#: opens on no blank, so the blanks after the colon are read one way, and stays on the name's line: read by review,
#: the string assigned under `if token:` was hidden as the token's value. A comma is one inside its brackets,
#: `dict[str, str]`: past any other stands the next parameter, whose password was weighed as this name's value.
_ANNOTATION = r"(?:[^\S\n]*:[^\S\n]*+[\w.\[\]|](?:[\w.\[\] |]|,(?=[\w.\[\], |]{0,79}\])){0,79}?)?"
#: What assigns a value in quotes to a name: `=`, `:`, or Go's and Python's `:=`. Not Ruby's and PHP's `=>`, which
#: says as often how a password is held, `'password' => 'hashed'`, as what it is.
_ASSIGNS = r"\s*(?::=|[:=])\s*"


def _assigned(words: str) -> str:
    """The pattern of a name that `words` spell and of what assigns a value to it."""
    return rf"{_name(words)}(?:{_QUOTE})?{_ANNOTATION}{_ASSIGNS}"


#: A name in quotes, as code writes a key: any but the shell's own folders, `PWD` and `OLDPWD`, which hold a word a
#: password goes by.
_KEY = rf"\s*(?!(?-i:{_QUOTE}(?:OLD)?PWD{_QUOTE})){_QUOTE}[\w.-]{{0,80}}?{_NAMED}{_QUOTE}\s*"
#: What gives a value to a name in quotes: `=` after a key in brackets, `config["SECRET_KEY"] = "..."`, or the default
#: of an environment's read, `os.getenv("DB_PASSWORD", "...")` or `os.getenv("DB_PASSWORD") or "..."`. Read in an
#: analysis of another repository's checks, and reproduced: neither rule named such a value, and a model was shown it.
#: Any other comma parts a list's members or a call's arguments: measured, five plain lists of the installed packages
#: were findings with every comma read. It opens on a bracket, which a search jumps to: measured over 60 million
#: characters of code, 0.4 s, where a look behind each character took 3.3.
_KEYED = (
    rf"(?:\[{_KEY}\]\s*="
    rf"|\((?:(?<=getenv\()|(?<=environ\.get\()|(?<=environ\.setdefault\()){_KEY}(?:,(?:\s*default\s*=)?|\)\s*or))\s*"
)


def _quoted(lead: str, end: str) -> re.Pattern[str]:
    """A value in quotes after `lead`, the pattern of a name and what gives it the value, `end` what closes it. Python's
    bytes are one, `b"..."`, but raw ones, which hold a pattern to search for."""
    return re.compile(rf"(?i)({lead}(?:b(?={_QUOTE}))?)(\\?([\"'])){_STAND_IN}{_QUOTED_VALUE}{end}")


#: A character of a query parameter's value: none that ends one, nor a bracket. Read by review: the digit's search,
#: unbounded and over a `?` too, read to the end of each run from each name, 1.76 s over 40,000 characters, and past
#: a bracket the value stops at, so redaction hid what `named-secrets` let go.
_QUERY_VALUE = r"[^\s&#?;\"'<>()\[\]{}]"
#: A named parameter of a URL's query, or of its fragment, `#access_token=`, after a `?`, an `&`, a `;` or HTML's
#: `&amp;`: read by the second review, an escaped separator and an OAuth fragment opened none.
_QUERY_SECRET = re.compile(
    r"(?i)(?<=[?&;#])([\w.-]{0,40}?"
    + _NAMED
    + r"=)(?="
    + _QUERY_VALUE
    + r"{0,255}?\d)"
    + _STAND_IN
    + r"("
    + _QUERY_VALUE
    + r"{8,})"
)
#: A character of an authorization header's token: none that ends a string, a word or a call around it.
_HEADER_VALUE = r"[^\s\"'`<>(){}\[\],;\\]"
#: An `Authorization` header's token after its scheme, as code, a config or a command writes the header:
#: `"Authorization": "Bearer ..."`, `Authorization: Basic ...`, `.header("Proxy-Authorization", "Token ...")`. Read by
#: an audit, and reproduced: the header's name holds no word a secret goes by, so the token was named by no rule and
#: reached the model and the report. Between the name and the scheme stand the marks a language puts there, ten at
#: most, PHP's and Ruby's `=>` and a template's backtick among them, which the branch's review found missing, and the
#: backslash a notebook's JSON writes before each quote. The token holds a digit, or base64's `=`, within 255
#: characters, as a query's value holds a digit: a word after the scheme, `Basic authentication`, is none, and a
#: `Basic` pair whose base64 holds neither is missed.
#: Measured over 2.99 million lines of the installed packages: 10 lines, each a documentation's.
_HEADER = re.compile(
    r"(?i)((?<![a-z0-9])authorization[\\\"'`\]:=>,( \t]{1,10}+(?:bearer|basic|token)[ \t]++)(?="
    + _HEADER_VALUE
    + r"{0,255}?[\d=])"
    + _STAND_IN
    + r"("
    + _HEADER_VALUE
    + r"{8,})"
)
#: A value in quotes that a key in brackets or a read of the environment gives, apart so that `_named` can say so.
_KEYED_VALUE = _quoted(_KEYED, r"\2")
#: A named value in quotes: code, JSON, YAML. A passphrase and a key's kind have a pattern of their own: read by three
#: reviews, in one, `if credentials: password = "..."` gave the password to the name before it, and it was let go.
_IN_QUOTES = (*(_quoted(_assigned(words), r"\2") for words in (_SAID_WORDS, _PASSPHRASE, _KIND_WORDS)), _KEYED_VALUE)
#: A value a name alone says is secret, with no vendor's shape: what `named-secrets` weighs. Read by validation, a
#: URL's query parameter was neither: `?api_key=`, `access_token=` and `password=` reached the model and the report.
_GENERIC = (
    *(("generic_secret", shape, r"\1\2[REDACTED]\2") for shape in _IN_QUOTES),
    (
        "generic_secret",  # a named value unquoted, a `.env`, YAML or Dockerfile line, holding a digit
        re.compile(
            # Past a byte-order mark, as each shape here that opens on a line: a file's text comes without its own, and
            # its diff, a commit's message and a tag's keep one.
            r"(?im)^([+ -]?\ufeff*[^\S\n]*(?:(?:export|env|arg)[^\S\n]+)?[\w.-]{0,80}?"
            + _NAMED
            + r"\s*[:=]\s*)(?=[^\s#]*\d)"  # never a spaced `:=`, which gives a name a variable in Go
            + _STAND_IN
            + r"([^\s\"'#(\[][^\s\"'#()\[\]{}]{7,})\s*$"
        ),
        r"\1[REDACTED]",
    ),
    ("generic_secret", _QUERY_SECRET, r"\1[REDACTED]"),  # a URL's query parameter, `?api_key=...`, holding a digit
    ("generic_secret", _HEADER, r"\1[REDACTED]"),  # an authorization header's token, holding a digit
)
#: The shapes whose value is a literal, in quotes or a header's token, where no code can stand: `"Bearer " + token`
#: and `f"Bearer {token}"` hold no token for the header's shape to read.
_LITERAL = (*_IN_QUOTES, _HEADER)
#: A named value in quotes running to the end of a text cut from a longer one, its closing quote past the cut: read
#: only where the text was cut there. Read by review: a scrub that read as far as a cut and a credential crossing it
#: could run found no closing quote for a token longer than that, and its first 385 characters were printed as a rule's
#: evidence; and read at the end of every text, it took the first line of a value written over lines for a whole one,
#: `PASSWORD_RULES="at least twelve characters,` a blocker of named-secrets, and a guideline's quote of such a line
#: scrubbed where its hunk was not, the finding dropped.
_OPEN_AT_THE_CUT = (
    "generic_secret",
    _quoted(rf"(?:{_assigned(SECRET_WORDS)}|{_KEYED})", r"\Z"),
    r"\1\2[REDACTED]",
)
#: Every shape, a vendor's first: what redaction scrubs, and what a cut never falls inside.
_PATTERNS = (*_VENDOR, *_GENERIC)
#: The vendors' shapes that open on a word's edge and a prefix of their own, read first as one pattern: a text none of
#: them is in holds none, and the other shapes alone read it. Measured by review: each took a search of every added
#: line and of every diff past its cap, `vendor_shape` over a million lines 2.22 s and `spans` over 35.7 million
#: characters 5.44 s, read first as one 1.04 s and 2.91 s, every answer the same. Only a shape that reads the same
#: inside an alternation joins: no flag, no group referred back to.
_PREFIXED = tuple(
    shape
    for shape in _VENDOR
    if shape[1].pattern.startswith(r"\b")
    and shape[1].flags == re.UNICODE
    and not re.search(r"\\[1-9]|\(\?P[<=]", shape[1].pattern)
)
_ANY_PREFIXED = re.compile("|".join(f"(?:{pattern.pattern})" for _kind, pattern, _ in _PREFIXED))
_VENDOR_REST = tuple(shape for shape in _VENDOR if shape not in _PREFIXED)
_PATTERNS_REST = (*_VENDOR_REST, *_GENERIC)


#: A private key's header or footer on a line of its own, as a key file, a YAML or TOML block or a Python string it
#: opens or closes holds it, a diff's mark before it or not, a PuTTY key file's header, or a key in base64 opening a
#: line, as `base64` wraps one at 76 characters: measured, the redaction hid its first line of eleven. And a Python
#: string that holds a header or a footer and its line break alone, a line of its own, as a key joined from strings
#: is written: read by review, every line of one was sent, since the redaction reads no quoted line as a key's. Read by
#: an audit, and reproduced: so was one whose line break is Windows' `\r\n`, or whose list closes on its footer; read
#: by the next, so was one in a dict, or whose lines end in the comment detect-secrets marks a test key with. Code
#: that names one in quotes, or a comment with words after it, holds none: measured over 31,089 text files, none
#: matched, where 30-odd do. A comment line that ends in one, or one on a line of its own in a docstring, matches: its
#: file is shown to no model, which fails safe. Read by an audit, 0 of 10,523 installed text files held either.
_HOLDS_KEY = re.compile(
    r"^[+\- ]?\ufeff*[ \t]*(?:" + _KEY_HEADER + "|" + _KEY_FOOTER + r"|PuTTY-User-Key-File-[23]:|" + _KEY_BASE64 + ")"
    r"|(?:" + _KEY_HEADER + "|" + _KEY_FOOTER + r")[ \t]*\r?$"
    # Its tail one class: read by review, two runs of blanks side by side took 1.9 s for 16,000 spaces, quadratic.
    r"|^[+\- ]?\ufeff*[ \t]*[bBrRuUfF]{0,2}(?P<quote>[\"'])(?:" + _KEY_HEADER + "|" + _KEY_FOOTER + r")(?:\\r)?\\n"
    r"(?P=quote)[ \t,+)\]};\\]*(?:#[^\r\n]*)?\r?$"
    # A key in base64 wrapped over lines whose first line follows a name, as a dotenv value holds one: a line of base64
    # goes on from it. A key in base64 on one line is hidden whole by the redaction, and its file is shown.
    r"|" + _KEY_BASE64 + r"[A-Za-z0-9+/]*+={0,2}[\"']?\r?\n[+\- ]?[ \t]*[A-Za-z0-9+/]{20,}+={0,2}[\"']?[ \t]*\r?$",
    re.MULTILINE,
)


#: What each form of a key above holds. Nearly no text holds one, and only one that does is read for a key.
_KEY_MARKS = ("PRIVATE KEY", "PuTTY-User-Key-File-", "LS0tLS1CRUdJTi")
#: A line of a notebook's cell, past a diff's mark: one of JSON's strings alone on its line, a line break its last, or
#: none at the cell's end. Each run of it is read once and kept: measured, a way back for each character took 545 MB
#: over an output line of 4 MB. Its tail is one class, as the key's above is.
_CELL_LINE = re.compile(r'^[+\- ]?[ \t]*("(?:[^"\\\n]++|\\(?!n")[^\n])*+(\\n)?")[ \t,]*\r?$', re.MULTILINE)


def _as_the_cell_reads(line: re.Match[str]) -> str:
    """A notebook's line as its cell reads; as it stands where JSON has no such string, or where it holds no line break
    and follows no line of a cell: a parser's list names a key's header so."""
    if line[2] is None and not line.string.endswith(('\\n",\n', '\\n",\r\n'), 0, line.start()):
        return line[0]
    try:
        return json.loads(line[1], strict=False).removesuffix("\n")
    except ValueError:  # another language's string, `"\\d+\\n"`
        return line[0]


def holds_private_key(text: str) -> bool:
    """Whether a file's text, or the part of a diff that shows it, holds a private key, which no model is shown any
    line of. Read by a finding from adk-spec, and reproduced: `scrub` hides a key from its header to its footer, and a
    diff shows three lines around each change, so a change beside a key, or inside one, showed lines of it alone. A
    notebook's lines are read as its cells read too: reproduced, `KEY = \"\"\"-----BEGIN ...` in a cell ends no line of
    the file with the key's header, and each model call held the key's lines."""
    if not any(mark in text for mark in _KEY_MARKS):
        return False
    return bool(_HOLDS_KEY.search(text) or _HOLDS_KEY.search(_CELL_LINE.sub(_as_the_cell_reads, text)))


def scrub(text: str, *, cut: bool = False) -> tuple[str, int]:
    """`text` with every known secret shape replaced, and how many were; `cut` where `text` was cut from a longer one,
    so a quoted value running to its end is one. A prefixed shape none of which is in the text is passed over until a
    shape rewrites it, since a rewrite can make one: `[REDACTED…]` is the word's edge a token glued to the value
    before it opens on. Measured by review: nine prefixed shapes more took scrubbing a request at the block cap from
    36 ms to 54, every request of every review, each on the event loop; passed over, 23."""
    total = 0
    unprefixed = not _ANY_PREFIXED.search(text)
    for shape in (*_PATTERNS, _OPEN_AT_THE_CUT) if cut else _PATTERNS:
        if unprefixed and shape in _PREFIXED:
            continue
        text, count = shape[1].subn(shape[2], text)
        total += count
        unprefixed = unprefixed and not count
    return text, total


#: How far past a cut a credential crossing it can run: past twice an 8,192-bit key's block, about 6,600 characters
#: with a diff's markers. A cut searches no further, so it costs its own length and never the text's: measured by
#: review, a 2 MB diff of padding shaped like a token took 3.6 s to cut at 16,000.
CREDENTIAL_REACH = 16_384


def spans(text: str, *, cut: bool = False) -> list[tuple[int, int]]:
    """Where each known secret shape sits in `text`, as `(start, end)`: what a cut must never fall inside, since half a
    credential no longer matches its shape and would be sent unredacted. `cut` as `scrub` takes it."""
    table = _PATTERNS if _ANY_PREFIXED.search(text) else _PATTERNS_REST
    if cut:
        table = (*table, _OPEN_AT_THE_CUT)
    return [match.span() for _kind, pattern, _replacement in table for match in pattern.finditer(text)]


def scrub_value(value: Any) -> tuple[Any, int]:
    """`scrub` applied to every string inside a tool result, however nested."""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        out, total = {}, 0
        for key, item in value.items():
            out[key], count = scrub_value(item)
            total += count
        return out, total
    if isinstance(value, list):
        out, total = [], 0
        for item in value:
            scrubbed, count = scrub_value(item)
            out.append(scrubbed)
            total += count
        return out, total
    return value, 0


def shape_of(text: str) -> str | None:
    """The kind of the first known secret shape `text` holds, or None. A vendor's shape comes first, so a line holding
    one and a named value is the vendor's: `generic_secret` is a named value alone, what `named-secrets` weighs."""
    table = _PATTERNS if _ANY_PREFIXED.search(text) else _PATTERNS_REST
    return next((kind for kind, pattern, _ in table if pattern.search(text)), None)


def vendor_shape(text: str) -> str | None:
    """The kind of the first vendor's shape `text` holds, or None: what the secrets rule asks of an added line. A
    named value's shapes are never searched, nearly every line holds no vendor's, and they cost the most."""
    table = _VENDOR if _ANY_PREFIXED.search(text) else _VENDOR_REST
    return next((kind for kind, pattern, _ in table if pattern.search(text)), None)


def _may_name(text: str) -> bool:
    """Whether `text` can hold a value of the generic shape: whether it holds one of `_WORD_CORES`, casefolded."""
    folded = text.casefold()
    return any(core in folded for core in _WORD_CORES)


def named_at(text: str) -> tuple[str, str, bool, bool] | None:
    """The first value of the generic shape in `text` as `(name, value, quoted, keyed)`, None where it holds none:
    `("password", "...", True, False)` for `db_password = "..."`, whose name is no key in brackets; a `.env` line's name
    is whole."""
    if not _may_name(text):
        return None
    found = [match for _kind, pattern, _ in _GENERIC if (match := pattern.search(text))]
    first = min(found, key=lambda match: match.start(), default=None)
    return None if first is None else _named(first)


def named_values(text: str) -> list[tuple[str, str, bool, bool]]:
    """Every value of the generic shape in `text`, as `named_at` gives one, in the order they stand: what a rule that
    weighs the name and the value asks; redaction weighs neither, and hides them all. Every one, not the first:
    measured, `{"token_type": "bearer", "access_token": …}` was let go for its first name, a token's type."""
    if not _may_name(text):
        return []
    found = sorted((match for _kind, pattern, _ in _GENERIC for match in pattern.finditer(text)), key=re.Match.start)
    return [_named(match) for match in found]


#: A name as code, a `.env` line, YAML or a Dockerfile spells it, past a diff's marker and an `export`, `ENV` or `ARG`,
#: or past the bracket and the quote that open a key.
_NAME = re.compile(rf"(?i)[+ -]?\ufeff*\s*(?:(?:export|env|arg)\s+)?(?:[\[(]\s*{_QUOTE})?([\w.-]+)")


def _named(found: re.Match[str]) -> tuple[str, str, bool, bool]:
    """A generic shape's match as `(name, value, quoted, keyed)`: `quoted` for each shape whose value is a literal,
    `keyed` where a key in brackets or a read of the environment gives it. What `Basic` carries is read as what it
    decodes to (`_basic`)."""
    lead, value = found.group(1), found.group(found.lastindex or 0)
    if found.re is _HEADER and lead.rstrip().lower().endswith("basic"):
        return (*_basic(value), True, False)
    name, quoted = _NAME.match(lead), found.re in _LITERAL
    if not quoted and value.startswith("="):  # a Makefile's `NAME:=value`, whose value is text and never code
        value, quoted = value[1:], True
    return (name.group(1) if name else lead), value, quoted, found.re is _KEYED_VALUE


def _basic(value: str) -> tuple[str, str]:
    """What `Basic` carries, as the name and the value to weigh: base64 of a name, a colon and a password. The
    password, which a person chose, whatever the name, since Azure DevOps takes a token with none; the name as a
    token where no password follows, as a service that takes a key alone writes it, unless it is an address, which
    names a person; and a blank, which holds no secret, where it decodes as no such pair. Measured: `Basic
    base64_encoded_creds`, a documentation's words, was a finding; and read by the branch's reviews, a pair with no
    name or no password was none, and then `john.doe2@acme.io:` was one."""
    try:
        name, colon, password = base64.b64decode(value, validate=True).decode("utf-8").partition(":")
    except ValueError:  # no base64, or no text
        return "password", ""
    if not colon or password:
        return "password", password
    return "token", "" if "@" in name else name


#: A value that only stands for a secret: a run of one character, `****` or `...` among them; the word that names its
#: field, `password` or `secret`; a word saying it is to be replaced; one holding the stand-in for what is hidden or
#: blanked, `[REDACTED]`; or a key that documentation cut short or masked, `hf_...`, `sk-1****cdef`, `6xxxxxxx`.
#: Measured: 11 of 17 such values were flagged as blockers by name, `"changeme"` and `"REPLACE_ME"` among them; the
#: field's own word, five times in ADK's source, was never a credential: an enum's `PASSWORD = "password"`, a
#: docstring's `client_secret="secret"`, a comment; nor were the cut and the masked keys of four projects' docstrings.
_PLACEHOLDER = re.compile(
    r"(?i)(.)\1*|change[-_ ]?me|replace[-_ ]?me|your[-_ ].*|.*[-_ ]here|example.*|dummy.*|placeholder.*|redacted"
    r"|pass(?:word|wd)?|pwd|secret|token|key|.*\[REDACTED\].*|.*(?:\.\.\.|…)|.*(?:[*•]{3}|xxxx).*"
)
#: A password that only masks one, at any host: `****`, `xxxx`, `...`.
_MASK = re.compile(r"\*+|x+|X+|\.+|…+|•+")
#: The names RFC 2606 keeps for documentation and tests, each with its dot: a credential to one opens nothing. A host
#: named `test` alone is a compose service's, and a real password to it opens one.
_EXAMPLE_HOST = re.compile(r"(?i)(?:[\w-]+\.)*example\.(?:com|net|org)|(?:[\w-]+\.)+(?:example|test|invalid)")
#: A host a machine names for itself: no dot in its name, `localhost` or a compose service, a loopback address, or
#: Docker's name for the host it runs on. A placeholder password to one stands for a developer's own.
_LOCAL_HOST = re.compile(r"(?i)[\w-]*|127(?:\.\d{1,3}){3}|0\.0\.0\.0|host\.docker\.internal")
#: A URL's credential as the url shape reads it, its password and its host apart.
_URL_CREDENTIAL = re.compile(r"(?i)" + _URL_LEAD + _STAND_IN + "(" + _URL_PASSWORD + r")@\[?([\w.-]*)")
_HOST_AFTER = re.compile(r"\[?([\w.-]*)")
#: A private key's header with an ellipsis where the key would be: a form's hint, or a docstring's.
_KEY_HINT = re.compile(_KEY_HEADER + r"(?:\\n|\s)*(?:\.\.\.|…)")
#: What an example is blanked with: the stand-in every shape skips, as it skips what redaction already hid, so no
#: shape and no named value is read from what is left of one.
_BLANK = "[REDACTED]"


def is_placeholder(value: str) -> bool:
    """Whether `value` only stands for a secret, `"changeme"` or `"****"`, and holds none; a blank holds none either.
    Read by review: blanks are a run of one character too, and stripped first they left the pattern nothing to match,
    so `passwd = " "`, written where a server takes no empty password, read as a password a person wrote."""
    stripped = value.strip()
    return not stripped or _PLACEHOLDER.fullmatch(stripped) is not None


def without_examples(text: str) -> str:
    """`text` with each credential that only shows a credential's shape blanked as `[REDACTED]`: a URL's to a
    documentation host, or with a mask for its password, or with a placeholder password to a host a machine names for
    itself, `localhost` or `127.0.0.1`; and a private key's header with an ellipsis for the key. Another host with such
    a password is a default credential, and a vendor's key in a URL is a key whatever its host: both stay. The rules
    weigh what is left, so a real key beside an example is still found: measured before, a line holding an example was
    let go whole. Redaction never calls this: it hides every shape, examples too."""
    return _KEY_HINT.sub(_BLANK, _URL_CREDENTIAL.sub(_unless_example, _URL_QUERY.sub(_query_unless_example, text)))


#: A URL with a query or a fragment, its host the first group and what follows its path the second: where a
#: documentation host's example credential is blanked. Read by an audit, and reproduced: read to its `#`, an example's
#: `#access_token=` was a blocker where its `?access_token=` was none. Its path is read 255 characters far, as a
#: query's digit is looked for: measured by the branch's review, on main too, a path read to the line's end from each
#: scheme's start took 4.5 s over 78 KB. A longer path's example is a finding, never a credential passed over.
_URL_QUERY = re.compile(
    r"(?i)\b[a-z][a-z0-9+.-]{0,40}://(?:[^\s/?#@\"'<>]*+@)?([^\s/?#:@\"'<>]++)"
    r"[^\s?#\"'<>]{0,255}+([?#][^\s\"'<>]*+)"
)


def _query_unless_example(found: re.Match[str]) -> str:
    """A URL's query with each named credential blanked where its host is a documentation's, as `_unless_example` does
    a password: read by review, `https://api.example.com/v1?api_key=...` was a blocker where the same key as the URL's
    password was not. Read by the second review, and reproduced: a vendor's key there is a key whatever its host, and
    a URL its query holds, a redirect's target, has a host of its own, so neither is blanked. The pattern reads each
    part once, none giving back what it read: an overlap of host and path took 17 s over a line of 80,000 characters."""
    url = found.group(0)
    if not _EXAMPLE_HOST.fullmatch(found.group(1)) or "://" in found.group(2):
        return url
    return _QUERY_SECRET.sub(lambda named: named[0] if vendor_shape(named[2]) else f"{named[1]}[REDACTED]", url)


def _unless_example(found: re.Match[str]) -> str:
    """A URL's credential blanked where it only shows one's shape, kept where it may open something. A vendor's shape
    comes before the URL's in the table, so a key as its user or its password is named first. A password may hold an
    `@`, and the host after the last one can be a query's: blanked only where it is an example read either way, to
    its first `@` or its last. Measured by review: a token in a URL to `api.example.com` was blanked with the URL; and
    read to the last `@` alone, `S3cret@api.acme.io?to=ops@example.com` was an example, and stopped at `?` or `#`,
    `Password@123#@sql.acme.io` was one: each a real credential that went unfound."""
    if vendor_shape(found.group(0)) != "url_credentials":
        return found.group(0)
    password, host = found.group(2), found.group(3)
    readings = [(password, host)]
    first, at, rest = password.partition("@")
    if at and (after := _HOST_AFTER.match(rest)):  # it matches any text: only `at` decides
        readings.append((first, after.group(1)))
    return _BLANK if all(_example(word, name) for word, name in readings) else found.group(0)


def _example(password: str, host: str) -> bool:
    """Whether a URL's credential opens nothing: to a documentation host, with a mask for a password, or with a
    placeholder password to a host a machine names for itself."""
    if _EXAMPLE_HOST.fullmatch(host) or _MASK.fullmatch(password):
        return True
    return _LOCAL_HOST.fullmatch(host) is not None and is_placeholder(password)


#: The endings of a name that is about a secret, never one: where it lives, what kind it is, how it is named, used,
#: counted or checked. Measured: 177 of 714 lines flagged in 2.1 million lines of published library code, none of them
#: a credential, carried one of these — `token_url`, `secret_name`, `password_field`, `TOKEN_TYPE`. Eight joined them,
#: `_action`, `_cost`, `_marker`, `_method`, `_profile`, `_scope`, `_source` and `_version`, read by review and
#: measured over the 2.4 million lines this project installs: 10 of the 26 major findings `lint` made of a password's
#: code outside tests stood under one, `token_endpoint_auth_method`, `TOKEN_COST`, `token_count_source`, and of the
#: 19,076 lines of any kind that hold one, `named-secrets` answers for each as before.
ABOUT = (
    "_action", "_arn", "_cost", "_endpoint", "_env", "_expiry", "_field", "_file", "_format", "_header", "_help",
    "_id", "_kind", "_label", "_length", "_limit", "_marker", "_method", "_name", "_path", "_prefix", "_profile",
    "_ref", "_regex", "_scope", "_seconds", "_source", "_type", "_uri", "_url", "_version",
)  # fmt: skip
#: A token a name says is no credential: a page's cursor, or a form's guard against forged requests, which a URL
#: carries in the open. Read by review: `?pageToken=` and `?csrf_token=` in a README were blockers.
_NOT_CREDENTIAL = re.compile(r"(?i)(?:page|cursor|continuation|sync|csrf|xsrf|csrfmiddleware)[_.-]?token$")
#: A name whose value a person chooses: a password or a passphrase.
_CHOSEN = re.compile(r"(?i)passw(?:or)?d|pwd|" + _PASSPHRASE)
#: A name that says a secret, and one that says a key by its kind, or credentials: each as a whole word of the name.
_BY_WORD, _BY_KIND = (
    re.compile(rf"(?i)(?:{words})(?:[_.-]|$)") for words in (f"{_SAID_WORDS}|{_PASSPHRASE}", _KIND_WORDS)
)
#: One run of hex's or base64's letters, long enough to tell a key a machine makes from a name: shorter, a random key
#: and `ecdsa-p256-sha256` read alike. A UUID is none: a key store's id for a key, which opens nothing.
_KEY_RUN = re.compile(r"(?!(?i:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\Z)[A-Za-z0-9+/_-]{20,}={0,2}")
#: How long a word of such a key is on average, at most, as `_WORDS` splits it: a key changes between capitals, letters
#: and digits every few characters, and a variable, an algorithm or a path holds words. Measured on random keys, from
#: 84% of hex's of twenty characters to over 99% of base64's of forty are under it, and of 1,645 strings and names of
#: the installed packages with a digit, 92, each sampled a hash, a UUID, a token or an identifier a machine made.
_KEY_WORD_MAX_CHARS = 2.75
#: A value's words, `apiKey`, `api_key` and `API-KEY` alike: runs of capitals, of letters, of digits.
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
#: A word a name says secret with, among a value's words joined by `_`: a value that holds one names a secret. Of the
#: plurals `passwords` alone, as a form's message says it, `"Passwords do not match"`: a vendor's key opens with
#: `tokens_`. Read by review: asked anywhere in a word, `passwords` let go of `"passwordstrong horse battery"`.
_SECRET_WORD = re.compile(r"(?:^|_)(?:" + _SAID_WORDS + r"|passwords)(?:_|$)")
#: The same word as a name's last, which says the value is the secret itself.
_SECRET_LAST = re.compile(r"(?:^|_)(?:" + SECRET_WORDS + r")$")
#: A token a variable's name says is no secret: a place in a list of pages, a tokenizer's marker, a hash of one. Read
#: by review over installed libraries: `next_token`, `eos_token` and `hashed_token` were each named a credential.
_NO_SECRET = re.compile(r"(?:^|_)(?:hashed|starting|next|prev|previous|eos|bos|pad|unk|sep|cls|mask)_token$")
#: What sets a value's words apart, as a label's are: `my_secret_key`, `Show password`.
_SEPARATOR = re.compile(r"[\s_.\-/]")
#: Code where a literal would stand: a chain of attributes, `raw_credential.oauth2.client_secret`, or a name passed on
#: as an argument, `aws_session_token=s3_aws_session_token,`; unquoted alone, as a quoted value is a literal.
_CODE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+[,)\]]*|[A-Za-z_]\w*[,)\]]+")
#: A number, a price per token or a count: no credential a machine makes. One way to split a run of digits: measured
#: by review, `\d+\.?\d*` had two and tried each on a failed match, 20,000 digits and a letter taking 6.9 s.
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
#: Marks of code, which no key's alphabet holds — base64's, hex's, a UUID's, Django's symbols: what a minified bundle
#: spans between two of its strings, `+(0,S.parse)(e))}finally{m(!1)}`.
_CODE_MARK = re.compile(r"[{};]")
#: The scheme an authorization header names before its token, `Bearer `: the token after it, one run to the value's
#: end, is what is weighed. Before prose, `"Token is invalid"`, the word is a label's.
_SCHEME = re.compile(r"(?i)\A(?:bearer|basic|token)\s+(?=\S+$)")
#: The shortest credential a machine makes: shorter is a documentation's example, `sk-1234`.
MADE_MIN_CHARS = 8


def names_secret(name: str) -> bool:
    """Whether a variable's or an attribute's own `name` says its value is a secret: its last word is one a secret goes
    by, `access_token`, `db_password`, `apiKey`, `SECRET_KEY` or `private_key`, and it is no cursor's, form guard's,
    tokenizer's or hashed token. A name that holds the word before its end, `token_count` or `password_hint`, says
    something about one, and `tokens` counts them."""
    words = "_".join(_WORDS.findall(name)).lower()
    if _NOT_CREDENTIAL.search(name) or _NO_SECRET.search(words):
        return False
    return _SECRET_LAST.search(words) is not None


def holds_no_secret(name: str, value: str, quoted: bool) -> bool:
    """Whether `value`, given to `name`, is ruled out as the credential the name says by what the two are, whatever
    its characters: a name about one, `token_url`, a placeholder, code, or a label that names a secret and holds none.
    Apart from `is_credential`, which also asks a digit of what a machine makes: a rule that names a secret of letters
    alone tells the two answers apart."""
    if name.lower().endswith(ABOUT) or _NOT_CREDENTIAL.search(name) or is_placeholder(value):
        return True
    if not quoted and _CODE.fullmatch(value):
        return True
    made = _SCHEME.sub("", value)
    digit = any(char.isdigit() for char in made)
    words = "_".join(_WORDS.findall(made)).lower()
    # `"OPENAI_API_KEY"`, `"my_secret_key"`, `"Show password"`: a label, where `"password123"` is not
    if _SECRET_WORD.search(words):
        return not digit or _SEPARATOR.search(made) is not None
    # `passphrase = "Enter passphrase"`: a password holding that word is a password still
    return not digit and all(re.search(_PASSPHRASE, text) for text in (words, name.lower()))


def _made_key(name: str, value: str) -> bool:
    """Whether `value`, given to a name that says a key by its kind, is one a machine made: its shape is a key's, and no
    name's, algorithm's or path's, and `name` says no id or fingerprint of one, `signing-key-id` in YAML among them."""
    if re.sub(r"[.-]", "_", name).lower().endswith((*ABOUT, "_fingerprint")):
        return False
    return bool(_KEY_RUN.fullmatch(value)) and len(value) < _KEY_WORD_MAX_CHARS * len(_WORDS.findall(value))


#: A password as Google writes one for an app. Measured: each password with blanks that public code gives a name, 17 of
#: them, was one.
_APP_PASSWORD = re.compile(r"[a-z]{4}(?: [a-z]{4}){3}")


def _is_message(value: str) -> bool:
    """Whether `value`, given to a password's name by a key in brackets or a read of the environment, is a form's
    message or `"Not Set"`, and no password: several words, or a letter outside ASCII, `errors["password"] = "This field
    is required"`. Measured on 928 values public code gives so in five programming languages: of the 268 such that say
    no password themselves, 248 were a message, 17 an app's password and 3 a list of users. Asked of these two forms
    alone, which were read last: read by review, asked of a dictionary's value too, it let go passwords that were found
    before. Read by four reviews, each reproduced: a test of how a message looks, by its capital, its digits or its
    place on the line, let go of a password or made a blocker of a message. So a token behind its scheme, `Bearer ...`,
    is let go too where its name says password as well: told by its digit, it made a blocker of `"Token v2"`."""
    words = value.strip()
    several = " " in words or any(char.isalpha() and not char.isascii() for char in words)
    return several and _APP_PASSWORD.fullmatch(words) is None


def is_credential(name: str, value: str, quoted: bool, written: bool, keyed: bool = False) -> bool:
    """Whether `value`, given to `name`, can be the credential the name says: never a name about one, a placeholder,
    code, a label that names a secret and holds none, or a form's message where the name is `keyed`, as `named_at` says;
    a password a person wrote, whatever its words; else what a machine makes, one run of eight characters or more, a
    digit among them, no number and no mark of code. Under a name that says only a key's kind, or credentials, it also
    has a key's shape. Read by review, each reproduced: a path, a cloud's address, an algorithm and a variable's name
    were blockers there."""
    if holds_no_secret(name, value, quoted) or (keyed and _CHOSEN.search(name) and _is_message(value)):
        return False
    made = _SCHEME.sub("", value)
    digit = any(char.isdigit() for char in made)
    if written and _CHOSEN.search(name):
        return True
    if _BY_KIND.search(name) and not _BY_WORD.search(name):
        return digit and _made_key(name, made)
    return (
        digit
        and len(made) >= MADE_MIN_CHARS
        and not any(char.isspace() for char in made)
        and not _NUMBER.fullmatch(made)
        and not _CODE_MARK.search(made)
    )
