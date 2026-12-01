# Backup, restore and rollback

Run these on the server, from the project folder, with `.env.production` there.
If your compose project name is not the folder name, set
`COMPOSE_PROJECT_NAME` first. Always use these scripts' two compose files;
`docker-compose.yml` alone is a development setup.

**Never run `docker compose down -v` on a server: it deletes the database.**

## What needs backing up

| Item | How | Notes |
|---|---|---|
| Database (accounts, documents, chats, daily counts) | `scripts/backup.sh` | Contains all users' private data |
| `.env.production` | Copy it to a password manager or other secure store | Not in the backup or in Git. Without it a new server needs new secrets (users then sign in again) |
| `caddy_data` volume (certificates) | Not required | Certificates are re-issued, but repeated re-issuing is rate limited |
| Redis | Not required | Only rate-limit counters |

Uploaded files themselves are not stored; their extracted text is in the database.

## Back up

```bash
bash scripts/backup.sh
```

It writes `backups/aika-<UTC time>-<id>.dump`, reads it back to check that it is
complete, and exits with an error (leaving no file) if anything fails. It never
deletes older backups, so watch disk space and remove old ones yourself.

**A backup on the same server is not enough.** Copy it elsewhere, for example
from your own computer:

```bash
scp youruser@your-server:/path/to/project/backups/aika-....dump .
```

Optional daily backup at 02:15 (`crontab -e`); check the log regularly, and note
that this still needs an off-server copy:

```cron
15 2 * * * cd /path/to/project && bash scripts/backup.sh >> backups/backup.log 2>&1
```

## Restore

```bash
bash scripts/restore.sh backups/aika-<...>.dump
```

You must type the database name to confirm. The script:

1. checks that the file is a complete backup;
2. loads it into a **new** database in one transaction (on failure, the live
   database is not touched);
3. stops the API and swaps the databases; the old one is **kept** as
   `<name>_before_<time>`;
4. runs migrations (so an older backup is upgraded) and starts the API. If
   either fails, it swaps the old database back.

Everything saved after the backup was taken will be missing. Afterwards, sign in
and check your data, then run the smoke test.

Kept databases use disk space. List them, and drop one **only** after you are
sure you no longer need it (this cannot be undone):

```bash
C="docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml"
$C exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "\l"'
$C exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" <exact_database_name>'
```

### Restore onto a new server

1. Clone the repository and check out the release tag you were running.
2. Put your saved `.env.production` in place.
3. Start the stack: `docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait`
4. Copy the backup file to the server and run `scripts/restore.sh` on it.

The backup must come from the same or an older release than the code.

## Release and roll back

Rollback only works between **tagged releases that contain these scripts**.

Before each deployment, back up, then tag what you deploy:

```bash
bash scripts/backup.sh
git tag -a v1.0.0 -m "release v1.0.0"     # use a new number each time
git push origin v1.0.0
```

To roll back:

```bash
bash scripts/rollback.sh v1.0.0
```

You must type the tag to confirm. The script refuses if tracked files were
edited, takes a backup, downgrades the database **using the current version**,
then builds and starts the tagged version. The app is unavailable while it
builds.

**A downgrade removes data held in anything the newer migrations added.** To get
it back, return to the newer version and restore the backup that the rollback
took:

```bash
git switch main        # or the branch/tag you came from
docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
bash scripts/restore.sh backups/<the backup taken during rollback>
```

Simply checking out an older tag and rebuilding does **not** work after a
database change: the older code stops with `Can't locate revision`.

Each new migration needs a working `downgrade()`; check that before releasing.
A change of PostgreSQL major version is not covered by these steps.

## Practise it

Before real users depend on the app, and every few months, restore your latest
off-server backup onto a separate test machine and sign in.
