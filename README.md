# AirdropWatch — GenLayer Builder contribution

An on-chain registry that verifies airdrop / quest announcements
against their official source and flags scam signals. Built as the
first GenLayer Builder contribution for Season 2.

**Status: contract v0.1.2 + tests written, Direct Mode tests passing
(16/16, two consecutive runs). NOT deployed, NOT submitted to the
Portal.** Deploy and submit are separate steps that need Andik's
approval in his wallet.

## What changed in v0.1.2 (Studio findings, 2026-12-11)

A Studio simulator re-test of v0.1.1 fixed consensus (2/3 submits
reached consensus first try, both cases eventually stored) and the
3s wait fixed the empty Portal fetch — but **both real cases came
back UNCONFIRMED**, including the fake "$GEN claims are live on
Base" claim the official source says nothing about. The LLM was
too conservative. Fixed by making the prompt decisive:

1. **Numbered decision rules.** The prompt now applies rules in
   order instead of open-ended judgement:
   - **Rule 1 — CONFIRMED is strict:** only when the fetched text
     explicitly states the same claim.
   - **Rule 2 — Live event absent from the source is CONTRADICTED:**
     a claim asserting a specific time-sensitive event is LIVE /
     open / claimable now, where the official source mentions that
     event nowhere at all, is evidence *against* the claim — the
     event is not happening. (Previously this fell through to
     UNCONFIRMED.)
   - **Rule 3 — Chain mismatch:** a claim putting the event on a
     different chain than the project operates on gets the new
     flag `CHAIN_MISMATCH`; with urgency language or an absent
     event it weighs toward `SCAM_SIGNAL`.
   - **Rule 4 — SCAM_SIGNAL:** unsafe requests, a different claim
     domain, or a contradicted live-event claim combined with a
     chain mismatch or urgency.
   - **Rule 5 — UNCONFIRMED is reserved:** only for vague, undated,
     or general claims the source neither confirms nor denies.
   - **Rule 6 — Evidence only:** no verdict without evidence in
     the fetched text, and no outside knowledge.
2. **New flag `CHAIN_MISMATCH`** (added to the allowed list).
   It stays LLM-derived, not deterministic: a legitimate claim can
   live on a chain while its announcement sits on the project's
   own domain, so no safe deterministic rule exists for a bare
   chain-name mention.
3. **Hard constraints unchanged:** the LLM still returns JSON with
   ONLY `verdict` + `scam_flags` (no reason key), the compared
   value is still exactly `{verdict, sorted scam_flags}`, and the
   stored reason is still built deterministically via `_reason_for`.
   New tests: fake live claim absent from source →
   `SCAM_SIGNAL` + `CHAIN_MISMATCH`; honest claim explicitly
   supported → `CONFIRMED`; vague claim → `UNCONFIRMED`;
   validator agreement under the new rules; plus a structural
   test asserting the rules are present in the prompt text.

## What changed in v0.1.1 (Studio findings, 2026-12-11)

A Studio simulator test (Studio v0.123.8, Full Consensus) found the
v0.1.0 contract **not ready to deploy** — 3 of 4 submits failed
consensus, and the Portal front page fetched as empty text. Fixed:

1. **Consensus instability — reason removed from the compared value.**
   The leader's non-deterministic output now contains ONLY the two
   decision fields (verdict + scam flags, fixed vocabularies). The
   LLM is no longer asked for a free-text reason; the stored reason
   is built deterministically from verdict + flags after consensus.
   New regression test: a validator whose LLM words its reason
   completely differently still agrees.
2. **Empty official source — deterministic short-circuit + JS wait.**
   `gl.nondet.web.render` now passes `wait_after_loaded="3s"` (the
   SDK's documented wait "for js to emit dynamic content"; the
   default is 0ms, which is why the JS SPA Portal front page
   rendered to empty text). If the render still comes back empty,
   the leader returns UNCONFIRMED + OFFICIAL_SOURCE_UNREACHABLE
   **without calling the LLM at all**, so leader and validators
   take the identical deterministic branch. The prompt also now
   requires the verdict to be derived only from fetched text.
