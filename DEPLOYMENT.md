# Deployment runbook

Everything in this repo (`Dockerfile`, `litestream.yml`, `fly.toml`,
`.github/workflows/fly-deploy.yml`, the `ptrainer-mcp-http` entry point) is
already built. This document is every step that requires *you* to act —
accounts, secrets, uploads, Claude settings. Run them in order.

## A note on auth

Claude's custom-connector UI does **not** support a static bearer token —
only OAuth (Dynamic Client Registration or Client ID Metadata Documents), or
no auth at all ([Claude connector docs](https://claude.com/docs/connectors/building/authentication),
[Claude Help Center](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)).
So instead of a generated bearer token, the server uses **GitHub OAuth**
via FastMCP's `OAuthProxy` (verified against the installed `fastmcp==3.4.2`
source and [gofastmcp.com/servers/auth/oauth-proxy](https://gofastmcp.com/servers/auth/oauth-proxy)),
restricted in code (`src/ptrainer/mcp_server.py`) to one allowed GitHub
login. You'll create a small GitHub OAuth App below instead of running
`openssl rand -hex 32`.

---

## 1. Install flyctl and sign in

```bash
curl -L https://fly.io/install.sh | sh
fly auth login   # or: fly auth signup
```

## 2. Push this repo to GitHub

```bash
gh repo create ptrainer --private --source=. --remote=origin
git push -u origin master
```

Then add the deploy token as a repo secret (do this after step 3, once the
Fly app exists — `fly tokens create deploy` scopes the token to one app):

```bash
fly tokens create deploy -x 999999h -a ptrainer
# copy the whole output, including the leading "FlyV1 " prefix
gh secret set FLY_API_TOKEN --repo <your-gh-username>/ptrainer
# paste the token when prompted
```

## 3. Create the Fly app and volume

```bash
fly apps create ptrainer
# if "ptrainer" is taken, pick another name and update `app =` in fly.toml to match

fly volumes create ptrainer_data --app ptrainer --region lhr --size 1
```

## 4. Create a GitHub OAuth App

1. Go to <https://github.com/settings/developers> → **New OAuth App**.
2. Application name: `ptrainer` (anything you like).
3. Homepage URL: `https://ptrainer.fly.dev`
4. Authorization callback URL: `https://ptrainer.fly.dev/auth/callback`
   (adjust the hostname if you used a different app name in step 3).
5. Register, then **Generate a new client secret** — copy both the Client ID
   and the secret now (the secret is shown once).

## 5. Set Fly secrets

Every secret name the app expects:

```bash
fly secrets set \
  GITHUB_CLIENT_ID="<from step 4>" \
  GITHUB_CLIENT_SECRET="<from step 4>" \
  PTRAINER_BASE_URL="https://ptrainer.fly.dev" \
  PTRAINER_ALLOWED_GITHUB_LOGIN="<your GitHub username>" \
  --app ptrainer
```

(`PTRAINER_DB` and `PORT` are already set as plain `[env]` values in
`fly.toml` — no need to set them as secrets.)

## 6. Create an R2 bucket and set Litestream secrets

1. Cloudflare dashboard → R2 → **Create bucket** (e.g. `ptrainer-backups`).
2. R2 → **Manage API tokens** → **Create API token** → permission
   **Object Read & Write**, scoped to that bucket. Copy the Access Key ID
   and Secret Access Key, and note your Cloudflare **Account ID** (shown in
   the R2 dashboard sidebar).

```bash
fly secrets set \
  LITESTREAM_BUCKET="ptrainer-backups" \
  LITESTREAM_ENDPOINT="https://<account-id>.r2.cloudflarestorage.com" \
  LITESTREAM_ACCESS_KEY_ID="<access key id>" \
  LITESTREAM_SECRET_ACCESS_KEY="<secret access key>" \
  --app ptrainer
```

## 7. First deploy

```bash
fly deploy --app ptrainer
```

This boots one machine, which creates a fresh (empty) `/data/ptrainer.db`
and starts Litestream replicating it. That's fine — it gets overwritten
with your real data next.

## 8. Upload your local database

Stop the machine first so nothing writes to the volume mid-copy:

```bash
fly machine list --app ptrainer            # note the machine ID
fly machine stop <machine-id> --app ptrainer

fly ssh sftp put data/ptrainer.db /data/ptrainer.db --app ptrainer

fly machine start <machine-id> --app ptrainer
```

The app and Litestream resume against your real data; Litestream begins a
fresh replication generation from this point.

## 9. Verify

```bash
curl https://ptrainer.fly.dev/healthz
# {"status":"ok","schema_version":2}
```

Authenticated MCP call — easiest is to add the connector in Claude first
(next step) and ask it to call `get_summary`. Then confirm Litestream has
shipped data to R2:

```bash
fly ssh console --app ptrainer -C "litestream databases -config /etc/litestream.yml"
fly ssh console --app ptrainer -C "litestream ltx -config /etc/litestream.yml /data/ptrainer.db"
```

(Litestream 0.5.x replaced the old "snapshots/generations" model with LTX
files — `litestream ltx` is the current equivalent check.)

## 10. Add the connector in Claude

Per [Claude's custom connector docs](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp):

1. claude.ai (or Claude Desktop) → **Settings → Connectors → Add custom connector**.
2. URL: `https://ptrainer.fly.dev/mcp`
3. Claude detects OAuth is required and walks you through GitHub login —
   only your allowed GitHub login (step 5) will be accepted.
4. This syncs to Claude mobile automatically — no separate mobile setup.

## 11. Remove the local stdio entry from Claude Desktop

Edit `claude_desktop_config.json` (Claude menu → Settings → Developer → Edit
Config) and remove the `ptrainer` entry under `mcpServers`. Restart Claude
Desktop — it will use the remote connector added in step 10 instead.

## 12. Restore drill (test this before you need it)

```bash
wget https://github.com/benbjohnson/litestream/releases/download/v0.5.13/litestream-0.5.13-linux-x86_64.deb
sudo dpkg -i litestream-0.5.13-linux-x86_64.deb
# (or `brew install benbjohnson/litestream/litestream` on macOS)

cat > /tmp/restore-test.yml <<EOF
dbs:
  - path: /tmp/ptrainer-restore-test.db
    replica:
      type: s3
      bucket: ptrainer-backups
      path: ptrainer
      endpoint: https://<account-id>.r2.cloudflarestorage.com
      region: auto
      access-key-id: <access key id>
      secret-access-key: <secret access key>
EOF

litestream restore -config /tmp/restore-test.yml /tmp/ptrainer-restore-test.db

sqlite3 /tmp/ptrainer-restore-test.db "select count(*) from meals;"
```

Compare the row count against what you expect. Delete `/tmp/restore-test.yml`
and the restored db afterward (it contains real data).

## Ongoing ops

```bash
fly logs --app ptrainer                                    # tail logs
fly ssh console --app ptrainer -C "ptrainer show summary"   # CLI admin, one-off
fly deploy --app ptrainer                                   # manual redeploy
```

Scaling: don't. SQLite + a single Fly volume means exactly one machine —
`fly.toml` sets `min_machines_running = 1` and the volume can't attach to a
second machine. If you ever outgrow this, that's a rewrite (e.g. to
Postgres/Turso), not a scale-up.
