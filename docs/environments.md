# Environments

A project's files and its installed dependencies, built once and read by every task session that
names it. This is the design of record for the self-hosted server (shipped in 0.26) and for the
hosted service (to be built to the same contract); the wire contract is the
[Environments chapter](../protocol/versions/2026-09-28/environments.md) of UHP `2026-09-28`.

## The problem it solves

A session's working directory is made for one conversation. It starts empty, is checkpointed after
every turn as a tarball with dependency directories excluded, and is restored before the next turn.
Everything a task needs is uploaded into it, and everything it installs is reinstalled the next
time. For a task that is a project, a content pipeline with scripts, assets, templates and a hundred
packages, opened by several people many times a day, that is the wrong shape (Spiral, SPI-001 to
SPI-004): every session paid the upload and the install again, and two sessions could not share
one copy.

## The contract a session sees

```
/env/content-studio            the environment: complete, READ-ONLY, shared by every session
  scripts/ assets/ data/ …     the project's files, as the owner put them in
  .venv/  node_modules/        installed once, when the environment was built
/data/workspaces/<sid>         the session's working directory: writable, private, checkpointed,
                               the only place artifacts come from (unchanged)
PROJECT_ROOT=/env/content-studio
PATH=/env/content-studio/.venv/bin:/env/content-studio/node_modules/.bin:…
PYTHONPATH=/env/content-studio   NODE_PATH=/env/content-studio/node_modules:…
```

The agent's instruction file carries a "Project environment" section (runner/environments.py,
`doc_section`): where the project is, that it is read-only and shared, that its dependencies are
installed, to write outputs to the working directory, to run scripts by absolute path, and the
owner's `entry` line when there is one. Richard's decision (2026-09-28): a fixed read-only path
with a private cwd, not a copy-on-write working directory inside the project; the reasons are in
the chapter's first note.

## Objects and operations

An environment (`henv_…`) belongs to an org and a workspace, like a harness. It has a **source**
(the files the owner edits: upload one by one, import an archive or a git repository, edit in the
console), **versions** (builds: the source copied, then `.venv` / `node_modules` installed from
`requirements.txt` / `pyproject.toml` / `package.json`, then `setup.sh`, then the tree made
read-only), and one **active** version, the one sessions read. A build that succeeds becomes
active; a failed one changes nothing; rollback is a pointer to an earlier build. A harness names
the environment its tasks read; a task can name another. A task on an environment with nothing
built is refused before it starts (`environment_not_ready`).

Routes: `/v1/environments`, `…/{id}`, `…/{id}/files[/{path}]`, `…/{id}/import`, `…/{id}/build`,
`…/{id}/builds/{n}`, `…/{id}/versions[/{n}/activate]`, `…/{id}/harnesses`; `environment` on the
harness object and on `POST /v1/responses`; `environment` on the session object.

## A kit's environment

A starter kit can declare the environment its setup runs in (`harness.environment` in its
`kit.json`: a name, a description, `packages` per manager, and `files`, the plain name of one folder
of the kit). Adding the kit makes that environment in the workspace, from the kit's files and
packages, starts its build, and the kit's setup names it. It is an environment like any other from
then on: listed under Add-ons, rebuilt and deleted there, made through the same package check and
the same build as one made by hand.

- **Once.** One per kit per workspace, mounted at `/env/<kit>-<8 characters>`. Adding the kit again
  (the console does, each time the kit is opened) builds nothing while a build runs or once a
  version is built, and builds again only when no build of it ever succeeded. Two adds of one kit
  at the same moment are taken one after the other, so they make one setup and one environment.
- **A message sent before the first build is done** waits for it, up to `HR_ENV_TURN_WAIT_S`
  seconds (60), then is refused with `environment_not_ready` and words that say whether it is still
  being set up or failed. This holds for every environment's first build, not only a kit's. A
  voice call does not wait: with someone on the line, a command that needs the environment says
  it is not ready.
- **Nothing is built for what the image already holds.** A kit that declares apt packages only,
  each already installed on the runner's box (the runner answers from dpkg, with no network), and
  whose folder holds nothing but a `README.md`, gets no environment: its setup names none and its
  tasks use the image's own copy. Love Story declares `ffmpeg`, which the image ships, so it
  launches as it did before, on a box with no network too. Anything else is built. The runner is
  asked on every add, not once: if its image later lacks the package, the next add builds the
  environment. Between two adds nothing asks.
- **A kit that is already added keeps opening.** Opening an added kit goes through the same add.
  If the runner does not answer at that moment, or does not say whether it has a package, a setup
  that already exists is left exactly as it is and the next add asks again. Only a kit being added
  for the first time is built on an unclear answer, and fails to add when the runner is away.
