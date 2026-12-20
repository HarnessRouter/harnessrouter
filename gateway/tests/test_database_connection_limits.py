"""What a database connection asks of this server.

A MySQL connection never offers to send a local file: it says local_infile off, whatever the driver's default.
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
