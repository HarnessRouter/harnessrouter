"""What a database connection string may ask of this server.

A MySQL connection never offers to send a local file: it says local_infile off, whatever the driver's default. The
host a connection string names passes the database address rule, when the connection is saved or tested and again
on the open socket. Only options that act on the connection alone pass, and the rest are refused by name with a 422,
because the driver reads them on this server. And the password is the one the string carries, never one the driver
would find on this server.
"""
from __future__ import annotations

import asyncio
import os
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


# ── options ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("option", [
    "sslrootcert=/etc/ssl/private/ca.pem", "sslcert=/root/.postgresql/client.crt",
    "sslkey=/root/.postgresql/client.key", "sslcrl=/etc/ssl/crl.pem", "sslcrldir=/etc/ssl/crl",
    "passfile=/root/.pgpass", "service=prod", "servicefile=/etc/pg_service.conf",
    f"sslpassword={QTOKEN}", "krbsrvname=postgres", "gsslib=gssapi",
    "host=/var/run/postgresql", "host=127.0.0.1", "hostaddr=127.0.0.1", "port=6432", "dbname=other",
])
def test_a_postgres_option_that_reads_a_file_or_moves_the_connection_is_refused(opened, option):
    name = option.split("=", 1)[0]
    r = _test("postgres", f"postgresql://alice:{KEY}@db.example.com:5432/shop?sslmode=require&{option}")
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "unsupported_connection_option"
    assert err["message"] == f"This connection option isn't supported: {name}. Remove it from the connection string."
    _no_planted(r.text)
    assert opened == []


@pytest.mark.parametrize("option", [
    "ssl_ca=/etc/mysql/ca.pem", "ssl_cert=/etc/mysql/client.pem", "ssl_key=/etc/mysql/client.key",
    "read_default_file=/etc/mysql/debian.cnf", "init_command=SET%20GLOBAL%20x%3D1", "plugin_dir=/tmp/plugins",
    "local_infile=1", "unix_socket=/var/run/mysqld/mysqld.sock",
])
def test_a_mysql_option_that_reads_a_file_is_refused(opened, option):
    name = option.split("=", 1)[0]
    r = _test("mysql", f"mysql://alice:{KEY}@db.example.com:3306/shop?{option}")
    assert r.status_code == 422, r.text
    assert r.json()["error"]["message"].startswith(f"This connection option isn't supported: {name}.")
    _no_planted(r.text)
    assert opened == []


def test_an_option_name_nobody_documents_is_not_said_back(opened):
    r = _test("postgres", f"postgresql://alice:{KEY}@db.example.com/shop?{QTOKEN}=1")
    assert r.status_code == 422
    assert r.json()["error"]["message"] == ("One of this connection string's options isn't supported. "
                                            "Remove it from the connection string.")
    _no_planted(r.text)


@pytest.mark.parametrize("engine,dsn", [
    ("postgres", "postgresql://alice:pw-1234abcd@db.example.com:5432/shop?sslmode=verify-full&application_name=dash"
                 "&options=endpoint%3Dep-cool-1&target_session_attrs=read-write&sslnegotiation=postgres"),
    ("mysql", "mysql://alice:pw-1234abcd@db.example.com:3306/shop?ssl-mode=REQUIRED&charset=utf8mb4"),
])
def test_the_options_a_hosted_database_hands_out_still_pass(opened, engine, dsn):
    r = _test(engine, dsn)
    assert r.status_code == 200 and r.json()["ok"] is False      # tested, and the (fake) database refused
    assert len(opened) == 1


def test_a_saved_connection_with_a_file_option_is_refused_before_the_driver_opens_it(opened):
    """A record saved before this check is held to it when it is used."""
    with pytest.raises(sql_plane.SqlError) as e:
        asyncio.run(sql_plane.run_query(
            "postgres", f"postgresql://alice:{KEY}@db.example.com/shop?sslkey=/root/.postgresql/client.key",
            "SELECT 1"))
    assert "isn't supported: sslkey" in str(e.value) and opened == []


def test_a_saved_connection_that_does_not_parse_is_still_a_database_error(opened):
    with pytest.raises(sql_plane.SqlError):
        asyncio.run(sql_plane.run_query("postgres", f"postgresql://alice:{KEY}@[::1/shop", "SELECT 1"))
    assert opened == []