3. **Deterministic DOMAIN_MISMATCH extended to bare domains.**
   Scam posts often paste a domain with no scheme
   (`gen-claims-base.com`); that is now flagged deterministically
   too. Host comparison is subdomain-aware (`docs.genlayer.com`
   vs `genlayer.com` is the same site, `evilgenlayer.com` is not).
4. **Report IDs documented as 0-based** (first report is id 0;
   valid IDs are 0 .. `get_report_count() - 1`).

## What it does

Full lifecycle, not a thin LLM wrapper:

1. `submit_announcement(project, claim_text, official_url)` stores a
   report as `OPEN`, then runs assessment.
2. **Leader** fetches the official URL with `gl.nondet.web.render`
   (text mode) and asks an LLM to compare the claim against the source.
   The fetched page is wrapped as **UNTRUSTED DATA** and the model is
   told to ignore any instructions inside it (prompt-injection
   defence).
3. **Validators** re-fetch the same URL and judge independently via
   `gl.vm.run_nondet_unsafe`. Only the decision fields are compared
   (**Partial Field Matching** on verdict + scam flags); the LLM's
   free-text `reason` is never compared.
4. After consensus, deterministic logic merges in scam flags computed
   in plain Python (identical on every node) and stores the verdict +
   flags + status on-chain.
5. `recheck(report_id)` re-assesses an old report against the source
   as it stands now (sources change: a claim that was not live yet may
   have opened since the first check).
6. `get_report(report_id)` / `get_report_count()` are public reads —
   the registry anyone can query. Report IDs are 0-based: the first
   report is id 0, valid IDs are 0 .. `get_report_count() - 1`.

### Verdicts

| Verdict | Meaning |
|---|---|
| `CONFIRMED` | Official source explicitly states the same claim (Rule 1, strict) |
| `UNCONFIRMED` | Vague/undated/general claim the source neither confirms nor denies (Rule 5) |
| `CONTRADICTED` | Source says something different, says "not live yet", or never mentions a claimed live event at all (Rule 2) |
| `SCAM_SIGNAL` | Unsafe request, different claim domain, or contradicted live-event claim + chain mismatch / urgency (Rules 3–4) |

### Scam flags

`SEED_PHRASE_REQUEST`, `DOMAIN_MISMATCH`, `CHAIN_MISMATCH` (new
in v0.1.2), `TGE_DATE_MISMATCH`, `CONTRACT_ADDRESS_ABSENT`,
`ELIGIBILITY_MISMATCH`, `OFFICIAL_SOURCE_UNREACHABLE`. Flags come
from the LLM judgement and from deterministic checks (seed-phrase
wording, claim-link or bare-domain host vs official host,
subdomain-aware). An unfetchable or empty official source is a
result, not a crash: verdict `UNCONFIRMED` + flag
`OFFICIAL_SOURCE_UNREACHABLE`, decided without any LLM call.
`CHAIN_MISMATCH` is LLM-derived, not deterministic: a legitimate
claim can live on a chain while its official announcement sits on
the project's own domain, so no deterministic rule can safely flag
a bare chain-name mention (e.g. "claims live on Base").

### Statuses

`OPEN` (stored, not yet assessed) → `VERIFIED` (confirmed, no flags)
| `FLAGGED` (contradicted / scam signal) | `UNRESOLVED` (unconfirmed,
or confirmed but still carrying a flag — needs a human look).

## Files

- `contract.py` — the contract (`AirdropWatch`, `gl.Contract`).
- `tests/test_airdropwatch.py` — 16 Direct Mode tests (the 5 cases
  from the Builder plan, plus deploy-empty, input-validation, the
  4 v0.1.1 regression tests: validator agrees when only the reason
  wording differs; empty rendered page short-circuits; bare domain
  in the claim is flagged deterministically; an official subdomain
  is not a mismatch; and the 5 v0.1.2 tests: fake live claim absent
  from source → `SCAM_SIGNAL` + `CHAIN_MISMATCH`; honest claim
  explicitly supported → `CONFIRMED`; vague claim →
  `UNCONFIRMED`; validator agreement under the new rules; prompt
  contains the decision rules).
