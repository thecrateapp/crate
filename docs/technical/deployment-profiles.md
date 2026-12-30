---
title: Deployment profiles
summary: Choose and operate the correct Crate deployment model without mixing their commands.
section: operations
audience: [operator, developer]
status: canonical
order: 110
verified: 2026-11-18
sources:
  [
    Makefile,
    install.sh,
    docker-compose.home.yaml,
    docker-compose.yaml,
    docker-compose.project.yaml,
    deploy/docker-proxy/haproxy.cfg,
    app/crate/secret_files.py,
    scripts/deploy.sh,
    scripts/deploy-remote.sh,
    scripts/worker_queue_contract.py,
  ]
---

# Deployment profiles

Crate has three supported operational profiles. They share application images,
but not their filesystems, secrets, compose overlays or upgrade command.

| Profile           | Use it for                    | Entry point                               | Do not use it for         |
| ----------------- | ----------------------------- | ----------------------------------------- | ------------------------- |
| Local development | feature work and tests        | `make dev`                                | persistent hosting        |
| Home self-hosted  | a single independent instance | `install.sh` + `docker-compose.home.yaml` | project production deploy |
| Project hosted    | the maintained project server | `make deploy`                             | generic self-hosting      |

## Local development

`make dev` combines the dev compose and readplane overlay, then runs Vite
servers. It uses fixtures and development credentials. Start/stop it with
`make dev` and `make dev-down`; reset only when it is safe to discard local
volumes with `make dev-reset`.

## Home self-hosted

The installer writes a small compose installation to `CRATE_INSTALL_DIR` and
starts pre-built images. Its media variable is `MUSIC_DIR`, unlike the base
production stack's `MEDIA_DIR/music` convention. It creates a cache Redis and
a durable AOF Redis, both protected by the same generated `REDIS_PASSWORD`.

Required secret state in its `.env`:

| Variable                        | Why it must persist                                  |
| ------------------------------- | ---------------------------------------------------- |
| `JWT_SECRET`                    | user sessions and signed application state           |
| `REDIS_PASSWORD`                | cache Redis, broker and durable Redis authentication |
| `CRATE_READPLANE_SERVICE_TOKEN` | API/readplane service authentication                 |
| PostgreSQL passwords            | database startup and application access              |

The home profile does not include the project stack's PostgreSQL backup sidecar.
Create and test a host-managed PostgreSQL backup procedure before depending on
it with irreplaceable media or user data.

## Project-hosted image-first deployment

`make deploy` delegates to `scripts/deploy.sh`. By default it resolves
`origin/main`, downloads its complete signed release manifest, verifies every
immutable GHCR digest and copies only the compose/Traefik deployment payload.
The remote deploy snapshots the previous release, pulls only changed images
and recreates only services whose digest or Compose configuration changed.
Images not rebuilt for a commit remain pinned to their last promoted digest.

Images are selected from the paths changed since the last promoted release
(`git diff --no-renames`, so moving a file out of a watched path still selects
its image). Edits to `build-images.yml` are scoped by job: changing only
`build-site` rebuilds only the site. Each job is compared by both its parsed value
and its raw text, so differences YAML 1.1 parsing hides (`yes`/`on` booleans,
duplicate keys) still count. Changes to shared workflow settings, change
detection, promotion, the reusable `build-image.yml` or shared actions rebuild
every image, as do unreadable workflow history, a missing PyYAML or an
unavailable release baseline. The agent image bakes the release context and is
rebuilt for every change. `crate-ryoku-site` copies only the `app/web` sources it
imports (styles, motion scripts, the clipboard helper, fonts and icons), so other
website changes, such as blog posts, do not rebuild it. `crate-decks-site`
(decks.cratemusic.app) works the same way; its build also reads the published
Decks release from GitHub, and its demo audio and captures are uploaded to the
host with `make decks-media-sync`.

The Crate Agent and Crate Operator containers carry no per-release environment:
their Compose services do not set `CRATE_RELEASE_SHA`, so a release changes them
only when their image or configuration changes. The deployed release reaches
them through `deployment.json` in the host context directory
(`${DATA_DIR}/crate-agent/context`, or `${CRATE_OPERATOR_ROOT}/context`), mounted
read-only at `/opt/crate-context`. Every deploy records that marker and activates
the exact release context there, creating the agent directory if needed; a
managed operator destination must already exist. The context server reads the
marker beside the active context, else the host marker, else the release of the
context it serves. Activation keeps the five most recently activated contexts.

The remote profile combines `docker-compose.yaml` and
`docker-compose.project.yaml`; it includes API, readplane, worker families,
projector, media worker, Admin, Listen, Site, Docs, PostgreSQL, cache Redis,
durable Redis and Traefik.

Migration safety changes rollback semantics: after the updated stack has been
started, automatic rollback is intentionally disabled because the database may
already have advanced. Treat a failed post-start verification as a forward-fix
or restore decision, not as permission to retag older images blindly.
For a release that did not advance state, use
`make deploy-image-rollback DEPLOY_ID=<id> CONFIRM=rollback-images` to restore
only the application services changed by that deployment. The destructive
`make deploy-rollback ... CONFIRM=restore-production` command remains the
database and durable-Redis recovery path.

