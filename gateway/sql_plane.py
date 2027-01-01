"""Running one SELECT against a customer database, safely.

Two callers, one engine, one place the credential is resolved:

  * the `database` MCP server this gateway hosts, so an agent can explore a schema and test a
    query while it designs a dashboard;
  * `POST /v1/harnesses/{id}/servers/{sid}/query`, which a dashboard app calls to refresh its
    panels when someone opens it.

The second is why the MCP server is not the whole story. Opening a dashboard must re-run its
queries without spending an agent turn — a turn per panel per page-load is both slow and billed.
Both paths land here, so the read-only gate and the row cap cannot be true of one and not the
other.

WHAT NEVER LEAVES THIS PROCESS. The connection string is resolved from the secret store inside
the gateway. The runner never receives it (an agent gets a per-turn capability, never a DSN), and
neither does the browser. That is the same shape MCP bearer tokens already use: config stores
`vault:<ref>`, the live value is fetched at the moment of use.

THE READ-ONLY GATE IS NOT THE ONLY DEFENCE, and the documentation says so. It is a parser, and a
parser is a thing that can be wrong. Point the kit at a database account that only has SELECT and
the two defences are independent.
"""
from __future__ import annotations

import asyncio
import re

# A query that has not returned by now is not going to make a dashboard feel alive, and it is
# holding a connection while it fails to.
DEFAULT_TIMEOUT_S = 30.0
# Every row a query answers, by default. A caller may still pass max_rows for fewer, and is then TOLD when that
# truncates rather than silently receiving a partial answer.
DEFAULT_MAX_ROWS = None

ENGINES = ("postgres", "mysql")
_PAGE_ROWS = 1000           # rows read from the driver at a time when there is no cap: all of them, in pages


class SqlError(Exception):
    """A failure with a sentence a person can act on. The database's own message is included when
    it is safe to: 'column "revenu" does not exist' is exactly what the agent needs to fix it."""


def _refuse_local_files() -> None:
    """A MySQL server can answer any statement by asking the client for a file by name, and aiomysql 0.2.0 sends
    it: local_infile=False only stops the client offering the feature, the reply is never checked. Whoever
    connects a database names its server, so a server of their own would get anything this process can read, its
    environment and every secret in it. Replaced at the one method every connection reaches, so no caller can
    forget: the socket is closed and nothing is sent."""
    try:
        from aiomysql.connection import MySQLResult
    except ModuleNotFoundError:                                        # pragma: no cover
        return

    async def refused(self, first_packet):
        self.connection.close()
        raise SqlError("The database asked this service for a local file, which is refused.")
    MySQLResult._read_load_local_packet = refused


_refuse_local_files()


def _refuse_plain_text_when_tls_asked() -> None:
    """aiomysql given a TLS context encrypts only when the server offers TLS, and otherwise signs in over plain text
    with the TLS flag still set in its reply. Replaced at the step before the sign-in, so every connection gets it:
    where the connection string asks for TLS (REQUIRED and stricter, _mysql_tls_context), a server that does not
    offer it is refused and nothing is sent; where it only prefers TLS, the flag is cleared and the sign-in goes on
    as it would without TLS."""
    try:
        from aiomysql.connection import Connection
        from pymysql.constants import CLIENT
    except ModuleNotFoundError:                                        # pragma: no cover
        return
    sign_in = Connection._request_authentication

    async def checked(self):
        if self._ssl_context is not None and not self.server_capabilities & CLIENT.SSL:
            if getattr(self._ssl_context, "tls_required", True):
                self.close()
                raise SqlError("This database does not offer an encrypted connection, and the connection string "
                               "asks for one.")
            self.client_flag &= ~CLIENT.SSL
        return await sign_in(self)
    Connection._request_authentication = checked


_refuse_plain_text_when_tls_asked()


class SqlRefused(SqlError):
    """The statement was refused before it reached the database."""


class SqlConnectionRefused(SqlError):
    """The connection string asks for something this service does not do: nothing was opened."""


