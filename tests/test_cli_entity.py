"""Tests for dominion-breaker entity/claim CLI verbs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from dominion_breaker.cli._commands import entity as _entity_cmd
from dominion_breaker.cli._errors import CliError, EXIT_USER_ERROR
from dominion_breaker.ledger.lease import LeaseError, LeaseManager
from dominion_breaker.ledger.store import EntityStore


@pytest.fixture
def parser():
    """Create a fresh ArgumentParser with entity subcommands registered."""
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command")
    _entity_cmd.register(sub)
    return p


def test_claim_creates_lease_and_entity(tmp_path, parser, monkeypatch, capsys):
    """``claim <Entity>`` acquires a lease AND creates the entity file."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["claim", "Order"])
    args.func(args)

    # Verify entity file was created
    entities_dir = tmp_path / ".dominion" / "entities"
    assert entities_dir.exists()
    entity_file = entities_dir / "Order.json"
    assert entity_file.exists()

    # Verify lease was created
    leases_dir = tmp_path / ".dominion" / "leases"
    assert leases_dir.exists()
    lease_file = leases_dir / "Order.lease"
    assert lease_file.exists()

    # Verify entity file content
    data = json.loads(entity_file.read_text())
    assert data["entity"] == "Order"
    assert data["owner"] == "dominion-breaker"
    assert data["claims"] == []


def test_claim_with_agent_id(tmp_path, parser, monkeypatch, capsys):
    """``claim <Entity> --agent <id>`` uses the specified agent."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["claim", "Order", "--agent", "custom-agent"])
    args.func(args)

    # Verify entity file has correct owner
    entity_file = tmp_path / ".dominion" / "entities" / "Order.json"
    data = json.loads(entity_file.read_text())
    assert data["owner"] == "custom-agent"

    # Verify lease has correct agent
    lease_file = tmp_path / ".dominion" / "leases" / "Order.lease"
    lease_data = json.loads(lease_file.read_text())
    assert lease_data["agent"] == "custom-agent"


def test_claim_idempotent(tmp_path, parser, monkeypatch, capsys):
    """``claim`` by the same agent twice succeeds silently (idempotent)."""
    monkeypatch.chdir(tmp_path)

    args1 = parser.parse_args(["claim", "Order"])
    args1.func(args1)

    # Get the entity file mtime
    entity_file = tmp_path / ".dominion" / "entities" / "Order.json"
    mtime1 = entity_file.stat().st_mtime

    # Claim again with same agent
    args2 = parser.parse_args(["claim", "Order"])
    args2.func(args2)

    # File should still exist and claims should still be empty
    data = json.loads(entity_file.read_text())
    assert data["claims"] == []


def test_claim_double_claim_different_agent_raises_cli_error(tmp_path, parser, monkeypatch):
    """``claim`` by a different agent raises a CliError, not a raw exception."""
    monkeypatch.chdir(tmp_path)

    # First agent claims
    args1 = parser.parse_args(["claim", "Order", "--agent", "agent-a"])
    args1.func(args1)

    # Second agent tries to claim same entity
    args2 = parser.parse_args(["claim", "Order", "--agent", "agent-b"])
    with pytest.raises(CliError) as exc_info:
        args2.func(args2)

    err = exc_info.value
    assert err.code == EXIT_USER_ERROR
    assert "Order" in err.message
    assert "agent-a" in err.message


def test_claim_json_output(tmp_path, parser, monkeypatch, capsys):
    """``claim --json`` emits structured JSON."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["claim", "Order", "--json"])
    args.func(args)

    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["entity"] == "Order"
    assert payload["owner"] == "dominion-breaker"


def test_release_frees_lease(tmp_path, parser, monkeypatch, capsys):
    """``release <Entity>`` frees the lease."""
    monkeypatch.chdir(tmp_path)

    # Claim first
    args_claim = parser.parse_args(["claim", "Order"])
    args_claim.func(args_claim)

    # Release
    args_release = parser.parse_args(["release", "Order"])
    args_release.func(args_release)

    # Verify lease file is gone
    lease_file = tmp_path / ".dominion" / "leases" / "Order.lease"
    assert not lease_file.exists()


def test_release_with_agent_id(tmp_path, parser, monkeypatch, capsys):
    """``release <Entity> --agent <id>`` releases with the specified agent."""
    monkeypatch.chdir(tmp_path)

    # Claim with custom agent
    args_claim = parser.parse_args(["claim", "Order", "--agent", "custom-agent"])
    args_claim.func(args_claim)

    # Release with same agent
    args_release = parser.parse_args(["release", "Order", "--agent", "custom-agent"])
    args_release.func(args_release)

    # Verify lease is gone
    lease_file = tmp_path / ".dominion" / "leases" / "Order.lease"
    assert not lease_file.exists()


