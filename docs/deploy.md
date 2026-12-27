# Going online

All services below have free plans. These steps follow the providers' documentation and have not been run
end to end yet. Type passwords and tokens only into the providers' own pages and into `.env.online`.

The online version uses **Energy-Charts**, because its data may be shown publicly (CC BY 4.0, with credit).

## 1. GitHub

Put the automation files where GitHub looks for them. They run code automatically, so read them first.

```bash
cd ~/Documents/my-project/grid-demand-forecaster
mkdir -p .github/workflows
mv github-setup/ci.yml github-setup/daily.yml github-setup/weekly.yml .github/workflows/
mv github-setup/pre-commit-config.yaml .pre-commit-config.yaml
rmdir github-setup
git init -b main
git add .
git status          # must NOT list .env, .env.online, data/ or my-notes/
git commit -m "feat: day-ahead electricity demand forecasting for Hungary"
```

Then publish from Cursor: *Source Control* (branch icon) > *Publish Branch* > public repository. The
*Actions* tab on GitHub should show a green CI run after a few minutes.

## 2. Neon: the online database

Create a project on [neon.com](https://neon.com). Press *Connect*, turn *Connection pooling* off and copy the
connection string.

## 3. DagsHub: the online model store

On [dagshub.com](https://dagshub.com), connect the GitHub repository. *Remote* > *Experiments* shows the MLflow
address, username and token.

## 4. Fill the online database

```bash
cat > .env.online <<'END'
DATABASE_URL=''
MLFLOW_TRACKING_URI=''
MLFLOW_TRACKING_USERNAME=''
MLFLOW_TRACKING_PASSWORD=''
END
```

Open `.env.online` in Cursor, paste the four values between the single quotes and save. Git ignores this file.
Then:

```bash
./start.sh online
```

## 5. A read-only user for the public page

In Neon's *SQL Editor*, with your own long password:

```sql
CREATE ROLE dashboard LOGIN PASSWORD 'choose-a-long-password';
GRANT USAGE ON SCHEMA public TO dashboard;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dashboard;
```

## 6. Streamlit Community Cloud: the public page

On [share.streamlit.io](https://share.streamlit.io): *Create app*, choose the repository, main file
`dashboard/app.py`. Under *Advanced settings* > *Secrets*, use the same connection string as in step 2, but with
the user `dashboard` and its password:

```toml
DATABASE_URL = "postgresql://dashboard:PASSWORD@HOST/DATABASE?sslmode=require"
DEMAND_SOURCE = "energy_charts"
```

You get a public `.streamlit.app` address. Put it in the README under *Live demo*.

## 7. Automatic daily forecasts

On GitHub, *Settings > Secrets and variables > Actions*:

- **Secrets:** `DATABASE_URL` (from step 2, not the read-only one), `MLFLOW_TRACKING_URI`,
  `MLFLOW_TRACKING_USERNAME`, `MLFLOW_TRACKING_PASSWORD`
- **Variables:** `PIPELINE_ENABLED` = `true`

Then *Actions > Daily forecast > Run workflow* to test it. This works after 09:00 Budapest time.

## Optional: the API on Render

New web service from the repository, Docker, free plan. Set `DATABASE_URL` (the read-only user) and
`DEMAND_SOURCE=energy_charts`. Use `/docs` as the health check path. `/health` answers 503 when forecasts are old,
and Render would then restart a working service.