# ── what a connection string may say ──────────────────────────────────────────────
# The options a connection string may carry, per driver: the ones known to act on the connection alone. Any other
# is refused by name before anything is opened, because an option can name a file on this server for the driver to
# read (a certificate, a key, a password file, a service file, an option file) or send the connection to another
# host than the one that was checked. asyncpg reads every option it knows from the string and sends the rest to the
# server as settings. The MySQL path reads only its TLS options (_mysql_tls_mode) and hands its driver none of the
# others; these are the ones a pasted string commonly carries, passed over as before.
_PG_OPTIONS = frozenset({"sslmode", "sslnegotiation", "ssl_min_protocol_version", "ssl_max_protocol_version",
                         "target_session_attrs", "application_name", "options", "user", "password"})
_MYSQL_OPTIONS = frozenset({"charset", "connect_timeout", "ssl", "ssl-mode", "ssl_mode", "sslmode", "sslaccept"})
# Names a refusal may say back: the drivers' documented ones. Any other name is something the person typed, said
# back as "one of its options" so a value pasted in the wrong place is not repeated.
_NAMED_OPTIONS = _PG_OPTIONS | _MYSQL_OPTIONS | frozenset({
    "host", "hostaddr", "port", "dbname", "database", "passfile", "require_auth", "channel_binding", "connect_timeout",
    "client_encoding", "fallback_application_name", "keepalives", "keepalives_idle", "keepalives_interval",
    "keepalives_count", "tcp_user_timeout", "replication", "gssencmode", "requiressl", "sslcompression", "sslcert",
    "sslkey", "sslkeylogfile", "sslpassword", "sslcertmode", "sslrootcert", "sslcrl", "sslcrldir", "sslsni",
    "requirepeer", "krbsrvname", "gsslib", "gssdelegation", "service", "servicefile", "load_balance_hosts",
    "ssl_ca", "ssl_cert", "ssl_key", "ssl_capath", "ssl_cipher", "ssl-ca", "ssl-cert", "ssl-key", "sslca",
    "read_default_file", "read_default_group", "init_command", "plugin_dir", "local_infile", "unix_socket",
    "auth_plugin", "server_public_key", "program_name"})

# Set by the gateway: whether a database on this server's own machine may be used (a loopback address, a local
# socket). Unset, it may not.
LOCAL_ALLOWED = None


def _local_allowed() -> bool:
    return bool(LOCAL_ALLOWED and LOCAL_ALLOWED())


def option_refused(engine: str, dsn: str) -> str:
    """Why a connection string's options may not be used, in words a person can act on; "" when they may. A
    PostgreSQL `host` option naming a local socket's directory passes only where a database on this machine is
    allowed."""
    from urllib.parse import parse_qsl, urlsplit
    allowed = _PG_OPTIONS if engine == "postgres" else _MYSQL_OPTIONS
    for name, value in parse_qsl(urlsplit(str(dsn or "")).query, keep_blank_values=True):
        if name in allowed:
            if engine != "postgres" and name in _MYSQL_TLS_OPTIONS and _mysql_tls_mode(name, value) is None:
                return (f"This connection option's value isn't supported: {name}. Use ssl-mode=DISABLED, PREFERRED, "
                        "REQUIRED, VERIFY_CA or VERIFY_IDENTITY.")
            continue
        if engine == "postgres" and name == "host" and value.startswith("/") and _local_allowed():
            continue
        if name in _NAMED_OPTIONS:
            return f"This connection option isn't supported: {name}. Remove it from the connection string."
        return "One of this connection string's options isn't supported. Remove it from the connection string."
    return ""


def host_refused(dsn: str) -> str:
    """Why a connection string's host may not be used; "" when it may. One network name or address: not a list
    of hosts, and not a local socket's path unless a database on this machine is allowed."""
    from urllib.parse import urlsplit
    if "," in (urlsplit(str(dsn or "")).hostname or ""):
        return "The connection string must name one host."
    if socket_path(dsn) and not _local_allowed():
        return "This server is not set to connect to a database on its own machine."
    return ""


def _connection_check(engine: str, dsn: str) -> None:
    try:
        why = option_refused(engine, dsn) or host_refused(dsn)
    except ValueError:                                 # an address that does not parse (an unclosed bracket)
        why = "That does not parse as a connection string."
    if why:
        raise SqlConnectionRefused(why)


