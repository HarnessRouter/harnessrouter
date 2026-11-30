"""Harness Tag's records: one SQLite table per kind, in the control store's file (control_store.sqlite_path).

Six kinds, each a table of its own: accounts, bindings, peers (people and groups let in, or waiting), chats,
messages and tasks. A record is its id and its properties; every property is kept as text, as core.py reads
and writes them. The properties a query filters or orders by are kept in their own indexed columns as well.

The operations are the ones core.py is written against, with these meanings:

  create_vertex   make the record only when no record has its id; one that is there is left exactly as it is
                  (a platform that delivers the same update twice stores it once)
  upsert_vertex   make it, or set these properties on the one there, keeping the rest
  set_props       set these properties on a record that exists; never makes one (a turn still writing as its
                  account is disconnected leaves nothing behind)
  update_existing the same, answering whether it wrote, with an optional property it must still have
  claim           compare-and-set one property: exactly one caller moves it from `expected` to `new`
  value_map       one record by id, with its `id` and `label`, or None
  find / ids      records of a kind whose properties equal the filters (ids: at most `limit`)
  find_range      the same, with after < key <= upto compared as text (times are kept as ten-digit seconds)
  drop            remove one record; with a label, only one of that kind

Every write is one transaction (BEGIN IMMEDIATE), so a compare-and-set has one winner across concurrent turns.
Nothing here is ever a secret: a bot's token and signing secrets live in the encrypted secret store.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading

ACCOUNT, BINDING, PEER, CHAT, MESSAGE, TASK = (
    "TagAccount", "TagBinding", "TagPeer", "TagChat", "TagMessage", "TagTask")

TABLES = {ACCOUNT: "tag_accounts", BINDING: "tag_bindings", PEER: "tag_peers", CHAT: "tag_chats",
          MESSAGE: "tag_messages", TASK: "tag_tasks"}
# the properties each table keeps in a column of its own as well, for its indexes
COLUMNS = {
    "tag_accounts": ("org_id", "channel", "external_account_id"),
    "tag_bindings": ("account_id", "harness_id"),
    "tag_peers": ("account_id", "kind", "state"),
    "tag_chats": ("account_id",),
    "tag_messages": ("account_id", "chat_id", "thread_key", "ts", "day"),
    "tag_tasks": ("account_id", "chat_id", "status", "held_day"),
}
INDEXES = (
    ("tag_accounts", ("channel", "external_account_id")),
    ("tag_accounts", ("org_id",)),
    ("tag_bindings", ("account_id",)),
    ("tag_bindings", ("harness_id",)),
    ("tag_peers", ("account_id", "state")),
    ("tag_chats", ("account_id",)),
    ("tag_messages", ("account_id", "chat_id", "ts")),
    ("tag_messages", ("day",)),
    ("tag_tasks", ("account_id", "status")),
    ("tag_tasks", ("account_id", "chat_id")),
    ("tag_tasks", ("status",)),
    ("tag_tasks", ("held_day",)),
)
# which table an id is most likely in, by its prefix (core's ids): read first, the others after
_PREFIX = (("tacc_", ACCOUNT), ("tbind.", BINDING), ("tpeer.", PEER), ("tchat.", CHAT), ("tmsg.", MESSAGE),
           ("ttask.", TASK))
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


class StoreError(RuntimeError):
    """The records could not be read or written. Its words never carry a record's contents."""


_path: str | None = None
_ready: set[str] = set()
_lock = threading.Lock()


def use(path: str | None) -> None:
    """Keep the records in this file from now on (tests); None goes back to the control store's file."""
    global _path
    _path = path


def path() -> str:
    if _path:
        return _path
    import control_store
    return control_store.sqlite_path()


