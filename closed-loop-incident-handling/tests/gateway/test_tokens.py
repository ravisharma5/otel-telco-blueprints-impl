"""Agent tokens: HS256 JWTs whose roles come from config/tool-roles.yml."""

from __future__ import annotations

import time

import jwt
import pytest
import yaml

from gw_support import AGENT

KEY = "k" * 48
NEVER_GRANTED = {"acknowledge_alarm", "clear_alarm", "comment_alarm", "create_ticket", "update_ticket"}
READ_ROLES = {
    "tmf642": {"tool:list_alarms", "tool:get_alarm"},
    "tmf621": {"tool:list_tickets", "tool:get_ticket"},
    "tmf628": {"tool:list_measurement_jobs", "tool:get_measurement_job", "tool:list_tracking_records"},
    "tmf639": {"tool:list_resources", "tool:get_resource"},
    "device": {"tool:device_show"},
    "classify": {"tool:classify_cause"},
}


def roles_of(claims: dict) -> dict:
    return {server: set(v["roles"]) for server, v in claims["resource_access"].items()}


@pytest.mark.parametrize("stage", ["shadow", "assist", "recommend", "act"])
def test_mint_builds_roles_from_the_role_file(stage):
    from gateway.tokens import mint, verify

    claims = verify(mint(AGENT, stage, KEY, ttl=60), KEY)
    assert claims["sub"] == AGENT
    assert claims["stage"] == stage
    roles = roles_of(claims)
    for server, expected in READ_ROLES.items():
        assert roles[server] == expected, server
    assert roles["action"] == {"tool:job_status", "tool:submit_action_request"}


def test_no_stage_grants_a_tmf_write_tool():
    from gateway.tokens import ROLES_FILE, mint, verify

    doc = yaml.safe_load(ROLES_FILE.read_text(encoding="utf-8"))
    for agent, spec in doc["agents"].items():
        for stage in spec["stages"]:
            claims = verify(mint(agent, stage, KEY, ttl=60), KEY)
            granted = {r.split(":", 1)[1] for v in claims["resource_access"].values() for r in v["roles"]}
            assert not granted & NEVER_GRANTED, (agent, stage)


def test_bad_signature_is_rejected():
    from gateway.tokens import TokenError, mint, verify

    token = mint(AGENT, "act", KEY, ttl=60)
    with pytest.raises(TokenError):
        verify(token, "x" * 48)
    head, body, sig = token.split(".")
    with pytest.raises(TokenError):
        verify(f"{head}.{body}.{sig[:-2]}AA", KEY)


def test_expired_token_is_rejected():
    from gateway.tokens import TokenError, verify

    now = int(time.time())
    token = jwt.encode({"sub": AGENT, "stage": "act", "iat": now - 120, "exp": now - 60, "resource_access": {}}, KEY, algorithm="HS256")
    with pytest.raises(TokenError):
        verify(token, KEY)


def test_token_without_exp_or_sub_is_rejected():
    from gateway.tokens import TokenError, verify

    with pytest.raises(TokenError):
        verify(jwt.encode({"sub": AGENT, "resource_access": {}}, KEY, algorithm="HS256"), KEY)
    with pytest.raises(TokenError):
        verify(jwt.encode({"exp": int(time.time()) + 60, "resource_access": {}}, KEY, algorithm="HS256"), KEY)


def test_unsigned_token_is_rejected():
    from gateway.tokens import TokenError, verify

    token = jwt.encode({"sub": AGENT, "exp": int(time.time()) + 60, "resource_access": {}}, None, algorithm="none")
    with pytest.raises(TokenError):
        verify(token, KEY)


def test_garbage_and_empty_tokens_are_rejected():
    from gateway.tokens import TokenError, verify

    for token in ("", "abc", "a.b.c"):
        with pytest.raises(TokenError):
            verify(token, KEY)


def test_unknown_agent_or_stage_cannot_be_minted():
    from gateway.tokens import TokenError, mint

    with pytest.raises(TokenError):
        mint("someone-else", "act", KEY)
    with pytest.raises(TokenError):
        mint(AGENT, "production", KEY)


def test_short_key_is_refused():
    from gateway.tokens import TokenError, mint

    with pytest.raises(TokenError):
        mint(AGENT, "act", "short")


def test_role_file_granting_a_write_tool_fails_to_load(tmp_path):
    from gateway.tokens import RolesError, load_roles

    bad = tmp_path / "roles.yml"
    bad.write_text(yaml.safe_dump({"agents": {AGENT: {"stages": {"act": {"tmf642": ["list_alarms", "clear_alarm"]}}}}}))
    with pytest.raises(RolesError, match="clear_alarm"):
        load_roles(bad)


def test_role_file_with_unknown_tool_or_server_fails_to_load(tmp_path):
    from gateway.tokens import RolesError, load_roles

    for stages in ({"act": {"tmf642": ["drop_table"]}}, {"act": {"billing": ["list_alarms"]}}, {"prod": {"tmf642": ["list_alarms"]}}):
        bad = tmp_path / "roles.yml"
        bad.write_text(yaml.safe_dump({"agents": {AGENT: {"stages": stages}}}))
        with pytest.raises(RolesError):
            load_roles(bad)