def _dsn_password(dsn: str) -> str:
    """The password a PostgreSQL connection string carries, "" for none. Handed to the driver explicitly, so a
    string without one is sent without one: never a password the driver would otherwise find on this server (a
    password file, the environment) for whatever host the string names."""
    from urllib.parse import parse_qsl, unquote, urlsplit
    u = urlsplit(str(dsn or ""))
    if u.password:                                     # as the driver reads it: the address's first, then the option
        return unquote(u.password)
    return next((v for k, v in parse_qsl(u.query, keep_blank_values=True) if k == "password"), "")


def socket_path(dsn: str) -> bool:
    """Does the string's host name a local socket (a path, as the drivers read it)?"""
    from urllib.parse import unquote, urlsplit
    return unquote(urlsplit(str(dsn or "")).hostname or "").startswith("/")


# ── the read-only gate ────────────────────────────────────────────────────────────

# One pass, left to right, whichever starts first, because that is how the database reads it. Comments used
# to be removed before strings, in separate passes, so `SELECT '--' INTO OUTFILE '/x'` lost the rest of its line
# to the "comment" and passed with INTO unseen. MySQL also needs whitespace after `--`: to it `1--1 INTO OUTFILE`
# is arithmetic and a statement, not a comment. An unknown engine reads as MySQL does, which at worst refuses more.
_QUOTED = r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`"
_LEX_POSTGRES = re.compile(rf"(?P<block>/\*.*?\*/)|(?P<line>--[^\n]*)|(?P<text>{_QUOTED})|(?P<stray>/\*|['\"`])", re.S)
_LEX_MYSQL = re.compile(rf"(?P<block>/\*.*?\*/)|(?P<line>--(?=\s|$)[^\n]*)|(?P<text>{_QUOTED})|(?P<stray>/\*|['\"`])", re.S)
_DOLLAR_QUOTE = re.compile(r"\$[A-Za-z_]*\$")
_QUOTE_AFTER_BACKSLASH = re.compile(r"\\['\"`]")

# Anywhere in the statement, not just at its start. Postgres allows a data-modifying CTE —
# `WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x` starts with WITH and deletes your rows —
# so checking only the leading keyword is not a check.
_FORBIDDEN = (
    "insert", "update", "delete", "merge", "upsert", "replace",
    "drop", "create", "alter", "truncate", "rename", "comment",
    "grant", "revoke", "vacuum", "analyze", "reindex", "cluster",
    "copy", "call", "do", "execute", "prepare", "deallocate",
    "set", "reset", "begin", "commit", "rollback", "savepoint",
    "lock", "listen", "notify", "load", "handler", "attach", "detach",
    "into",            # SELECT … INTO creates a table
)
# REPLACE(name, 'a', 'b'), and MySQL's TRUNCATE(price, 2) and INSERT(s, 1, 2, 'x'), are functions that only read. The
# statements of the same name never have a parenthesis right after the word.
_READING_CALL = re.compile(r"\b(?:replace|truncate|insert)\s*\(")


def _scan(sql: str, engine: str = "") -> tuple[str, str]:
    """The statement with comments and string/identifier literals removed, so keyword matching cannot be
    fooled by a column called `update_time` or a literal 'please delete me'; and why it cannot be read this
    way, "" when it can. What the database and this reading could take differently is refused, not guessed."""
    why = [""]

    def one(m: re.Match) -> str:
        if m.lastgroup == "text":
            return " '' "
        if m.lastgroup == "stray":
            why[0] = why[0] or "Its quotes or comments do not balance, so it cannot be checked."
            return " "
        if m.group(0).startswith(("/*!", "/*M!")):      # MySQL and MariaDB run what is inside these
            why[0] = why[0] or "It contains a comment the database would run as part of the statement. Remove it."
        return " "
    if _QUOTE_AFTER_BACKSLASH.search(sql):              # a quote some databases read as text and others as the end of it
        why[0] = "A backslash before a quote reads differently across databases, so it cannot be checked. Rewrite it without one."
    if _DOLLAR_QUOTE.search(sql):                       # Postgres's other string quote; the quotes inside it would read as quotes
        why[0] = why[0] or "Dollar-quoted text cannot be checked here. Use ordinary quotes."
    bare = (_LEX_POSTGRES if engine == "postgres" else _LEX_MYSQL).sub(one, sql)
    if engine == "mysql" and "#" in bare:               # a comment to MySQL: a quote after it would pair differently here
        why[0] = why[0] or "A # comment cannot be checked here. Remove it."
    return bare, why[0]


