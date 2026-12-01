# Deployment Checklist

For one server running Docker Compose with Caddy. See
`DEPLOYMENT_READINESS_SUMMARY.md` for what has and has not been verified.
Always use **both** compose files: `docker-compose.yml` alone is a development
setup that exposes the database.

## 1. Before the first deployment

- [ ] A Linux server with Docker Engine and Docker Compose 2.24 or newer, plus
      `git`, `bash` and `curl`
- [ ] A domain whose DNS A record points at the server
- [ ] Firewall allows TCP 80 and 443 (UDP 443 for HTTP/3) and your SSH access
- [ ] An OpenAI project and API key, with a **hard spend limit** set in the
      OpenAI settings (an alert alone does not stop spending)
- [ ] Your users know that their document text and questions are sent to OpenAI

## 2. Settings

On the server:

```bash
cp .env.production.example .env.production
chmod 600 .env.production
```

Fill it in with an editor. Do not paste secrets into chats, tickets or Git.

| Variable | Requirement |
|---|---|
| `APP_DOMAIN` | your domain, without `https://` |
| `APP_CORS_ORIGINS` | JSON list, for example `["https://your-domain"]` |
| `POSTGRES_PASSWORD` | strong; letters and digits only |
| `APP_JWT_SECRET_KEY` | at least 32 characters |
| `APP_METRICS_TOKEN` | at least 16 characters |
| `APP_ALLOWED_EMAILS` | your users' addresses and a smoke-test address, comma-separated |
| `APP_DAILY_QUESTION_LIMIT` | questions per user per day (default 50) |
| `APP_LLM_PROVIDER`, `APP_EMBEDDING_PROVIDER` | `openai` |
| `APP_OPENAI_API_KEY` | your key |

Generate each secret separately:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

All other settings are optional; the README lists them with their defaults.
Do not `source` this file in a shell. Keep a copy of it in a secure place off
the server.

## 3. Deploy

```bash
docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml config -q
```

```bash
docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```

Order: PostgreSQL and Redis become healthy, `migrate` runs and exits, then the
API starts, then Caddy.

## 4. Verify

```bash
curl -fsS http://127.0.0.1:8000/health/ready
```

On the server, set `METRICS_TOKEN`, `COMPOSE_PROJECT_NAME` (normally the folder
name), `SMOKE_TEST_EMAIL`, `SMOKE_TEST_PASSWORD` and
`SMOKE_EXPECT_PROVIDER=openai`, then:

```bash
bash scripts/smoke-test.sh http://127.0.0.1:8000
```

From another computer, with the same account settings:

```bash
SMOKE_PUBLIC=1 bash scripts/smoke-test.sh https://your-domain
```

- [ ] Both runs pass
- [ ] The site opens in a browser with a valid certificate, on desktop and phone
- [ ] A real question about a real document gets a correct, cited answer
- [ ] Someone whose address is not listed cannot register

`scripts/reliability-test.sh` restarts and stops containers: use it on a test
copy, not while people are using the app.

## 5. HTTPS, metrics and monitoring

- Caddy obtains and renews certificates; keep the `caddy_data` volume.
- `/metrics` returns 404 publicly. On the server it needs
  `Authorization: Bearer <APP_METRICS_TOKEN>`.
- No uptime monitoring or error tracking is set up by this project. At minimum,
  point an external uptime check at `https://your-domain/health/ready`, and look
  at the `api` logs regularly.
- Check that your Docker host rotates container logs, and watch disk space.

## 6. Updates, backup and rollback

Before each update: back up, then tag the release. See
[deploy/BACKUP_AND_ROLLBACK.md](deploy/BACKUP_AND_ROLLBACK.md).

- [ ] Backups run regularly and are copied off the server
- [ ] A restore from an off-server copy has been practised
- [ ] The current release is tagged
- [ ] CI is green for the commit you deploy

## 7. Troubleshooting

See the Troubleshooting table in the README.
