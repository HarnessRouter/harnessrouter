"""What a database connection asks of this server.

A MySQL connection never offers to send a local file: it says local_infile off, whatever the driver's default. The
host a connection string names passes the database address rule, when the connection is saved or tested and again
on the open socket.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import sql_plane  # noqa: E402

KEY = "hf_kp7vq2planted91c4e3b0"
QTOKEN = "qt-planted-0d8e5b7a2f6c"


@pytest.fixture
def opened(monkeypatch):
    """Both drivers, recording what they were asked to open and opening nothing."""
    calls: list[tuple[str, object]] = []

    async def pg_connect(dsn, **kw):
        calls.append(("postgres", dsn))
        raise OSError("connection refused")

    async def my_connect(**kw):
        calls.append(("mysql", kw))
        raise OSError("connection refused")

    import types
    monkeypatch.setitem(sys.modules, "asyncpg", types.SimpleNamespace(connect=pg_connect))
    monkeypatch.setitem(sys.modules, "aiomysql", types.SimpleNamespace(connect=my_connect))

    async def member(request):
        return "org-db", "me@local"
    monkeypatch.setattr(gw, "_pub_org_member", member)
    monkeypatch.setattr(gw, "_pool_is_local", lambda: True)
    monkeypatch.delenv("HR_DATABASE_LOCAL", raising=False)
    monkeypatch.delenv("HR_DATABASE_PRIVATE_NETWORKS", raising=False)

    async def resolve(host, port):
        table = {"db.example.com": "140.82.112.3", "db.lan": "10.0.0.5", "db.loop.example": "127.0.0.1"}
        import socket
        if host in table:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], port))]
        if host.replace(".", "").isdigit():
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port))]
        if ":" in host:
            return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (host, port, 0, 0))]
        raise socket.gaierror(socket.EAI_NONAME, "not known")
    monkeypatch.setattr(gw, "_resolve", resolve)
    return calls


def _test(engine: str, dsn: str):
    return TestClient(gw.app).post("/v1/mcp-test/database", json={"engine": engine, "connection_string": dsn})


def _no_planted(text: str) -> None:
    assert KEY not in text and QTOKEN not in text


# ── MySQL never offers a local file ──────────────────────────────────────────────────────────

def test_every_mysql_connection_says_local_infile_off(opened):
    with pytest.raises(sql_plane.SqlError):
        asyncio.run(sql_plane.run_query("mysql", f"mysql://alice:{KEY}@db.example.com/shop", "SELECT 1"))
    assert opened[0][1]["local_infile"] is False
    assert sql_plane._parse_mysql_dsn("mysql://u:p@h/d")["local_infile"] is False


# ── the host ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("host,why", [
    ("127.0.0.1", "its own machine"), ("db.loop.example", "its own machine"), ("[::1]", "its own machine"),
    ("[::ffff:127.0.0.1]", "its own machine"), ("0.0.0.0", "its own machine"),
    ("169.254.169.254", "link-local or cloud metadata"), ("[::ffff:169.254.169.254]", "link-local or cloud metadata"),
    ("[64:ff9b::a9fe:a9fe]", "link-local or cloud metadata"), ("[fd00:ec2::254]", "link-local or cloud metadata"),
    ("168.63.129.16", "link-local or cloud metadata"), ("100.100.100.200", "link-local or cloud metadata"),
])
def test_a_self_hosted_instance_refuses_its_own_machine_and_metadata_by_default(opened, host, why):
    r = _test("postgres", f"postgresql://alice:{KEY}@{host}:5432/shop")
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "unreachable_host" and why in err["message"]
    _no_planted(r.text)
    assert opened == []


def test_a_local_socket_path_as_the_host_is_this_machine(opened):
    r = _test("postgres", f"postgresql://alice:{KEY}@%2Fvar%2Frun%2Fpostgresql/shop")
    assert r.status_code == 400 and "its own machine" in r.json()["error"]["message"]
    _no_planted(r.text)
    assert opened == []


def test_a_self_hosted_instance_reaches_its_own_network_by_default(opened):
    r = _test("postgres", "postgresql://alice:pw-1234abcd@db.lan:5432/shop")
    assert r.status_code == 200 and len(opened) == 1


def test_the_operator_can_refuse_private_networks(opened, monkeypatch):
    monkeypatch.setenv("HR_DATABASE_PRIVATE_NETWORKS", "refuse")
    r = _test("postgres", f"postgresql://alice:{KEY}@db.lan:5432/shop")
    assert r.status_code == 400 and "private network" in r.json()["error"]["message"]
    assert opened == []


def test_the_operator_can_allow_this_machine_and_metadata_stays_refused(opened, monkeypatch):
    monkeypatch.setenv("HR_DATABASE_LOCAL", "allow")
    assert _test("postgres", "postgresql://alice:pw-1234abcd@127.0.0.1:5432/shop").status_code == 200
    assert _test("postgres", "postgresql://alice:pw-1234abcd@%2Fvar%2Frun%2Fpostgresql/shop").status_code == 200
    assert _test("postgres", "postgresql://alice:pw-1234abcd@169.254.169.254/shop").status_code == 400


def test_a_shared_deployment_refuses_private_networks_and_this_machine(opened, monkeypatch):
    monkeypatch.setattr(gw, "_pool_is_local", lambda: False)
    for host in ("db.lan", "127.0.0.1", "169.254.169.254"):
        assert _test("postgres", f"postgresql://alice:pw-1234abcd@{host}/shop").status_code == 400
    assert opened == []


@pytest.mark.parametrize("peer,local,private,refused", [
    ("127.0.0.1", False, True, True), ("::1", False, True, True), ("", False, True, True),
    ("127.0.0.1", True, True, False), ("", True, True, False),
    ("169.254.169.254", True, True, True), ("::ffff:169.254.169.254", True, True, True),
    ("2002:a9fe:a9fe::1", True, True, True), ("2001:0:a9fe:a9fe::", True, True, True),
    ("10.0.0.5", False, True, False), ("10.0.0.5", False, False, True),
    ("140.82.112.3", False, False, False),
])
def test_the_open_socket_is_held_to_the_same_rule(monkeypatch, peer, local, private, refused):
    """A name that answered outside when it was saved and inside now is caught here."""
    monkeypatch.setenv("HR_DATABASE_LOCAL", "allow" if local else "refuse")
    monkeypatch.setenv("HR_DATABASE_PRIVATE_NETWORKS", "allow" if private else "refuse")
    monkeypatch.setattr(gw, "_pool_is_local", lambda: True)
    assert bool(asyncio.run(gw._sql_peer_check(peer))) is refused