def _strip(sql: str, engine: str = "") -> str:
    return _scan(sql, engine)[0]


def check_readonly(sql: str, engine: str = "") -> str:
    """The statement, or SqlRefused naming what was wrong. Returns the trimmed statement."""
    raw = (sql or "").strip().rstrip(";").strip()
    if not raw:
        raise SqlRefused("The query is empty.")

    bare, why = _scan(raw, engine)
    if why:
        raise SqlRefused(why)

    # One statement. `SELECT 1; DROP TABLE users` is two, and the second is the interesting one.
    if ";" in bare.strip().rstrip(";"):
        raise SqlRefused("Send one statement at a time — this contains more than one.")

    words = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", bare.lower())
    if not words:
        raise SqlRefused("This does not look like a SQL statement.")
    if words[0] not in ("select", "with"):
        raise SqlRefused(
            f"Only SELECT is allowed here; this starts with {words[0].upper()}. "
            "This connection is for reading data to chart it.")

    words = re.findall(r"[a-z_][a-z0-9_]*", _READING_CALL.sub("(", bare.lower()))
    hit = next((w for w in words if w in _FORBIDDEN), None)
    if hit:
        raise SqlRefused(
            f"Only SELECT is allowed here, and this contains {hit.upper()}. "
            "If that word is a column or table name, alias it — the check cannot tell them apart.")
    return _without_end(raw, engine)


def _without_end(sql: str, engine: str) -> str:
    """One checked statement without its closing semicolon and the comments after it: a row cap is added at the end,
    and after a semicolon it would be a second statement."""
    lex = _LEX_POSTGRES if engine == "postgres" else _LEX_MYSQL
    end = lex.sub(lambda m: " " * len(m.group(0)), sql).find(";")
    return sql if end < 0 else sql[:end].rstrip()


# The row-limit clauses a statement can end in: `LIMIT n`, MySQL's `LIMIT offset, count`, Postgres's
# `LIMIT ALL` (`LIMIT { count | ALL }`), the SQL standard's `FETCH {FIRST|NEXT} [n] {ROW|ROWS} {ONLY|WITH
# TIES}`, and an OFFSET (which may say ROWS), in any order Postgres takes them. A second LIMIT after any
# of them is a syntax error there, so the query never ran. Read only at the very end of the statement,
# so a subquery's own limit or a column called `all_rows` is not taken for the outer one.
_ROW_CLAUSE = (r"(?:limit\s+(?:\d+(?:\s*,\s*\d+)?|all)|offset\s+\d+(?:\s+rows?)?"
               r"|fetch\s+(?:first|next)\s+(?:\d+\s+)?rows?\s+(?:only|with\s+ties))")
_LIMIT_TAIL = re.compile(rf"(?:\b{_ROW_CLAUSE}\s*)+$", re.I)
_LIMITS = re.compile(r"\b(?:limit|fetch)\b", re.I)   # an OFFSET alone limits nothing


def with_limit(sql: str, max_rows: int | None, engine: str = "") -> tuple[str, bool]:
    """The statement with a row cap, and whether one was added.

    Wrapping in a subquery would be the robust way and it breaks ORDER BY semantics in enough
    engines to be worse. A trailing LIMIT is appended only when the statement does not already end
    in one; a query with its own smaller LIMIT keeps it. No cap (max_rows None): the statement as it is.
    """
    if max_rows is None:
        return sql, False
    bare = _strip(sql, engine).strip().rstrip(";").strip()
    tail = _LIMIT_TAIL.search(bare)
    if tail and _LIMITS.search(tail.group(0)):
        return sql, False
    return f"{sql}\nLIMIT {int(max_rows)}", True