`make deploy-build` and `make deploy-sync` are exceptional/manual workflows.
Do not replace the image-first flow with a repository-wide `rsync --delete`:
the server owns media and data outside the checkout.

### Image build cache and build assets

The images built by the reusable `build-image.yml` (API, readplane, the worker
families and the media worker) keep their BuildKit layer cache in GHCR, as
`ghcr.io/thecrateapp/crate-buildcache:<scope>-<arch>` (`mode=max`). The GitHub
Actions cache has a 10 GiB limit per repository and evicts least recently used
entries once it is over; in December 2026 these images filled it (the analysis
worker alone held about 3.6 GiB of final layers per build, plus intermediate
stages) and eviction removed blobs that a cache index still referenced, so a
build failed with `blob sha256:... not found`. The registry cache has no such
limit and is not evicted. The small web images (Admin, Listen, Cast receiver,
Docs, Site, Ryoku and Decks sites) still use the Actions cache; the agent image
uses none, because it only copies files onto a pinned base.

Only runs on `main` export a cache, to the registry or the Actions cache; a
workflow run on any other ref may read the caches but never writes layers that
`main` reuses. Every export sets `ignore-error=true`, so a failed export costs
the next build its cache but never fails a release. In `build-image.yml` a
failed build is retried once with `no-cache` (no cache read at all, export
kept), which rebuilds every layer and re-seeds the cache; the job then shows a
warning and a summary line, and a genuine build error is reported after both
attempts. The two architectures build with `fail-fast: false`, so one failing
does not cancel the other. The web images have no in-job retry; they read the
Actions cache only on a run's first attempt, so "Re-run failed jobs" builds them
uncached.

The first cache export from `main` creates the `crate-buildcache` package. Make
it public right after that run, like the image packages (package settings,
Danger Zone): a new package starts private, and private storage counts against
the organisation's small free-plan package quota; once that is used up, cache
exports fail (quietly, because of `ignore-error`) and builds run uncached. Each
export leaves the previous cache manifest untagged; untagged versions of
`crate-buildcache` (and only that package, never an image package, whose
per-architecture manifests are untagged too) can be deleted at any time.

The Actions cache report workflow (`actions-cache-report.yml`, weekly and on
demand) summarises what fills the Actions cache and warns above 8 GiB. To look
or prune by hand:

```bash
gh api repos/thecrateapp/crate/actions/cache/usage
gh cache list --limit 500 --sort last_accessed_at --order asc
```

Moving the worker images to the registry left about 9.5 GiB of their old
`buildkit-blob-*` entries in the Actions cache. Deleting only `index-*` entries
frees nothing and does not stop eviction, so delete both kinds once, while no
`Build & Push Docker Images` run is in progress:

```bash
gh cache list --limit 1000 --json key \
  --jq '.[].key | select(startswith("index-") or startswith("buildkit-blob-"))' |
  xargs -n1 gh cache delete
```

Every scope that still uses the Actions cache then builds cold once. The first
`main` build after the move to the registry cache is also cold: every image
rebuilds (the reusable workflow changed) and `crate-buildcache` starts empty.
Never delete single `buildkit-blob-*` entries while builds use the cache: a blob
deleted while an index still points at it is exactly the failure above.

Third-party files the analysis image downloads are mirrored on the
`build-assets` GitHub release (a prerelease, never "latest"; its tag points at
the repository's first commit, which has no workflows, so it starts no CI). The
release notes carry their attribution:

| Asset                      | Upstream                                  | Licence                                        |
| -------------------------- | ----------------------------------------- | ---------------------------------------------- |
| `Cnn14_mAP-0.431.pth`      | PANNs, Kong et al., Zenodo record 3987831 | CC BY 4.0                                      |
| `class_labels_indices.csv` | AudioSet class labels, Google             | dataset CC BY 4.0, ontology names CC BY-SA 4.0 |

`app/scripts/download_models.sh` tries the release asset first and the upstream
host second (Zenodo has answered HTTP 403 to GitHub-hosted runners), keeps a
file only if its SHA-256 matches the value pinned in the script, and names the
URL and HTTP status of every failed download. To mirror a new file, upload it to
that release (`gh release upload build-assets <file>`), read the asset URL back
with `gh release view build-assets --json assets`, and pin its SHA-256 in the
script.

## Docker API access

In the home and project profiles `crate-api` does not mount the Docker socket.
It reaches Docker through `crate-docker-proxy`, an HAProxy filter on the
internal `docker-api` network that only `crate-api` joins
(`DOCKER_HOST=tcp://crate-docker-proxy:2375`). The proxy is the only Crate
service that mounts `/var/run/docker.sock`; it runs as the HAProxy user with the
socket's group (`DOCKER_GID`), a read-only filesystem, no capabilities and no
published port. Traefik keeps its own read-only socket mount for its provider.

`deploy/docker-proxy/haproxy.cfg` allows only what the Stack page and the worker
restart use:

- `GET` `/_ping`, `/info`, `/containers/json`, `/containers/<name>/json` and
  `/containers/<name>/logs`;
- `POST` `/containers/<name>/restart|stop|start` for the containers Admin
  manages (`librarian-*`, `tidalrr*`, `slskd*`, `soulsync*`, `traefik*`,
  `nginx*`), and `POST /containers/crate-worker/restart`.

Everything else, including container creation, exec, images, volumes and
archives, gets `403`. Container inspection still returns environment values, so
keep secrets in files where a service supports it (see Secrets from files).
When the managed prefixes in `app/crate/api/stack.py` change, change the filter
in the same commit; `app/tests/test_docker_proxy_compose.py` fails otherwise.
A deploy that changes `crate-api` also starts the proxy, and `make deploy` ships
its configuration. HAProxy reads it only at start, so restart
`crate-docker-proxy` after changing it. `docker-compose.dev.yaml` still mounts
the socket into the development API; without `DOCKER_HOST`, `docker_ctl` uses
the Unix socket.

## Secrets from files

Both profiles pass secrets as environment variables by default, so anyone who
can inspect a container can read them. Crate's Python services (API, workers,
projector and their CLIs) also accept `<NAME>_FILE`: when it is set, the content
of that file becomes `NAME` and wins over any `NAME` value; trailing line
breaks are ignored. A file that cannot be read stops the process instead of
falling back to the environment. The supported names are listed in
`app/crate/secret_files.py` (`SECRET_NAMES`): the JWT, credential and federation
secrets, the PostgreSQL passwords, the Redis URLs, the readplane service token,
the default admin password and the external service keys (slskd API key,
Last.fm, Spotify, Discogs, Google, Apple, AI providers and others).

