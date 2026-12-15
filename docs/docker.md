# Docker — Running OpenOutFind on a Server

> **This is not the install path.** The supported install is
> `uvx --from git+https://github.com/Tasima/OpenOutFind outfind find 10` — see the README quick start.
> (`uvx --from openoutfind` installs **upstream's** package from PyPI, not this fork; see
> [FORK.md](../FORK.md).) This page is for running it unattended on
> a server, which is the one job the image still does better than a shell.
> Development and tests run natively; there is no `docker-test`.

> **There is no daemon any more.** The work verb is bounded by a goal, so **the container runs one job
> and exits** — `docker run … 10 emails` means ten more leads with addresses, then stop. Nothing here
> loops; whatever schedules the container (a systemd timer, a cron entry) decides how often, which is
> the right place for that decision. A container that ends is also a container you can see fail.

The image is a slim Python runtime with **no browser and no VNC** — a venv at `/opt/venv` holding the
installed package, and nothing from the build stage.

## Quick Start (Pre-built Image)

Pre-built images of this fork are published to GitHub Container Registry as
`ghcr.io/tasima/openoutfind` by `.github/workflows/deploy.yml` on every green push to `main`.
(Upstream's image is `ghcr.io/eracle/openoutfind`; it does not carry this fork's changes.)

```bash
docker run --pull always --env-file openoutfind.env -v ~/.openoutfind/data:/app/data \
  ghcr.io/tasima/openoutfind:latest 10 emails > leads.csv
```

- **The arguments are the goal.** Anything after the image name goes to `find`, so `10 emails` is ten
  more leads carrying an address; with none given it finds one. The CSV lands on **stdout** —
  redirect it, and note that it carries every lead in the store, so the newest file supersedes the last.
- **There is no onboarding and no prompt** — configuration is the environment, so pass it in with
  `--env-file openoutfind.env` (or `-e OPENOUTFIND_…` per variable; see
  [configuration.md](configuration.md)). A run missing a value stops with one error naming every
  variable that would satisfy it. The container needs no TTY. Do not pass `-t` when redirecting: a TTY makes stdout and
  stderr the same stream, and the CSV would arrive with the logs mixed into it.
- `-v ~/.openoutfind/data:/app/data` persists everything (the CRM database, with the embeddings and the walk's measurements in it) on
  your host across restarts. The image sets `OPENOUTFIND_DB=/app/data/db.sqlite3`.

There are **no ports to publish** — there is no web server of its own and no browser to watch.
(To browse your CRM, run the Django Admin separately; see below.)

### Available Tags

| Tag | Description |
|:----|:------------|
| `latest` | Latest published build |
| `sha-<commit>` | Pinned to a specific commit |
| `1.0.0` / `1.0` | Semantic version (when tagged) |

### Running it repeatedly

The container exits when its goal is met, so "keep it running" is a scheduling question and belongs to
whatever schedules things on that host. A systemd timer firing hourly:

```ini
# outfind.service — pair with a .timer of your choosing
[Service]
Type=oneshot
ExecStart=/usr/bin/docker run --rm --env-file /srv/openoutfind.env -v /srv/openoutfind:/app/data \
  ghcr.io/tasima/openoutfind:latest 10 emails
StandardOutput=append:/srv/openoutfind/leads.csv
```

Exit 0 means the goal was met; non-zero means it stopped short and said why on stderr, which the
journal will have. Stopping it is `docker stop`, and data persists in the mounted directory —
the number you ask for is *more than you already have*, so the next run continues rather than
restarting.

### View your CRM (Django Admin)

The image runs a job, not a web server. To browse Leads and Deals, run the admin server
(locally or in a second container) and publish port 8000 **on the loopback address only** —
the Admin holds every lead's name and address, and a bare `-p 8000:8000` opens it on every
interface of the host, past a host firewall such as ufw:

```bash
docker run --pull always -it -p 127.0.0.1:8000:8000 -v ~/.openoutfind/data:/app/data \
  ghcr.io/tasima/openoutfind:latest outfind runserver --insecure 0.0.0.0:8000
```

`0.0.0.0` is inside the container, so the published port can reach it; `--insecure` serves the
Admin's stylesheets now that `DEBUG` is off. On a remote server, reach it through
`ssh -L 8000:127.0.0.1:8000 <server>` rather than opening the port.

Then open **http://localhost:8000/admin/** (create a superuser first with
`outfind createsuperuser`).

---

## Build from Source (Docker Compose)

`local.yml` builds the same production image from a checkout.

### Prerequisites

- [Make](https://www.gnu.org/software/make/)
- [Docker](https://www.docker.com/)
- [Docker Compose](https://docs.docker.com/compose/)

### Build & Run

```bash
git clone https://github.com/Tasima/OpenOutFind.git
cd OpenOutFind

# Build and start
make up
```

**The code is what the image was built from.** Only `./data` is mounted, so moving an instance
forward is `git pull` + rebuild — never a live edit inside the container.

**Note:** The compose file uses `HOST_UID` / `HOST_GID` environment variables (defaulting to 1000)
for file ownership. If your host UID differs from 1000, set them explicitly:

```bash
HOST_UID=$(id -u) HOST_GID=$(id -g) make up
```

### Useful Commands

| Command | Description |
|:--------|:------------|
| `make build` | Build the Docker image without starting |
| `make up` | Build and run one job |
| `make stop` | Stop the running containers |
| `make logs` | Follow application logs |

### Use an existing `db.sqlite3`

To run against a database file you already have, bind-mount the host **directory** containing it onto
`/app/data` (the image opens `/app/data/db.sqlite3`):

```bash
docker run --pull always -v ~/.openoutfind/data:/app/data ghcr.io/tasima/openoutfind:latest
```

Place your `db.sqlite3` inside the mounted directory (`~/.openoutfind/data/` above; swap for your own
path). Two caveats: the dir and file must be writable by uid 1000 (the container user) or writes fail
with `readonly database`; and `find` applies migrations on the way in, so back the file up first
(`cp db.sqlite3{,.bak}`) if it's precious.

Note that a native install uses the **same default path**, so `outfind` and the container can
be pointed at one CRM — but never at the same time. **One job per database, ever**: SQLite's WAL lets
`status` read alongside a running job, not two jobs write.
