---
type: Decision
title: A wire proxy replays what WDK answered, and refuses what it never saw
description: veupathdb.testing.wire records a host's WDK, EDA and VDI exchanges through a mitmproxy addon, replays them by key and write epoch, answers 418 for any request it holds no recording for, and refreshes a recording against a site by re-sending it with the minted ids mapped; a transport inside the clients and a plain HTTP replay server were rejected.
tags: [testing, e2e, replay, redaction]
generated: { by: claude-code/opus-5, at: 2026-11-24T00:00:00Z }
verified: { by: claude-code/opus-5, at: 2026-11-24T00:00:00Z }
status: stable
---

# What was decided

`veupathdb.testing.wire` is the replay a host's end-to-end suite runs against. It installs with
the `wire` extra (`mitmproxy`, `cryptography`) and runs as
`python -m veupathdb.testing.wire serve --mode replay|record`.
A recording proxy takes `--upstream <proxy URL>` and forwards every request through that
HTTP proxy, so a host outside a site's network records through a machine inside it; a
replaying proxy refuses one.
A recording proxy signs the test account in again at each test's `begin` (`--login-site`,
`WDK_TEST_EMAIL`, `WDK_TEST_PASSWORD`) and answers with that test's own token, so each test
is a new login when it is recorded, as each is a new user when it is replayed: a read a host
keeps per login, and the session a new login opens, are in every test's recording.

| part | what it holds |
|---|---|
| `key` | host, method, path, sorted query and the body after three normalizers: a UUID, an ISO-8601 datetime and a multipart boundary become constants. Numbers are never normalized. |
| `changes_user_state` (`wdk/_http.py`) | the closed write set: `PUT`, `PATCH`, `DELETE`, and the creates the clients send with `idempotent=False`, the EDA analysis create and the VDI upload. Every other `POST` is a read. |
| `replay` | per key, writes in order and reads at the current write epoch; a poll repeats the last read of its epoch, a read with none at its epoch takes the last one before it, and a read with none at or before its epoch takes the first one after it, because a write the read does not depend on can reach the site after it. A step id in a path or under `stepId` and `rootStepId` is keyed as the request that created it, so two steps made by one request are interchangeable; once a strategy create or a step-tree write places a step over inputs, it is keyed as its create and its inputs, because a combine's create names no input and two combines made by one request differ only by the tree they are placed in. A read every user is answered alike (`key.answers_every_test`: a definition or a site read of `held_reads`, the service root, the `/app` page, the EDA study list, a study and an entity count of it) that the test's own recording lacks is answered from any recording of it, and a test the recorder drops keeps those reads in the stack recording. |
| `addon` | the proxy. A token's `e2e_cassette` claim names the recording set; a request with no registered token reads `stack`. It answers `/users/current`, the OAuth JWKS (from a P-521 key made at start) and the OpenAI host itself, and never records them. A recording proxy does not write a test in which a request of the test had no answer from the site (the proxy answered the client 502 or the client left); `end` names each such request, because a replay answers what the site did not, and the test then takes another path. |
| `redact` | an `Authorization` key starts the word it is in (EDA's `actionAuthorization` is data), and a header line's value never starts an object or a list; every account value and every credential a test's own requests and answers carried is replaced before that test is written, and a guard that shares no pattern with the redactor refuses to write a recording in which any account value or any credential the run has seen is still found, in any encoding. |
| `refresh` | re-sends each recording to the site, maps every id a write minted into later requests, writes a consistent new set and a drift report. |

A request with no recording is answered with `418` and `X-Wire-Miss: 1`. WDK never sends 418, so
no client branch reads it, and it is a 4xx, so the client raises at once.

# Rejected

- **A transport inside the clients, switched by an environment variable.** It touches nine client
  constructions on a production path, and replay state would have to be shared between the api and
  worker processes of the host. The proxy holds it in one process.
- **Rewriting the site URLs to a plain HTTP replay server.** Record links, strategy URLs and the
  EDA and VDI origins derive from the site's scheme and host, so replay would change what a test
  asserts on.
- **Counting every non-search POST as a write.** Parameter refreshes, record reads and every EDA
  compute are POSTs; as writes they would move the epoch on a read and make two concurrent reads
  depend on their order.
- **A miss for a read the recording holds only after its epoch.** The epoch counts every write
  of the test, and a background job and a turn write independently, so the order in which a
  read and an unrelated write reach the site differs from run to run. The miss named no change
  in what the app sends.