def _connect() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(os.path.abspath(p)) or ".", exist_ok=True)
    con = sqlite3.connect(p, timeout=30, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA synchronous=NORMAL")
    if p not in _ready:
        with _lock:
            if p not in _ready:
                for table, cols in COLUMNS.items():
                    extra = "".join(f", {c} TEXT" for c in cols)
                    con.execute(f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, props TEXT NOT NULL{extra})")
                for table, cols in INDEXES:
                    con.execute(f"CREATE INDEX IF NOT EXISTS {table}_{'_'.join(cols)} ON {table}({', '.join(cols)})")
                _ready.add(p)
    return con


def text(v) -> str:
    """A property as kept: text. A bool is "true"/"false", a dict or a list its JSON."""
    if isinstance(v, (dict, list)):
        return json.dumps(v, separators=(",", ":"), default=str)
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _clean(props: dict | None) -> dict:
    return {str(k): text(v) for k, v in (props or {}).items() if v is not None and k not in ("id", "label")}


def _table(label: str) -> str:
    t = TABLES.get(label)
    if not t:
        raise StoreError(f"not a kind of record kept here: {label}")
    return t


def _col_values(table: str, props: dict) -> list:
    return [props.get(c) for c in COLUMNS[table]]


def _write(con, table: str, vid: str, props: dict, exists: bool) -> None:
    cols = COLUMNS[table]
    body = json.dumps(props, separators=(",", ":"), ensure_ascii=False)
    if exists:
        con.execute(f"UPDATE {table} SET props=?{''.join(f', {c}=?' for c in cols)} WHERE id=?",
                    (body, *_col_values(table, props), vid))
    else:
        con.execute(f"INSERT INTO {table} (id, props{''.join(f', {c}' for c in cols)}) VALUES (?, ?{', ?' * len(cols)})",
                    (vid, body, *_col_values(table, props)))


def _read(con, table: str, vid: str) -> dict | None:
    row = con.execute(f"SELECT props FROM {table} WHERE id=?", (vid,)).fetchone()
    return json.loads(row[0]) if row else None


def _run(fn):
    """One transaction: every write here reads, decides and writes under one lock on the file."""
    try:
        con = _connect()
    except sqlite3.Error as e:
        raise StoreError(f"the records could not be opened ({type(e).__name__})") from None
    try:
        con.execute("BEGIN IMMEDIATE")
        out = fn(con)
        con.execute("COMMIT")
        return out
    except StoreError:
        con.execute("ROLLBACK")
        raise
    except sqlite3.Error as e:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise StoreError(f"the records could not be written ({type(e).__name__})") from None
    finally:
        con.close()


def _query(sql: str, args: tuple) -> list:
    try:
        con = _connect()
    except sqlite3.Error as e:
        raise StoreError(f"the records could not be opened ({type(e).__name__})") from None
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.Error as e:
        raise StoreError(f"the records could not be read ({type(e).__name__})") from None
    finally:
        con.close()


def _where(table: str, filters: dict | None) -> tuple[str, list]:
    parts, args = [], []
    for k, v in (filters or {}).items():
        if not _KEY.fullmatch(str(k)):
            raise StoreError("not a property name")
        if k == "id":
            parts.append("id = ?")
        elif k in COLUMNS[table]:
            parts.append(f"{k} = ?")
        else:
            parts.append(f"json_extract(props, '$.{k}') = ?")
        args.append(text(v))
    return (" WHERE " + " AND ".join(parts)) if parts else "", args


def _expr(table: str, key: str) -> str:
    if not _KEY.fullmatch(key):
        raise StoreError("not a property name")
    return key if key in COLUMNS[table] else f"json_extract(props, '$.{key}')"


def _view(label: str, vid: str, props: dict) -> dict:
    return {**props, "label": label, "id": vid}


# ── writes ───────────────────────────────────────────────────────────────────
async def create_vertex(label: str, vid: str, props: dict | None = None) -> None:
    table, clean = _table(label), _clean(props)

    def fn(con):
        if _read(con, table, vid) is None:
            _write(con, table, vid, clean, exists=False)
    _run(fn)


async def upsert_vertex(label: str, vid: str, props: dict | None = None) -> None:
    table, clean = _table(label), _clean(props)

    def fn(con):
        was = _read(con, table, vid)
        _write(con, table, vid, {**(was or {}), **clean}, exists=was is not None)
    _run(fn)


async def update_existing(label: str, vid: str, props: dict, *, where: tuple[str, str] | None = None) -> bool:
    table, clean = _table(label), _clean(props)
    if not clean:
        return False

    def fn(con):
        was = _read(con, table, vid)
        if was is None or (where is not None and was.get(where[0]) != text(where[1])):
            return False
        _write(con, table, vid, {**was, **clean}, exists=True)
        return True
    return _run(fn)


async def set_props(label: str, vid: str, props: dict) -> None:
    await update_existing(label, vid, props)


async def claim(label: str, vid: str, key: str, expected, new) -> bool:
    table = _table(label)

    def fn(con):
        was = _read(con, table, vid)
        if was is None or was.get(key) != text(expected):
            return False
        _write(con, table, vid, {**was, key: text(new)}, exists=True)
        return True
    return _run(fn)


async def drop(vid: str, label: str = "") -> None:
    tables = [_table(label)] if label else list(TABLES.values())

    def fn(con):
        for t in tables:
            con.execute(f"DELETE FROM {t} WHERE id=?", (vid,))
    _run(fn)


# ── reads ────────────────────────────────────────────────────────────────────
def _order(vid: str) -> list[str]:
    first = [label for prefix, label in _PREFIX if vid.startswith(prefix)]
    return first + [label for label in TABLES if label not in first]


def get_raw(vid: str) -> dict | None:
    """One record by id, whatever its kind, with its `id` and `label`; None when there is none."""
    for label in _order(str(vid or "")):
        rows = _query(f"SELECT props FROM {TABLES[label]} WHERE id=?", (vid,))
        if rows:
            return _view(label, vid, json.loads(rows[0][0]))
    return None


async def value_map(vid: str) -> dict | None:
    return get_raw(vid)


async def find(label: str, filters: dict | None = None) -> list[dict]:
    table = _table(label)
    where, args = _where(table, filters)
    return [_view(label, r[0], json.loads(r[1])) for r in _query(f"SELECT id, props FROM {table}{where}", tuple(args))]


async def find_range(label: str, filters: dict | None, key: str, after: str, upto: str) -> list[dict]:
    table = _table(label)
    where, args = _where(table, filters)
    e = _expr(table, key)
    where = (where + " AND " if where else " WHERE ") + f"{e} > ? AND {e} <= ?"
    rows = _query(f"SELECT id, props FROM {table}{where}", (*args, text(after), text(upto)))
    return [_view(label, r[0], json.loads(r[1])) for r in rows]


async def ids(label: str, filters: dict, limit: int) -> list[str]:
    table = _table(label)
    where, args = _where(table, filters)
    return [r[0] for r in _query(f"SELECT id FROM {table}{where} LIMIT ?", (*args, int(limit)))]


# ── for tests: every record, raw ─────────────────────────────────────────────
def all_records() -> list[dict]:
    out = []
    for label, table in TABLES.items():
        out += [_view(label, r[0], json.loads(r[1])) for r in _query(f"SELECT id, props FROM {table}", ())]
    return out


def put_raw(label: str, vid: str, props: dict) -> None:
    """Write a record as it is given, whatever was there (tests only)."""
    table, clean = _table(label), _clean(props)

    def fn(con):
        con.execute(f"DELETE FROM {table} WHERE id=?", (vid,))
        _write(con, table, vid, clean, exists=False)
    _run(fn)
