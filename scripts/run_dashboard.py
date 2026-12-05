"""Open the dashboard on the restored informs_2026 database in the user-local cluster.

    python scripts/run_dashboard.py [streamlit options]

Uses the cluster scripts/local_sample.py created. Starts the server when it is not
running and stops it again when the dashboard exits.
"""

import os
from pathlib import Path
import socket
import subprocess
import sys

import embedded_postgres


ROOT = Path(__file__).resolve().parents[1]
BIN = Path(embedded_postgres.__file__).parent / "pginstall/bin"
STATE = Path(os.environ["LOCALAPPDATA"]) / "INFORMS-Team03-Sample"
DATA = STATE / "pgdata"
# The server gets a hidden console of its own. Sharing this terminal's console leaves a
# server that refuses every new connection once the terminal is closed.
DETACHED = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)


def main():
    if not (DATA / "PG_VERSION").exists():
        raise SystemExit(f"No PostgreSQL cluster at {DATA}. Run scripts/local_sample.py first.")
    ctl = [BIN / "pg_ctl.exe", "-D", DATA]
    started = subprocess.run([*ctl, "status"], **DETACHED).returncode != 0
    if started:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        subprocess.run([*ctl, "-w", "-l", STATE / "server.log", "-o", f"-h 127.0.0.1 -p {port}", "start"],
                       check=True, **DETACHED)
    port = (DATA / "postmaster.pid").read_text("utf-8").splitlines()[3].strip()
    env = dict(os.environ, PGHOST="127.0.0.1", PGPORT=port, PGUSER="sample_owner",
               PGDATABASE="informs_2026", PGCLIENTENCODING="UTF8",
               PGPASSWORD=(STATE / "local-password").read_text("utf-8-sig").strip())
    # Use only this cluster, even when the caller normally connects to a remote DB.
    for name in ("DATABASE_URL", "PGHOSTADDR", "PGSERVICE"):
        env.pop(name, None)
    try:
        subprocess.run([sys.executable, "-m", "streamlit", "run", ROOT / "app/dashboard.py",
                        "--server.address=127.0.0.1", "--browser.gatherUsageStats=false", *sys.argv[1:]],
                       cwd=ROOT, env=env)
    except KeyboardInterrupt:
        pass
    finally:
        if started:
            subprocess.run([*ctl, "-w", "-m", "fast", "stop"], **DETACHED)


if __name__ == "__main__":
    main()
