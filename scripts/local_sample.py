"""Run the sample in a persistent, user-local PostgreSQL cluster on Windows."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys

import embedded_postgres
import psycopg


ROOT = Path(__file__).resolve().parents[1]
BIN = Path(embedded_postgres.__file__).parent / "pginstall/bin"


@contextmanager
def local_server(data, log):
    ctl = [BIN / "pg_ctl.exe", "-D", data]
    status = subprocess.run([*ctl, "status"], stdout=subprocess.DEVNULL)
    if status.returncode == 0:
        port = (data / "postmaster.pid").read_text("utf-8").splitlines()[3]
        yield port
        return
    if status.returncode != 3:
        status.check_returncode()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    subprocess.run([*ctl, "-w", "-l", log, "-o", f"-h 127.0.0.1 -p {port}", "start"], check=True)
    try:
        yield port
    finally:
        subprocess.run([*ctl, "-w", "-m", "fast", "stop"], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--shell", action="store_true", help="open psql on the saved database")
    modes.add_argument("--check-connection", action="store_true", help="print the PostgreSQL version")
    modes.add_argument("--full", action="store_true", help="load and verify the complete program in the existing database")
    args = parser.parse_args()
    state = Path(os.environ["LOCALAPPDATA"]) / "INFORMS-Team03-Sample"
    state.mkdir(exist_ok=True)
    data = state / "pgdata"
    secret = state / "local-password"
    if args.full and not (data / "PG_VERSION").exists():
        raise RuntimeError(f"Full expansion requires the existing PostgreSQL cluster at {data}")
    if not secret.exists():
        if (data / "PG_VERSION").exists():
            raise RuntimeError(f"Missing password file for existing cluster: {state}")
        with secret.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_hex(32) + "\n")
    if not (data / "PG_VERSION").exists():
        subprocess.run([BIN / "initdb.exe", "-D", data, "-U", "sample_owner",
                        "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C",
                        f"--pwfile={secret}"], check=True)
    env = dict(os.environ, PGHOST="127.0.0.1", PGUSER="sample_owner",
               PGDATABASE="informs_sample", PGPASSWORD=secret.read_text("utf-8-sig").rstrip("\r\n"))
    # Use only this cluster, even when the caller normally connects to a remote DB.
    env.pop("DATABASE_URL", None)
    env.pop("PGHOSTADDR", None)
    env.pop("PGSERVICE", None)
    env["PGCLIENTENCODING"] = "UTF8"
    with local_server(data, state / "server.log") as port:
        env["PGPORT"] = port
        if not args.full:
            with psycopg.connect(host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname="postgres",
                                 user=env["PGUSER"], password=env["PGPASSWORD"], autocommit=True) as admin:
                if not admin.execute("SELECT 1 FROM pg_database WHERE datname = 'informs_sample'").fetchone():
                    admin.execute("CREATE DATABASE informs_sample")
        if args.shell:
            command = [BIN / "psql.exe", "-X"]
        elif args.check_connection:
            command = [BIN / "psql.exe", "-XAtc", "SELECT version()"]
        else:
            command = [sys.executable, "-m", "src.informs_program"]
            if args.full:
                command.append("--full")
        subprocess.run(command, cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    main()