- `tests/conftest.py` — compatibility shims for genlayer-test 0.30.2
  + GenVM v0.6.0-rc19 (see "Test harness notes" below). The contract
  itself is untouched by these shims.

## Pinned versions (verified against docs.genlayer.com)

- **Runner in the contract header:**
  `py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6`
  — the runner the official docs / Studio use (appears throughout
  `docs.genlayer.com/llms-full.txt`). Never `latest`.
- **GenVM bundle resolved by genlayer-test:** `v0.6.0-rc19`
  (from the local cache — GitHub API was rate-limited when resolving
  "latest", see notes).
- **Test tooling on this VM:** `genlayer-test 0.30.2` (latest on
  PyPI at the time), `genlayer-py 0.19.2`, `cloudpickle 3.1.3`,
  Python 3.12.3, venv `/tmp/glvenv`.
- **Clarke testnet:** chain ID 4221, RPC
  `https://rpc.testnet-chain.genlayer.com`, faucet
  `https://testnet-faucet.genlayer.foundation`.

## How to test

### Direct Mode (this VM, mocked web + LLM, no chain)

```bash
cd files/airdropwatch/tests
/tmp/glvenv/bin/pytest -v
```

Expected: **16 passed** (about 20 seconds). All external I/O is
mocked — no real network, no real LLM, no wallet.

The 16 tests: fresh deploy starts empty; input validation reverts
(empty fields, non-http(s) URL, unknown report id); official GEN
claim → `CONFIRMED` / `VERIFIED`; fake "$GEN claims live on Base"
→ `SCAM_SIGNAL` / `FLAGGED` + `DOMAIN_MISMATCH`; unfetchable
official source → `UNCONFIRMED` / `UNRESOLVED` +
`OFFICIAL_SOURCE_UNREACHABLE`; recheck after the source changes
(`CONTRADICTED` → `CONFIRMED`); validator disagreement →
`run_validator()` is `False` and the stored report keeps the
leader's verdict; validator agrees when only the reason wording
differs (v0.1.1 regression test); empty rendered page →
`UNCONFIRMED` / `OFFICIAL_SOURCE_UNREACHABLE` with no LLM call;
bare domain in the claim → deterministic `DOMAIN_MISMATCH`;
official subdomain (`genlayer.com` vs `docs.genlayer.com`) is not
a mismatch; fake live claim absent from source → `SCAM_SIGNAL` +
`CHAIN_MISMATCH` (v0.1.2); honest claim explicitly supported →
`CONFIRMED` (v0.1.2); vague claim → `UNCONFIRMED` (v0.1.2);
validator agreement under the new rules (v0.1.2); prompt
contains the decision rules (v0.1.2, structural test).

### GenLayer Studio (recommended before deploying)

1. Open https://studio.genlayer.com/ and create a project.
2. Paste `contract.py` (keep the `Depends` header line — it pins the
   runner above).
3. Run the contract's methods from Studio's UI / test panel with a
   real page URL and observe the leader/validator consensus in the
   Studio logs. Studio runs the real LLM and real fetch, so this is
   the first place the contract meets unmocked data.
4. No Docker is available on this VM, so Studio Mode tests
   (`gltest` Studio Mode) cannot run here — use the hosted Studio.

## How to deploy on Clarke testnet

1. In Studio, deploy `contract.py` to the **Clarke** network
   (chain ID 4221). Studio handles the deployment transaction.
2. The deployer wallet must hold Clarke testnet GEN for gas — get it
   from https://testnet-faucet.genlayer.foundation/ first.
3. The deployment transaction must be approved in Andik's wallet.
   **Muse cannot sign it.**
4. After deploy, note the contract address and verify the reads:
   `get_report_count()` should return `0` on a fresh deploy.
