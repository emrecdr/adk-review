---
title: "A fix to the secret filter lets another secret through, and a check over real code does not show it"
status: active
date: 2026-12-29
applies_to:
  - "adk_review/core/secrets.py"
rule: "Change this file only with a comparison against the released version, over generated lines and over real code, and explain every line it no longer finds or hides, not a sample"
revisit_by: 2027-06-27
---

## What happened

The filter learned the names of more secrets: a passphrase, and a key by its kind, such as `signing_key`. The first
build was compared with the released version over 3.2 million real lines, and no finding was lost. Five code review
rounds followed. Each found a secret that an earlier step of the same work had let go.

| Step | What it no longer found | Found by |
|---|---|---|
| 853b647, the first build | a password whose value holds one of the new names | round 1 |
| d6d0dbf, the fix of round 1 | a password after `credentials: Credentials,` in a function's parameters | round 2 |
| d6d0dbf | a password after `if credentials:` | round 3 |
| d2f1a1d, the fix of round 3 | Vault's `secret-id`, and a token after `VAULT_TOKEN:=` | round 4 |
| d77804b, the fix of round 4 | a key after `SIGNING_KEY:=` | round 5 |

Each row was run again on the code of its commit. The fixes of rounds 2 and 3 were also compared over 60,000 generated
lines, and no finding was lost. The next round found a form that those lines did not hold.

## Why

The same patterns find a secret and hide it, in every format a repository holds. A new name or a wider shape changes
which name on a line takes a value. Real code holds hardly any password. So a comparison over real code shows false
findings, and it cannot show a password let go. Generated lines can, but only for the forms they hold.

Round 4's losses came from extras. The fix of round 3 also closed some older gaps, and those lines let the token go.

## Can a machine catch it?

In part. `tests/test_rules.py` holds each form above. A script can load the released file beside the new one, and print
each line that only one of them finds or hides. No such script stands in this repository. It cannot fail a build by
itself, since a change may let a line go on purpose: a person explains each one.

The generated lines need each name, in each format: Python, YAML, JSON, an env file, Go and a Makefile. They also need a
second name before the one that counts.
