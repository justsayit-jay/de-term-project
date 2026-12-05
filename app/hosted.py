"""A database for a host that has none, such as Streamlit Community Cloud.

With INFORMS_EMBEDDED_DB=1 in the environment (on Community Cloud: a line in the app's Secrets) the app starts
a PostgreSQL server of its own, restores db/informs_2026.dump into it and points DATABASE_URL at it. The server
lives in a temporary directory, so it is rebuilt from the dump every time the app restarts. Without the setting
nothing happens and the pages connect as before.
"""

import os
from pathlib import Path
import subprocess
import tempfile

import psycopg
import streamlit as st


DUMP = Path(__file__).resolve().parents[1] / "db/informs_2026.dump"


@st.cache_resource(show_spinner="Starting the database from db/informs_2026.dump…")
def server():
    """The app's own PostgreSQL server and the URL of the restored database. Started once per app process."""
    import embedded_postgres  # needed only on such a host

    own = embedded_postgres.get_server(Path(tempfile.mkdtemp()) / "pgdata", cleanup_mode="delete")
    with psycopg.connect(own.get_uri(), autocommit=True) as admin:
        admin.execute("CREATE DATABASE informs_2026")
    url = own.get_uri(database="informs_2026")
    # The same restore the README describes, with the client that comes with the server.
    subprocess.run([Path(embedded_postgres.__file__).parent / "pginstall/bin/pg_restore", "--no-owner", "--no-acl",
                    "--single-transaction", "--dbname", url, DUMP], check=True)
    return own, url  # the handle is kept so that the server stays up


def own_database():
    """Call before connecting. Does nothing unless INFORMS_EMBEDDED_DB=1."""
    if os.environ.get("INFORMS_EMBEDDED_DB") == "1":
        os.environ["DATABASE_URL"] = server()[1]