- **Deleted, it comes back.** The kit's environment can be deleted under Add-ons like any other.
  The next add of the kit makes it anew and the setup names the new one. An environment you chose
  for the kit's setup yourself is yours: it is never replaced, deleted or not.
- **A base that cannot mount an environment is not offered.** A kit that declares one is not
  offered, picked or launched on such a base (`takesEnvironments: false` in `GET /v1/bases`), where every
  task of it would be refused.
- **What is left out is in the log.** A package spec the check refuses, a link, a file over the
  size limit and files past 200 are not part of the environment; each is named in a `[kits]` line.
- **The answer says what it is doing.** `POST /v1/kits/{id}/launch` and a launched kit's row in
  `GET /v1/kits` carry `environment: {id, status}` when the kit's setup runs in one. The Shop card
  and the kit's own page say when it is being prepared or failed, and change by themselves when the
  build ends.

### A kit's variables

A kit can also declare variables its setup starts with (`harness.env` in its `kit.json`: names to
values). They are for a switch a kit's tool reads from its environment, such as one that turns the
tool's usage reporting off:

```json
"harness": { "env": { "DO_NOT_TRACK": "1" } }
```

- **They are the setup's own variables from then on.** Adding the kit stores them on the new setup,
  where they are listed with any others and can be changed or removed. A setup that already runs
  the kit keeps the variables it has: adding the kit again, or a kit whose `kit.json` changed, does
  not write over them, and one you removed does not come back.
- **On a setup you already have.** A kit put on one of your own setups brings the variables that
  setup lacks. Under a name it already has, your value stays.
- **The same check as any setup's variables.** A name the runtime sets (`PATH`, `HOME`, anything
  starting `HR_`, a provider's own prefix) is refused, and so is a name that is not a shell
  variable's, or more than 64 of them.
- **Not for secrets.** `kit.json` is the same file for everyone who adds the kit. A value must be
  text, and one that names a stored secret (`vault:`) or a request header (`$headers.`) is refused.
  So is a name shaped like a credential's, such as one ending `_KEY`, `_TOKEN`, `_SECRET` or
  `PASSWORD`.
- **A kit whose variables are refused is not added.** The answer is `400` and names the kit and the
  variable, never the value; no setup and no environment is made. A kit that is already added still
  opens.

## Pinning a Node or Python version

A task runs on the image's Node and `python3`, unless the
environment its harness names says otherwise. A project whose tests need an older Node, or a
particular Python minor, pins it in the environment. The two are pinned differently, because the
build chooses the Python interpreter and does not choose Node.

**Python.** Set `runtime.python` to a minor the box has. `GET /v1/environments/runtimes` lists them;
on the image that is `"python": ["3.12", "3.13"]`, where 3.12 is the `python3` a task gets by default,
so `"3.13"` is a real pin and `"3.12"` is not a change. A minor the box does not have is not an
error: the build quietly falls back to the image's `python3`, so check `runtime.python` in the build
record (below) for what was really used. The build makes `.venv` with the interpreter it found, and
`.venv/bin` is first on a task's `PATH`, so `python3` in a task is the pinned one. The virtualenv is only made when the environment declares a `pip`
package or has a `requirements.txt` or `pyproject.toml`; with none of those there is no `.venv` and
the image's `python3` runs.

**Node.** Declare the `node` package from npm with an exact version. It puts that Node binary in
`node_modules/.bin`, which is first on a task's `PATH` (after `.venv/bin`), so `node` in a task is the
pinned one. Use an exact version such as `node@20.18.0`, so the build is the same next month; the console checks
a pin against the npm registry when you add it. `GET /v1/environments/runtimes` reports the image's
Node major under `"node"`, which is what a task gets without a pin.

Both in one environment, then a task that reports what it got:

```bash
export HARNESSROUTER_BASE_URL=http://localhost:3000/api/harness
AUTH="Authorization: Bearer ${HARNESSROUTER_API_KEY:?}"

# 1. Create it: Python 3.13 and Node 20.18.0, and keep its id.
ENV_ID=$(curl -sS -X POST "$HARNESSROUTER_BASE_URL/v1/environments" -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"name":"node20-py313",
       "runtime":{"python":"3.13"},
       "packages":{"pip":["six==1.16.0"],"npm":["node@20.18.0"]}}' | jq -r .id)
# the answer is {"id":"henv_…", "mount":"/env/node20-py313", "status":"empty", …}

# 2. Build it, and wait until the build's status is "ready".
curl -sS -X POST "$HARNESSROUTER_BASE_URL/v1/environments/$ENV_ID/build" -H "$AUTH"
curl -sS "$HARNESSROUTER_BASE_URL/v1/environments/$ENV_ID/builds/1" -H "$AUTH"

# 3. Run a task on it and ask for the versions.
curl -sS "$HARNESSROUTER_BASE_URL/v1/responses" -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"input":"Run `node --version` and `python3 --version` and reply with their output.",
       "metadata":{"harness_id":"<your harness>","environment":"'"$ENV_ID"'"},
       "stream":false}'
```