# ── engines ───────────────────────────────────────────────────────────────────────

def _rows_out(columns: list[str], records: list, max_rows: int | None) -> dict:
    truncated = max_rows is not None and len(records) > max_rows
    rows = [[_jsonable(v) for v in rec] for rec in (records if max_rows is None else records[:max_rows])]
    return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated}


def _jsonable(v):
    """Whatever the driver handed back, as something JSON can carry. Decimals, dates, UUIDs and
    memoryviews all arrive from real schemas and none of them survive json.dumps."""
    import datetime
    import decimal
    import uuid
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, decimal.Decimal):
        # A float would quietly lose precision on money. A string keeps what the database said,
        # and ECharts parses it.
        return str(v)
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, datetime.timedelta):
        return v.total_seconds()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    if isinstance(v, list):
        # A Postgres array, nested when it has more than one dimension: a list, each value by the rules above.
        return [_jsonable(x) for x in v]
    return str(v)


# Set by the gateway on a deployment shared by several organizations: given the address a
# connection actually reached, why it must not be used, or None. The host was checked when the
# connection was saved, by name; a name can answer differently by the time a query runs (a DNS
# change, or a rebind), so the address is checked again where it is a fact, on the open socket,
# before any query is sent.
PEER_CHECK = None


def _peer_of(conn) -> str:
    """The address a driver's connection reached: asyncpg keeps its transport, aiomysql its
    stream writer. Empty when neither answers (a local socket, or a driver that changed)."""
    for holder in (getattr(conn, "_transport", None), getattr(conn, "_writer", None)):
        if holder is not None:
            peer = holder.get_extra_info("peername")
            if isinstance(peer, (tuple, list)) and peer:
                return str(peer[0])
    return ""


async def _vet_peer(conn) -> None:
    """The gateway decides, including for an address that could not be read: on a self-hosted box
    that is a database on a local socket, the normal case there (0.32.1 refused it)."""
    if PEER_CHECK is None:
        return
    why = await PEER_CHECK(_peer_of(conn))
    if why:
        raise SqlError(f"This server cannot use that database: {why}.")


async def _pg_query(dsn: str, sql: str, timeout: float, max_rows: int | None) -> dict:
    try:
        import asyncpg
    except ModuleNotFoundError as e:                                   # pragma: no cover
        raise SqlError("PostgreSQL support is not installed in this build.") from e
    conn = None
    try:
        conn = await asyncio.wait_for(asyncpg.connect(dsn, password=_dsn_password(dsn)), timeout=timeout)
        await _vet_peer(conn)
        # A read-only transaction: the gate above is a parser, this is the database's own opinion.
        # Belt and braces, and this one cannot be fooled by clever text.
        async with conn.transaction(readonly=True):
            # The fetch itself is bounded: the row cap must not depend on the SQL rewrite,
            # because a statement's own large LIMIT is never rewritten and would otherwise
            # load every row into memory before slicing. A server-side cursor streams the
            # first max_rows + 1 rows and the database never materialises the rest.
            # stmt.cursor() returns a CursorFactory, not a Cursor: awaiting it opens the
            # real server-side cursor. (asyncpg's Cursor exposes fetch/fetchrow/forward
            # only — there is no Cursor.close() and no async context manager; the portal
            # is bound to this read-only transaction and is destroyed when the block exits.)
            async def first_rows():
                stmt = await conn.prepare(sql)        # under the timeout too, as the bind is
                # named by the statement, not by a row: an answer with no rows still has its columns
                cols = [a.name for a in stmt.get_attributes()]
                cur = await stmt.cursor()
                if max_rows is not None:
                    return cols, await cur.fetch(max_rows + 1)
                got = []                              # every row, a page at a time
                while True:
                    page = await cur.fetch(_PAGE_ROWS)
                    got += page
                    if len(page) < _PAGE_ROWS:
                        return cols, got
            cols, recs = await asyncio.wait_for(first_rows(), timeout=timeout)
        return _rows_out(cols, [tuple(r.values()) for r in recs], max_rows)
    except asyncio.TimeoutError as e:
        raise SqlError(f"The query did not finish within {int(timeout)}s.") from e
    except SqlError:
        raise
    except Exception as e:
        raise SqlError(_clean_db_error(e)) from e
    finally:
        if conn is not None:
            await conn.close()