def test_a_saved_connection_with_a_file_option_answers_422_on_the_query_route(opened, monkeypatch):
    async def principal(request):
        return {"org": "org-db", "member": "me@local"}

    async def harness(hid, caller):
        return {"org": "org-db", "mcp_servers": "[]"}

    async def resolve(server, hid, org, listed, entry_id=None, **kw):
        return {"id": "mcp.database"}, {"engine": "postgres", "sample_rows": 0,
                                        "dsn": f"postgresql://alice:{KEY}@db.example.com/shop?sslpassword={QTOKEN}"}
    monkeypatch.setattr(gw, "_pub_principal", principal)
    monkeypatch.setattr(gw, "_harness_for_route", harness)
    monkeypatch.setattr(gw, "_hosted_resolve", resolve)
    r = TestClient(gw.app).post("/v1/harnesses/h1/servers/e1/query", json={"sql": "select 1"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_connection_option"
    _no_planted(r.text)
    assert opened == []


def test_a_list_of_hosts_is_refused(opened):
    r = _test("postgres", f"postgresql://alice:{KEY}@db.example.com,db.loop.example/shop")
    assert r.status_code == 400 and r.json()["error"]["message"] == "The connection string must name one host."
    assert opened == []


def test_where_this_machine_is_allowed_a_host_option_may_name_its_socket_and_nothing_else(opened, monkeypatch):
    monkeypatch.setenv("HR_DATABASE_LOCAL", "allow")
    assert _test("postgres", "postgresql://alice:pw-1234abcd@db.example.com/shop?host=/var/run/postgresql"
                 ).status_code == 200
    assert _test("postgres", "postgresql://alice:pw-1234abcd@db.example.com/shop?host=127.0.0.1").status_code == 422


# ── the password is the string's own ─────────────────────────────────────────────────────────

PLANTED_PG = "pgpass-planted-7c1e9a2d4b"


def _resolved_password(monkeypatch, dsn: str) -> str | None:
    """The password asyncpg would send for this string, as sql_plane calls it."""
    asyncpg = pytest.importorskip("asyncpg")
    from asyncpg import connect_utils as cu
    monkeypatch.setitem(sys.modules, "asyncpg", asyncpg)
    seen: list = []

    async def connect(dsn, **kw):
        params = cu._parse_connect_arguments(
            dsn=dsn, host=None, port=None, user=None, password=kw.get("password"), passfile=None, database=None,
            command_timeout=None, statement_cache_size=100, max_cached_statement_lifetime=300,
            max_cacheable_statement_size=15 * 1024, ssl=None, direct_tls=None, server_settings=None,
            target_session_attrs=None, krbsrvname=None, gsslib=None)[1]
        seen.append(params.password)
        raise OSError("connection refused")
    monkeypatch.setattr(asyncpg, "connect", connect)
    with pytest.raises(sql_plane.SqlError):
        asyncio.run(sql_plane.run_query("postgres", dsn, "SELECT 1"))
    return seen[0]


def test_a_string_without_a_password_is_not_given_this_servers_password_file(monkeypatch, tmp_path):
    passfile = tmp_path / "pgpass"
    passfile.write_text(f"db.example.com:5432:shop:alice:{PLANTED_PG}\n")
    os.chmod(passfile, 0o600)
    monkeypatch.setenv("PGPASSFILE", str(passfile))
    monkeypatch.delenv("PGPASSWORD", raising=False)
    got = _resolved_password(monkeypatch, "postgresql://alice@db.example.com:5432/shop")
    assert got != PLANTED_PG and not got


def test_a_string_without_a_password_is_not_given_this_servers_environment_password(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", PLANTED_PG)
    got = _resolved_password(monkeypatch, "postgresql://alice@db.example.com:5432/shop")
    assert got != PLANTED_PG and not got


@pytest.mark.parametrize("dsn", ["postgresql://alice:pw%2Fin-string-1234@db.example.com/shop",
                                 "postgresql://alice@db.example.com/shop?password=pw%2Fin-string-1234"])
def test_the_strings_own_password_is_the_one_sent(monkeypatch, dsn):
    monkeypatch.setenv("PGPASSWORD", PLANTED_PG)
    assert _resolved_password(monkeypatch, dsn) == "pw/in-string-1234"