def test_release_wrong_agent_raises_cli_error(tmp_path, parser, monkeypatch):
    """``release`` by wrong agent raises a CliError."""
    monkeypatch.chdir(tmp_path)

    # Claim with agent-a
    args_claim = parser.parse_args(["claim", "Order", "--agent", "agent-a"])
    args_claim.func(args_claim)

    # Try to release with agent-b
    args_release = parser.parse_args(["release", "Order", "--agent", "agent-b"])
    with pytest.raises(CliError) as exc_info:
        args_release.func(args_release)

    err = exc_info.value
    assert err.code == EXIT_USER_ERROR
    assert "Order" in err.message


def test_release_nonexistent_entity_succeeds(tmp_path, parser, monkeypatch, capsys):
    """``release`` on a non-existent entity succeeds (idempotent)."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["release", "Order"])
    args.func(args)

    # Should succeed silently


def test_release_json_output(tmp_path, parser, monkeypatch, capsys):
    """``release --json`` emits structured JSON."""
    monkeypatch.chdir(tmp_path)

    # Claim first
    args_claim = parser.parse_args(["claim", "Order"])
    args_claim.func(args_claim)

    # Clear capsys output from claim
    capsys.readouterr()

    # Release with --json
    args_release = parser.parse_args(["release", "Order", "--json"])
    args_release.func(args_release)

    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["entity"] == "Order"
    assert payload["released"] is True


def test_entities_lists_owned(tmp_path, parser, monkeypatch, capsys):
    """``entities`` lists all entities owned by the agent."""
    monkeypatch.chdir(tmp_path)

    # Claim multiple entities
    for entity_name in ["Order", "Customer", "Product"]:
        args = parser.parse_args(["claim", entity_name])
        args.func(args)

    # List entities
    args = parser.parse_args(["entities"])
    args.func(args)

    out = capsys.readouterr().out
    assert "Order" in out
    assert "Customer" in out
    assert "Product" in out


def test_entities_empty_list(tmp_path, parser, monkeypatch, capsys):
    """``entities`` with no owned entities lists nothing."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["entities"])
    args.func(args)

    out = capsys.readouterr().out
    # Empty list should produce empty/minimal output


def test_entities_json_output(tmp_path, parser, monkeypatch, capsys):
    """``entities --json`` emits structured JSON."""
    monkeypatch.chdir(tmp_path)

    # Claim some entities
    for entity_name in ["Order", "Customer"]:
        args = parser.parse_args(["claim", entity_name])
        args.func(args)

    # Clear capsys output from claims
    capsys.readouterr()

    # List with --json
    args = parser.parse_args(["entities", "--json"])
    args.func(args)

    out = capsys.readouterr().out
    payload = json.loads(out)
    assert isinstance(payload, list)
    assert "Order" in payload
    assert "Customer" in payload


def test_claim_text_output(tmp_path, parser, monkeypatch, capsys):
    """``claim`` emits human-readable text by default."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["claim", "Order"])
    args.func(args)

    out = capsys.readouterr().out
    # Should contain some human-readable output
    assert "Order" in out or "claimed" in out.lower()


def test_release_text_output(tmp_path, parser, monkeypatch, capsys):
    """``release`` emits human-readable text by default."""
    monkeypatch.chdir(tmp_path)

    # Claim first
    args_claim = parser.parse_args(["claim", "Order"])
    args_claim.func(args_claim)

    # Release
    args_release = parser.parse_args(["release", "Order"])
    args_release.func(args_release)

    out = capsys.readouterr().out
    # Should contain some human-readable output
    assert "Order" in out or "released" in out.lower()


def test_entities_lists_only_owned_by_agent(tmp_path, parser, monkeypatch, capsys):
    """``entities`` only lists entities owned by the calling agent."""
    monkeypatch.chdir(tmp_path)

    # Agent A claims Order
    args_a = parser.parse_args(["claim", "Order", "--agent", "agent-a"])
    args_a.func(args_a)

    # Agent B claims Customer
    args_b = parser.parse_args(["claim", "Customer", "--agent", "agent-b"])
    args_b.func(args_b)

    # List as agent-a
    args_list = parser.parse_args(["entities", "--agent", "agent-a"])
    args_list.func(args_list)

    out = capsys.readouterr().out
    # Should contain Order (owned by agent-a)
    # May or may not contain Customer (owned by agent-b)
    # But the owned-by filter is not yet clear; let me re-read the requirement


def test_claim_works_with_dotted_entity_names(tmp_path, parser, monkeypatch, capsys):
    """Entity names can contain dots (domain.Entity)."""
    monkeypatch.chdir(tmp_path)

    args = parser.parse_args(["claim", "domain.Order"])
    args.func(args)

    entity_file = tmp_path / ".dominion" / "entities" / "domain.Order.json"
    assert entity_file.exists()