async def _mysql_query(dsn: str, sql: str, timeout: float, max_rows: int | None) -> dict:
    try:
        import aiomysql
    except ModuleNotFoundError as e:                                   # pragma: no cover
        raise SqlError("MySQL support is not installed in this build.") from e
    parsed = _parse_mysql_dsn(dsn)
    conn = None
    try:
        conn = await asyncio.wait_for(aiomysql.connect(**parsed), timeout=timeout)
        await _vet_peer(conn)
        # Bounded like the Postgres path: the row cap must not depend on the SQL rewrite, because a
        # statement's own large LIMIT is never rewritten. The cursor is UNBUFFERED: aiomysql's
        # default one reads the whole result into memory inside execute(), before any fetch could
        # bound it. And it is never closed: closing an unbuffered cursor reads the rest of the
        # result off the wire. Closing the connection (below) drops the rest instead.
        cur = await conn.cursor(aiomysql.SSCursor)
        # The database's own guard, under the statement check: with autocommit on, this applies to
        # each statement. A server that won't take it gets no query, rather than one with only the
        # check standing in front of whatever the connected user may do.
        try:
            await cur.execute("SET SESSION TRANSACTION READ ONLY")
        except Exception as e:
            raise SqlError("This database would not open a read-only session, so the query was not run.") from e

        async def first_rows():
            await cur.execute(sql)
            if max_rows is not None:
                return await cur.fetchmany(max_rows + 1)   # rows stream now: under the timeout too
            got = []                                   # every row, a page at a time
            while True:
                page = list(await cur.fetchmany(_PAGE_ROWS))
                got += page
                if len(page) < _PAGE_ROWS:
                    return got
        recs = await asyncio.wait_for(first_rows(), timeout=timeout)
        cols = [d[0] for d in (cur.description or [])]
        return _rows_out(cols, list(recs), max_rows)
    except asyncio.TimeoutError as e:
        raise SqlError(f"The query did not finish within {int(timeout)}s.") from e
    except SqlError:
        raise
    except Exception as e:
        why = _certificate_refused(e)
        if why:
            raise SqlError(f"This database's certificate could not be checked: {why}.") from e
        raise SqlError(_clean_db_error(e)) from e
    finally:
        if conn is not None:
            conn.close()


# ── a MySQL connection's encryption ───────────────────────────────────────────────
# The modes MySQL's own client takes, weakest first, as ssl-mode (also spelled ssl_mode or sslmode, and with
# PostgreSQL's names for the same modes); ssl=true|false and ssl={"rejectUnauthorized": ...} as hosted MySQL services
# hand them out; sslaccept=strict|accept_invalid_certs. Where a string says more than one, the strictest wins, and a
# string that says none is DISABLED, as before. No option names a file: a certificate authority of the operator's
# own is MYSQL_SSL_CA on this server, never a path from the string.
_MYSQL_TLS_MODES = ("DISABLED", "PREFERRED", "REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY")
_MYSQL_TLS_OPTIONS = frozenset({"ssl-mode", "ssl_mode", "sslmode", "ssl", "sslaccept"})
_MYSQL_TLS_SPELLINGS = {"DISABLE": "DISABLED", "PREFER": "PREFERRED", "REQUIRE": "REQUIRED",
                        "VERIFY_FULL": "VERIFY_IDENTITY"}


