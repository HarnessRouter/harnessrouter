"""The read-only gate, pinned.

This is the file that decides whether an agent can write to a customer's production database, so
the cases worth testing are the ones an attacker or a confused model would actually produce: a
second statement hidden behind a semicolon, a data-modifying CTE that starts with the word WITH,
a keyword buried in a comment, and a column legitimately called `update_time` that must NOT be
refused.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sql_plane import SqlRefused, check_readonly, with_limit  # noqa: E402


def refused(sql):
    with pytest.raises(SqlRefused) as e:
        check_readonly(sql)
    return str(e.value)


# ── what must be allowed ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "select * from orders",
    "  SELECT count(*) FROM users;  ",
    "WITH recent AS (SELECT * FROM orders WHERE created_at > now() - interval '7 days')"
    " SELECT count(*) FROM recent",
    # A column whose NAME contains a forbidden word. Refusing this would make the kit useless on
    # half the schemas in the world.
    "SELECT id, updated_at, created_at FROM users",
    "SELECT deleted_flag FROM accounts WHERE deleted_flag = false",
    # The word only appears inside a string literal.
    "SELECT * FROM logs WHERE message = 'please delete this row'",
    "SELECT * FROM t WHERE note = 'drop table users'",
])
def test_allowed(sql):
    assert check_readonly(sql)


@pytest.mark.parametrize("engine, sql", [
    ("postgres", "SELECT replace (phone, '-', '') AS phone FROM users"),
    ("mysql", "SELECT REPLACE(phone, '-', '') AS phone FROM users"),
    ("mysql", "SELECT TRUNCATE(AVG(price), 2) AS avg_price FROM orders"),
    ("mysql", "SELECT INSERT(card, 1, 12, '****') AS card FROM payments"),
])
def test_a_function_named_like_a_write_is_allowed(engine, sql):
    """REPLACE(...) was refused as the REPLACE statement, and a function cannot be aliased around the check."""
    assert check_readonly(sql, engine) == sql


@pytest.mark.parametrize("sql, why", [
    ("REPLACE users (phone) VALUES (REPLACE('555-01', '-', ''))", "starts with REPLACE"),
    ("SELECT replace(a, 'x', '') INTO backup FROM t", "contains INTO"),
    ("WITH x AS (INSERT INTO t (a) VALUES (replace('a', 'a', 'b')) RETURNING a) SELECT a FROM x", "contains INSERT"),
    ("WITH x AS (DELETE FROM t WHERE a = replace('a', 'a', 'b') RETURNING a) SELECT a FROM x", "contains DELETE"),
])
def test_a_write_beside_such_a_function_is_still_refused(sql, why):
    assert why in refused(sql)


# ── what must be refused ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("sql", [
    "DELETE FROM users",
    "UPDATE users SET admin = true",
    "INSERT INTO users VALUES (1)",
    "DROP TABLE users",
    "TRUNCATE users",
    "ALTER TABLE users ADD COLUMN x int",
    "GRANT ALL ON users TO public",
    "CREATE TABLE t (id int)",
])
def test_refuses_plain_writes(sql):
    assert "only select" in refused(sql).lower()


def test_refuses_a_second_statement():
    # The classic. The first statement is innocent and the second is the point.
    assert "one statement" in refused("SELECT 1; DROP TABLE users").lower()
    assert "one statement" in refused("SELECT 1;DELETE FROM users;").lower()


def test_refuses_data_modifying_cte():
    """Starts with WITH, deletes your rows. Checking only the leading keyword is not a check —
    Postgres runs this and it is the single most likely way a write would have slipped through."""
    sql = "WITH gone AS (DELETE FROM orders WHERE id < 100 RETURNING *) SELECT count(*) FROM gone"
    assert "delete" in refused(sql).lower()


def test_refuses_select_into():
    """SELECT … INTO creates a table in Postgres. It starts with SELECT and it is not a read."""
    assert "into" in refused("SELECT * INTO backup_users FROM users").lower()


def test_keyword_hidden_in_a_comment_does_not_sneak_through_or_falsely_trip():
    # Commented-out text is not executed, so it must not refuse the query…
    assert check_readonly("SELECT id FROM users -- delete this later")
    assert check_readonly("SELECT id /* drop table users */ FROM users")
    # …but a real statement after a comment is still a real statement.
    assert "one statement" in refused("SELECT 1 -- ok\n; DROP TABLE users").lower()


def test_refuses_empty_and_nonsense():
    assert "empty" in refused("   ").lower()
    assert "starts with" in refused("EXPLAIN ANALYZE SELECT 1").lower()


def test_trailing_semicolon_is_fine_but_stripped():
    assert check_readonly("SELECT 1;") == "SELECT 1"


@pytest.mark.parametrize("engine", ["postgres", "mysql"])
@pytest.mark.parametrize("sql, sent", [
    ("SELECT a FROM t; -- all of them", "SELECT a FROM t"),
    ("SELECT a FROM t; /* all; of them */", "SELECT a FROM t"),
    ("SELECT a FROM t;; -- twice", "SELECT a FROM t"),
    ("SELECT ';' AS a /* ; */ FROM t; -- b", "SELECT ';' AS a /* ; */ FROM t"),
    ("SELECT a FROM t -- not the end;\nWHERE a > 1; -- b", "SELECT a FROM t -- not the end;\nWHERE a > 1"),
])
def test_a_comment_after_the_closing_semicolon_goes_with_it(engine, sql, sent):
    """The semicolon stayed when a comment followed it, so the row cap landed after it as a statement of its own
    ("SELECT a FROM t; -- all of them\\nLIMIT 11") and the database refused the query."""
    checked = check_readonly(sql, engine)
    assert checked == sent
    assert with_limit(checked, 11, engine) == (f"{sent}\nLIMIT 11", True)


def test_a_comment_with_no_semicolon_before_it_is_left_as_written():
    assert check_readonly("SELECT a FROM t -- all;of them", "postgres") == "SELECT a FROM t -- all;of them"


# ── the row cap ──────────────────────────────────────────────────────────────────

def test_limit_is_added_when_absent():
    out, added = with_limit("SELECT * FROM t", 500)
    assert added and out.endswith("LIMIT 500")


def test_existing_limit_is_respected():
    """A query that asked for 10 rows means 10 — appending another LIMIT would be a syntax error
    in some engines and a surprise in the rest."""
    out, added = with_limit("SELECT * FROM t ORDER BY x LIMIT 10", 500)
    assert not added and out.count("LIMIT") == 1


@pytest.mark.parametrize("sql", [
    "SELECT * FROM t LIMIT 5 --top five",
    "SELECT * FROM t ORDER BY x FETCH FIRST 3 ROWS ONLY --x",
    "SELECT * FROM t\nLIMIT 5\n--note",
])
def test_postgres_word_comments_after_a_limit_do_not_add_another_limit(monkeypatch, sql):
    """Postgres reads `--word` as a comment, MySQL only `-- word`. The row cap read the statement as
    MySQL does, so it missed the statement's own limit and appended a second LIMIT after the
    comment, which Postgres refuses: the query never ran."""
    import asyncio
    import sql_plane

    received = []

    async def fake(dsn, statement, timeout, max_rows):
        received.append(statement)
        return {"columns": [], "rows": [], "row_count": 0, "truncated": False}

    monkeypatch.setattr(sql_plane, "_pg_query", fake)
    asyncio.run(sql_plane.run_query("postgres", "", sql, max_rows=10))
    assert received == [sql]


def test_limit_with_offset_is_respected():
    out, added = with_limit("SELECT * FROM t LIMIT 10 OFFSET 20", 500)
    assert not added


def test_mysqls_limit_offset_count_is_respected():
    """MySQL spells an offset as `LIMIT 5, 10`. The tail check knew only `LIMIT n [OFFSET m]`, so it
    appended a second LIMIT after this one, a syntax error, and the query never ran."""
    for sql in ("SELECT * FROM t LIMIT 5, 10", "SELECT * FROM t ORDER BY x limit 5 ,10"):
        out, added = with_limit(sql, 500)
        assert not added and out == sql


def test_postgres_limit_all_is_respected():
    """Postgres spells "no limit" `LIMIT ALL` (`LIMIT { count | ALL }`). The tail check read only a
    digit, so it appended a second LIMIT after this one — `LIMIT ALL LIMIT 500`, two LIMIT clauses,
    which Postgres refuses, so the query never ran. The fetch is bounded by the cursor either way
    (_pg_query, _mysql_query), so leaving the statement alone still returns at most max_rows."""
    for sql in ("SELECT * FROM t LIMIT ALL", "SELECT * FROM t ORDER BY x limit all",
                "SELECT * FROM t LIMIT ALL OFFSET 20"):
        out, added = with_limit(sql, 500)
        assert not added and out == sql, sql


def test_the_standards_fetch_and_an_offset_in_rows_are_the_statements_own_limit():
    """Postgres takes the SQL standard's row limit too, `FETCH {FIRST|NEXT} [n] {ROW|ROWS} {ONLY|WITH
    TIES}`, before or after an OFFSET, and an OFFSET may say ROWS. Each ended in a shape the tail
    check did not read, so a second LIMIT went after it, and Postgres 16 refused every one of them
    (`syntax error at or near "LIMIT"`, measured 2026-10-22): the query never ran."""
    for sql in ("SELECT * FROM t ORDER BY x FETCH FIRST 4 ROWS ONLY",
                "SELECT * FROM t ORDER BY x fetch first row only",
                "SELECT * FROM t ORDER BY x FETCH NEXT 2 ROWS WITH TIES",
                "SELECT * FROM t ORDER BY x OFFSET 2 ROWS FETCH FIRST 2 ROWS ONLY",
                "SELECT * FROM t ORDER BY x FETCH FIRST 2 ROWS ONLY OFFSET 3",
                "SELECT * FROM t ORDER BY x LIMIT 2 OFFSET 3 ROWS",
                "SELECT * FROM t ORDER BY x OFFSET 3 LIMIT 2"):
        out, added = with_limit(sql, 500)
        assert not added and out == sql, sql


def test_an_offset_alone_still_gets_the_cap():
    """An OFFSET with no LIMIT or FETCH beside it limits nothing: the cap goes after it, which
    Postgres takes (`OFFSET 5 ROWS LIMIT 501` answered, 2026-10-22)."""
    for sql in ("SELECT * FROM t OFFSET 5", "SELECT * FROM t OFFSET 5 ROWS"):
        out, added = with_limit(sql, 500)
        assert added and out.rstrip().endswith("LIMIT 500"), sql
    out, added = with_limit("SELECT fetch_count, rows FROM t", 500)
    assert added and out.rstrip().endswith("LIMIT 500")


def test_all_as_a_name_is_not_read_as_a_limit():
    """`ALL` is only the statement's own limit directly after LIMIT at the end of it."""
    out, added = with_limit("SELECT all_rows FROM t", 500)
    assert added and out.rstrip().endswith("LIMIT 500")
    out, added = with_limit("SELECT * FROM (SELECT * FROM t LIMIT ALL) s", 500)
    assert added and out.rstrip().endswith("LIMIT 500")


def test_a_comma_inside_the_query_is_not_read_as_a_limit():
    out, added = with_limit("SELECT a, b FROM (SELECT a, b FROM t LIMIT 5, 10) s", 500)
    assert added and out.rstrip().endswith("LIMIT 500")


def test_limit_inside_a_subquery_does_not_count_as_the_outer_one():
    """The outer query is unbounded and must still be capped."""
    out, added = with_limit("SELECT * FROM (SELECT * FROM t LIMIT 10) s", 500)
    assert added and out.rstrip().endswith("LIMIT 500")


# ── credentials must never appear in an error ────────────────────────────────────

def test_connection_errors_do_not_echo_the_password():
    from sql_plane import _clean_db_error
    e = Exception('could not connect to postgresql://app:hunter2@db.internal:5432/analytics')
    cleaned = _clean_db_error(e)
    assert "hunter2" not in cleaned and "://***@" in cleaned


# ── a capped answer says it was capped ───────────────────────────────────────────

def _engine_over(monkeypatch, n_rows: int):
    """A stand-in for the database that honours a trailing LIMIT, as both real engines do."""
    import asyncio
    import re as _re
    import sql_plane

    async def fake(dsn, sql, timeout, max_rows):
        m = _re.search(r"LIMIT (\d+)\s*$", sql)
        recs = [(i,) for i in range(n_rows)][: int(m.group(1)) if m else None]
        return sql_plane._rows_out(["x"], recs, max_rows)

    monkeypatch.setattr(sql_plane, "_pg_query", fake)
    return lambda sql, max_rows: asyncio.run(sql_plane.run_query("postgres", "", sql, max_rows=max_rows))


def test_a_result_cut_by_the_row_cap_is_marked_truncated(monkeypatch):
    """The cap appended LIMIT max_rows, so the database never returned more than max_rows rows and
    `truncated` (len(records) > max_rows) could not be true: a caller was handed a partial answer
    as if it were the whole one."""
    run = _engine_over(monkeypatch, 100)
    out = run("SELECT x FROM big", 10)
    assert out["row_count"] == 10 and out["truncated"] is True and out["limit_applied"] == 10


def test_a_result_within_the_cap_is_not_marked_truncated(monkeypatch):
    run = _engine_over(monkeypatch, 10)
    out = run("SELECT x FROM small", 10)          # exactly the cap: nothing was left out
    assert out["row_count"] == 10 and out["truncated"] is False
    out = run("SELECT x FROM small", 50)
    assert out["row_count"] == 10 and out["truncated"] is False and out["limit_applied"] == 50


# ── the fetch itself is bounded, not just the SQL ──────────────────────────────
# #493: the row cap was enforced by appending LIMIT to the SQL and slicing after
# fetchall(). A statement carrying its own large LIMIT (or MySQL's all-rows idiom)
# was never rewritten, so the driver loaded every row into memory first. The fix
# bounds the fetch at the driver: the plane must return max_rows rows, mark
# truncated, and never ask the driver for more than max_rows + 1.

class _PgRecord(dict):
    pass   # asyncpg Records answer .keys()/.values()


class _PgCursor:
    # Mirrors asyncpg's real Cursor: fetch/fetchrow/forward only. There is deliberately
    # NO close() here — asyncpg has none, so production code calling cur.close() would
    # raise AttributeError and fail the test instead of passing silently.
    def __init__(self, rows):
        self._rows = rows
        self.fetched = None

    async def fetch(self, n):
        self.fetched = n
        return self._rows[:n]


class _PgStatement:
    def __init__(self, cursor, columns):
        self._cursor, self._columns = cursor, columns

    def get_attributes(self):
        import types
        return tuple(types.SimpleNamespace(name=c) for c in self._columns)

    async def cursor(self):
        # Mirrors asyncpg: PreparedStatement.cursor() returns an awaitable CursorFactory,
        # and awaiting it opens the real server-side cursor.
        return self._cursor


class _PgConn:
    def __init__(self, cursor, columns=("x",)):
        self._cursor, self._columns = cursor, columns

    async def prepare(self, sql):
        return _PgStatement(self._cursor, self._columns)

    def transaction(self, readonly=False):
        class _Tx:
            async def __aenter__(self):
                return None

            async def __aexit__(self, *a):
                return False

        return _Tx()

    async def close(self):
        pass


def _any_address(monkeypatch):
    """The stand-in connections reach no address. Loading the gateway anywhere in the run sets the check of the address
    a connection reached, which refuses that; these tests are about the rows, so they run without it."""
    import sql_plane
    monkeypatch.setattr(sql_plane, "PEER_CHECK", None)


def _stub_asyncpg(monkeypatch, conn):
    import sys
    import types

    _any_address(monkeypatch)

    mod = types.ModuleType("asyncpg")

    async def connect(dsn, **kw):
        return conn

    mod.connect = connect
    monkeypatch.setitem(sys.modules, "asyncpg", mod)


class _SSCursor:
    """Stands for aiomysql.SSCursor, the unbuffered cursor class."""


class _MysqlCursor:
    def __init__(self, rows):
        self._rows = rows
        self.fetched = None
        self.closed = False
        self.description = [("x",)]

    async def execute(self, sql):
        pass

    async def fetchmany(self, n):
        self.fetched = n
        return self._rows[:n]

    async def close(self):
        # An unbuffered cursor's close() reads the rest of the result off the wire.
        self.closed = True


class _MysqlConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.cursor_classes = None
        self.closed = False

    async def cursor(self, *classes):   # aiomysql's cursor() is awaitable
        self.cursor_classes = classes
        return self._cursor

    def close(self):
        self.closed = True


def _stub_aiomysql(monkeypatch, conn):
    import sys
    import types

    _any_address(monkeypatch)

    mod = types.ModuleType("aiomysql")

    async def connect(**kw):
        return conn

    mod.connect = connect
    mod.SSCursor = _SSCursor
    monkeypatch.setitem(sys.modules, "aiomysql", mod)


def test_the_postgres_fetch_never_asks_for_more_than_the_cap_plus_one(monkeypatch):
    """The stand-in engine ignores the appended LIMIT and returns the statement's own
    huge result; the plane still returns max_rows rows, says truncated, and the driver
    was asked for exactly max_rows + 1."""
    import asyncio
    import sql_plane

    rows = [_PgRecord({"x": i}) for i in range(10_000)]
    cur = _PgCursor(rows)
    _stub_asyncpg(monkeypatch, _PgConn(cur))
    out = asyncio.run(sql_plane._pg_query("postgres://u@h/db", "SELECT x FROM t LIMIT 1000000", 5.0, 100))
    assert out["row_count"] == 100 and out["truncated"] is True
    assert cur.fetched == 101, f"driver asked for {cur.fetched} rows, not 101"
    # No close() assertion: asyncpg's Cursor has no close() — the server-side portal
    # is bound to the read-only transaction and dies when the block exits.


@pytest.mark.parametrize("max_rows", [None, 100])
def test_an_answer_with_no_rows_still_names_its_columns(monkeypatch, max_rows):
    """The names were read off the first row, so a Postgres query that matched nothing answered `columns: []`.
    MySQL's come from the cursor and were always there."""
    import asyncio
    import sql_plane

    _stub_asyncpg(monkeypatch, _PgConn(_PgCursor([]), ["day", "total"]))
    out = asyncio.run(sql_plane._pg_query("postgres://u@h/db", "SELECT day, total FROM t", 5.0, max_rows))
    assert out["columns"] == ["day", "total"] and out["rows"] == [] and out["row_count"] == 0


def test_a_postgres_array_is_a_list_and_not_pythons_text_for_one(monkeypatch):
    """asyncpg hands an array over as a list, and it went out as `str(list)`: "['new', None]", and for dates
    "[datetime.date(2026, 12, 30)]", which nothing but Python reads."""
    import asyncio
    import datetime
    import decimal
    import json
    import sql_plane

    row = {"tags": ["new", "it's", None], "days": [datetime.date(2026, 12, 30)], "prices": [decimal.Decimal("1.50")],
           "grid": [[1, 2], [3, 4]], "none": []}
    _stub_asyncpg(monkeypatch, _PgConn(_PgCursor([_PgRecord(row)]), list(row)))
    out = asyncio.run(sql_plane._pg_query("postgres://u@h/db", "SELECT * FROM t", 5.0, None))
    assert out["rows"] == [[["new", "it's", None], ["2026-12-30"], ["1.50"], [[1, 2], [3, 4]], []]]
    assert json.loads(json.dumps(out)) == out


def test_the_mysql_fetch_never_asks_for_more_than_the_cap_plus_one(monkeypatch):
    """MySQL's all-rows idiom `LIMIT 0, 18446744073709551615` is never rewritten; with a
    bounded fetchmany the driver still hands over at most max_rows + 1 rows."""
    import asyncio
    import sql_plane

    rows = [(i,) for i in range(10_000)]
    cur = _MysqlCursor(rows)
    conn = _MysqlConn(cur)
    _stub_aiomysql(monkeypatch, conn)
    out = asyncio.run(sql_plane._mysql_query(
        "mysql://u@h/db", "SELECT x FROM t LIMIT 0, 18446744073709551615", 5.0, 100))
    assert out["row_count"] == 100 and out["truncated"] is True
    assert cur.fetched == 101, f"driver asked for {cur.fetched} rows, not 101"
    # The default cursor buffers the whole result inside execute(): only an unbuffered one is bounded.
    assert conn.cursor_classes == (_SSCursor,)
    # Closing the unbuffered cursor would read the rest of the result; the connection is closed instead.
    assert not cur.closed and conn.closed


def test_the_postgres_cursor_calls_match_real_asyncpg():
    """Regression guard for the #497 review thread: asyncpg's PreparedStatement.cursor() returns
    an awaitable CursorFactory (NOT a Cursor), and Cursor exposes fetch/fetchrow/forward
    only — no close(), no async context manager. The stub above mirrors this; if a future
    asyncpg changes the interface, this fails loudly instead of shipping a broken call."""
    import inspect

    asyncpg = pytest.importorskip("asyncpg")
    from asyncpg.cursor import Cursor, CursorFactory
    from asyncpg.prepared_stmt import PreparedStatement

    assert inspect.iscoroutinefunction(asyncpg.Connection.prepare)
    assert not inspect.iscoroutinefunction(PreparedStatement.cursor)
    assert not inspect.iscoroutinefunction(PreparedStatement.get_attributes)
    assert hasattr(CursorFactory, "__await__")
    assert not hasattr(CursorFactory, "fetch")
    assert hasattr(Cursor, "fetch")
    assert not hasattr(Cursor, "close")
    assert not hasattr(Cursor, "__aenter__")


def test_the_mysql_cursor_calls_match_real_aiomysql():
    """Guard for the MySQL stubs above: aiomysql's SSCursor is its unbuffered cursor, and its close()
    is its own (it reads the rest of the result off the wire), which is why the plane closes the
    connection instead of the cursor."""
    aiomysql = pytest.importorskip("aiomysql")
    assert issubclass(aiomysql.SSCursor, aiomysql.Cursor)
    assert aiomysql.SSCursor.close is not aiomysql.Cursor.close


# ── a schema the row cap cut short says truncated ───────────────────────────────
# `introspect` runs its schema query through run_query with max_rows=20000 and read only its own
# table-cap comparison, never run_query's `truncated`. A database past 20,000 columns therefore
# answered `truncated: false` with columns missing — and since the query orders by
# ordinal_position, the cut lands inside a table, so an agent sees a real table carrying a short
# column list and is told nothing was left out.

def _schema_rows(n_tables: int, cols_per_table: int = 3):
    return [("public", f"t{t}", f"c{c}", "text", "NO")
            for t in range(n_tables) for c in range(cols_per_table)]


def _stub_schema_query(monkeypatch, rows, truncated):
    """Stand in for run_query the way introspect calls it: rows plus the flags it returns."""
    import sql_plane

    async def fake(engine, dsn, sql, *, timeout=None, max_rows=None):
        return {"columns": ["table_schema", "table_name", "column_name", "data_type",
                            "is_nullable"],
                "rows": rows, "row_count": len(rows), "truncated": truncated,
                "limit_applied": max_rows if truncated else None}

    monkeypatch.setattr(sql_plane, "run_query", fake)


def test_a_schema_the_row_cap_cut_short_says_truncated(monkeypatch):
    """run_query reported the schema query itself was capped, so columns are missing from the last
    table returned. The response must say truncated even though every table that was read fits
    under max_tables."""
    import asyncio
    import sql_plane

    _stub_schema_query(monkeypatch, _schema_rows(5), truncated=True)
    out = asyncio.run(sql_plane.introspect("postgres", "postgres://u@h/db"))
    assert out["table_count"] == 5 and len(out["tables"]) == 5   # the table cap cut nothing
    assert out["truncated"] is True


def test_a_whole_schema_within_both_caps_is_not_marked_truncated(monkeypatch):
    """The guard against the flag becoming always-on: nothing was cut, so nothing is claimed."""
    import asyncio
    import sql_plane

    _stub_schema_query(monkeypatch, _schema_rows(5), truncated=False)
    out = asyncio.run(sql_plane.introspect("postgres", "postgres://u@h/db"))
    assert out["table_count"] == 5 and len(out["tables"]) == 5
    assert out["truncated"] is False


def test_the_table_cap_still_marks_a_schema_truncated(monkeypatch):
    """The original condition is kept: more tables than max_tables, with an uncapped row query."""
    import asyncio
    import sql_plane

    _stub_schema_query(monkeypatch, _schema_rows(5), truncated=False)
    out = asyncio.run(sql_plane.introspect("postgres", "postgres://u@h/db", max_tables=2))
    assert out["table_count"] == 5 and len(out["tables"]) == 2
    assert out["truncated"] is True


@pytest.mark.parametrize(("engine", "dsn", "schema", "table", "quoted"), [
    ("postgres", "postgres://u@h/db", 'pub"lic', 'we"ird', '"pub""lic"."we""ird"'),
    ("mysql", "mysql://u@h/db", "db`name", "we`ird", "`db``name`.`we``ird`"),
    # A name shaped like an injection is one identifier, and the gate reads it as one: on 0.41.26
    # this one was refused as two statements, and one whose quotes balanced reached the database.
    ("postgres", "postgres://u@h/db", "public", 'x"; DROP TABLE public.plain; --',
     '"public"."x""; DROP TABLE public.plain; --"'),
    # To MySQL a # outside quotes is a comment; inside a quoted name it is text.
    ("mysql", "mysql://u@h/db", "db", "we`ird #x", "`db`.`we``ird #x`"),
], ids=["postgres", "mysql", "postgres-injection-shaped", "mysql-hash"])
def test_introspection_samples_identifiers_containing_quote_characters(
        monkeypatch, engine, dsn, schema, table, quoted):
    """Quoted schema and table names reach the driver instead of failing the read-only gate."""
    import asyncio
    import sql_plane

    sample_sql = []

    async def fake_driver(dsn, sql, timeout, max_rows):
        if "information_schema.columns" in sql:
            return sql_plane._rows_out(
                ["table_schema", "table_name", "column_name", "data_type", "is_nullable"],
                [(schema, table, "value", "text", "YES")], max_rows)
        sample_sql.append(sql)
        return sql_plane._rows_out(["value"], [("sampled",)], max_rows)

    monkeypatch.setattr(sql_plane, f"_{'pg' if engine == 'postgres' else 'mysql'}_query", fake_driver)
    out = asyncio.run(sql_plane.introspect(engine, dsn, sample_rows=1))

    assert "sample" in out["tables"][0]
    assert sample_sql[0].startswith(f"SELECT * FROM {quoted}")