This is opt-in; neither compose file uses it yet. To move a secret into a file
with an override file:

```yaml
services:
  crate-api:
    environment:
      - JWT_SECRET_FILE=/run/secrets/jwt_secret
    secrets: [jwt_secret]
secrets:
  jwt_secret:
    file: ./secrets/jwt_secret
```

Give the file mode `0400`, owned by `PUID`. Add the same lines to every service
that reads the secret (for `JWT_SECRET`: `crate-api`, the worker families and
the projector), then remove the value from `.env` so Compose no longer
interpolates it into the environment. Services that are not Crate's Python code
read their own variables: the Go readplane, PostgreSQL (which has its own
`POSTGRES_PASSWORD_FILE`), Redis, Traefik and slskd, including the Soulseek
login in `SLSKD_SLSK_USERNAME` and `SLSKD_SLSK_PASSWORD`. A secret that one of
them also reads stays in its environment until that service changes too, so plan
such moves as one coordinated deploy.

## Preflight and post-deploy

Before any non-development deployment:

1. Back up PostgreSQL and the deployment `.env`.
2. Check `docker compose config -q` with the exact compose/profile files.
3. Check that the AI queues have a consumer (below).
4. Confirm music mount ownership, free disk, required secrets and release digests.
5. Record the previous release manifest and migration state.

After startup, check container health, API status, readplane readiness,
projector progress, worker queues and an authenticated Admin/Listen request.

### AI queue consumers

Every call to an AI provider runs as a task on the `ai` or `ai_bulk` queue (see
[Where model calls run](ai-agents.md#where-model-calls-run)). A task sent to a
queue that no worker consumes stays pending for good, which would silently stop
every proposal, draft and extraction. Only `crate-worker` consumes these queues:
its command is `worker --queues default,fast,content,ai,ai_bulk` in
`docker-compose.yaml` (`default,content,ai,ai_bulk` in the home profile), and it
starts one Dramatiq pool per general process, `CRATE_CONTENT_WORKER_PROCESSES`
pools for the `content` lane (`process_new_content`, default 1) and one per AI
lane. An overlay that replaces that command must keep the three lanes.

`make deploy-preflight VERSION=<sha>` and `make deploy` check this twice. The
local preflight renders the candidate Compose files
(`docker compose config --format json`) and pipes the result into
`scripts/worker_queue_contract.py`; `DEPLOY_SKIP_LOCAL_COMPOSE_CHECK=1` skips
this local step together with the local `config -q`. The remote release
preflight renders the candidate with the production environment and runs the
same script, staged next to the candidate files. The script reads
`--queues X` and `--queues=X` in list or string commands, ignores services that
start no container by default (`scale: 0`, `deploy.replicas: 0` or an opt-in
profile), and exits non-zero when `ai`, `ai_bulk` or `content` has no consumer. On success
it prints the consumer of each lane, for example
`Queue ai consumed by crate-worker`.

After the deploy, the Admin Tasks page lists `ai` and `ai_bulk` with their
running and pending tasks and the age of their oldest pending task. The
operator overlay's worker readiness requires the same queues
(`CRATE_READINESS_QUEUES=default,fast,content,ai,ai_bulk`). `crate-worker` has
`stop_grace_period: 2m`, so recreating it during a deploy waits up to two
minutes for in-flight AI calls to finish. Thread counts and memory are sized in
[Smart Mix operations](smart-mix-operations.md#ai-worker-lanes-and-sizing).
For federation-enabled changes also run the relevant harness acceptance gate;
see [Federation production acceptance](federation-production-acceptance.md).