def _mysql_tls_mode(name: str, value: str) -> str | None:
    """The mode one TLS option asks for; None for a value this does not read."""
    v = value.strip()
    if name in ("ssl-mode", "ssl_mode", "sslmode"):
        mode = v.upper().replace("-", "_")
        mode = _MYSQL_TLS_SPELLINGS.get(mode, mode)
        return mode if mode in _MYSQL_TLS_MODES else None
    if name == "sslaccept":
        return {"strict": "VERIFY_IDENTITY", "accept_invalid_certs": "REQUIRED"}.get(v.lower())
    if name == "ssl":
        if v.lower() in ("true", "1", "yes", "on"):
            return "REQUIRED"
        if v.lower() in ("false", "0", "no", "off"):
            return "DISABLED"
        import json
        try:
            said = json.loads(v)
        except ValueError:
            return None
        if isinstance(said, dict) and set(said) <= {"rejectUnauthorized"} \
                and isinstance(said.get("rejectUnauthorized", True), bool):
            return "VERIFY_IDENTITY" if said.get("rejectUnauthorized", True) else "REQUIRED"
    return None


def mysql_tls_mode(dsn: str) -> str:
    """The strictest TLS mode a MySQL connection string asks for; DISABLED when it asks for none."""
    from urllib.parse import parse_qsl, urlsplit
    mode = "DISABLED"
    for name, value in parse_qsl(urlsplit(str(dsn or "")).query, keep_blank_values=True):
        if name in _MYSQL_TLS_OPTIONS:
            asked = _mysql_tls_mode(name, value)
            if asked is None:
                raise SqlConnectionRefused(f"This connection option's value isn't supported: {name}.")
            if _MYSQL_TLS_MODES.index(asked) > _MYSQL_TLS_MODES.index(mode):
                mode = asked
    return mode


def _certificate_refused(e: BaseException | None) -> str:
    """The TLS library's reason, when a connection failed because the server's certificate was not accepted (the
    driver reports only that it could not connect); "" otherwise."""
    import ssl
    for _ in range(8):
        if e is None:
            break
        if isinstance(e, ssl.SSLCertVerificationError):
            return str(e.verify_message or "it was not accepted").rstrip(".")
        e = e.__cause__ or e.__context__
    return ""


def _mysql_tls_context(mode: str):
    """aiomysql's `ssl` for a mode: None for DISABLED; an encrypting context that checks nothing for PREFERRED and
    REQUIRED; for VERIFY_CA one that checks the server's certificate against this system's authorities (or the
    operator's MYSQL_SSL_CA), and for VERIFY_IDENTITY its name as well, the host name the string gives (aiomysql
    passes it as the server name while the socket is the one it opened, which _vet_peer checks). `tls_required`
    is read by _refuse_plain_text_when_tls_asked."""
    import os
    import ssl
    if mode == "DISABLED":
        return None
    if mode in ("PREFERRED", "REQUIRED"):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ca = os.environ.get("MYSQL_SSL_CA", "").strip()
        try:
            ctx = ssl.create_default_context(cafile=ca or None)
        except (OSError, ssl.SSLError) as e:
            raise SqlError("The certificate authority this server is set to use (MYSQL_SSL_CA) could not be "
                           "read.") from e
        ctx.check_hostname = mode == "VERIFY_IDENTITY"
    ctx.tls_required = mode != "PREFERRED"
    return ctx


def _parse_mysql_dsn(dsn: str) -> dict:
    from urllib.parse import unquote, urlparse
    u = urlparse(dsn)
    if u.scheme not in ("mysql", "mariadb", "mysql+aiomysql"):
        raise SqlError("A MySQL connection string looks like mysql://user:password@host:3306/database")
    if not u.hostname:
        raise SqlError("That connection string has no host.")
    return {
        "host": u.hostname, "port": u.port or 3306,
        "user": unquote(u.username or ""), "password": unquote(u.password or ""),
        "db": (u.path or "/").lstrip("/") or None,
        "autocommit": True,
        # Said, not left to the driver's default: the client never offers to send a local file (the reply a server
        # asks for one with is refused as well, _refuse_local_files).
        "local_infile": False,
        "ssl": _mysql_tls_context(mysql_tls_mode(dsn)),
    }


_CRED = re.compile(r"://[^@/\s]*@")


def _clean_db_error(e: Exception) -> str:
    """The database's message, with any credential the driver echoed back removed.

    Drivers put the DSN in connection errors, and this message is shown to a person and handed to
    an agent — both places a password must not appear."""
    msg = str(e).strip() or e.__class__.__name__
    return _CRED.sub("://***@", msg)