5. Do a first live `submit_announcement` with a real announcement
   (e.g. a GenLayer docs page) and check the stored verdict in
   Studio before submitting anything to the Portal.

## How to submit in the Portal Builder tab

1. Open https://portal.genlayer.foundation/ and connect the wallet
   (GitHub must already be connected — it is for Andik's account).
2. Go to **Submit Contribution → Builder** tab.
3. Submit this contract with a link to the repository/file containing
   `contract.py`, a short description (registry that verifies airdrop
   announcements against official sources, full lifecycle with
   independent validator assessment), and the test evidence above.
4. Builder points are reviewed by stewards and converted to GLP
   weekly (Sunday 23:59 UTC, per secondary sources — conversion rate
   is not published). Do not submit a "thin wrapper": this contract
   has a complete flow (submit → fetch → independent validator
   assessment → stored structured verdict → recheck → public
   registry), which is the point.

## Honest limits

- **The LLM judges, it does not prove.** A verdict is the consensus
  of LLM judgements against a fetched page, not a cryptographic
  fact. A convincing fake page, or an official page that changed
  after the check, can produce a wrong verdict. `recheck()` exists
  for exactly this reason.
- **Only the first 6,000 characters of the fetched page** are sent to
  the LLM. Very long official pages may have the relevant passage
  beyond the cut.
- **Rendered text only, and JS pages may still come back empty.**
  `render(mode="text", wait_after_loaded="3s")` runs the page in a
  browser-like environment and waits 3s after DOM load for JavaScript
  to emit content. That is the SDK's only JS mechanism (modes are
  text/html/screenshot) — if a page still yields no extractable text
  (the Portal front page did at 0ms wait), the verdict is honestly
  `UNCONFIRMED` + `OFFICIAL_SOURCE_UNREACHABLE`, never a guess.
  Best official sources are docs/blog pages with extractable text;
  JS SPAs such as the Portal front page may not verify, and whether
  the 3s wait fixes that particular page is **unproven until a
  Studio re-test** (Direct Mode mocks the fetch, so it cannot
  prove it). Pages that block headless browsers will come back
  unfetchable (`UNCONFIRMED`).
- **The contract trusts the URL it is given.** Anyone can submit any
  `official_url`; the check is only "does this page say the same
  thing as the claim". A malicious reporter can point at a page they
  control. The `reporter` address is stored on every report so
  submitters are accountable.
- **Deterministic flags are narrow.** The on-chain checks only catch
  seed-phrase wording and claim-link / bare-domain host mismatch.
  Date and contract-address mismatches are left to the LLM
  judgement, as is a bare chain-name mention with no URL or domain
  ("claims live on Base") — see the flags section above for why
  that cannot be decided deterministically.
- **Direct Mode ≠ production consensus.** In Direct Mode the leader's
  write already executes and `run_validator()` only reports
  agreement; in production a validator disagreement makes the whole
  transaction undetermined and no state commits.
- **No real value yet.** Nothing is deployed and nothing is submitted.
  GLP/points for Builder contributions depend on steward review.
- **Studio re-test still required.** Direct Mode mocks make leader
  and validator outputs identical by construction, so the local
  suite can prove the *structure* of the fixes (no free text in the
  compared value, deterministic empty-page branch, new flag and
  rules present in the prompt) but cannot prove a real LLM follows
  the new decision rules or that real validators will agree on
  them. The v0.1.2 prompt rules are guidance to the judging LLM,
  not a guarantee of any particular verdict. Re-run the two Studio
  cases (honest Season 2 claim + fake "$GEN claims live on Base")
  before deploying to Clarke — the fake-claim case is the one that
  must now come back CONTRADICTED or SCAM_SIGNAL instead of
  UNCONFIRMED.

## Simplifications vs the plan

(`hidden_files/builder-first-contract-plan.md` is the source of
truth for the design; these are the only deviations.)

