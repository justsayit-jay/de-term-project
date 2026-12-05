# Share the INFORMS 2026 demo

Streamlit Community Cloud serves the app from GitHub. Neon stores the conference program and each visitor's saved profile. Once both services are configured, visitors can use the same link while your computer is offline.

## 1. Push the app to GitHub

Commit and push the release to your deployment branch. In the GitHub file browser, confirm that the branch contains `app.py`, `requirements.txt`, `.streamlit/config.toml`, `src/informs_program/`, `sql/recommend_interests.sql`, `sql/user_profiles.sql`, and `data/raw/mirasmart/informs_2026_topic_filter.html`. The app reads both the ranking SQL and the topic file at startup. Keep credentials in the hosting service's Secrets settings. For an invite-only launch, a private GitHub repository gives the app private visibility on its first deployment. [Streamlit sharing settings](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app)

## 2. Restore the conference into an empty Neon database

Sign in to Neon, or use your existing GitHub account to sign up on your first visit. Create a project with **PostgreSQL 18**. The author search uses PostgreSQL 18's Unicode case folding. In **Connect**, select the database owner and your empty database, turn **Connection pooling** off, and copy the direct connection string with its TLS settings. Use the repository's conference backup. It contains the program and ORCID enrichment, and the profile migration creates empty attendee tables. [Neon accounts](https://neon.com/docs/manage/accounts) · [Neon connection settings](https://neon.com/docs/get-started/connect-neon) · [Conference backup](../db/informs_2026.dump)

Open PowerShell 7.1 or later in the project root with PostgreSQL 18 client tools on your path. If you installed `requirements-local.txt` on Windows, the following commands add the bundled clients to the current PowerShell session.

```powershell
$pgBin = .\.venv\Scripts\python.exe -c "from scripts.local_sample import BIN; print(BIN)"
$env:Path = "$pgBin;$env:Path"
```

Run the restore **once**, against the empty database. Routine app updates use the existing database.

```powershell
$ownerUrl = Read-Host 'Paste the direct Neon owner connection string' -MaskInput
pg_restore --no-owner --no-acl --single-transaction --dbname="$ownerUrl" db/informs_2026.dump
if ($LASTEXITCODE -ne 0) { throw 'Conference restore failed.' }
psql -X -v ON_ERROR_STOP=1 -1 --dbname="$ownerUrl" -f sql/user_profiles.sql
if ($LASTEXITCODE -ne 0) { throw 'Profile schema initialization failed.' }
psql -X -v ON_ERROR_STOP=1 --dbname="$ownerUrl"
```

## 3. Give the app its own database login

At the `psql` prompt opened above, paste the following block. It gives the app read access to the program and the writes required to save profiles. At the password prompt, enter a password generated for this login. [Neon database roles](https://neon.com/docs/manage/roles)

```sql
BEGIN;
CREATE ROLE informs_app LOGIN;
GRANT CONNECT ON DATABASE :"DBNAME" TO informs_app;
GRANT USAGE ON SCHEMA informs TO informs_app;
GRANT SELECT ON ALL TABLES IN SCHEMA informs TO informs_app;
GRANT INSERT, UPDATE ON informs.app_user, informs.user_conference_plan TO informs_app;
GRANT INSERT ON informs.topic TO informs_app;
GRANT INSERT, DELETE ON informs.user_interest, informs.user_network,
    informs.user_known_program_credit TO informs_app;
COMMIT;
\password informs_app
```

Type `\q` to return to PowerShell.

## 4. Deploy and share the app

1. Sign in to Streamlit Community Cloud. On your first visit, select **Continue with GitHub** to create your Community Cloud account. Then connect GitHub to grant access to the repository. Deploying requires repository admin access. Select **Create app**, choose the repository and branch you pushed, and enter `app.py` as the main file. [Create your account](https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/create-your-account) · [Connect GitHub](https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/connect-your-github-account) · [Deploy from GitHub](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
2. Open **Advanced settings**, select **Python 3.12**, and paste the following into **Secrets**. Substitute your direct Neon host, database name and the `informs_app` password. Preserve the TLS parameters from Neon and URL-encode any reserved characters in the password. Keep `DATABASE_URL` at the top level so Streamlit exposes it to the app as an environment variable. Then select **Deploy**. [Community Cloud secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management)

   ```toml
   DATABASE_URL = "postgresql://informs_app:PASSWORD@HOST/DATABASE?sslmode=require&channel_binding=require"
   ```

3. Open the deployed `.streamlit.app` URL. Search for `manufacturing` and check for **Sessions (5)** and **Researchers (5)** with linked evidence. In **My profile**, select **Manufacturing**, save a test profile, and reopen it from a second browser session using its return code.
4. For invited viewers, select **Share**, add their email addresses, and send them the app URL. For an open demo, set **Settings → Sharing → Who can view this app** to **This app is public and searchable**, then share the URL. Each visitor keeps their own profile return code. [Manage viewer access](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app)
