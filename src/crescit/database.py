"""One disposable PostgreSQL server per experiment, one database per scale."""

from __future__ import annotations

import os
import secrets
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic, sleep
from uuid import uuid4

import psycopg
from psycopg import sql

from .config import Fixture

IMAGE = "postgres:18.6@sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42"


def remaining_ms(deadline: float) -> int:
    ms = int((deadline - monotonic()) * 1000)
    if ms < 1:
        raise TimeoutError("Benchmark time budget exhausted")
    return min(ms, 2_147_483_647)


def _docker(*args, timeout, env=None):
    result = subprocess.run(
        ["docker", *args], check=False, capture_output=True, text=True, timeout=timeout, env=env
    )
    if result.returncode:
        raise RuntimeError(f"Docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


@dataclass(frozen=True)
class Server:
    port: str
    password: str = field(repr=False)
    reader_password: str = field(repr=False)

    def connect(self, deadline: float, dbname="postgres", *, reader=False):
        budget = remaining_ms(deadline)
        return psycopg.connect(
            host="127.0.0.1",
            hostaddr="127.0.0.1",
            port=self.port,
            user="crescit_reader" if reader else "postgres",
            password=self.reader_password if reader else self.password,
            dbname=dbname,
            autocommit=True,
            connect_timeout=2,
            sslmode="disable",
            options=f"-c statement_timeout={budget} -c transaction_timeout={budget}",
        )


@contextmanager
def postgres(deadline: float):
    name = "crescit-" + uuid4().hex
    password = secrets.token_urlsafe(32)
    try:
        _docker(
            "run",
            "--rm",
            "-d",
            "--name",
            name,
            "--shm-size=256m",
            "--publish",
            "127.0.0.1::5432",
            "--env",
            "POSTGRES_PASSWORD",
            IMAGE,
            env={**os.environ, "POSTGRES_PASSWORD": password},
            timeout=remaining_ms(deadline) / 1000,
        )
        address = _docker("port", name, "5432/tcp", timeout=remaining_ms(deadline) / 1000)
        host, port = address.split(":")
        if host != "127.0.0.1":
            raise RuntimeError("Expected a loopback-only PostgreSQL port")

        server = Server(port, password, secrets.token_urlsafe(32))
        # The image starts a temporary socket-only server before enabling TCP.
        startup = min(deadline, monotonic() + 30)
        while True:
            try:
                admin = server.connect(deadline)
                break
            except psycopg.OperationalError as exc:
                if monotonic() >= startup:
                    raise TimeoutError("PostgreSQL did not become ready") from exc
                sleep(0.1)
        with admin:
            with psycopg.ClientCursor(admin) as cursor:
                cursor.execute(
                    "CREATE ROLE crescit_reader LOGIN PASSWORD %s", (server.reader_password,)
                )
            yield server, admin
    finally:
        # Also cover an interrupted 'docker run' before it returns a container ID.
        try:
            _docker("rm", "-f", name, timeout=15)
        except RuntimeError as exc:
            if "No such container" not in str(exc):
                raise


@contextmanager
def dataset(
    server: Server, admin: psycopg.Connection, fixture: Fixture, rows: int, deadline: float
):
    admin.execute(sql.SQL("SET statement_timeout = {}").format(remaining_ms(deadline)))
    admin.execute("CREATE DATABASE crescit")
    with server.connect(deadline, "crescit") as setup, setup.transaction():
        # The trusted seed can contain multiple statements. Psycopg quotes values
        # client-side here. Query trials use server-side binding as a separate login.
        setup.execute(fixture.schema)
        started = monotonic()
        with psycopg.ClientCursor(setup) as cursor:
            cursor.execute(fixture.seed, {**fixture.params, "rows": rows})
        seed_seconds = monotonic() - started
        setup.execute("ANALYZE")
        actual = setup.execute(
            sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(fixture.table))
        ).fetchone()[0]
        if actual != rows:
            raise ValueError(f"Expected {rows} rows in {fixture.table}, got {actual}")
        setup.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO crescit_reader")
    with server.connect(deadline, "crescit", reader=True) as reader:
        reader.read_only = True
        with reader.transaction():
            yield reader, seed_seconds
    # On errors the outer container cleanup reclaims the entire cluster instead.
    admin.execute("DROP DATABASE crescit")