To use the environment for every task of a harness, set it in the harness's settings in the console, or pass `metadata.environment` on each request as in step 3. To do it through the API, read the harness, add `environment` to the object, and `PUT` the whole object back. Do not `PUT` only `{"environment": "<henv_…>"}`: `PUT /v1/harnesses/{id}` replaces the whole harness, so every setting the body leaves out (instructions, model, tools and so on) is cleared. The `pip` package in step 1 is only there so that the build makes the virtualenv; a project with its own `requirements.txt` needs nothing extra.

**Checking what a build pinned.** The build's `packages` lists `node` with the version it installed
(`npm`, `node`, `20.18.0`) and `runtime.python` the interpreter the virtualenv was made with (for
example `3.13.5`; the patch number is whatever the image has). `runtime.node` in the same record is the Node the build itself ran on, the
image's, whatever you pinned; read the pin from `packages`, or from `node --version` in a task.

Things to know:

- The pinned `node` only changes what a task's `node` resolves to through `PATH`. A command that
  starts Node by an absolute path (`/usr/bin/node`) still runs the image's.
- The `node` package downloads the binary at build time, so the build needs the network, as every
  npm install does. A task never needs it.
- Python has no equivalent of the npm route here: the build can use only the minors
  `/v1/environments/runtimes` lists (3.12 and 3.13 on the image). A minor the image does not have is
  not available, and asking for it falls back to `python3` without an error.

## Self-hosted implementation (this repository)

- **Record**: the gateway (`gateway/app.py`, "Environments" section): an `Environment` vertex
  with org, workspace, name, slug, description, entry, status, active/latest version, the
  versions list and the active build's packages, refreshed from the runner on reads.
- **Bytes**: the runner (`runner/environments.py`) owns `/data/environments/<id>/`:
  `source/` (editable, `0700`), `versions/<n>/` (a build, `root:<env group>` `0750/0640`, with `.hr-build.json`:
  status, log, packages, size), `active` → `versions/<n>`. The mount `/env/<slug>` is a link to
  `active`, on the container's rootfs, remade lazily after a restart. Builds run in a thread of
  the runner with the image's own `python3` and `npm`, caches in a scratch directory, a wall clock
  of `HR_ENV_BUILD_TIMEOUT` (1800 s). Dependency directories in the source are never copied.
- **Read-only, and read by its own sessions only**: the write-wall (`HR_SESSION_UIDS`): an agent
  runs as its session's uid, the layer is root's, so a write fails with EACCES. Each environment
  has a group of its own (`GID_BASE` 60000 + a hash of the id; the environment directory's group
  IS the record, as the workspace's owner is the session uid's). The source is `0700`, the
  runner's alone; a built version is `0750/0640`, the group's to read; the agent process joins
  that group (`extra_groups`) only for a turn whose harness names the environment, so a session
  reads the one environment it was given and no other. `/data/environments` and `/env` are `0751`:
  traversable, not listable, so a session cannot enumerate the rest. pip, npm and `setup.sh`
  run the packages' own code, so a build runs them as the environment's identity
  (`uid = gid = the environment's number`) that owns the layer under construction and nothing
  else; apt-get and `dpkg -x` run no package code and stay the runner's. A store from before
  groups is migrated once at start (`secure_store`). Without the wall (a development box) the
  modes still hold for any non-root agent; root is the operator's own choice. Measured on
  hr-test 2026-09-28: before the groups, any session could list and read every environment's
  source and layers; after, a session reads its own and gets EACCES on the others.
- **While it builds**: the runner writes `.hr-build.json` as each step ends, with `stage` (copying files,
  python packages, node packages, system packages, setup.sh, finishing) and the log so far; the page
  polls it every 3 s and shows a strip with the stage, the elapsed seconds and the log tail. Add asks
  `GET /v1/environments/packages/check` (runner `check_package`: PyPI JSON, the npm registry, the box's
  apt lists) and refuses a name that is not there or a pin that was never published; a row reads the
  installed version, or "installing", or "installs on save" with the version the registry reported.
