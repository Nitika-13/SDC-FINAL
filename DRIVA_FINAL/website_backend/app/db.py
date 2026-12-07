"""Database access. One small class hides the driver: MySQL (PyMySQL) on the real server, SQLite only for local tests.
All SQL elsewhere is written once, with %s placeholders, and works on both."""
import os
import queue
import re
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from urllib.parse import unquote, urlparse

SCHEMA_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "database", "schema.sql")


class IntegrityError(Exception):
    """A rule of the database was broken (duplicate, missing parent row, CHECK)."""


def mysql_settings(cfg):
    """From MYSQL_URL (mysql://user:pass@host:3306/dbname) or the separate MYSQL_* variables."""
    s = {"host": cfg.mysql_host, "port": cfg.mysql_port, "user": cfg.mysql_user, "password": cfg.mysql_password, "database": cfg.mysql_database}
    if cfg.mysql_url:
        u = urlparse(cfg.mysql_url)
        s.update(host=u.hostname or s["host"], port=u.port or 3306, user=unquote(u.username or ""), password=unquote(u.password or ""),
                 database=(u.path or "/").lstrip("/") or s["database"])
    s["ssl_ca"] = cfg.mysql_ssl_ca
    s["ssl"] = cfg.mysql_ssl
    return s


class Tx:
    """One connection inside one transaction."""
    def __init__(self, conn, kind):
        self.conn, self.kind = conn, kind

    def _sql(self, sql):
        return sql.replace("%s", "?") if self.kind == "sqlite" else sql

    @staticmethod
    def _run(cur, sql, params, many=False):
        try:
            (cur.executemany if many else cur.execute)(sql, params)
        except Exception as e:
            if Db._is_integrity(e):
                raise IntegrityError(str(e)) from e
            raise

    def q(self, sql, params=()):
        """SELECT -> list of dicts."""
        cur = self.conn.cursor()
        try:
            self._run(cur, self._sql(sql), tuple(params))
            if self.kind == "sqlite":
                cols = [c[0] for c in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]
            return list(cur.fetchall())
        finally:
            cur.close()

    def one(self, sql, params=()):
        r = self.q(sql, params)
        return r[0] if r else None

    def x(self, sql, params=()):
        """INSERT / UPDATE / DELETE -> (rows changed, last insert id)."""
        cur = self.conn.cursor()
        try:
            self._run(cur, self._sql(sql), tuple(params))
            return cur.rowcount, cur.lastrowid
        finally:
            cur.close()

    def many(self, sql, rows):
        rows = [tuple(r) for r in rows]
        if not rows:
            return 0
        cur = self.conn.cursor()
        try:
            self._run(cur, self._sql(sql), rows, many=True)
            return cur.rowcount
        finally:
            cur.close()


class Db:
    def __init__(self, kind, settings=None, path=None, pool_size=5):
        self.kind = kind
        self.settings = settings or {}
        self.path = path
        self._pool = queue.LifoQueue(pool_size)
        self._tmp = None
        self.lock = threading.Lock()
        if kind == "sqlite" and not path:
            fd, self.path = tempfile.mkstemp(suffix=".db", prefix="driva_test_")
            os.close(fd)
            self._tmp = self.path
        if kind == "mysql":
            import pymysql  # noqa: F401  (fail early with a clear message)

    # ---- connections
    def _connect(self):
        if self.kind == "sqlite":
            c = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=30)
            c.execute("PRAGMA foreign_keys=ON")
            return c
        import pymysql
        from pymysql.cursors import DictCursor
        s = self.settings
        kw = dict(host=s["host"], port=int(s["port"]), user=s["user"], password=s["password"], database=s["database"], charset="utf8mb4",
                  cursorclass=DictCursor, autocommit=False, connect_timeout=15, read_timeout=60, write_timeout=60)
        if s.get("ssl_ca"):
            kw.update(ssl_ca=s["ssl_ca"], ssl_verify_cert=True, ssl_verify_identity=True)
        elif s.get("ssl"):
            import certifi
            kw.update(ssl_ca=certifi.where(), ssl_verify_cert=True, ssl_verify_identity=True)
        return pymysql.connect(**kw)

    def _get(self):
        if self.kind == "sqlite":
            return self._connect()
        try:
            c = self._pool.get_nowait()
            try:
                c.ping(reconnect=True)
            except Exception:
                c = self._connect()
            return c
        except queue.Empty:
            return self._connect()

    def _put(self, c):
        if self.kind == "sqlite":
            c.close()
            return
        try:
            self._pool.put_nowait(c)
        except queue.Full:
            c.close()

    @contextmanager
    def tx(self):
        """All statements inside succeed together or not at all."""
        c = self._get()
        t = Tx(c, self.kind)
        try:
            if self.kind == "sqlite":
                c.execute("BEGIN IMMEDIATE")
            yield t
            c.commit() if self.kind == "mysql" else c.execute("COMMIT")
        except BaseException as e:
            try:
                c.rollback() if self.kind == "mysql" else c.execute("ROLLBACK")
            except Exception:
                pass
            if self._is_integrity(e):
                raise IntegrityError(str(e)) from e
            raise
        finally:
            self._put(c)

    @staticmethod
    def _is_integrity(e):
        if isinstance(e, sqlite3.IntegrityError):
            return True
        return type(e).__name__ == "IntegrityError" and type(e).__module__.startswith("pymysql")

    # ---- schema
    def create_schema(self):
        """Create any missing tables from database/schema.sql (safe to run on every start)."""
        ddl = open(SCHEMA_FILE, encoding="utf-8").read()
        ddl = re.sub(r"--[^\n]*", "", ddl)
        stmts = [s.strip() for s in ddl.split(";") if s.strip()]
        if self.kind == "sqlite":
            stmts = [self._to_sqlite(s) for s in stmts]
        with self.tx() as t:
            have = self._tables(t)
            for s in stmts:
                m = re.match(r"CREATE TABLE (\w+)", s)
                if m and m.group(1) in have:
                    continue
                m = re.match(r"CREATE INDEX (\w+) ON (\w+)", s)
                if m and m.group(2) in have:
                    continue          # indexes of an existing table were made with it
                if self.kind == "mysql":
                    t.x(s)
                else:
                    t.conn.execute(s)

    def _tables(self, t):
        if self.kind == "sqlite":
            return {r["name"] for r in t.q("SELECT name FROM sqlite_master WHERE type='table'")}
        return {list(r.values())[0] for r in t.q("SHOW TABLES")}

    @staticmethod
    def _to_sqlite(s):
        s = re.sub(r"\)\s*ENGINE=\w+[^;]*$", ")", s)
        s = re.sub(r"\b(?:BIGINT|INT)\s+UNSIGNED\s+NOT NULL\s+AUTO_INCREMENT", "INTEGER NOT NULL", s)
        s = re.sub(r"\s+UNSIGNED", "", s)
        return s

    def close(self):
        while not self._pool.empty():
            try:
                self._pool.get_nowait().close()
            except Exception:
                pass
        if self._tmp:
            try:
                os.remove(self._tmp)
            except OSError:
                pass
