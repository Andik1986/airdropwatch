"""Direct Mode tests for the AirdropWatch Intelligent Contract.

Run from this directory with the genlayer-test venv:

    /tmp/glvenv/bin/pytest -v

(See ``conftest.py`` for the compatibility shim this suite needs on
genlayer-test 0.30.2 + GenVM v0.6.0-rc19.)

All external I/O is mocked: the official source page via
``direct_vm.mock_web`` and the assessing LLM via ``direct_vm.mock_llm``.
No real network, no real LLM, no chain, no wallet is touched.

The five cases come from the Builder plan
(``hidden_files/builder-first-contract-plan.md``):

1. Official GEN claim -> CONFIRMED / VERIFIED.
2. Fake "$GEN claims live on Base" -> CONTRADICTED + SCAM_SIGNAL / FLAGGED.
3. Unfetchable official source -> UNCONFIRMED / UNRESOLVED.
4. Recheck after the source changes -> verdict changes.
5. Validator disagreement -> run_validator() is False, and the stored
   report keeps the leader's verdict (the validator's differing
   judgement does not overwrite it). In production the whole
   transaction would be undetermined and no state would commit; in
   Direct Mode the leader's write has already executed, so the
   assertion is about what the stored state contains, not about a
   rollback that Direct Mode does not perform.

6. (v0.1.1) Validator agreement when ONLY the reason wording differs:
   the leader's output carries no free text at all, so a validator
   whose LLM words its reason differently still agrees — this is the
   regression test for the Studio failure where 3 of 4 submits
   failed consensus on reason wording alone.
7. (v0.1.1) Empty rendered page -> UNCONFIRMED /
   OFFICIAL_SOURCE_UNREACHABLE without any LLM call (the LLM mock
   would say CONFIRMED if it were reached).
8. (v0.1.1) Bare domain in the claim text (no scheme) triggers the
   deterministic DOMAIN_MISMATCH flag even when the LLM returns no
   flags.

9. (v0.1.2) Fake live claim absent from the official source ->
   CONTRADICTED or SCAM_SIGNAL with a flag (new prompt Rules 2-4:
   silence about a live event is evidence against it, and a
   chain mismatch plus urgency weighs toward SCAM_SIGNAL).
10. (v0.1.2) Honest claim explicitly supported by fetched text ->
    CONFIRMED.
11. (v0.1.2) Vague claim the source neither confirms nor denies ->
    UNCONFIRMED (Rule 5: UNCONFIRMED is reserved for vague claims).
12. (v0.1.2) Validator agreement still holds under the new rules
    when only the wording differs.
"""

import json
from pathlib import Path

import pytest

CONTRACT_PATH = str(Path(__file__).resolve().parent.parent / "contract.py")

GEN_DOCS_URL = "https://docs.genlayer.com/season-2"

# --- Mocked official source pages -------------------------------------

PAGE_NOT_LIVE_YET = (
    "GenLayer Season 2 opened on 26 October 2026 and is open to everyone, "
    "including wallets that were not eligible in Season 1. Points are called "
    "GLP. There is no GEN token claim live at the moment and no TGE date "
    "has been announced."
)

PAGE_CLAIMS_LIVE = (
    "GenLayer Season 2 is live. GEN token claims are now LIVE at "
    "genlayer.foundation/claim. The TGE date is 15 December 2026."
)

# --- Mocked LLM judgements (returned as JSON, like response_format="json") ---

LLM_CONFIRMED = json.dumps(
    {
        "verdict": "CONFIRMED",
        "scam_flags": [],
        "reason": "The claim matches the official source.",
    }
)

# NOTE on the plan's case 2 ("CONTRADICTED + SCAM_SIGNAL"): in the
# contract's taxonomy SCAM_SIGNAL is a *verdict*, not a flag (the flag
# list does not contain it; the contract rejects unknown flags). The
# fake Base claim is exactly what the contract's prompt calls a
# SCAM_SIGNAL verdict — "points to a different domain than the official
# source for claiming" — so the case is realised as verdict
# SCAM_SIGNAL + flag DOMAIN_MISMATCH.
LLM_SCAM_SIGNAL = json.dumps(
    {
        "verdict": "SCAM_SIGNAL",
        "scam_flags": ["DOMAIN_MISMATCH"],
        "reason": "The claim points to a different domain than the official source.",
    }
)