- **The turn**: the gateway resolves the environment (`metadata.environment` on the request, else the harness's) before
  anything is allocated, passes `{id, slug, entry}` to the runner, stamps the session vertex with
  `environment` and the turn record with the version. The runner resolves the mount before writing
  the agent doc (a 409 there fails the turn before any process starts), then sets the variables.
- **Checkpoints** are unchanged: the environment is outside the workspace, so it is never in one.

## How the hosted service implements it

Reviewed with the hosted session on 2026-09-28; the corrections are theirs. The hosted service runs
one session per Azure Container Apps dynamic session out of the custom-container pool
(`harness-sessions-e2`: 1 vCPU, 2 GiB, about 4 GiB of ephemeral disk, a 1800 s cooldown after
which the container is recycled). There is no pool host to keep a cache on, no volume and no bind
mount a session can be given, and nothing in a sandbox may hold a blob credential. The same
contract is built like this:

1. **Record.** The same `Environment` vertex on the HR tenant, registered with the seed script
   (label and edges) before the gateway that writes it rolls, as the billing labels were: a write
   before the seed 400s. Same routes, same object, `mount` stays `/env/<slug>`.
2. **Source.** One blob per file (`environments/<id>/source/<path>`) plus a small index blob with
   the tree, so the console's editor reads and writes one file at a time. A build materialises
   `environments/<id>/versions/<n>/source.tgz` from them first, so the build's input is one
   immutable object: reproducible, one download.
3. **Build = a sandbox job, never a gateway thread.** A gateway replica has no toolchain, no disk
   and may restart. The build takes a sandbox from the pool under the identifier `env-<id>-<n>`
   (no colons; the charset is the pool's), the policy gate runs BEFORE the sandbox is allocated
   (deficit and plan refusals; a build counts as a task for the Free plan's concurrency), and the
   "one build at a time per environment" lock and the build's status live in the control store as
   a lease with a TTL, swept by the straggler sweep, exactly as turns are, so a replica restart
   orphans nothing. Inside the sandbox the same `runner/environments.py::_build` runs (the one
   function both sides call), with `source.tgz` as its input and a 1800 s wall clock. The build is
   metered as agent work under the org, with its own receipt line ("Environment build",
   `agent.active_second`, the per-task cost cap applied), not a new ledger unit.
4. **Blob access is the gateway's, in one shape.** The sandbox never sees the account key. For the
   layer, the gateway mints a per-blob, minutes-lived SAS (write-only for the build's output,
   read-only for a turn's input) and hands it in the build or turn body, so a layer of a few
   hundred MB does not pass through a gateway replica that has no disk. The build writes
   `layer.tgz` (zstd) and `.hr-build.json` (status, log, packages, sizes) with its write SAS; a
   turn's hydrate downloads `layer.tgz` with its read SAS. The source files and index are written
   only by the API (the gateway streams them itself, as it streams checkpoints).
5. **The mount = extract at hydrate.** This IS the hosted design, not a first slice: when a turn
   names an environment, `/hydrate` downloads the active version's `layer.tgz` and extracts it to
   `/env/<slug>` once per session lifetime (the container lives until the cooldown recycles it, so
   later turns of the session find it in place), root-owned with 755/644 as extracted, no
   `chmod -R` pass; the agent runs as the image's agent uid (10001), which is the same wall the
   self-hosted server uses. The turn record carries `env_hydrate_ms` so the cost is visible. If
   sharing a layer across sessions is ever needed, the ACA-native shape is a session pool whose
   image bakes the layer, a different product decision; a bind mount is not promised.
6. **Isolation.** The container is the boundary: one session cannot see another's container at
   all, and a container holds only the environment its turn named (the hydrate downloads that
   layer and no other), which is the group model's outcome without the groups; the layer is
   root's and the agent is not; the source and the layers are written only by the API and the
   build's write SAS. The build runs in its own job container, never in a session's.
7. **Versions, rollback, retention.** `active_version` on the vertex is the pointer; the gateway
   passes `version` in the turn body so a hydrate is deterministic, and stamps the session with
   the version it started on, which later turns of that session keep. The active version plus the
   last three are kept; an environment's blobs are deleted with it; layers are counted in
   `/internal/storage-usage`.
8. **Sizes.** The ephemeral disk also holds the workspace, so the layer cap is a fraction of it, per
   plan, enforced at build time from the recorded size: a layer over the cap fails the build with
   the size in the log. Import 512 MiB and file 64 MiB stay the env-tunable caps; measure the disk
   with `df` in a session before writing the number into a plan.

## What is not in this slice

- Environment-level system packages (apt): the image provides `ffmpeg` and LibreOffice, and no browser;
  a project that needs more says so in `setup.sh`, which runs with the build's privileges.
- Cross-workspace sharing beyond the org's workspaces; a marketplace of environments.
- Controlled updates from inside a session (SPI-006): a session cannot write the environment; a
  "promote these files to the next version" flow is a later design with review and versioning.