def test_no_row_cap_by_default_every_row_comes_back(monkeypatch):
    """With no max_rows (the default), no LIMIT is added and every row the query answers comes back, read from the
    driver a page at a time; a caller's own max_rows still caps, and says so."""
    import asyncio
    import sql_plane

    assert sql_plane.DEFAULT_MAX_ROWS is None
    real_pg = sql_plane._pg_query
    seen = []

    async def fake(dsn, sql, timeout, max_rows):
        seen.append(sql)
        return sql_plane._rows_out(["x"], [(i,) for i in range(12_000)], max_rows)
    monkeypatch.setattr(sql_plane, "_pg_query", fake)
    out = asyncio.run(sql_plane.run_query("postgres", "", "SELECT x FROM big"))
    assert seen == ["SELECT x FROM big"] and out["row_count"] == 12_000 and out["truncated"] is False
    assert out["limit_applied"] is None

    class Paging(_PgCursor):
        async def fetch(self, n):
            page, self._rows = self._rows[:n], self._rows[n:]
            return page

    _stub_asyncpg(monkeypatch, _PgConn(Paging([_PgRecord({"x": i}) for i in range(2_500)])))
    out = asyncio.run(real_pg("postgres://u@h/db", "SELECT x FROM t", 5.0, None))
    assert out["row_count"] == 2_500 and out["rows"][-1] == [2_499] and out["truncated"] is False

    class MyPaging(_MysqlCursor):
        async def fetchmany(self, n):
            page, self._rows = self._rows[:n], self._rows[n:]
            return page

    _stub_aiomysql(monkeypatch, _MysqlConn(MyPaging([(i,) for i in range(2_500)])))
    out = asyncio.run(sql_plane._mysql_query("mysql://u@h/db", "SELECT x FROM t", 5.0, None))
    assert out["row_count"] == 2_500 and out["truncated"] is False


def test_a_schema_lists_every_table_and_column_and_a_long_error_whole(monkeypatch):
    """No table count and no column count of ours; a database's error is handed on whole, its credential still out."""
    import asyncio
    import sql_plane

    asked = []

    async def fake(engine, dsn, sql, *, timeout=None, max_rows=None):
        asked.append(max_rows)
        rows = _schema_rows(250, 120)
        return {"columns": [], "rows": rows, "row_count": len(rows), "truncated": False, "limit_applied": None}
    monkeypatch.setattr(sql_plane, "run_query", fake)
    out = asyncio.run(sql_plane.introspect("postgres", "postgres://u@h/db"))
    assert asked == [None] and out["table_count"] == 250 and len(out["tables"]) == 250
    assert all(len(t["columns"]) == 120 for t in out["tables"]) and out["truncated"] is False
    long = "relation does not exist: " + "detail " * 200 + "at postgresql://app:hunter2@db.internal/x"
    said = sql_plane._clean_db_error(Exception(long))
    assert "hunter2" not in said and said.startswith("relation does not exist: " + "detail " * 200)