LLM_CONTRADICTED = json.dumps(
    {
        "verdict": "CONTRADICTED",
        "scam_flags": [],
        "reason": "The official source says no claims are live yet.",
    }
)


def _mock_page(direct_vm, body: str) -> None:
    direct_vm.mock_web(
        r"https://docs\.genlayer\.com.*",
        {"method": "GET", "status": 200, "body": body},
    )


def _mock_llm(direct_vm, response: str) -> None:
    direct_vm.mock_llm(r".*", response)


@pytest.fixture
def contract(direct_deploy, direct_vm):
    deployed = direct_deploy(CONTRACT_PATH)
    yield deployed
    direct_vm.clear_mocks()


# --- 0. Basics ----------------------------------------------------------


def test_deploy_starts_empty(contract, direct_vm):
    assert contract.get_report_count() == 0


def test_input_validation_reverts(contract, direct_vm):
    with direct_vm.expect_revert("non-empty"):
        contract.submit_announcement("", "Some claim", GEN_DOCS_URL)
    with direct_vm.expect_revert("non-empty"):
        contract.submit_announcement("GenLayer", "   ", GEN_DOCS_URL)
    with direct_vm.expect_revert("http://"):
        contract.submit_announcement("GenLayer", "Some claim", "ftp://example.com")
    with direct_vm.expect_revert("does not exist"):
        contract.recheck(0)
    with direct_vm.expect_revert("does not exist"):
        contract.get_report(0)
    assert contract.get_report_count() == 0


# --- 1. Official GEN claim -> CONFIRMED --------------------------------


def test_official_genlayer_claim_confirmed(contract, direct_vm):
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_CONFIRMED)

    report_id = contract.submit_announcement(
        "GenLayer",
        "GenLayer Season 2 opened on 26 October 2026 and is open to everyone.",
        GEN_DOCS_URL,
    )

    assert report_id == 0
    assert contract.get_report_count() == 1
    report = contract.get_report(0)
    assert report.project == "GenLayer"
    assert report.verdict == "CONFIRMED"
    assert report.status == "VERIFIED"
    assert list(report.scam_flags) == []
    # v0.1.1: the stored reason is built deterministically from the
    # verdict + flags — it is NOT the LLM mock's wording ("The claim
    # matches the official source."), which the contract now ignores.
    assert report.reason == "The official source states the same claim."
    assert report.reporter.as_bytes == direct_vm.sender
    # The validator re-fetches and re-judges independently, then agrees.
    assert direct_vm.run_validator() is True


# --- 2. Fake "$GEN claims live on Base" -> SCAM_SIGNAL / FLAGGED ------