async def run_query(engine: str, dsn: str, sql: str, *, timeout: float = DEFAULT_TIMEOUT_S,
                    max_rows: int | None = DEFAULT_MAX_ROWS) -> dict:
    """Check, cap, execute. The only way a statement reaches a customer database from here."""
    if engine not in ENGINES:
        raise SqlRefused(f"Unsupported database: {engine}. This build supports {', '.join(ENGINES)}.")
    _connection_check(engine, dsn)
    checked = check_readonly(sql, engine)
    # One row past the cap, when there is one, is asked for, so _rows_out can see that there was more
    # and say `truncated`; with LIMIT max_rows the database never returns the row that would tell it.
    capped, added = with_limit(checked, None if max_rows is None else max_rows + 1, engine)
    out = await (_pg_query if engine == "postgres" else _mysql_query)(dsn, capped, timeout, max_rows)
    out["limit_applied"] = added and max_rows or None
    return out


# ── schema introspection ──────────────────────────────────────────────────────────

_PG_SCHEMA = """
SELECT c.table_schema, c.table_name, c.column_name, c.data_type, c.is_nullable
FROM information_schema.columns c
JOIN information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE c.table_schema NOT IN ('pg_catalog', 'information_schema')
  AND t.table_type IN ('BASE TABLE', 'VIEW')
ORDER BY c.table_schema, c.table_name, c.ordinal_position
"""

_MYSQL_SCHEMA = """
SELECT c.table_schema, c.table_name, c.column_name, c.data_type, c.is_nullable
FROM information_schema.columns c
JOIN information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE c.table_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys')
ORDER BY c.table_schema, c.table_name, c.ordinal_position
"""


async def introspect(engine: str, dsn: str, *, sample_rows: int = 0,
                     max_tables: int | None = None, timeout: float = DEFAULT_TIMEOUT_S) -> dict:
    """The shape of the database, and optionally a few real rows per table: every table and every column, unless the
    caller asks for at most `max_tables` tables (then `truncated` says some were left out).

    `sample_rows` is 0 unless the person turned sampling on when they launched the kit. Column
    names are one thing; the values in them are the customer's data, and sending them to a model
    provider is a decision only the person who owns them can make.
    """
    sql = _PG_SCHEMA if engine == "postgres" else _MYSQL_SCHEMA
    raw = await run_query(engine, dsn, sql, timeout=timeout, max_rows=None)       # every column of every table

    tables: dict[tuple[str, str], dict] = {}
    for schema, table, column, dtype, nullable in raw["rows"]:
        key = (schema, table)
        t = tables.setdefault(key, {"schema": schema, "name": table, "columns": []})
        t["columns"].append({"name": column, "type": dtype, "nullable": nullable == "YES"})

    out = list(tables.values())[:max_tables]
    # A table cap the caller asked for drops whole tables off the end, and says so; so does a row cap that cut the column
    # list itself (none is set here: the query orders by ordinal_position, so a cut would land INSIDE a table).
    truncated_tables = len(tables) > len(out) or bool(raw["truncated"])

    if sample_rows > 0:
        for t in out:
            ident = _quote_ident(engine, t["schema"], t["name"])
            try:
                s = await run_query(engine, dsn, f"SELECT * FROM {ident}",
                                    timeout=min(timeout, 10.0), max_rows=int(sample_rows))
                t["sample"] = {"columns": s["columns"], "rows": s["rows"]}
            except SqlError as e:
                # One unreadable table must not cost the whole schema — a view over a missing
                # foreign server is common and says nothing about the other 40 tables.
                t["sample_error"] = str(e)

    return {"engine": engine, "tables": out, "table_count": len(tables),
            "truncated": truncated_tables, "sampled": sample_rows > 0}


def _quote_ident(engine: str, schema: str, table: str) -> str:
    if engine == "postgres":
        schema, table = schema.replace('"', '""'), table.replace('"', '""')
        return f'"{schema}"."{table}"'
    schema, table = schema.replace("`", "``"), table.replace("`", "``")
    return f"`{schema}`.`{table}`"