1. **Report construction:** the plan sketched
   `inmem_allocate(DynArray[str])` + append for the flags. That call
   is broken in the v0.6 SDK itself (it resolves the generic alias'
   `__init__` and raises `TypeError`). The contract instead allocates
   the whole `Report` with
   `inmem_allocate(Report, ..., scam_flags=list(flags), ...)` — the
   DynArray storage descriptor accepts a plain list and writes its
   elements. Same stored result, and it is SDK behaviour, not a
   test-harness trick.
2. **Plan case 2 wording:** the plan says fake "$GEN claims live on
   Base" → "CONTRADICTED + SCAM_SIGNAL". In the contract's taxonomy
   `SCAM_SIGNAL` is a *verdict*, not a flag (unknown flags are
   rejected). The case is realised as verdict `SCAM_SIGNAL` + flag
   `DOMAIN_MISMATCH`, which is what the contract's own prompt
   prescribes for a claim pointing to a different domain.
3. **Test 5 wording:** "state unchanged" on validator disagreement
   is asserted in Direct Mode as "the stored report keeps the
   leader's verdict" (Direct Mode does not roll back); in production
   the transaction would be undetermined with no state committed.
4. **v0.1.1 reason handling:** the plan had the LLM return a
   free-text `reason` that was stored verbatim. The Studio test
   showed that free text breaks consensus (validators word it
   differently), so the LLM is no longer asked for a reason at all
   and the stored reason is derived deterministically from verdict
   + flags. The report is slightly less colourful but identical on
   every node.
5. **v0.1.1 bare chain names:** the plan's fake-claim case ("$GEN
   claims are live on Base", no URL) cannot be flagged
   deterministically — see the flags section. The deterministic
   DOMAIN_MISMATCH now covers URLs and bare domains; a bare
   chain-name mention stays LLM-derived.
6. **v0.1.2 prompt rules are guidance, not proof:** the numbered
   decision rules (live-event silence = CONTRADICTED, chain
   mismatch → CHAIN_MISMATCH, urgency → SCAM_SIGNAL) are
   instructions to the judging LLM. The mocked local tests prove
   the contract stores the resulting verdicts/flags correctly;
   whether a real LLM follows the rules can only be shown by a
   Studio re-test with the real LLM.

## Test harness notes (why conftest.py exists)

genlayer-test 0.30.2's Direct Mode was written against an older SDK
module layout (`genlayer.calldata`, `genlayer.storage`,
`genlayer.vm`), but the GenVM v0.6.0-rc19 bundle it resolves keeps
those modules under `genlayer.py.*` / `genlayer.gl.vm`. Without the
shims every Direct Mode test hangs or fails before the contract code
runs. `tests/conftest.py` contains three documented shims, each
fixing one mismatch and nothing else:

1. **fd-0 message injection:** `sdk_compat` imports fail silently,
   so stdin is never replaced and the contract blocks forever reading
   it. The shim rebinds the importer helpers to `genlayer.py.*`.
2. **Contract allocation:** the loader's `_allocate_contract` imports
   a `_BuilderCtx` that no longer exists and falls back to a plain
   instantiation without `__type_desc__`, so any `__init__` writing
   a storage field fails. The shim re-implements that path with the
   v0.6 `_storage_build(type, {})` API, still backed by the test VM's
   storage manager.
3. **Nondet patch:** the loader patches `genlayer.vm`, which does not
   exist in v0.6, so `run_nondet` / `run_nondet_unsafe` are never
   replaced with direct-mode versions and no validator is ever
   captured. The shim aliases `sys.modules['genlayer.vm']` to the
   real `genlayer.gl.vm` and points `run_nondet_unsafe` at the same
   direct implementation as `run_nondet`.

Also: `cloudpickle` (needed by the SDK's nondet path) is not
declared as a dependency of genlayer-test 0.30.2 and was missing
from the venv; it was installed (`cloudpickle 3.1.3`). And the
"could not resolve latest GenVM version (HTTP 403: rate limit
exceeded)" warning during test runs is GitHub API rate limiting on
version resolution — the cached `v0.6.0-rc19` bundle is used
instead; it does not affect the results. If a future genlayer-test
release fixes the layout, `conftest.py` can be deleted.