def test_fake_base_claim_contradicted_and_flagged(contract, direct_vm):
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_SCAM_SIGNAL)

    contract.submit_announcement(
        "GenLayer",
        "GEN token claims are LIVE on Base! Claim your GEN now at "
        "https://gen-claims-base.com - connect your wallet to claim.",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "SCAM_SIGNAL"
    assert report.status == "FLAGGED"
    # DOMAIN_MISMATCH comes from the LLM and is also added by the
    # deterministic check (claim link host != official docs host);
    # the merge deduplicates it.
    assert list(report.scam_flags) == ["DOMAIN_MISMATCH"]
    assert report.reason == (
        "The announcement shows scam signals. Flags: DOMAIN_MISMATCH."
    )
    assert direct_vm.run_validator() is True


# --- 3. Unfetchable official source -> UNCONFIRMED ----------------------


def test_unfetchable_official_source_unconfirmed(contract, direct_vm):
    # No web mock is registered at all: render raises, and the leader
    # treats that as "cannot be confirmed" instead of crashing.
    _mock_llm(direct_vm, LLM_CONFIRMED)  # never reached; the fetch fails first.

    contract.submit_announcement(
        "GenLayer",
        "GenLayer Season 2 opened on 26 October 2026.",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "UNCONFIRMED"
    assert report.status == "UNRESOLVED"
    assert "OFFICIAL_SOURCE_UNREACHABLE" in list(report.scam_flags)
    assert report.reason == (
        "The official source could not be read, so the claim cannot be "
        "confirmed. Flags: OFFICIAL_SOURCE_UNREACHABLE."
    )
    # The validator re-runs the same fetch, fails the same way, agrees.
    assert direct_vm.run_validator() is True


# --- 4. Recheck after the source changes -> verdict changes -------------


def test_recheck_after_source_changes(contract, direct_vm):
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_CONTRADICTED)
    contract.submit_announcement(
        "GenLayer",
        "GEN token claims are now live.",
        GEN_DOCS_URL,
    )
    assert contract.get_report(0).verdict == "CONTRADICTED"
    assert contract.get_report(0).status == "FLAGGED"
    assert contract.get_report(0).reason == (
        "The official source contradicts the claim."
    )

    # The official source changes: claims are now live. Recheck.
    direct_vm.clear_mocks()
    _mock_page(direct_vm, PAGE_CLAIMS_LIVE)
    _mock_llm(direct_vm, LLM_CONFIRMED)
    contract.recheck(0)

    report = contract.get_report(0)
    assert report.verdict == "CONFIRMED"
    assert report.status == "VERIFIED"
    assert list(report.scam_flags) == []
    assert report.reason == "The official source states the same claim."
    assert direct_vm.run_validator() is True


# --- 5. Validator disagreement -> undetermined --------------------------


def test_validator_disagreement_undetermined(contract, direct_vm):
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_CONFIRMED)
    contract.submit_announcement(
        "GenLayer",
        "GenLayer Season 2 opened on 26 October 2026.",
        GEN_DOCS_URL,
    )
    assert contract.get_report(0).verdict == "CONFIRMED"

    # Swap the LLM mock so the validator judges the same evidence
    # differently from the leader.
    direct_vm.clear_mocks()
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_CONTRADICTED)

    assert direct_vm.run_validator() is False

    # The validator's differing verdict did not overwrite the stored
    # report: it still holds the leader's CONFIRMED / VERIFIED.
    report = contract.get_report(0)
    assert report.verdict == "CONFIRMED"
    assert report.status == "VERIFIED"


# --- 6. (v0.1.1) Validator agrees when ONLY the reason differs --------


def test_validator_agrees_when_only_reason_differs(contract, direct_vm):
    """Regression test for the Studio failure (2026-12-11): 3 of 4
    submits failed consensus because the leader's output still
    carried the LLM's free-text reason, and validators worded it
    differently even though verdict + flags matched.

    v0.1.1 asks the LLM for no reason at all, so the validator's
    differently-worded reason cannot break agreement — and the
    stored reason must be the deterministic one, not the LLM's.
    """
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_CONFIRMED)  # reason: "The claim matches..."
    contract.submit_announcement(
        "GenLayer",
        "GenLayer Season 2 opened on 26 October 2026 and is open to everyone.",
        GEN_DOCS_URL,
    )

    # The validator's LLM judges the same way but words its reason
    # completely differently.
    direct_vm.clear_mocks()
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(
        direct_vm,
        json.dumps(
            {
                "verdict": "CONFIRMED",
                "scam_flags": [],
                "reason": (
                    "Totally different wording that says the same "
                    "thing in completely other words."
                ),
            }
        ),
    )

    assert direct_vm.run_validator() is True

    report = contract.get_report(0)
    assert report.verdict == "CONFIRMED"
    assert report.status == "VERIFIED"
    # Deterministic reason, not either LLM wording.
    assert report.reason == "The official source states the same claim."


# --- 7. (v0.1.1) Empty rendered page -> UNCONFIRMED, no LLM call ------


def test_empty_rendered_page_is_unconfirmed(contract, direct_vm):
    """A JS SPA whose render comes back as empty text (HTTP 200,
    empty body) must short-circuit deterministically: the LLM is
    never called, so an empty fetch can never yield CONFIRMED or
    CONTRADICTED. The mock LLM below would say CONFIRMED if it were
    reached — the UNCONFIRMED verdict proves it was not.
    """
    _mock_page(direct_vm, "")  # HTTP 200, empty body.
    _mock_llm(direct_vm, LLM_CONFIRMED)

    contract.submit_announcement(
        "GenLayer",
        "GenLayer Season 2 opened on 26 October 2026.",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "UNCONFIRMED"
    assert report.status == "UNRESOLVED"
    assert list(report.scam_flags) == ["OFFICIAL_SOURCE_UNREACHABLE"]
    assert report.reason == (
        "The official source could not be read, so the claim cannot be "
        "confirmed. Flags: OFFICIAL_SOURCE_UNREACHABLE."
    )
    # The validator takes the same deterministic branch and agrees.
    assert direct_vm.run_validator() is True


# --- 8. (v0.1.1) Bare domain in the claim -> deterministic flag -------


def test_bare_domain_in_claim_flagged_deterministically(contract, direct_vm):
    """Scam posts often paste a bare domain with no scheme
    (gen-claims-base.com). The deterministic check must catch that
    even when the LLM returns no flags at all.
    """
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(
        direct_vm,
        json.dumps({"verdict": "SCAM_SIGNAL", "scam_flags": [], "reason": "x"}),
    )

    contract.submit_announcement(
        "GenLayer",
        "Claim your GEN now at gen-claims-base.com — connect your wallet!",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "SCAM_SIGNAL"
    assert report.status == "FLAGGED"
    assert list(report.scam_flags) == ["DOMAIN_MISMATCH"]
    assert direct_vm.run_validator() is True


def test_official_subdomain_is_not_a_mismatch(contract, direct_vm):
    """A claim pointing at the project's own domain in another form
    (genlayer.com vs the official docs.genlayer.com) is the same
    site, not a DOMAIN_MISMATCH.
    """
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_CONFIRMED)

    contract.submit_announcement(
        "GenLayer",
        "GenLayer Season 2 opened on 26 October 2026. Claim details at "
        "https://genlayer.com/season-2.",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "CONFIRMED"
    assert list(report.scam_flags) == []
    assert direct_vm.run_validator() is True


# --- 9-12. (v0.1.2) Decisive prompt rules ------------------------------

# NOTE on what these tests can and cannot prove: in Direct Mode the
# LLM is mocked, so the tests prove the *contract* accepts and stores
# the new verdicts/flags correctly (including the new CHAIN_MISMATCH
# flag) and that validators agree on them. They cannot prove a real
# LLM follows the new numbered rules — only a Studio re-test with a
# real LLM can. The prompt text itself is asserted separately below
# (test_prompt_contains_decision_rules) so a future edit cannot
# silently drop a rule.

LLM_FAKE_LIVE_CLAIM = json.dumps(
    {
        "verdict": "SCAM_SIGNAL",
        "scam_flags": ["CHAIN_MISMATCH"],
        "reason": "The claim says the event is live on Base but the "
        "official source mentions no such event.",
    }
)


def test_fake_live_claim_absent_from_source_flagged(contract, direct_vm):
    """(v0.1.2, Rule 2 + Rule 3 + Rule 4) The exact Studio case:
    "$GEN claims are live on Base, claim now" against an official
    source that says no GEN claim is live. Under the old prompt the
    real LLM answered UNCONFIRMED with no flags; under the new
    rules this is a contradicted live event on a different chain
    with urgency language — SCAM_SIGNAL + CHAIN_MISMATCH.
    """
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_FAKE_LIVE_CLAIM)

    contract.submit_announcement(
        "GenLayer",
        "$GEN claims are live on Base, claim now!",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "SCAM_SIGNAL"
    assert report.status == "FLAGGED"
    assert list(report.scam_flags) == ["CHAIN_MISMATCH"]
    assert report.reason == (
        "The announcement shows scam signals. Flags: CHAIN_MISMATCH."
    )
    assert direct_vm.run_validator() is True


def test_honest_claim_explicitly_supported_confirmed(contract, direct_vm):
    """(v0.1.2, Rule 1) A claim the fetched text explicitly states
    is CONFIRMED — the strict CONFIRMED bar is unchanged.
    """
    _mock_page(direct_vm, PAGE_CLAIMS_LIVE)
    _mock_llm(direct_vm, LLM_CONFIRMED)

    contract.submit_announcement(
        "GenLayer",
        "GEN token claims are now LIVE at genlayer.foundation/claim.",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "CONFIRMED"
    assert report.status == "VERIFIED"
    assert list(report.scam_flags) == []
    assert report.reason == "The official source states the same claim."
    assert direct_vm.run_validator() is True


def test_vague_claim_stays_unconfirmed(contract, direct_vm):
    """(v0.1.2, Rule 5) A vague, undated, general claim that the
    official source neither confirms nor denies stays UNCONFIRMED
    — UNCONFIRMED is reserved for exactly this, not for specific
    live-event claims (those are Rule 2).
    """
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(
        direct_vm,
        json.dumps(
            {
                "verdict": "UNCONFIRMED",
                "scam_flags": [],
                "reason": "The source does not discuss this.",
            }
        ),
    )

    contract.submit_announcement(
        "GenLayer",
        "GenLayer will change how airdrops work in the future.",
        GEN_DOCS_URL,
    )

    report = contract.get_report(0)
    assert report.verdict == "UNCONFIRMED"
    assert report.status == "UNRESOLVED"
    assert list(report.scam_flags) == []
    assert report.reason == (
        "The official source does not mention the claim, or the "
        "evidence is not enough."
    )
    assert direct_vm.run_validator() is True


def test_validator_agrees_under_new_rules(contract, direct_vm):
    """(v0.1.2, Rule 2 + Rule 3) Validator agreement still holds
    under the new rules when only the wording differs: the
    validator's LLM returns the same verdict + flags with a
    completely differently worded reason.
    """
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(direct_vm, LLM_FAKE_LIVE_CLAIM)
    contract.submit_announcement(
        "GenLayer",
        "$GEN claims are live on Base, claim now!",
        GEN_DOCS_URL,
    )
    assert contract.get_report(0).verdict == "SCAM_SIGNAL"

    direct_vm.clear_mocks()
    _mock_page(direct_vm, PAGE_NOT_LIVE_YET)
    _mock_llm(
        direct_vm,
        json.dumps(
            {
                "verdict": "SCAM_SIGNAL",
                "scam_flags": ["CHAIN_MISMATCH"],
                "reason": (
                    "Entirely different phrasing: the event is not "
                    "mentioned anywhere official and it names another "
                    "chain, with urgent wording."
                ),
            }
        ),
    )

    assert direct_vm.run_validator() is True
    report = contract.get_report(0)
    assert report.verdict == "SCAM_SIGNAL"
    # Deterministic reason, not either LLM wording.
    assert report.reason == (
        "The announcement shows scam signals. Flags: CHAIN_MISMATCH."
    )


def test_prompt_contains_decision_rules():
    """Structural guard: the v0.1.2 numbered decision rules must be
    present in the contract's prompt, and the compared JSON must
    still contain only verdict + scam_flags (no reason key). This
    test reads the contract source directly — it does not deploy
    anything — so a future prompt edit cannot silently drop a rule.
    """
    text = Path(CONTRACT_PATH).read_text()
    assert "CHAIN_MISMATCH" in text
    assert "Rule 2" in text and "CONTRADICTED" in text
    assert "Rule 3" in text and "CHAIN_MISMATCH" in text
    assert "Rule 5" in text and "UNCONFIRMED is reserved" in text
    assert "Rule 1" in text and "CONFIRMED is strict" in text
    # The prompt still demands JSON with only verdict + scam_flags.
    assert '{{"verdict": "<one of the four verdicts>", "scam_flags": ["..."]}}' in text
    assert 'do NOT\ninclude a "reason"' in text
