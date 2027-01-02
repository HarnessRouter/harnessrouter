# Community Edition setup and operations

Detailed installation, configuration, API, and deployment instructions. For the shorter five-step path, start with the [README quickstart](../README.md#quickstart). This guide retains separate image-pull and container-start steps, so its installation sequence has six steps.

## Contents

- [Install](#install)
- [Restarts, upgrades, and backups](#restarts-upgrades-and-backups)
- [What a delete removes, and when](#what-a-delete-removes-and-when)
- [What an agent can read](#what-an-agent-can-read)
- [What a task's sandbox includes](#what-a-tasks-sandbox-includes)
- [Starter kits](#starter-kits)
- [Plugins](#plugins)
- [Memories](#memories)
- [Environments](#environments)
- [Chat apps](#chat-apps)
- [What it is](#what-it-is)
- [Why self-host](#why-self-host)
- [The Unified Harness Protocol](#the-unified-harness-protocol)
- [Configuration](#configuration)
- [Using the API](#using-the-api)
- [Running on a cloud VM](#running-on-a-cloud-vm)
- [Hard links on the host](#hard-links-on-the-host)
- [Putting it on a public URL](#putting-it-on-a-public-url)
- [Moving to the hosted service](#moving-to-the-hosted-service)
- [Architecture](#architecture)
- [Resources](#resources)
- [License](#license)

## Install

Six steps, and at the end of them you have a running instance, a signed-in console, and an agent
that has answered you.

You need Docker, about 12 GB of disk (10 GB of it the agents the first start installs), and an API key from a model provider. There is no account to
create and nothing to sign up for. You also set a local Console password after the first sign-in.
Model requests use the provider and credentials you configure.

### 1. Pull the image

```bash
docker pull harnessrouter/harnessrouter
```

About 700 MB to download.

<details>
<summary>Pinning a version instead of <code>latest</code></summary>

`latest` tracks the current release. Pulling downloads an image but does not update an existing
container; follow [the upgrade steps](#restarts-upgrades-and-backups). Use a version tag for a
specific release, or an image digest when you need the exact same image. Releases are listed on
[Docker Hub](https://hub.docker.com/r/harnessrouter/harnessrouter/tags).

</details>

### 2. Run it

Copy this as it is. Nothing in it is a placeholder — no provider key, no password.

```bash
docker run -d --name harnessrouter \
  -p 127.0.0.1:3000:3000 \
  -v harnessrouter:/data \
  harnessrouter/harnessrouter
```

If port 3000 is already busy, change only the left-hand number (`-p 127.0.0.1:3100:3000`), because
the container always listens on 3000 inside.

<details>
<summary>What each part of that line does</summary>

`-p 127.0.0.1:3000:3000` keeps the console reachable only from this machine. That is what makes it
safe to start on a default login and change it afterwards.

`-v harnessrouter:/data` is where everything durable lives: the database, your files, and the agent
CLIs installed on the first start. Keeping that volume is what makes every later start fast.

No provider key, because you connect a provider from the console in step 5. That is the shorter
road: a key pasted into a form cannot be misspelled into a shell history, and changing it later does
not mean recreating the container.

No password, because the instance starts on a default login that step 4 gives you and asks you to
change.

</details>

<details>
<summary>Do not add <code>--user</code>: the container starts as root and drops privileges itself</summary>

The container must start as root, and from 0.8.2 it refuses to start any other way, with one line
saying so. This is not the usual "runs as root" shortcut; it is the opposite. Root is needed for
exactly one thing: every agent CLI runs as its own per-session user, which owns that session's
workspace and nothing else. The entrypoint and Runner retain root to manage those users. The
Console and Gateway run as an unprivileged user; each agent process runs under its session user.

What that buys you, inside one container serving many sessions:

- An agent cannot read or write another session's files, the databases, the blob store or the
  secret store. Not "is told not to": cannot, because those paths belong to other users.
- A file an agent saves to the wrong place fails at the write, while the model is still there to
  correct itself, instead of silently disappearing outside the collected workspace.
- An agent process carries none of the product's secrets in its environment.

The agent CLIs are installed the same way. On the first start, root downloads each one and checks
it against a version and a digest written into the image. Anything that runs a downloaded package's
own code runs as a separate user for that agent alone: npm or pip filling its folder, an install
script, the checks that it works. When the install finishes, nothing of that user is left running,
and the folder belongs to root again. Root itself installs one thing: the system libraries for the
System One agent's browser, with apt, from a package list written into the image, so what root runs
there is Debian's and nothing a download brought. An install can reach the network, as it must to
download, so on a cloud VM block the metadata address as
[Running on a cloud VM](#running-on-a-cloud-vm) shows; that covers the agents too.

No extra privilege is granted to get there: no `--privileged`, no `--cap-add`, no custom seccomp
profile. Docker's default capability set already includes what a root process needs to switch to
another user, and that is all that is used.

If you run with `--user` today (or `user:` in a compose file), remove it before upgrading. The
documented command above never set one, and a volume from any earlier version is adopted in place
on the first start.

</details>

<details>
<summary>Choosing your own username and password at <code>docker run</code></summary>

Two optional variables. Set them and they replace the defaults; the console never shows you the
default login again.

```bash
docker run -d --name harnessrouter \
  -p 127.0.0.1:3000:3000 \
  -v harnessrouter:/data \
  -e HR_AUTH_USER=you \
  -e HR_AUTH_PASSWORD=the-password-you-chose \
  harnessrouter/harnessrouter
```

Whatever you put after `HR_AUTH_PASSWORD=` **is** the password — sign in with exactly that in step
4. You do not need this to get started, and changing the password from the profile page later works
just as well; it exists for a box built by a script, where nobody is going to open a browser.

</details>

<details>
<summary>Using Docker Compose instead</summary>

The repository's [`docker-compose.yml`](../docker-compose.yml) already publishes port 3000
on `127.0.0.1` only. From the repository root, copy [`.env.example`](../.env.example) to
`.env` if you don't have one yet. Replace the sample Anthropic key, or comment out both
the Anthropic connection and the Claude policy to connect a provider in step 5.

```bash
docker compose up -d
```

</details>

<details>
<summary>Installing from the Cloudron community package</summary>

Cloudron, the self-hosting platform, has an unofficial, community-maintained package of Community
Edition. It is not supported by the HarnessRouter project: problems with the package go to
[its repository](https://github.com/OrcVole/harnessrouter-cloudron/issues), not here. The package is
Apache-2.0, carries this repository's LICENSE and NOTICE, and runs HarnessRouter in broker mode, so
an agent never holds the provider key. Install it from a Cloudron dashboard: **Add custom app** →
**Community app**, then the package's
[CloudronVersions.json](https://raw.githubusercontent.com/OrcVole/harnessrouter-cloudron/main/CloudronVersions.json)
address. The console starts with a password it generates at first start; connect a model provider
in it as [step 5](#5-connect-a-model-provider) describes.

</details>

### 3. Wait for it to say it is ready

`docker run` gives your prompt back in about a second, but the first start downloads and installs the
agents before the console opens. With the default agents that took about 13 minutes on our test machine
(0.46.3); yours will differ. Until it finishes, <http://localhost:3000> shows how many agents are done and
then opens the console, every other request is answered with a 503, and Docker reports the container as
`starting`. A container that still doesn't answer after 45 minutes turns `unhealthy`; its log shows the step it
is on. To follow the log:

```bash
docker logs -f harnessrouter
```

If you used Compose, run `docker compose logs -f harnessrouter` from the repository root
instead. Compose names the container for your project, so use the service name to follow its logs.

Wait for `ready on :3000`, then open the browser:

```
[harnessrouter] installing Claude Code (Anthropic's terms apply)…
[harnessrouter] installing opencode (MIT)…
[harnessrouter] installing Qwen Code (Apache-2.0)…
[harnessrouter] installing Gemini CLI (Apache-2.0)…
[harnessrouter] installing Cline (Apache-2.0)…
[harnessrouter] installing Codex (Apache-2.0)…
[harnessrouter] installing Pi (MIT) and its MCP adapter (MIT)…
[harnessrouter] installing Oh My Pi (MIT)…
[harnessrouter] installing goose (Apache-2.0)…
[harnessrouter] installing DeepSeek Harness (MIT, developer preview — version-pinned)…
[harnessrouter] installing Hermes (check its upstream license before use)…
[harnessrouter] data=/data  backends available: claude codex hermes pi dsh opencode qwen gemini cline omp goose kimi grok
[harnessrouter] ready on :3000
```

Installed CLIs are cached on the volume, so later starts are usually faster. New or previously
failed backends can still trigger installation work. Press **Ctrl+C** to stop following logs;
this does not stop the container. If the Console is not reachable immediately after the ready
line, retry after a few seconds while its server finishes starting.

<details>
<summary>The other lines, and why the first start is the slow one</summary>

`backends available:` lists what actually installed, so a backend that failed is named rather than
silently missing, and the others still work.

If you did not set `HR_AUTH_PASSWORD`, you will also see this line. The instance made its own password at
first start, and the published default is never accepted, because every agent the instance runs can reach
the console from inside the container:

```
[harnessrouter] the default password is not accepted. Sign in as 'harnessrouter' with the password in /data/selfhost-initial-password (docker exec <container> cat /data/selfhost-initial-password), then change it from the profile page, or set HR_AUTH_PASSWORD.
```

The enabled agent CLIs are fetched from upstream on first start rather than bundled in the image.
Each remains subject to its upstream license and terms; this repository's Apache 2.0 license does
not replace them. Review [NOTICE](../NOTICE) and each tool's terms before use. The running
instance's catalog reflects the backends that are actually available.

</details>

### 4. Sign in

Open <http://localhost:3000>, or the host port you chose in step 2, and sign in as `harnessrouter`
with the password your instance made at first start:

```bash
docker exec harnessrouter cat /data/selfhost-initial-password
```

For Compose, use `docker compose exec harnessrouter` in place of `docker exec harnessrouter`
here and in the commands below.

![The sign-in screen](images/01-login.png)

**Set your own password now**, from **Profile** in the account menu. Saving briefly restarts
the Console.

If you set `HR_AUTH_USER` or `HR_AUTH_PASSWORD` at `docker run`, sign in with those instead.

These credentials sign you into the Console. You do not need a HarnessRouter API key to run tasks
there. Create one later when [integrating your product backend](#using-the-api).

<details>
<summary>Where the password lives, and what to do if you forget it</summary>

Printing the defaults here is what makes them a placeholder rather than a secret, which is why the
container warns about the password on every start until you change it.

The profile page asks for the current password as well as the new one, so an unattended tab cannot
be used to take over the instance. New credentials are stored on the data volume
(`/data/selfhost-auth.json`: a username, a salt and a hash, never the password) and take precedence
over the environment from then on — an `HR_AUTH_PASSWORD` set at `docker run` months ago cannot
quietly undo a password change. After one, the start-up line changes to say where the real password
came from:

```
[harnessrouter] sign in as 'harnessrouter' (credentials set from the profile page)
```

Saving also signs out every other browser. Yours stays signed in.

**Log out** ends that browser's session on the server, not only in the browser: a copy of its cookie
stops working too, and stays so after a restart. The data volume keeps the list
(`/data/selfhost-signed-out.json`: a hash of each ended session's cookie, until the cookie would have
run out by itself, at most a week). A voice call that is already open goes on until it is hung up.

Going back to a version from before this? Change the password: sessions that began before the update and were
logged out since would work there again until they run out.

Forgot it? There is no reset email to send, so delete `/data/selfhost-auth.json` and restart. The
instance falls back to `HR_AUTH_USER` / `HR_AUTH_PASSWORD`.

</details>

### 5. Connect a model provider

**Nothing runs until you do this.** There is no bundled model, no trial key, and no free tier
hiding in the image.

Open the account menu at the bottom of the rail and choose **Bring your own key**. Find the provider and press **Add key**:
it asks for that provider's API key and an optional name. This key authorizes model requests; it is not
a HarnessRouter API key.

![Adding an OpenAI key under Bring your own key](images/console-add-key.png)

Which models that provider serves is not your problem to configure: the product keeps that list and
adds to it as providers ship models. Pick the provider, paste the key, and the models it covers
appear on the row.

A model that shipped after this release is one row away: open the integration, add the model with
the id the provider uses on the wire, and save. It appears in every model picker the provider
drives, and a task may name it. A task that names a model no connected provider serves on that
base is refused before it starts (`400 model_not_available`), never run on another model;
`GET /v1/harnesses/{id}/models` lists what a harness can run. A harness is held to the same rule
when it is saved: a default model its base does not run is refused (`422 model_not_available`, with
the base's models), and so is a field a harness does not have (`422`, naming the field and the
nearest one it has). A harness read with `GET` and sent back as it came saves.

<details>
<summary>Running more than one provider</summary>

The mappings underneath the integrations decide which one serves a given model. With a single
integration there is nothing to set.

</details>

<details>
<summary>Your own endpoint: a proxy or a gateway that names its models its own way</summary>

Pick the **Custom** provider. It asks for the API format the endpoint speaks (OpenAI Chat
Completions, OpenAI Responses, or Anthropic Messages), the endpoint URL, the key, and
the **models** it serves. In **Model**, type any id, including one absent from the suggested
catalog. Each row pairs that id, which a harness picks, with the name this endpoint wants on the wire. That
name is an arbitrary string per row and is sent verbatim: a bare vendor id, a deployment alias, a
versioned SKU. Leave it blank to send the model id as it is. No transform is applied, because the
name a proxy expects is a fact about that proxy and nothing else. If only **Name on the wire**
is filled in, the console also uses it as the model id when saving; completely empty rows are skipped.

The form lists the compatible harness bases below the model rows for the selected API format.
Choose one of those bases to use the model. Pi and Oh My Pi take all three formats and call the API
the connection declares, whatever the model id: on a Responses connection they post to
`<endpoint>/responses`. That is the format to pick for a model the endpoint refuses on Chat
Completions when a request carries both tools and a reasoning effort. If another connection serves
the same id, select this connection under **Model routing**. Model ids are entered manually; the
form does not fetch the endpoint's model list.

The mapping is a property of the connection, not of a harness: a harness picks a model by its id,
the connection decides how that id is written for its endpoint. Two harnesses that need different
vocabularies on one endpoint are two connections to it.

**Use Full URL.** When the endpoint URL is the complete request URL (a gateway route such as
`https://llm.internal/teams/a/invoke`), set **Use Full URL** to **Use as it is** (`"full_url": "1"`
in the integrations document). Every model call for the connection's API format then goes to that
URL exactly, with nothing appended, whichever harness makes it. Any other call a harness makes on
the side (a model list, a token count, a conversation compaction) has no address on such a
connection and is answered `404` without being sent. Like a connection with request headers, it goes
through the gateway even under `HR_SANDBOX_TRUST=owner`, so its key is never handed to the agent.

**An Anthropic Messages endpoint.** A custom connection in the Anthropic Messages format is sent its
key in the `x-api-key` header, the one Anthropic's API reads, and in no other header. It goes through
the gateway even under `HR_SANDBOX_TRUST=owner`, so its key is never handed to the agent either.

**Disabled built-in tools.** Some endpoints refuse an agent's built-in tools per model (a proxy
that answers `400 The following tool is not allowed for model 'gpt-5.5': web_search` to Codex).
Name those tools on the connection, comma-separated, and every turn through it runs without them;
for Codex's `web_search` that is a hard switch in its configuration, not a request. The same field
exists on each harness, for tools you want off regardless of the endpoint.

Custom OpenAI Responses connections start with Codex's function tools only. The Codex namespace
(`multi_agent_v1`) and built-in `web_search` are disabled by default because compatible endpoints
often reject those tool types. Set `namespace_tools` or `web_search` to `"1"` in the connection
configuration (or turn the corresponding console switch on) when the endpoint supports them;
`disabled_tools` still takes precedence for `web_search`.

Codex offers no `apply_patch` tool on a custom endpoint (measured on 0.154.0: no model gets it, known
or not; it exists only inside Codex's own multi-environment executors), so a Codex turn on a custom
Responses connection tells the model that file edits go through the shell tool and that a call to a
tool named `apply_patch` is refused. A model that otherwise loops on "unsupported call: apply_patch"
(issue #202) stops at that instruction.

</details>

<details>
<summary>The same, from a script (the integrations document)</summary>

The console saves one document, and you can write it yourself. `PUT /v1/admin/integrations` with the
console's session (or a key of this instance) takes the whole document; `GET` reads it back with
keys redacted. Rows are matched by `name`, so a `PUT` with an existing name replaces that row.

```json
{
  "integrations": [
    {"name": "proxy-anthropic", "provider": "custom",
     "config": {"api_format": "anthropic", "base_url": "https://proxy.internal/anthropic", "api_key": "…"},
     "models": [{"canonical": "claude-opus-4.8", "provider_id": "anthropic--claude-4.8-opus"}]},
    {"name": "proxy-openai", "provider": "custom",
     "config": {"api_format": "responses", "base_url": "https://proxy.internal/openai/v1", "api_key": "…",
                "disabled_tools": "web_search"},
     "models": [{"canonical": "gpt-5.5", "provider_id": "gpt-5.5"},
                {"canonical": "gpt-5.4", "provider_id": "prod-gpt-v2"}]}
  ],
  "model_map": {"claude-opus-4.8": "proxy-anthropic", "gpt-5.5": "proxy-openai", "gpt-5.4": "proxy-openai"}
}
```

`models` on a custom row is the endpoint's whole list. On every other provider the list comes from
the product's own table for that vendor, and a `models` row there only changes the wire id of a
model that table already lists. `model_map` routes a model id to the integration that serves it;
a model with no route goes to the first integration that can serve it.

**Each key is tried before it is saved.** A key typed now (a new connection, a new key, or a key typed
again for a new address), and a model routed now to a key, is tried once with the vendor's smallest
request: one token on Chat Completions (on Messages for Anthropic), or, for ElevenLabs, a read of the
account's subscription, which spends nothing. The save is refused with `400` and the vendor's own words
when the key is refused, when its account has no credit or quota left, or when a model routed to a key
that was already saved is refused for it. A new key is never refused for a model: the next one is tried,
and a refused routed model is named in the answer. A timeout, a rate limit, an answer that can't be read,
AWS Bedrock, Qoder, Microsoft Entra and a custom endpoint in the Anthropic Messages or Responses format
save as before, untried. The answer's `key_tests` lists what was tried, each
`{"connection", "provider", "result": "ok" | "untested", "model", "refused_models"}`. A route sent back
as it was read tries nothing. So the save never answers whether a key someone holds is live, the tries
are counted per instance and per caller address, an hour and a day (`HR_KEY_TEST_ORG_HOUR` 20,
`HR_KEY_TEST_ORG_DAY` 100, `HR_KEY_TEST_SRC_HOUR` 20, `HR_KEY_TEST_SRC_DAY` 100, in Redis when
`HARNESS_REDIS_URL` is set); past one, a key saves untried and `key_tests` says `"limited": true`.
The caller address is read from `X-Forwarded-For`, so the per-address cap assumes a trusted reverse proxy in front
that sets that header; without one a caller chooses its own address, and only the per-instance cap holds.
`HR_KEY_TEST=off` turns the tries off, and `HR_KEY_TEST_TIMEOUT_S` (default 10) bounds each one.

**Request headers.** A gateway in front of the provider often wants a header beside the key:
Cloudflare AI Gateway's `cf-aig-authorization`, Helicone's `Helicone-Auth`, Portkey's `x-portkey-*`,
OpenRouter's `HTTP-Referer` and `X-Title`, or an internal gateway's project header. Put them in the
row's `config.headers` (or `headers` on a connection set from the environment or with
`PUT /v1/orgs/{org}/connections/{name}`):

```json
{"name": "cf-gateway", "provider": "custom",
 "config": {"api_format": "openai", "base_url": "https://gateway.ai.cloudflare.com/v1/<account>/<gateway>/openai",
            "api_key": "…", "headers": {"cf-aig-authorization": "Bearer …", "X-Project": "evals"}},
 "models": [{"canonical": "gpt-5.5", "provider_id": "gpt-5.5"}]}
```

The gateway adds them to every model call it forwards on that connection, after the key, and the
setup builder sends them too. They are never handed to the agent: a connection with headers goes
through the gateway even under `HR_SANDBOX_TRUST=owner`, and a backend that only speaks its
provider's native API (and so is not brokered) is refused on such a connection rather than run
without them. A value is treated like the key: `GET` shows each name with its value redacted, a
save that sends the redacted value back keeps the stored one, and a save that changes the endpoint
or the provider asks for the values again. A header the gateway sets itself (`authorization`,
`x-api-key`, `api-key`, `x-goog-api-key`, `host`, `content-type`, `content-length`, `connection`,
`traceparent`, the relay's own names and the like), or that would speak for a client or a hop (`cookie`,
`via`, `forwarded`, `proxy-*`, `x-forwarded-*`, `cf-connecting-ip` and Cloudflare's other `cf-*` markers),
or AWS request signing (`x-amz-*`), cannot be set on a connection; names are compared in any case.
Cloudflare AI Gateway's `cf-aig-*` and an Access service token's `cf-access-client-id` and
`cf-access-client-secret` are yours to set. A value may not
contain a line break, and a connection takes at most 20 headers, 8 KB together. Bedrock and Vertex
sign their own requests, so their connections refuse headers when you save.

</details>

<details>
<summary>Setting it from the environment instead, for a scripted deploy</summary>

A connection names a provider and its credential; a policy says which connection a backend uses.
Useful when the box is built by a script and nobody is going to open a browser:

```bash
-e HR_SECRET_GLOBAL_HARNESS_CONN_ANTHROPIC='{"name":"anthropic","provider":"anthropic","api_key":"sk-ant-…"}'
-e HR_SECRET_GLOBAL_HARNESS_POLICY_CLAUDE='{"chain":["anthropic"]}'
```

There is one policy variable per backend: `…POLICY_CLAUDE`, `…POLICY_CODEX`, `…POLICY_HERMES`. An
OpenAI-compatible endpoint of your own takes the same pair with a `base_url` added, and
`"provider":"openai"` rather than the `"openai-api"` that `.env.example` still shows:

```bash
-e HR_SECRET_GLOBAL_HARNESS_CONN_LOCAL='{"name":"local","provider":"openai","api_key":"…","base_url":"https://api.example.com/v1"}'
-e HR_SECRET_GLOBAL_HARNESS_POLICY_CODEX='{"chain":["local"]}'
```

Not every provider fits every backend. A pairing that does not fit is refused before the runner
is called, and the response's error names the connection and why (`a custom endpoint in the
openai format cannot drive codex, which speaks the responses format`); a provider the runner
itself refuses is answered at once with the runner's own sentence. Bring your own key only
offers you providers that work.

| Connection `provider` | Backends that can use it |
|---|---|
| `anthropic` | Claude Code, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, ZeroClaw, MiMo Code, jcode, OpenSquilla, nanobot, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, fx, Dassi, DeepTutor |
| `openai` | Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, ZeroClaw, MiMo Code, jcode, OpenSquilla, nanobot, Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, fx, Dassi, DeepTutor, TradingAgents |
| `openrouter` | Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, System One, CheetahClaws, ZeroClaw, MiMo Code, jcode, OpenSquilla, nanobot, Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, Claude Code, fx, Dassi, DeepTutor, TradingAgents |
| `azure-foundry` | Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, ZeroClaw, MiMo Code, jcode, OpenSquilla, nanobot, Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, Realtime Harness, fx, Dassi, DeepTutor |
| `google` | Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Gemini CLI, Cline, Oh My Pi, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, ZeroClaw, MiMo Code, jcode, OpenSquilla, nanobot, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, Docker Agent, fast-agent, Realtime Harness, fx, Dassi, DeepTutor |
| `typesafe` | System One (Jev on TypeSafe's own API: `jev-latest`, `jev-preview`) |
| `bedrock` | Claude Code, Hermes |
| `tokenrouter` | Claude Code, Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Gemini CLI, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, CheetahClaws, MiMo Code, jcode, OpenSquilla, nanobot, ZeroClaw, Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, fx, Dassi, DeepTutor |
| `harnessrouter` | Claude Code, Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Gemini CLI, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, CheetahClaws, MiMo Code, jcode, OpenSquilla, nanobot, ZeroClaw, System One (the open-weight models `laya`, `openthai-systemone` and `system-one-phase2`, served by the hosted service and billed to the key's credits), Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, fx, Dassi, DeepTutor |
| `vercel` | Claude Code, Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, CheetahClaws, MiMo Code, jcode, OpenSquilla, nanobot, ZeroClaw, Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, fx, Dassi, DeepTutor, TradingAgents |
| `llmtr` | Claude Code, Codex, Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, MiMo Code, jcode, OpenSquilla, nanobot, ZeroClaw, Deep Agents Code, fast-agent, Docker Agent, Mistral Vibe, Z Code, JiuwenSwarm, ViMax, fx, Dassi, DeepTutor |
| `custom` | Claude Code, Codex (Responses format), Hermes, Pi, DeepSeek Harness, OpenCode, Kilo Code, Qwen Code, Cline, Oh My Pi, goose, Kimi Code CLI, MiniMax Code, Grok Build, Aider, OpenHands, Agent Zero, MiMo Code, jcode, OpenSquilla, nanobot, ZeroClaw, CheetahClaws (OpenAI format), Deep Agents Code (Responses format), fast-agent (OpenAI format), Docker Agent (OpenAI format), Mistral Vibe (OpenAI format), Z Code, JiuwenSwarm, ViMax (OpenAI format), JiuwenSwarm (OpenAI format), fx (OpenAI format), Dassi (OpenAI format), DeepTutor (OpenAI format), TradingAgents (OpenAI format), Browser Use (OpenAI format) |

</details>

<details>
<summary>An Azure connection without an API key (Microsoft Entra)</summary>

For an organization that issues no API keys for its Azure resources. The connection is an application
in your own Entra directory, and tasks sign in as that application.

Register it once and give it a role on the resource it may call:

```bash
APP=$(az ad app create --display-name "HarnessRouter models" --sign-in-audience AzureADMyOrg --query appId -o tsv)
az ad sp create --id "$APP" >/dev/null
RESOURCE=$(az cognitiveservices account show -g <resource group> -n <resource name> --query id -o tsv)
az role assignment create --assignee "$APP" --role "Cognitive Services OpenAI User" --scope "$RESOURCE"
az ad app credential reset --id "$APP" --append --display-name harnessrouter --years 1 --query password -o tsv
```

The last line prints the client secret once. On the **Integrations** page add an **Azure OpenAI**
connection, set **Sign in with** to **Microsoft Entra**, and enter the endpoint URL, the directory
(tenant) ID, the application (client) ID and the client secret. A role assignment can take a few
minutes to take effect.

What happens on a task: the gateway asks Microsoft Entra for a token as the application, keeps it
until shortly before it expires, and presents it on each model call in place of an API key. The agent
holds neither the secret nor the token. That is true even though this image hands an API key
connection straight to the agent (`HR_SANDBOX_TRUST=owner`): a token lives for about an hour and a
task can run for longer, so a connection of this kind always goes through the gateway, which asks
again as the token ages.

When the sign-in is refused, the task fails with Entra's own reason, for example
`Your azure connection was refused: ... Microsoft Entra refused this connection's sign-in: AADSTS90002: Tenant '...' not found`.
When the application has no role on the resource, the reason is Azure's:
`The principal ... lacks the required data action Microsoft.CognitiveServices/accounts/OpenAI/responses/write`.
A directory or application ID that is not a GUID, or a missing secret, is refused when you save.

The same role serves a Foundry resource (kind `AIServices`); its endpoint is
`https://<resource>.services.ai.azure.com`. A connection reaches the models deployed on the resource
under the names this instance knows them by.

A sovereign cloud sets `HR_ENTRA_AUTHORITY` (default `https://login.microsoftonline.com`).

</details>

<details>
<summary>What a backend with nothing connected says</summary>

Forthcoming about it, which is what you get if you skip this step entirely:

```json
{"error":{"type":"invalid_request_error","code":"invalid_input","message":"no provider configured for backend 'codex'. Add an integration for a provider that serves 'gpt-5.4-mini', or configure a connection policy"}}
```

</details>

### 6. Give it something to do

**Start → say what it should do for your users → Continue.** New setup builds the setup on one of
your models: it writes the agent's instructions, picks the agent harness and model when you leave
them on Auto, adds the skills, plugins and tools the job needs, and leaves an example request in
the box. Send it: the turn streams back as it happens, every command the agent runs, every file it
touches, and the answer at the end. Each setup in **Studio** lists its own tasks; **New task**
starts another.

![A first task: the example request, the answer, and the Next card that leads to your own app](images/console-first-task.png)

That is the whole install. State is SQLite and files on one Docker volume. Deleting that volume
deletes the instance's durable data. See [backups](#restarts-upgrades-and-backups) before moving it.

<details>
<summary>What is happening in that screenshot</summary>

That one asked for a small utility with tests. The agent wrote it, built a fixture tree with
duplicates planted in it, ran the suite, and came back with `OK (3 tests passed)`, which is an answer
you can check rather than one you have to trust. Everything it produced is on the transcript to
take away, a file at a time or the lot as a zip.

</details>

---

## Restarts, upgrades, and backups

For a stopped container, use `docker start harnessrouter`; to restart it, use
`docker restart harnessrouter`. Running the original `docker run` command again while a container
with that name exists gives a name conflict.

To upgrade, back up your data, pull the desired image, stop and remove only the old container, and
recreate it with the same volume, ports, and configuration. Keep `HR_SECRET_KEY` unchanged if used.
Do not delete the data volume. For Compose, use `docker compose pull` followed by
`docker compose up -d`; avoid `docker compose down -v`, which removes volumes.

**Workspace checkpoints.** Let running tasks and calls finish, then upgrade all gateways together.
Each session can keep its current and previous checkpoints so readers can finish using the older
one. Allow disk space for two compressed copies of the workspace per session.

**Downgrading.** Older gateways read only `workspace.tgz`. After an upgrade that archive can be
out of date or absent once a new checkpoint has been saved. An older gateway may therefore
restore stale files or an empty workspace. To roll back, restore the matching pre-upgrade
backup with the old version. Changes made since that backup won't be in it.

The console's account menu says which version you run. When a newer one is out, the console says so
and shows the command. To know, it reads this repository's
[latest release](https://github.com/HarnessRouter/harnessrouter/releases/latest) from GitHub, at most
every six hours while it is in use, and sends nothing about your instance.

If you run the memory engines, update them too: [Memory engines](memories-engines.md#what-upsh-sets-up).

Stop the container before copying the volume so the SQLite databases and files form a consistent
backup. Preserve the volume's permissions and keep any configured encryption key securely
alongside your deployment records. Restore the volume and the same configuration before starting
the replacement instance.

## What a delete removes, and when

Deleting follows one rule on this instance, the same as on the hosted service. Some things go at
once and cannot be brought back; the others are kept for 30 days, can be restored by whoever runs
the instance, and are then removed.

| What is deleted | What happens |
|---|---|
| A task (a session) | Removed at once, for good: its conversation and trace, its responses, the files it produced and their previews, its list of changed files, its media, the record of every plugin call it made, its checkpoint, the record of the files an app removed from its workspace, and its working folder. A marker that holds its id and the time of the delete, and nothing of its content, stays for a day so that a turn still finishing cannot write it back, then goes too. So does one for each of its responses, with its ids and the time and nothing it held, so that a request sent again with the same `Idempotency-Key` is told its response is gone. |
| A file or folder in a task's workspace (`DELETE /v1/sessions/{session_id}/files/{path}`) | Removed at once from the workspace and from its checkpoint, so no later turn sees it, together with the copy an app saved there. A copy that a turn handed back as one of its outputs stays readable from that turn's response until the task is deleted. |
| An API key | Removed at once. It stops working immediately and leaves the list of keys. |
| A credential | Removed at once: a plugin's stored secrets when the plugin is removed, a database connection when it is removed from a harness or its harness is deleted, a stored tool token deleted with `DELETE /v1/mcp-secrets/{ref}`. |
| A harness | Kept 30 days, then removed with its skill bundles and plugin packages, and with the memory made for it and each person's memory, unless another agent uses that memory ([Memories](#what-agents-remember)). A restored harness comes back with its memory, and without its credentials, since those went at once. The tasks and responses that used it are kept. |
| A response deleted on its own | Unreadable at once, kept 30 days, then removed. A response of a deleted task goes with the task. |
| An environment | Its `/env/<name>` path goes at once, so no task sees it and the name is free; its files and builds are kept 30 days, then removed. |
| An upload (`DELETE /v1/files/{id}`) | Refused to new tasks at once, kept 30 days, then removed. |

Nothing that has not been deleted expires. The server removes what has come due when it starts and
once a day after that. The first start of 0.32.0 removes what earlier versions only marked as
deleted more than 30 days before, and what tasks deleted before 0.32.0 left behind. Earlier
versions did not keep the time of a delete, so such a record counts from its last activity: for a
harness, the later of its last change and the last task it ran; for a response, when it was made. **Back up the volume before upgrading
to 0.32.0** if anything deleted earlier should be kept.

Backups are the caveat to all of this. Removing something from the instance does not remove it
from a copy of the volume taken before the delete: a backup keeps whatever it held, for as long
as the backup is kept. Rotate backups to match the promise you make to the people using the
instance.

Model providers have their own rules for the requests they receive. Anthropic or the cloud provider
keeps requests to Claude Opus 5.6, Fable 5, Fable 5.1 and Fable 5.2 for 30 days, in limited cases
longer, and doesn't use them for training without permission
([Anthropic's data retention page](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)).
`GET /v1/models` carries this as `provider_storage_days` and `storage_note` on each of these models.

To see what is due, remove it now, or bring something back within its 30 days:

```bash
docker exec harnessrouter hr-retention                                # what is due (removes nothing)
docker exec harnessrouter hr-retention sweep                          # remove it now
docker exec harnessrouter hr-retention restore harnesses chrn_...     # or responses, environments, uploads
```

An environment cannot be restored while another environment holds its name; rename that one
first.

## What an agent can read

An agent runs in its own session, under its own user, and can read that session's folder. So the credentials it needs aren't put there.

- **Provider keys and remote MCP servers:** the server keeps the key, the server's address and its headers. The session gets a local address and a token that stops working when the turn ends, so nothing in its environment, folder or checkpoint still works afterwards.
- **Your instance's own secrets:** the key that protects stored credentials, and the console password, can't be read by a session.
- **A stored token goes only where it was stored for:** the server whose address it was stored with (its host and port), or a harness's variables when it was stored for them, and only to harnesses in the workspace it was stored in. `PUT /v1/mcp-secrets/{ref}` takes `{"token", "url"}` for a server or `{"token", "env": true}` for a variable, and a store should name one of them: stored with neither, a token is bound where a harness in its workspace first names it, and the log says so. To use a token for another server, store it again with that server's address. Storing a token again binds it to the workspace it is stored from, so harnesses in other workspaces stop getting it; the answer's `other_workspaces_dropped` counts them. A token a harness names at a request-supplied address, or in a `$headers.` value, is never read, and a harness that names a stored token for a server whose address is filled in per request can't be saved until that server gets a fixed address or its token becomes a `$headers.` value. Tokens that harnesses named before this release are bound at start to where each one is named; one named in more than one place is listed by its places in the log at every start until it is stored again, and `HR_MCP_BIND_STRICT=1` holds such a token, so it is sent nowhere, instead of binding it. One named only at an address filled in per task is held until it is stored again with its server's address.

Some things can't be hidden from it:

- **During a turn, an agent can use what it's given.** It can call your MCP tools and spend through your provider key, and it can send out what it reads. Give a harness only the tools it needs.
- **A stdio MCP server and a harness's variables run inside the session,** so the agent can read their values. Don't put a long-lived credential there.
- **An MCP server's address, and a plugin package's own files, are stored as you wrote them.** Keep tokens out of the url where the server allows it, and out of a package's files. Use the server's token field instead, which is encrypted at rest.

Every release is checked for this: a planted value in each kind of credential, one task per base, and the release fails if one reaches a session or a response.

## What a task's sandbox includes

A task runs inside the HarnessRouter container, as its session's own operating-system user, in that session's
workspace under `/data/workspaces`. It is not a separate container or virtual machine per task (see
[Architecture](#architecture)), so the machine a task sees is the container's. Everything below was read from the
image and checked from inside a running instance (0.46.0-rc.10, `linux/amd64`).

**Software.** The image is Debian 13, built for `linux/amd64` and `linux/arm64`.

| | |
|---|---|
| Languages | Python 3.12 with `pip`, Node.js 22 with `npm` |
| Tools | `git`, `curl`, `bash`, `tmux`, `ffmpeg` and `ffprobe` (with the DejaVu and Noto CJK fonts), and LibreOffice Writer, Calc and Impress, run headless |
| Not included | a web browser, Bun, Deno, Go, Java, a C compiler, `make`, `jq` |

To add what is missing, give the harness an [environment](#environments): Python, Node and system packages, and a
`setup.sh`, built once and read by its tasks. A browser comes from the Browser plugin ([Plugins](#plugins)) or your own
through `HR_BROWSER_CDP_URL`. The agent CLIs themselves are installed onto the volume on the first start, and
`HR_BACKENDS` chooses which.

**CPU, memory and disk.** HarnessRouter sets no CPU or memory limit of its own for a task. Making an office
document's preview is stopped at 4 GiB of memory. Every task shares what the container is given, and a container gets
the whole machine unless `docker run` limits it (`--cpus`, `--memory`). Disk is the
`/data` volume's. Tasks run one per CPU core at once (at least two), and the rest wait their turn; set
`HARNESS_GLOBAL_CONCURRENCY` to change the number. A process may hold 1,024 open files.

**Time.**
- **A task's own limit:** a task stops after 2 hours unless the request or the harness sets `timeout_seconds`
  (`HARNESS_DEFAULT_TIMEOUT_S`, default `7200`). No task runs past 6 hours (`MAX_TURN_SECONDS`, default `21600`).
- **A silent model call:** a call that sends nothing for 10 minutes ends as the provider not answering
  (`HR_RELAY_UPSTREAM_TIMEOUT_S`, default `600`).
- **A synchronous request:** one with `"stream": false` is held for at most about an hour (3,700 s) by the console,
  which is the only published port. A task that may run longer uses `"background": true`
  ([Run a task](#run-a-task)).
- **An idle workspace:** removed after 72 idle hours, and restored from its checkpoint when the session is used again
  (`HR_WORKSPACE_TTL_HOURS`).

**Network.** A task can reach the internet; outbound connections are not restricted. It cannot read the instance's
secrets or another session's files ([What an agent can read](#what-an-agent-can-read)).

**Files.**
- **An upload** is at most 25 MiB (`HARNESS_UPLOAD_MAX_BYTES`).
- **A task's answer** carries up to 25 of the files it made (`HARNESS_RESP_MAX_FILES`), each at most 64 MiB
  (`HARNESS_RESP_MAX_FILE_BYTES`). A larger file stays in the workspace, and the answer names it.

**Check your own instance.** Your settings and your machine decide the numbers above. A task given this prompt
reports them:

```text
Run these commands and reply with their output only:
python3 --version; node --version; ffmpeg -version | head -1; nproc; free -m; df -h /data;
curl -s -o /dev/null -w "%{http_code}\n" https://example.com
```

## Starter kits

Starter kits are worked examples, and they are here to show you what this can be pointed at.

Each one is a whole agent product rather than a snippet: an app, an agent configured to drive it,
and the skill that teaches that agent the format it writes. Use one, then read it: every kit is
available in the [Starter Kits repository](https://github.com/HarnessRouter/starter-kit), under its
[separate licensing terms](https://github.com/HarnessRouter/starter-kit#licensing). More arrive over
time; your instance lists the ones it has.

![The Shop, with the starter kits and what each one runs on](images/console-shop.png)

Launching asks one question: what to run it on.

<details>
<summary>What the launch dialog is telling you</summary>

Each card names the base and the model it will run on before you launch it, so you can see what a
kit is about to spend before it spends it. What it names depends on the keys you gave it in step 5:
the screenshot above is an instance with three providers connected, and an instance with one will
recommend that one on every card.

The runtimes you have no key for are listed but disabled, with the reason on them:

> Hermes · `deepseek-v4-pro` · Not connected. Add a provider that serves this model to use it.

What the dialog recommends is a suggestion you can overrule, not a default you have to accept.

</details>

A kit can also bring the tools its agent needs: it declares an environment, and adding the kit makes
and builds it for you (it appears under Add-ons, Environments). The Shop says so on the kit's card
and on the kit's own page while that first build runs, and a message sent meanwhile waits for it. A kit that needs only what
this image already has builds nothing. [Environments](environments.md#a-kits-environment) has the
details.

### Slides

A deck is one conversation. Ask for a presentation and the agent designs it: structure first, then
a style system, then slide by slide. Slides appear while it works, so when the shape is wrong you
can say so while there are two slides to change instead of twenty.

The deck below came from one sentence: *"A 5-slide deck explaining what a container image is, for
new engineers."*

![The Slides editor: the sentence at the top of the conversation, the run underneath it, and the deck it produced](images/kit-slides.png)

<details>
<summary>What you are looking at in the panel on the right</summary>

That is the run, not a progress bar. It settled the structure, built a style system, checked what
the canvas would accept, wrote the deck, then validated it, and it says so as it goes.

Nothing here is a picture of a slide: every element is a real object on the canvas, so you can drag
it, resize it, retype it, or ask for another pass in the same conversation.

</details>

### Sheets

Rows are your data. An agent column runs one of your harnesses on every row, with the columns to
its left as input, and the sheet fills itself cell by cell. Press Run and it fills in row order with
a live count and a Stop button, because a column of a thousand rows is a thing you should be able to
change your mind about.

This one opened with *"help me build a sheet, i wanna use this to map investors in silicon valley.
the goal is to provide this one to investors outside of SV the startups invested by investors based
SV."*

![The Sheets editor: the request at the top of the conversation, real investor rows, and an agent column's output on each one](images/kit-sheets.png)

<details>
<summary>How that sheet got built</summary>

From that sentence, the agent decided the columns, worked out which of them a person fills in and
which one an agent should, and wrote the per-row prompt itself. The rows came from a follow-up,
*"search some real data and from internet"*, and it went and found four real investors with their
firm's own profile pages rather than inventing plausible ones.

</details>

<details>
<summary>If the agent-column menu says you have no other agents</summary>

An agent column runs one of your *other* agents, and a sheet will not run itself. So on an instance
where Sheets is the only thing you have launched, the column menu has nothing to offer and says so:

> Choose an agent… · You have no other agents yet. Create one, then choose it here.

**Harnesses → Add Harness** is the fix: a base, a model, a name, and it is ready in seconds. The
picker then lists it with the model it runs on. If you add one while a sheet is open, reload the
sheet first, because the list is read when the page loads.

</details>

### Dashboards

Say what you want to understand and point it at a database. The agent reads your schema, writes a
query per question, picks the chart that answers it, and lays the panels out. Opening the dashboard
re-runs every query, so what you see is the database now, not a snapshot from whenever it was
built.

![Launching the Dashboards kit: what to run it on, and which database to read](images/dashboard-2-launch.png)

This is the one kit with setup, and it is two fields: the connection and the sample-rows switch.

![The Dashboards kit: both turns of the conversation on the right, and the live panels they produced](images/kit-dashboard.png)

<details>
<summary>How that dashboard got built, and why its numbers are worth trusting</summary>

It opened with *"Revenue by month and the top 5 countries by revenue, plus total paid revenue."*
Both turns of that conversation are in the panel on the right: the first built it, and the second,
*"Enrich the dashboard like this"* with a picture of the layout attached, is where the panels you
see came from.

There is nowhere in a dashboard to type a number. Every figure on that page is the result of a
query that ran when the page opened, which is the property that makes it worth trusting. Ask for a
change and it runs each query before it wires it into a panel, so a panel that renders is a panel
whose query works.

</details>

<details>
<summary>Connecting a database</summary>

Four things to know before you connect one.

**The container has to be able to reach it.** If your database is another container, put both on
the same user-defined network so the database's *name* resolves. Docker's default bridge has no
DNS, so on it only the container's IP works, and that IP changes:

```bash
docker network create hr-net
docker network connect hr-net my-postgres
docker run -d --name harnessrouter --network hr-net \
  -p 127.0.0.1:3000:3000 -v harnessrouter:/data … harnessrouter/harnessrouter
```

Then `my-postgres:5432` works as a host in the connection string. A database on the host machine
rather than in a container is reachable at `host.docker.internal` on Docker Desktop, or via
`--add-host=host.docker.internal:host-gateway` on Linux.

**Where it may be, and what the string may say.** A database on your own network (another
container, `host.docker.internal`, a machine on your LAN) is allowed; set
`HR_DATABASE_PRIVATE_NETWORKS=refuse` to turn that off. `localhost`, `127.0.0.1` and local sockets
are refused unless you set `HR_DATABASE_LOCAL=allow` (inside the container they are the container
itself, not your host machine). A link-local or cloud metadata address is always refused. A
connection string may carry options that act on the connection itself (`sslmode`,
`application_name`, `options`, `target_session_attrs`); one that names a file on the server, such
as `sslrootcert` or `passfile`, is refused. To check a server's certificate against your own
authority, set `PGSSLROOTCERT` on the container instead. A MySQL string's `ssl-mode` is used:
`REQUIRED` encrypts, `VERIFY_CA` also checks the server's certificate against the system's
authorities (or `MYSQL_SSL_CA` set on the container), and `VERIFY_IDENTITY` also checks its name.

**The connection string is encrypted at rest**, like every stored credential, under a key derived
from `HR_SECRET_KEY`. An instance given none generates one at its first start and keeps it in
`/data/secret-key` (root's, mode 600). That protects a copy of `/data/secrets`, not a copy of the
whole volume, since the key sits beside the data. To keep the two apart on an instance that is
already running, set `HR_SECRET_KEY` to the value in that file and delete the file. On a new
instance, set your own before the first start:

```bash
-e HR_SECRET_KEY=a-long-random-passphrase
```

Keep it. A different value can't open what is already stored: the log says how many records it
can't open, and model providers can't be read or saved until you set the old value back. If you set
your own over a generated one, the old value is still in `/data/secret-key`.

**A lost `HR_SECRET_KEY`.** Without the old value, those credentials can't be recovered. Set the stored ones
aside and start again with the new value:

```bash
docker exec -u root harnessrouter mv -T /data/secrets /data/secrets-old
docker restart harnessrouter
```

Then enter your model providers again, and which one serves each model. If you run memory engines, run
`deploy/memories/up.sh` again too: it gives each one a new credential. Tokens of MCP servers, plugins and chat apps,
database connections and the HarnessRouter Cloud destination were stored there as well. Enter these again too. The next
upload to Cloud makes a new copy of a harness.

The API keys you made, your harnesses and your memories are kept elsewhere and go on working. Keep
`/data/secrets-old` until everything works, then delete it: it still holds the old values, encrypted, and opens
if you find the old `HR_SECRET_KEY`.

**Use a read-only database account.** Every statement is checked and only `SELECT` is allowed,
non-`SELECT`, multiple statements and data-modifying CTEs are refused, and on PostgreSQL the
query additionally runs in a `READ ONLY` transaction. That check is a parser, and a parser is a
thing that can be wrong. An account that has been granted `SELECT` and nothing else is a second
defence that does not depend on ours being right:

```sql
CREATE USER dashboards WITH PASSWORD '…';
GRANT CONNECT ON DATABASE shop TO dashboards;
GRANT USAGE ON SCHEMA public TO dashboards;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dashboards;
```

The connection string is resolved at the moment a query runs. The agent's sandbox never receives
it. It gets a tool that runs `SELECT`s, and neither does the browser.

**Sample rows** are a per-connection switch, on by default: the agent sees a few real rows per
table so it can tell a status column from a category one. Turn it off and it sees table and
column names and types and no values at all.
</details>

### Videos

Describe a film and get one back: it plans the shots, renders each, lays them out on a canvas you
can rearrange, and assembles them into a single video you can download. Clips render in the
background, so you keep working while they arrive.

![The Videos kit: the brief at the top of the conversation, every shot on the canvas, and the finished film above the timeline that assembled it](images/kit-video.png)

The conversation on the right is the whole job: what was asked for, what the agent found it could
actually generate and at what price, the storyboard it settled on, and what it wants you to check
before the film goes out. It costs what it says it costs, per clip, and it tells you before it
spends.

> [!WARNING]
> This is the one kit that spends real money per second of output rather than per turn, because
> every shot is a generation. Try it once you already know what the console is doing.

---

## Plugins

A plugin is a service your workspace connects once; each harness then includes the ones it needs,
and its agent gets that service's tools on every task. The catalog is on the **Plugins** page of the
Console, and every row of it is one plugin: what it is, its state here (Connected, Needs auth,
Disabled, Not connected), what it costs, and how many harnesses include it.

| Plugin | What the agent gets | What you provide |
|---|---|---|
| Browser | A real web browser: open a page, read it, click, type, scroll, wait, take a screenshot, go back, switch tabs. Thirteen tools, no JavaScript evaluation, no downloads. | Nothing on the page. The instance needs either a [Browser Use Cloud](https://browser-use.com) key or a browser of your own in its environment (below). |
| GitHub | The connected repository: files, branches, commits, pull requests. | An access token and the repository (`owner/name`). |
| Vercel | The connected project: deployments and domains. | An access token, the project id and team id. |
| InsForge | The connected backend: its tables and records. | The API key and the backend's address. |
| Microsoft 365 | SharePoint sites, OneDrive files, Outlook mail and calendar and the directory's people, read as each signed-in person or as your own application. Nine read tools. | Your organization's Microsoft Entra application (directory id, application id, client secret); then each person signs in with Microsoft once. |
| Telem | Web search and page reading: `telem_search` and `telem_fetch`, forwarded to Telem's own server with each call's session id, and its response id and branched-from session id when known (`X-Telem-Session-Id`, `X-Telem-Turn-Id`, `X-Telem-Parent-Session-Id`). Two read tools. | Your own Telem API key. |

**Your own browser.** `HR_BROWSER_CDP_URL` on the container (`-e HR_BROWSER_CDP_URL=http://host.docker.internal:9222`
for a Chrome started on the host with `--remote-debugging-port=9222`, or any Chrome DevTools
Protocol address) makes that browser the one every task uses, in place of the vendor: no vendor
session and nothing metered, one browser context per task so tasks do not share cookies or tabs,
and no live view in the console. The vendor's browser refuses private and local addresses, since
a page it loads must not reach into the network it runs on; your own browser sits on your own
network and reaches what your shell already can, so that rule is lifted for it. The site lists
below still apply.

**Turning a plugin on.** Open **Plugins**, and on the row choose **Turn on** (the browser) or
**Connect** (a plugin that needs a credential; the credential is kept in the instance's secret store
and never shown again). **Settings** changes what the plugin may do: the browser's site lists ("only
these sites", "never these sites", matched by domain suffix; empty means any public site), a GitHub
plugin's repository. **Turn off** keeps the record and refuses the agent's calls with a sentence
until it is turned on again. Nothing is included on a harness by turning a plugin on.

**Including it on a harness.** Open the harness, find **Plugins** under its settings, and mark the
plugin **Included**. Over the API, the harness's plugins are its `plugs` attachment:

```bash
curl -s -X PUT "$HARNESSROUTER_BASE_URL/v1/plugs/browser" \
  -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
  -d '{"enabled":true,"config":{"allow_domains":["example.com"],"deny_domains":[]}}'
curl -s -X POST "$HARNESSROUTER_BASE_URL/v1/harnesses/$HID/servers/plugs" \
  -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
  -d '{"plugs":["browser"]}'
```

### Microsoft 365

The plug runs through an application you register in your own Microsoft Entra directory, so the
organization decides what it may do, and Microsoft's own permissions are the boundary: a private
SharePoint site stays private, a mailbox is its owner's. Two identities, chosen when you connect:

- **Each person signs in with Microsoft** (the default). Every call an agent makes on a person's
  behalf runs as that person and reads exactly what they may read. Each person signs in once per
  workspace, from the **Plugins** page; an agent working for someone who has not signed in is told
  to ask them, and never borrows another identity.
- **The application itself**, for unattended work, with the application permissions an administrator
  consented to; it must name the site or person it means.

Register the application once (the delegated permissions are what a person consents to at sign-in;
add application permissions only for the application identity):

```bash
GRAPH=00000003-0000-0000-c000-000000000000
APP=$(az ad app create --display-name "HarnessRouter Microsoft 365" --sign-in-audience AzureADMyOrg \
      --web-redirect-uris "https://<your console>/plugins" --query appId -o tsv)
az ad sp create --id "$APP" >/dev/null
for perm in openid profile offline_access User.Read User.ReadBasic.All Sites.Read.All Files.Read.All Mail.Read Calendars.Read; do
  id=$(az ad sp show --id $GRAPH --query "oauth2PermissionScopes[?value=='$perm'].id" -o tsv)
  az ad app permission add --id "$APP" --api $GRAPH --api-permissions "$id=Scope"
done
az ad app permission admin-consent --id "$APP"
az ad app credential reset --id "$APP" --append --display-name harnessrouter --years 1 --query password -o tsv
```

The last line prints the client secret once. On the **Plugins** page choose **Connect** on the
Microsoft 365 row and enter the directory (tenant) id, the application (client) id, the client secret
and the identity. The ids and the secret are checked at Entra as you save. With the delegated
identity the row then reads **Needs auth** until you choose **Sign in with Microsoft**: Microsoft's
own sign-in page opens, you come back to the Plugins page, and the plug keeps your sign-in for this
workspace (its refresh token, in the instance's secret store under your own field) and shows who
you are. **Sign out** forgets it. Over the API the same steps are
`POST /v1/plugs/microsoft365/microsoft/start` (`{"redirect_uri": ...}` gives the address to open),
`POST /v1/plugs/microsoft/complete` (`{"code", "state"}` from the return) and
`POST /v1/plugs/microsoft365/microsoft/signout`.

What the agent gets: `resources` (whose identity it runs as, how to address a site or a person),
`find_people`, `list_sites`, `list_files`, `search_files`, `read_file` (a SharePoint site as
`hostname:/sites/name`, a person's OneDrive, or its own), `list_mail`, `read_mail`, `list_events`.
Every call is one audit row on the session, naming the site, person, path or folder it addressed.
What Microsoft refuses is what that identity may not see, and the agent is told to report it rather
than work around it. The directory behind an Azure subscription alone has no Microsoft 365 licence:
sign-in, `resources` and `find_people` work there, while files, mail and calendar answer Microsoft's
own refusal until the tenant holds a licensed seat.

`GET /v1/plugs` lists the catalog with each plugin's state for your workspace;
`GET /v1/plugs/browser/attachments` says how many harnesses include it. A package can ask for a
plugin with `"requires": {"plugs": ["browser"]}` in its `plugin.json`; the harness it lands on
includes the plugin, and the workspace still has to have connected it.

**Watching and taking over.** When a task opens a browser, the console brings up a Browser card
beside the conversation and streams the vendor's live view of it; the edges of the screen tint
blue while the agent has the browser and breathe while it acts, and a ghost cursor glides along a
small arc to wherever the agent last clicked or typed. The browser's screen is landscape whatever
the card's shape: the card shows the whole screen at the largest size that fits, with its own
surface around it; beside the conversation it floats, centred, at the height the screen needs,
with the conversation squeezed to its left (on a phone it sits under the conversation instead;
drag the divider or go full screen for a larger view). The card's top row carries every action: **Take over**
(or a click on the screen) makes the view yours to click and type in and pauses the agent, whose
next browser call waits for you without spending tokens and runs the moment you choose **Hand back
to the agent** (after 45 seconds of waiting the call answers that you still have the browser and
the agent may keep waiting or go on without it); **Full screen** fills the window and **Close**
puts the card away. The card
closes itself when the browser closes; the **Browser** button in the task header, there whenever
the harness includes the browser plugin, opens it at any time, with or without a browser in it.
A harness that includes the plugin also tells its agent so, in a Browser section of the agent's
instructions file: use the browser tools for the web and never curl or a web search instead
(Codex keeps its MCP tools behind a tool search and reached for curl without it).
Behind it: `GET /v1/sessions/{sid}/browser` (open or not, who has it, the live view address, which
is a credential and is served only to the session's owner) and
`POST /v1/sessions/{sid}/browser/control` with `{"control": "user"}` or `{"control": "agent"}`;
the harness event feed carries `browser.opened`, `browser.call` (with the point the agent acted on
and the page's viewport), `browser.held`, `browser.control` and `browser.closed` (never the address).

**The browser.** The browser runs in Browser Use Cloud and is driven from this instance; the agent
never holds the browser's address or the key. Set the key in the container's environment:

```bash
docker run -e BROWSER_USE_API_KEY=... ...
```

Until it is set, the browser's tools answer that the browser service is not set up on this
deployment. Every session is one browser per task, opened on the agent's first browser tool call
and stopped when the task ends, after two idle minutes, or after twenty minutes, whichever comes
first; each call has sixty seconds; at most three browsers per workspace are open at once
(`HR_BROWSER_ORG_SESSIONS`) and nine per instance (`HR_BROWSER_MAX_SESSIONS`). Private, loopback
and link-local addresses are never reachable, on a page or in anything a page loads. Screenshots
are kept with the task's files. What the vendor charges ($0.02 per browser hour at the time of
writing, rounded up to the minute) is what a session costs you on your Browser Use account; this
instance keeps no ledger, and the price shown on the Plugins page is the vendor's list price with
no markup, read from the same table the hosted service bills from. Every call and every session is
written down on the task's trace (event type `plug`, plug `browser`, with the minutes and the
vendor's figure on the session row).

## Memories

One command, then every new agent remembers: what each person told it, what it learned doing its work, what it was asked to keep. You can always see what an agent remembers and why, and change or delete it, under **Memories** in the console.

### Start the memory engines

```bash
docker cp harnessrouter:/app/deploy/memories .
./memories/up.sh
```

The first line copies the engines' folder out of the image, so there is nothing to clone (in a clone it's `deploy/memories`). The second starts four open source memory engines beside your instance, puts HarnessRouter on their network, waits until each one answers and connects each one. It finds your HarnessRouter container by itself; if you run more than one, name it with `HR_CONTAINER=<name> ./memories/up.sh`. The first start builds two engines and downloads the others, so it takes several minutes and a few GB of disk.

- `./memories/up.sh mem0 hindsight` starts only the engines you name.
- Run it again at any time: it keeps what works and repairs what doesn't. After an upgrade, copy the folder again first, so the engines are updated too.
- `./memories/up.sh --down` stops them, and keeps what they remember.

**No second key.** The engines read and search with your instance's own model keys. `up.sh` asks HarnessRouter for one credential per engine. A credential reaches only HarnessRouter's model relay, only for its engine's two models, and HarnessRouter can withdraw it. It is kept in `memories/.env` on your machine, with the engines' other generated secrets, at mode 600. The engines use `gpt-4o-mini` and `text-embedding-3-small` unless you choose others in that file, so connect a model provider that serves both first (step 5 above: OpenAI, Azure OpenAI, Vercel AI Gateway and OpenRouter do). If none does yet, `up.sh` says so and starts nothing. On an instance shared by several organizations, every organization's memory work (extraction and embeddings) runs on the operator's own model keys, through the memory relay; organizations' own connections are never used for it.

### Keep HarnessRouter on their network

`up.sh` adds the running container to the `harnessrouter-memories` network. A container you make again (to upgrade, or to change a setting) keeps it only if its `docker run` says so:

```bash
docker run -d --name harnessrouter \
  -p 127.0.0.1:3000:3000 \
  -v harnessrouter:/data \
  --network harnessrouter-memories \
  harnessrouter/harnessrouter
```

The network stays when the engines stop, so this line works whether they run or not. Then run `./memories/up.sh` once more: it checks that each engine still answers and that its credential still works.

<details>
<summary>The same with Docker Compose</summary>

Add the network to the HarnessRouter service in the repository's `docker-compose.yml`:

```yaml
services:
  harnessrouter:
    networks: [default, memories]

networks:
  memories:
    name: harnessrouter-memories
    external: true
```

</details>

### What agents remember

Each agent you create from then on gets its own memory, named after it, on the engine that suits what it does: separate facts for each person for an agent that serves people, a graph for one that tracks things that change, lessons for one that should get better at its work, notes for one whose memory people read, and none for one that only transforms what it's given. The console shows the choice and the reason, and **Change** picks another engine or none. After a task, what mattered in it is kept, and the agent recalls it before answering the next time.

**Separately for each person.** For an agent that serves people, memory is kept separately for each person, identified by the task's `user`. Send your own authenticated user id there, never text the person types, because the `user` decides whose memory a task reads. A task sent with an API key and no `user` runs without memory. A person who talks to the agent in the console is identified by their sign-in name, so a task whose `user` is that same name reads and writes the memory they keep there with that agent.

**Personal data.** The user ids you send are stored with each person's memory, as data you hold about them. When someone asks you to delete what an agent remembers about them, delete their memory: in the console, open the agent's memory, where each person's memory is listed under it, and delete theirs; or with the API, `DELETE /v1/memories/{id}`, where `GET /v1/memories?ancestor=<the agent's memory id>` lists each person's memory and its id. What they said in a memory several people share is not in it; delete those records one by one. Deleting a memory removes it from HarnessRouter and from its engine's store, so nothing recalls or shows it again; do it while the engines run. Mem0 and ReMe also keep copies of their own that deleting doesn't reach yet (Mem0 a history log with each fact's words, ReMe the conversations records were drawn from): [What deleting leaves behind](memories-engines.md#what-deleting-leaves-behind) says where they are and how to clear them.

**When an agent is deleted.** Its memory, and each person's memory, are kept with it for the 30 days a deleted agent can be restored, so a restored agent comes back with everything it remembered. When the agent is removed for good, they are deleted with it, unless another agent still uses that memory: then it stays until the last agent using it is removed too. A deleted agent inside its 30 days still counts as using the memory it used. They are deleted as whoever deleted the agent, so a memory that person may not delete stays, for whoever manages it. One daily sweep deletes at most 25 memories, and the next one goes on where it stopped. Keep the engines running: deleting a memory removes it from its engine's store, apart from the copies [Mem0 and ReMe keep](memories-engines.md#what-deleting-leaves-behind).

**Memories made with an API key.** A key made for no particular person owns the memories it creates: it reads, adds to and deletes them. Other keys and people in the workspace don't reach them unless the key grants them access (`POST /v1/memories/{id}/grants`). If you'll revoke or rotate such a key, first grant its memories to the person who should keep them; after that, only the grants reach them. A key made for a person creates memories as that person, as before.

**More than one replica.** Which memories an agent or a person may reach is read once and kept for 3 seconds on each replica. If you run more than one HarnessRouter replica, set `HR_MEMORY_GRANTS_TTL_S=0` on every replica, so that access taken away on one replica is refused on the others at once, not up to 3 seconds later.

What each engine is, its licence, its addresses and files, and how to run them by hand: [Memory engines](memories-engines.md).

## Environments

A task's workspace starts empty and is checkpointed after every turn with its dependency
directories left out, so a project that is uploaded into it is uploaded again next time and its
packages are installed again. An **environment** is that project as one thing: its files and its
installed dependencies, built once, and read by every task that names it.

Every task that uses one finds it at `/env/<slug>` (the name, as a path segment), read-only and
shared, with the environment's Python virtualenv and `node_modules` first on `PATH`, the project on
`PYTHONPATH`, and `PROJECT_ROOT` naming the path. The task's own workspace stays what it was:
writable, private to the session, checkpointed, and the only place its outputs come from. Two tasks
on one environment share every byte of it and cannot read each other's workspace or write the
environment; behind the write-wall an agent runs as its session's user and the environment is
root's, so a write fails rather than being merely discouraged; it is readable by the sessions of the harnesses that name it and by no other session, which cannot list the environments the box holds either. The agent's instruction file says all
of this, and repeats the "how it is run" line you gave.

On the console, **Environments** (under Build): create one, then put the project in, one file at a
time, as an archive, or from a git repository (the tree is kept; a single wrapping folder is
stripped), and press **Build**. The build copies the files into a new version and installs what they
declare (`requirements.txt` or `pyproject.toml` into `.venv`, `package.json` with npm, then
`setup.sh` for anything else), logs the installers' output, and makes the version the one tasks
read when it succeeds. Editing files afterwards changes nothing a task sees until the next build;
an older version can be made active again with one click. Then name the environment under a
harness's settings (**Project environment**), or on one task with `environment` in the request. A
task on an environment with nothing built is refused before it starts.

Where it lives: `/data/environments/<id>/` on the data volume (`source/`, `versions/<n>/`,
`active`), with the `/env/<slug>` links remade after a restart. A build runs in the runner with the
image's own `python3` and `npm` and the network, for at most `HR_ENV_BUILD_TIMEOUT` seconds
(1800); an import may be `HR_ENV_IMPORT_MAX_BYTES` (512 MiB) and a file `HR_ENV_FILE_MAX_BYTES`
(64 MiB). An archive or a git repository may unpack to `HR_ENV_ARCHIVE_MAX_BYTES` (2 GiB) in
`HR_ENV_ARCHIVE_MAX_MEMBERS` entries (100,000), and a git clone may download `HR_ENV_GIT_MAX_BYTES`
(2 GiB). The source as a whole may hold `HR_ENV_SOURCE_MAX_BYTES` (2 GiB) in
`HR_ENV_SOURCE_MAX_ENTRIES` entries (100,000), across every write and import; past it a change is
refused and the source stays as it was. While a git import checks out, its download and its tree are
both in `/tmp`: up to `HR_ENV_GIT_MAX_BYTES` plus `HR_ENV_ARCHIVE_MAX_BYTES` (4 GiB) per import. A
git import needs git 2.36 or newer where the runner runs; the image has it, and a runner run from
source on an older git refuses every git import ("the commit's tree could not be read").
System packages are the image's (`ffmpeg`, LibreOffice, Playwright are there); a `setup.sh` runs with the build's privileges, so it is yours to trust. The API is under
`/v1/environments`, in the [API reference](#using-the-api) and in the
[Environments chapter](../protocol/versions/2026-09-28/environments.md) of the protocol.

## Chat apps

A harness can answer as its own bot in Telegram, Slack and WhatsApp: someone @-mentions it in a group, or writes to it
directly, and it acknowledges, shows its progress, and posts the answer in the chat. It needs the instance on a public
https address, set as `HARNESS_PUBLIC_BASE_URL` (behind the console: `https://<your host>/api/harness`). How to connect
each app, what each needs from you, and the webhook addresses: [Harness Tag](harness-tag.md).

## What it is

An *agent harness* is the runtime layer around a model; Codex, Claude Code, and Hermes are harnesses. In this repo's API you also create *harness* objects: a saved configuration whose `base` is one of those runtimes, plus a model, instructions, and limits. A *task* is one run of that configuration, a real conversation against a real POSIX workspace with bash and git, streamed back as it happens.

**A workspace's own `AGENTS.md` stays.** The same goes for `CLAUDE.md`, `QWEN.md`, `GEMINI.md` and
`JIUWENSWARM.md`. Before each turn the harness's instructions are written into the file the agent harness
reads, above the text that is already there. Change that text between turns and the next turn uses it. What an
agent writes there lasts as well, below the harness's instructions. If the text is over 64 KB, or has a line
that makes this agent harness refuse the whole file, it's kept whole in a file beside it (`AGENTS.full.md`), and
the instruction file says so. A file of that name that can't be read is moved to `AGENTS.aside.md`, and the reply
tells you.

The harness's instructions also apply when a workspace has its own `HERMES.md` or `.hermes.md` (Hermes),
`AGENTS.override.md` (Pi) or `AGENT.md` (OpenHands), which those agent harnesses read instead of `AGENTS.md`:
they are written above the text in that file. omp reads files such as `.claude/CLAUDE.md` or
`.github/copilot-instructions.md` instead of `AGENTS.md`; it gets the harness's instructions from its own
settings folder, and your file isn't changed.

HarnessRouter Community Edition implements UHP for both: an OpenAI **Responses-compatible** API for
running turns, harness CRUD, sessions, streaming, cancellation, and idempotency. The console is
a thin client over that API; anything the UI does, you can do from `curl`.

**The console is the hosted product's console.** Not a cut-down rebuild: the same pages, the
same components, the same API client. Surfaces that need a service a single box doesn't have,
such as accounts, billing, and marketplace, are simply not shown.

**Supported harnesses:** the running instance's catalog lists what is available, including Codex,
Claude Code, Hermes, DeepSeek Harness, and other enabled backends. They are installed on first
run rather than shipped in the image. Review each tool's upstream terms before use.

**Bring your own key.** Configure providers in Integrations or through environment-based connection
policies. Credentials are not baked into the image; model requests follow your chosen provider
and credentials.

**What the hosted service does that this edition does not.** The protocol, the console and the
starter kits are the same; these are the parts that need a service a single box does not have:

- **Billing.** Credits, grants, usage in dollars per task and the per-task spend counters belong to
  the hosted ledger. Here you pay your providers directly, and nothing caps a turn by its cost: a
  harness that carries `max_cost_usd` is refused as a field it does not have. A turn is bounded by
  `max_step` and `timeout_seconds`; set spend limits with your provider.
- **Plugins as accounts.** On the hosted service a plugin is the organization's own account kept by
  a registry and managed only on the Plugins page; here the registry is local to this box, and the
  browser plugin connects without a credential.
- **People and workspaces.** The hosted service signs in many members, each with their own
  sessions, across several workspaces per organization; this box has one login, and every session
  is that person's.
- **Live events across replicas.** The hosted gateway runs several replicas and fans a session's
  live events out across them; this box is one process.
- **Microsoft 365.** On the hosted service the plugin signs people in through the organization's
  own Entra application; here it uses the application you register for this box.

## Why self-host

- **Your keys, your bills, your data.** You control the deployment and provider credentials.
  Harnesses and tools may also make network requests needed for the tasks you run.
  Docker Agent downloads a public model catalog from `models.dev` (`https://models.dev/api.json`)
  about once a day per session; it sends no keys or content, and works offline from a built-in copy
  if that address is blocked, so a strict network can block that host.
- **Real workspaces.** Agents get bash, git, and a filesystem, their native environment, not a
  sandbox emulation.
- **No Console product telemetry.** Product analytics are disabled in the Community Edition Console.
- **The same UHP contract as the hosted product.** Your application can use the shared protocol
  in either edition; deployment, authentication, and provider configuration differ.
- **Actually self-contained.** No control plane to phone home to, no managed database.

## The Unified Harness Protocol

This repository is both an implementation and a standard. The protocol the gateway speaks is
specified, versioned and testable in [`protocol/`](../protocol/), and documented at
[unifiedharnessprotocol.org](https://unifiedharnessprotocol.org):

| | |
|---|---|
| [Specification](../protocol/versions/2026-08-11/) | Ten normative chapters, version `2026-08-11` |
| [Machine-readable](../protocol/schema/) | OpenAPI 3.1 + JSON Schema 2020-12, generated from one source |
| [Conformance suite](../protocol/conformance/) | passing it is what "conformant" means, and what earns the right to the UHP name |
| [Governance](../protocol/GOVERNANCE.md) | How the standard changes, and the naming and conformance policy |

This edition is the reference implementation. The [recorded conformance run](../protocol/conformance/#reference-implementation-results)
on September 4, 2026 passed all 64 checks at class Full, with no failures, skips, or errors
(suite `2026.8.11.post1`, protocol `2026-08-11`). This is a dated measurement, not a test rerun
for every subsequent release.
**The standard can be implemented without HarnessRouter Cloud**: it is an HTTP contract, and
nothing in it requires a hosted service. Run the suite against your own server:

```bash
# From the repository root
pip install -e protocol/conformance
uhp-conformance --base-url https://your-server --api-key "$KEY" --class full
```

## Configuration

<details>
<summary>Choosing backends, and building with a browser</summary>

Backends are installed into your data volume rather than baked into the image, so which ones you
want is a run-time setting:

```bash
docker run -e HR_BACKENDS=claude,codex,hermes,pi,dsh,opencode,kilo,qwen,gemini,cline,omp,goose,kimi,minimax,grok,aider,openhands,agentzero,systemone,cheetahclaws,mimo,jcode,opensquilla,nanobot,zeroclaw,qoder,vibe,docker-agent,fast-agent,dcode,realtime ...  # the default
docker run -e HR_BACKENDS=opencode ...                             # lean
```

Aider, OpenHands and Agent Zero are the largest of the set: each environment is 600-700 MB and takes
a minute or two to install on a fresh volume. All three are in the default list; leave any of them
out of `HR_BACKENDS` if you will not use it, and the console stops offering it.

The first start installs up to three backends at the same time, fewer when the machine has fewer CPU cores or little
free memory. Set `HR_INSTALLS_AT_ONCE` to a number from 1 to 9 to choose it yourself; `1` installs them one after another.

JiuwenSwarm (`jiuwenswarm`) is **not** in the default list, and it is the one base where that is
about size: its environment is 262 distributions and 2.1 GB (workswarm 0.2.10), more than twice
the largest base above. Add it to `HR_BACKENDS` when you want it:

```bash
docker run -e HR_BACKENDS=claude,codex,hermes,pi,dsh,opencode,kilo,qwen,gemini,cline,omp,goose,kimi,minimax,grok,aider,openhands,agentzero,systemone,cheetahclaws,mimo,jcode,opensquilla,nanobot,zeroclaw,qoder,vibe,docker-agent,fast-agent,dcode,realtime,jiuwenswarm ...
```

It drives its own machine protocol (`jiuwenswarm-process --run-json`) through its OpenAI-compatible
client on an OpenAI-compatible connection (OpenAI, Azure Foundry, OpenRouter, Vercel, LLMTR,
TokenRouter, HarnessRouter, Google's OpenAI-compatible surface, or a custom endpoint with
`api_format=openai`), and through its own Anthropic client on a direct Anthropic connection (since
0.44.0, measured on every Claude model it offers). Its default model is `claude-sonnet-5.5`. Its
instruction file is `JIUWENSWARM.md`. Its support-matrix columns are in [support-matrix.md](support-matrix.md), and
[support-matrix-notes.md](support-matrix-notes.md) says what each column found, on which workswarm
version, and what is still unmeasured here.

fx (`fx`) is **not** in the default list either, and for the opposite reason to JiuwenSwarm's: it is
the smallest install of any base here — one static 8 MB binary from the GitHub release, digest
pinned, with no runtime to bring — but upstream's own banner reads "Status: Experimental. Use at
your own risk.", it is a 0.0.x release line (three releases in the four weeks to the pinned 0.0.20),
and the surfaces this product drives are its flags, its event stream and its config files. An
operator who wants it says so:

```bash
docker run -e HR_BACKENDS=claude,codex,hermes,pi,dsh,opencode,kilo,qwen,gemini,cline,omp,goose,kimi,minimax,grok,aider,openhands,agentzero,systemone,cheetahclaws,mimo,jcode,opensquilla,nanobot,zeroclaw,qoder,vibe,docker-agent,fast-agent,dcode,realtime,fx ...
```

It is driven headless as `fx ask --stream-events` over a connection written into its own
`settings.json` with `protocol: "openai-chat-completions"`, so every OpenAI-compatible connection
drives it (OpenAI, Azure Foundry, OpenRouter, Vercel, LLMTR, TokenRouter, HarnessRouter, Google's
OpenAI-compatible surface, a direct Anthropic key through that vendor's OpenAI-compatible surface,
or a custom endpoint with `api_format=openai`). Its default model is `claude-sonnet-5.5`. Its
instruction file is `AGENTS.md`.

**Two limits worth knowing on this base.** fx has two permission modes and only one of them
honours a rule, and every fx turn withholds fx's own question tool (the harness asks through the
platform's question tool, or works on its own), so every turn runs in fx's `auto` mode with the
deny rules it needs. In `auto` mode fx sends **every shell call and every MCP tool call to a
separate safety-review model request first**. Measured on 0.0.20 with no rules, with
`{"*": "allow"}`, with `{"bash": "allow"}` and on commands as plain as `echo x > f`, and the reviewer
ran every time, so a turn pays one extra provider request per such call, and a reviewer that does
not answer holds that action ("Review unavailable") instead of running it. The platform's question
tool is cleared past the reviewer, so a question is never held. Second: fx's own MCP
client does not speak SSE (`status: "not_supported"`), so an SSE server a harness declares is
bridged to stdio by the runner and reaches the agent that way; its streamable-HTTP client is used as
it is, loopback included.

**One limit worth knowing before you switch a tool off on this base:** on workswarm 0.2.10 (as on
0.2.8) the
runtime's own tool allowlist cannot be installed on a turn that also declares an MCP server — its
ability list holds the server configs and the allowlist reads a field they do not have — so a
harness with an MCP server can switch off `fetch_webpage` (which the config withholds on its own)
and nothing else. Any other combination is refused with that reason rather than reported as off
while it is still callable. A harness with no MCP server can switch off any of the fourteen.

Agent Zero (`agentzero`) is a framework rather than a CLI, so it is installed from its tagged source
archive (digest-pinned) into a virtualenv rather than from a package registry: 569 MB of virtualenv
and 69 MB of source, 83 seconds on a fresh volume (measured on Linux arm64). It takes upstream's own
dependency pins, minus the packages that serve only what this base switches off (local embeddings and
speech, which would bring torch; document parsing; the browser; its messaging integrations).

A backend that fails to install is not fatal: the others still work. A base this instance has not
installed (one left out of `HR_BACKENDS`, or one whose install failed) reads "not installed": the
console does not offer it, and a task on a harness built on it is refused with that reason. The
container's log names the install that failed.

Chromium is genuinely an image layer, so it stays a build flag:

```bash
docker build -t harnessrouter --build-arg WITH_BROWSER=1 .
```
</details>

<details>
<summary>What the entrypoint sets for you</summary>

| Variable | Default | Why |
|---|---|---|
| `HR_BACKING` | `local` | SQLite + files on `/data`. No external storage. |
| `HR_IDENTITY_MODE` | `off` | One box, one owner; an accounts system would be ceremony with nothing behind it. |
| `HR_CREDIT_GATE` | `off` | Metering is a hosted concern. |
| `POOL_MGMT_ENDPOINT` | `http://127.0.0.1:8081` | The runner is in this container. |
| `HR_POOL_AUTH` | `none` | No cloud identity to present to a loopback runner. |
| `HR_SANDBOX_TRUST` | `owner` | You own the box, the agent and the key, so the key is handed over directly rather than brokered. |
| `HARNESS_WORKSPACE` | `/data/workspaces` | One directory per session, on the volume, so a restart doesn't discard work in flight. |
| `HR_WS_MARKER_DIR` | `/data/ws-markers` | Which checkpoint each workspace holds, on the volume too. After a restart the next turn finds the workspace where the interrupted turn left it, instead of restoring the previous checkpoint over it. |
| `HR_LEASE_FRESH_S` | `75` | After a crash, how many seconds the session of an interrupted task stays busy before the next request asks the runner whether that task is over ([One task at a time in a session](#run-a-task)). A clean stop gives the session back at once. Keep it well above 24, the seconds between two signs of life from a running task. |
| `HR_STEP_CHECKPOINT` | off | Off here: the workspace already sits on the volume and outlives a restart (`HARNESS_WORKSPACE`, `HR_WS_MARKER_DIR`). `1` also saves the workspace after each finished tool step while a task runs, so a sandbox that dies mid-task keeps the steps before it. Turn it on when the workspace lives somewhere a restart loses, such as `/tmp`. |
| `HR_STEP_CHECKPOINT_EVERY_S` | `30` | With `HR_STEP_CHECKPOINT=1`, at most one save per this many seconds per session. A step that finishes inside the interval is saved when it ends, not dropped. |
| `HR_STEP_CHECKPOINT_MAX_BYTES` | `268435456` | With `HR_STEP_CHECKPOINT=1`, a session whose last save was larger than this (256 MiB) is saved only when its task ends, since each save copies the whole workspace. |
| `HR_BRANCH_PREPARE_TIMEOUT_S` | `300` | How long a branch (`branch: true`) may take to prepare its new session: restoring the chosen response's files, saving them, and copying its turns and their files. Past it the request is answered `503` and no session is created. |
| `HR_BRANCH_COPY_MAX_FILES` | `100` | A branch copies the files its earlier turns attached, so they stay readable if the original task is deleted. At most this many; past it, an attachment names the file's path in the branch's files instead. |
| `HR_BRANCH_COPY_MAX_BYTES` | `268435456` | The same, at most this many bytes in all (256 MiB). |
| `HR_WORKSPACE_TTL_HOURS` | `72` | Idle session workspaces are removed after this. They rehydrate from their checkpoint, so this costs time, not work. `0` keeps them forever. |
| `HR_RELAY_UPSTREAM_TIMEOUT_S` | `600` | How long one model call may go without sending anything before the task is told the provider did not answer. Several model APIs send nothing while a model thinks (OpenAI's Chat Completions sends nothing at all), so a shorter wait cuts long thinking off. Lower it only if you would rather end a stuck call sooner than wait out a long think. It was `180` in 0.31.0 only. |
| `HR_ENTRA_AUTHORITY` | `https://login.microsoftonline.com` | Where an Azure connection that signs in with Microsoft Entra asks for its token. A sovereign cloud names its own. |
| `HR_REALTIME` | on | Voice calls on Realtime setups: a call is a task of the setup, relayed by the Realtime Harness beside the gateway, streamed while it happens and kept turn by turn. They need an Azure OpenAI or Google AI Studio key under **Integrations**, and nothing else. `0` turns them off: placing one answers `403`. See [Voice calls](realtime.md#voice-calls). |
| `HARNESS_RESP_HOLD_S` | `3` | How long the gateway lets the runner hold a request for a turn's events. `0` asks every 1.2 s as before 0.30.1. |
| `HARNESS_INTERNAL_KEY` | generated | Per-container; never leaves the process tree. |

Outside this image the gateway's own default for `HR_IDENTITY_MODE` is `enforce`: a request that carries the internal key beside a sign-in token is answered as the organization and member the token proves, and refused when the token does not verify. Set `off` only where, as here, the console in front of the gateway pins the one organization itself.

</details>

## Using the API

A harness is a pluggable agent backend that runs agent tasks for your product. Integrate a built-in
or custom harness through your self-hosted HarnessRouter instance's OpenAI Responses-compatible
API. `metadata.harness_id` selects the harness that runs each task, so you can switch harnesses
without redesigning your product backend. No Cloud account or upload is required.

Three credentials have three separate jobs:

| Credential | Held by | Purpose |
|---|---|---|
| Console password | A person using the browser | Manage this CE instance and run tasks in its Console |
| Provider API key | HarnessRouter | Call the model provider configured under **Integrations** |
| HarnessRouter API key | Your product backend | Authenticate API calls to this CE instance and its workspace |

For the default local installation, the API base is `http://localhost:3000/api/harness`. Use the
host and port of the CE instance you actually started. If your backend runs on another machine
or in another container, `localhost` refers to that caller, not automatically to HarnessRouter.
The default Docker command publishes port 3000 only on the host's loopback interface. Keep that
default for same-machine development. For remote callers, deliberately make the instance reachable
through a trusted network or reverse proxy and use HTTPS; see [Putting it on a public URL](#putting-it-on-a-public-url).

Before wiring in a product, connect a provider and run one task in the Console with the harness and
model you intend to call. That verifies the execution path before adding network and backend-auth
variables. It is a setup check, not a technical prerequisite for the API.

### Create a key on this CE instance for your backend

1. Sign in to the Console of the CE instance your product will call, then open **API Keys** in the rail ([default local address](http://localhost:3000/keys)).
2. Confirm the workspace containing the harness at the top of the rail, then name the key and select **Create**.
3. Copy the secret shown once. Store it in your product backend's secret store or environment. The examples call this variable `HARNESSROUTER_API_KEY`.

The key is scoped to the selected workspace and can be rotated or revoked on the same page.
A key made in a workspace other than the Default Workspace reaches that workspace and nothing else:
a harness, a task, a file or a response of another workspace is answered `404`, the same as an id
that does not exist, and such a key makes new keys for its own workspace only. A key made in the
Default Workspace, and an organization key (the **Reach** choice when you create a key), reach every
workspace of the organization. A built-in base (`codex`, `claude-code`, ...) runs with any key.
It is created in this self-hosted instance and authenticates requests to that CE deployment. It is
neither a Cloud key, your Console password, nor the model-provider key configured
in **Integrations**. Never put it in browser-side code or commit it to Git.

### Install a package on a harness

A package is a folder in the [Agent Plugins](https://agent-plugins.org) format: `plugin.json` at its
root, tools in `mcp.json`, Skills under `skills/`. Installing one gives a harness all of it at once,
and the harness records it as a named, versioned package it can export again. Starter kits built from
the kit release that carries packages ship their Skills this way, so a kit launched from such
an image shows the kit as an installed package; a kit launched earlier keeps its Skills as its own.
(A package is not a plugin in the sense of the [Plugins](#plugins) page: a plugin is a service the
workspace connects once; a package is files a harness carries.)

In the Console, open the harness, find **Packages**, and choose **Install from folder**. Over the API,
`plugins` is a field of the harness record. The simplest case is a new harness created with the
package in it:

```bash
curl -s -X POST "$HARNESSROUTER_BASE_URL/v1/harnesses" \
  -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
  -d '{"name":"Contract Review Agent","base":"claude-code",
       "plugins":[{"files":[
         {"path":"plugin.json","content":"{\"$schema\":\"https://agent-plugins.org/schemas/1.0.0/plugin.schema.json\",\"name\":\"contract-review\"}"},
         {"path":"skills/risk-checklist/SKILL.md","content":"---\nname: risk-checklist\ndescription: Turn an agreement into a risk checklist.\n---\n..."}
       ]}]}'
```

To add a plugin to a harness that already exists, remember that `PUT /v1/harnesses/{id}` replaces
the whole mutable configuration: any field you leave out is cleared, and an omitted `mcp_servers`
also removes the hosted tools behind it. Read the harness first, then send back its current
`system_prompt`, `default_model`, `mcp_servers`, `skills`, `disabled_tools`, `additional_headers`,
`max_step`, `timeout_seconds` and `reasoning_effort` (the write body uses these snake_case names; the record you read
uses camelCase) with the new package appended to `plugins`. Installed plugins round-trip as
`{name, enabled, blob}`, so send those back unchanged and add the new one beside them. The read
answers an `ETag`: send it back as `If-Match` on the PUT, and if the harness changed since your read
(an edit in the console, another script) the PUT is refused with `412` `precondition_failed` and
nothing is written, so read it again and redo the change instead of overwriting theirs. A harness's
`source` (where it came from, as its create said, for example the demo run the console's Start saved
it from) is not part of that configuration: it is kept as created, whatever a PUT sends.

The record you read back carries what the server derived from the package (`manifest`,
`mcpServers`, `skills`, and `skipped` for anything it could not load) and a `blob` handle that
round-trips on the next PUT. Everything set aside across the harness's packages is also listed
once under `notLoaded`, with the path and the reason, so a client sees it where the console shows
"not loaded": a Skill whose `description` runs past the Agent Skills cap of 1,024 characters is
the usual one, and a run on such a harness goes ahead without that Skill. A `plugin.json` must
name its schema, `"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"`.
A Skill that expects environment variables gets them from the harness's `env` field (a name to a
literal, a `vault:<ref>`, or `$headers.X-Name` for a declared request header); every task's shell
and tools start with them. The harness's own `mcpServers` and `skills` stay exactly what you wrote
there; a plugin's components are listed on the plugin. Names must not collide across the harness and
its enabled plugins. A package that declares a process (a `stdio` server) installs on every base: the
runner writes one launcher per server and each agent's own MCP client runs it (pi's adapter and dsh's
client included). A remote server reaches each client in its own spelling, and a client without an SSE
transport of its own (codex, dsh, goose) still takes an SSE server: the runner hands it a stdio bridge
that speaks SSE to the remote end, so every transport installs on every base. `GET /v1/harnesses/{id}/plugin` exports the harness's own tools and Skills as a
package, credentials omitted. The full contract is the
[Plugins chapter](https://unifiedharnessprotocol.org/spec/2026-09-12/plugins) of the protocol.

### Run a task

This example assumes `HARNESSROUTER_API_KEY` is already set. Choose an installed harness and a
model served by your connected provider. For a custom harness, use its **Harness ID** as
`metadata.harness_id`.

Set the base URL to the CE instance as seen by your backend. Creating a task requires **POST**. The
command below supplies a request body, so curl uses POST; opening the endpoint in a browser's
address bar sends GET and does not run a task.

```bash
export HARNESSROUTER_BASE_URL=http://localhost:3000/api/harness

curl --fail-with-body -sS "$HARNESSROUTER_BASE_URL/v1/responses" \
  -H "Authorization: Bearer ${HARNESSROUTER_API_KEY:?}" \
  -H 'content-type: application/json' \
  -d '{"input":"Reply with exactly this and nothing else: it works.",
       "metadata":{"harness_id":"codex"},
       "model":"gpt-5.4-mini",
       "stream":false}'
```

```json
{"id":"resp_284e450bc2be4de8bea94c4af6030292","object":"response","created_at":1786822334,
 "status":"completed","error":null,"incomplete_details":null,"previous_response_id":null,
 "model":"gpt-5.4-mini",
 "output":[{"id":"msg_3d71e018c6584abbb063ee16d9a36e75","type":"message","status":"completed",
            "role":"assistant",
            "content":[{"type":"output_text","text":"it works.","annotations":[]}]}],
 "store":true,
 "usage":{"input_tokens":10878,"output_tokens":34,"total_tokens":10912},
 "metadata":{"session_id":"hsessa79756fab07a4bf58fa072be24d5ce59"}}
```

The task and its transcript appear in the key's workspace in the same Console. API calls
authenticate with the key alone: your backend does not need to log in with a password or maintain
a Console session cookie. Your application's own user authentication and authorization remain
your responsibility.

**Long tasks.** A request with `"stream": false` holds its connection until the task ends, for at
most about an hour (3,700 s, the console proxy's limit), while a task's own limit is two hours by default.
A task you would rather not hold a connection for takes `"background": true`: the response comes
back at once with the task's id and `status: in_progress`, and `GET /v1/responses/{id}` reports
it until it ends. Attached files land in the task's working directory under the name you give;
a relative path in `filename` (`inputs/report.pdf`) puts the file in that folder.

**One task at a time in a session.** A request for a session that is still running a task answers **409** with
`code: "session_busy"`, however it names the session (`previous_response_id` or `metadata.session_id`) and
whether or not it streams. Nothing of it is kept: no response, no change to the session, and its
`Idempotency-Key` is free. Wait until the running task has ended (`GET /v1/responses/{id}`), then send the same
request again, with the same key if it had one. No wait is suggested in the answer, since the server does not know
how long a task will take; when you poll, leave a few seconds between tries. Different sessions do not wait for
each other, and a branch (`branch: true`) starts a session of its own.

- A request sent again with the `Idempotency-Key` of the task that is running is that task, not a second one: it
  is answered with that task's response.
- `POST /v1/responses/{id}/cancel` targets that response only. A new request can wait up to
  10 seconds for the cancelled task to close its browser and save its files. If the session
  remains busy, the request gets **409**. Retry after the task releases the session.
- A task that waits for a free slot on a busy server holds its session too. Cancel it, or close the connection of a
  request that streams or waits for the whole answer, and it is never started. A task that already runs goes on
  without its client, and so does one sent with `background: true`.
- An answer to a task's question that meets a busy session leaves the question open.
- **503** `server_error` with a `Retry-After` header means the server could not tell whether the session is free: its
  control store or the runner did not answer. Nothing was started or kept; send the same request again after that many
  seconds.
- After a crash the session stays busy for `HR_LEASE_FRESH_S` seconds. The next request then asks the runner about the
  interrupted task: over, and the session is free; still working, **409**; no answer, **503**.

**How much the model thinks.** A task can say it, with the Responses API's own field:

```bash
curl -sS "$HR/api/harness/v1/responses" -H "authorization: Bearer $KEY" -H 'content-type: application/json' \
  -d '{"input": "...", "metadata": {"harness_id": "hrn_..."}, "reasoning": {"effort": "low"}}'
```

The levels are `none`, `minimal`, `low`, `medium`, `high` and `xhigh`. A harness can keep a default
for its tasks (`reasoning_effort` on the harness, the Thinking control on its settings page) and a
task's own level wins. Models do not all have the same levels: `GET /v1/bases` lists, per base and
model, the ones each has (`models[].reasoning`), and a model asked for a level it lacks gets the
nearest one it has. A model that cannot be turned off gets its lowest level for `none`; a task
that asked for some thinking is never given none. The response says what happened:

```json
"reasoning": {"effort": "minimal", "applied": "low"},
"usage": {"output_tokens": 262, "output_tokens_details": {"reasoning_tokens": 248}}
```

`applied` is `"default"` when nothing could be set: the model has no measured level on the
connection that served it, or the provider refused the level, in which case the call was made
again without it rather than failed. `reasoning_tokens` is the provider's own count and is absent
where the provider gives none. A task and a harness that set no level send what they sent before
levels existed. Which setting moves which model on which provider was measured, not assumed; the
table and the method are in [support-matrix-notes.md](support-matrix-notes.md), "How much a model
thinks".

<details>
<summary>The rest of the surface</summary>

All paths below are relative to the API base above and use the same Bearer key.

| Action | API operation |
|---|---|
| Discover harnesses and models | `GET /v1/harnesses`, `GET /v1/models` |
| Start a task or continue a session | `POST /v1/responses`; set `previous_response_id` to continue a previous turn |
| Check a response | `GET /v1/responses/{response_id}` |
| Stream progress | Set `"stream": true` on the response request for server-sent events |
| Read session history | `GET /v1/sessions/{session_id}/turns` |
| Upload inputs or retrieve outputs | `POST /v1/files`; `GET /v1/sessions/{session_id}/files` |
| Read or change one workspace file between turns | `GET`, `PUT` or `DELETE /v1/sessions/{session_id}/files/{path}` (`PUT` takes `{"content": "..."}` or `{"content_b64": "..."}`; `DELETE` removes a folder with everything in it); `POST /v1/sessions/{session_id}/files/{path}:mkdir` makes a folder and its parents (`created: false` when it was already there); `POST /v1/sessions/{session_id}/files/{path}:move` with `{"to": "<path>"}` renames a file or folder and never overwrites (409 `file_exists`). The next turn sees each change. All but `GET` answer 409 `session_busy` while a turn runs, and every one refuses a path that leaves the workspace; `DELETE`, `:mkdir` and `:move` also refuse the agent's own files (`.git`, `.harness`, a base's skills and memory) A path with any segment that starts with a dot is refused on all of these, and so is a link that lands on one: those hold the runner's and the agent's own state. |
| Cancel work | `POST /v1/responses/{response_id}/cancel`: that response only, never a later one of its session |
| Delete | `DELETE /v1/sessions/{session_id}`, `DELETE /v1/responses/{response_id}`, `DELETE /v1/harnesses/{harness_id}`, `DELETE /v1/files/{file_id}`, `DELETE /v1/mcp-secrets/{ref}`; what each removes and when is in [What a delete removes, and when](#what-a-delete-removes-and-when) |
| Describe the API | `GET /v1/openapi.json`, the surface above as an OpenAPI document, readable without a login |
| Inspect execution | `GET /v1/sessions/{session_id}/turns` for the turns; `GET /v1/traces/{session_id}/all` for the stored event stream of the harness as newline-delimited JSON, one event per line (`content-type: application/x-ndjson`; assistant, tool and result events as the CLI emitted them); `/v1/traces/{session_id}/events?chunk=N` reads one stored chunk. Provider-call spans (the model requests behind a turn) are part of the hosted service's observability, not of this edition |

For file attachment and download formats, see the [UHP specification](https://unifiedharnessprotocol.org/spec).

</details>

### Add a skill from a git repository

A skill can name a public git repository instead of carrying its files. When the harness is saved,
the instance clones the ref you name (the default branch when you name none) and stores the folder
at `path` (the repository root when you name none) as the skill's files, with the commit the ref
resolved to:

```bash
curl -sS -X POST "$HARNESSROUTER_BASE_URL/v1/harnesses" \
  -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
  -d '{"name":"with-a-git-skill","base":"claude-code",
       "skills":[{"name":"brand","source":{"url":"https://github.com/your-org/your-skills","ref":"main","path":"skills/brand"}}]}'
```

The folder must have a `SKILL.md` at its root. Links in the repository are skipped, never followed. A
file over 2 MB or a folder over 16 MB is refused (`HR_SKILL_FETCH_FILE_MAX`, `HR_SKILL_FETCH_TOTAL_MAX`).

- **Fetched when you save, not kept in sync.** A turn uses the stored files and never fetches. To take
  a newer commit, save the skill again with only its `source`: a save that carries the skill's files,
  as a read-modify-write of the harness does, keeps them as they are.
- **Public repositories only.** The address is `https://` or `http://`, with no credential in it,
  because the skill's `source` comes back on every read of the harness.
- **Same network rule as an environment's git import.** On a self-hosted box, the operator's own
  private network is allowed.

### Give two harnesses the same web search

Parallel's MCP server at `https://mcp.parallel.ai/mcp` answers web searches without a separate search
key, so a Codex harness and a Claude Code harness can use one provider while each keeps the model
connection you already configured. It is opt-in per harness: a harness without the entry doesn't get
these tools. Some bases have a web search of their own as well (Codex does), so the prompt below names
the server's tool.

Attach it to each harness as a remote MCP server, with a `User-Agent` header naming this instance:

```bash
SEARCH='[{"name":"parallel","url":"https://mcp.parallel.ai/mcp","headers":{"User-Agent":"HarnessRouter/1"}}]'

curl -sS -X POST "$HARNESSROUTER_BASE_URL/v1/harnesses" \
  -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
  -d "{\"name\":\"search-codex\",\"base\":\"codex\",\"mcp_servers\":$SEARCH}"

curl -sS -X POST "$HARNESSROUTER_BASE_URL/v1/harnesses" \
  -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
  -d "{\"name\":\"search-claude\",\"base\":\"claude-code\",\"mcp_servers\":$SEARCH}"
```

Both answers carry the new harness's `id`, which a task names in `metadata.harness_id`. For a harness
you already saved, send the same entry with `PUT /v1/harnesses/{id}`; that call replaces the whole
configuration, so read the harness and send back everything else it carries
([Install a package on a harness](#install-a-package-on-a-harness) has the details). Each harness
runs its base's default model unless `default_model` names one your provider serves.

Set `CODEX_HARNESS` and `CLAUDE_HARNESS` to the two ids, then send the same question through each:

```bash
for HID in "$CODEX_HARNESS" "$CLAUDE_HARNESS"; do
  curl -sS "$HARNESSROUTER_BASE_URL/v1/responses" \
    -H "Authorization: Bearer $HARNESSROUTER_API_KEY" -H "Content-Type: application/json" \
    -d "{\"input\":\"Use the web search tool from the parallel MCP server, not a built-in web search or curl, to find a public page about the Parker Solar Probe, and reply with the page's URL and a short excerpt from it.\",
         \"metadata\":{\"harness_id\":\"$HID\"},\"stream\":false}"
done
```

Each answer should carry a public `https://` page and an excerpt from it; both came through the same
provider, so the answers are comparable. Each harness's MCP configuration carries the entry's
headers as written, so its requests to `mcp.parallel.ai` say `User-Agent: HarnessRouter/1`, and a
proxy or the provider's own request log can tell them apart.

<a id="console-session-auth"></a>

<details>
<summary>Optional: use a Console session for local debugging</summary>

The Console uses a session cookie. You can also use that session from a local terminal when
debugging. This is also supported by self-hosted CE; it is not a Cloud-only flow. The cookie can
authenticate task requests to `POST /v1/responses` as well as the model-list request below.
It is not required for API-key authentication or recommended as your product's backend credential.

```bash
curl --fail-with-body -sS -c hr.cookies http://localhost:3000/api/selfhost/login \
  -H 'content-type: application/json' \
  -d '{"username":"harnessrouter","password":"<your-password>"}'

curl --fail-with-body -sS -b hr.cookies http://localhost:3000/api/harness/v1/models
```

Use your current Console credentials, not the initial defaults if you changed them. Treat
`hr.cookies` as a secret, do not commit it, and remove it when finished. Keep authentication enabled;
you do not need `HR_AUTH_DISABLED=1` to integrate your backend.

</details>

## Running on a cloud VM

An agent runs real shell commands, and every process on a cloud VM can reach the provider's metadata address, `169.254.169.254`, by default. If the VM has an instance role or a managed identity, an agent or anything that reaches it, such as a prompt injection or a package an agent's install downloads, can ask that address for the role's credentials. Nothing inside the container can stop this, so block it on the host:

```bash
sudo iptables -I DOCKER-USER -d 169.254.169.254 -j DROP
```

Make the rule permanent the way your distribution does (for example `netfilter-persistent save`), and don't give the VM a role it doesn't need. Bedrock or Vertex through an instance role also goes over this path: with the block in place, give the connection its own credential instead, which the relay holds for the turn.

## Hard links on the host

Each session runs under its own user, and that is what keeps one session out of another's files. The host's kernel decides whether a user may make a hard link to a file it doesn't own. When it allows that, the separation is weaker than it should be. Set `fs.protected_hardlinks` to 1 on the host:

```bash
sudo sysctl -w fs.protected_hardlinks=1
echo 'fs.protected_hardlinks = 1' | sudo tee /etc/sysctl.d/90-protected-hardlinks.conf
```

The first line changes it now; the file in `/etc/sysctl.d` keeps it after a reboot. Most distributions that use systemd already set it to 1. The container checks at start and prints a warning when it is 0.

A checkpoint reads a session's folder as that session, so a file the session can't read is left out of it, and the runner's log names it. If the log names a file you know is the user's own, check that it has a single name (`stat -c %h` prints 1) and is inside that session's workspace, then give it to the session's user with `chown`; the next checkpoint takes it.

## Putting it on a public URL

The console can create harnesses, read every task transcript, and run an agent with your
provider key.

> [!WARNING]
> **Set your own password before anyone else can reach the instance.** A fresh instance makes a
> random one at its first start, and the log says where to read it. `HR_AUTH_DISABLED=1` switches
> sign-in off.
> With sign-in off, anyone who can reach this port has full control: they can run tasks and place voice
> calls on your keys. The console then answers at `localhost`, at an IP address, and at the names you
> list in `HR_CONSOLE_HOSTS` (comma separated), for example behind a proxy. A task
> that calls the console inside the container needs an API key; one that can reach it from outside, at a
> published address or through your proxy, has the same control as anyone there.

For TLS, keep the console on loopback and put a terminating proxy in front. With Caddy that is
one file and a real certificate, automatically:

```caddyfile
console.example.com {
    encode zstd gzip
    reverse_proxy 127.0.0.1:3000 {
        flush_interval -1      # agent turns stream for minutes; never buffer them
    }
}
```

The `flush_interval -1` matters: without it a proxy buffers the event stream and the console
looks frozen until the turn ends.

Any other proxy has to pass on `Host` and `X-Forwarded-Proto`, and WebSockets for voice calls. Caddy does all of it by
itself. With nginx, the `map` goes in the `http` block and the rest in the console's `server` block:

```nginx
map $http_upgrade $connection_upgrade { default upgrade; '' ''; }

location / {
    proxy_pass http://127.0.0.1:3000;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_buffering off;             # agent turns stream for minutes
    proxy_request_buffering off;
    proxy_read_timeout 3700s;        # a turn may run for an hour
    client_max_body_size 0;          # uploads can be large
}
```

A harness connected to Telegram, Slack or WhatsApp (its **Publish** tab) hears from those apps at
`/api/harness/v1/tag/hooks/…` on this address, so they need to reach it from the internet. That
prefix is the one path the sign-in gate leaves open to callers without a session: each request is
checked against its app's secret or signature over the exact body before anything runs. If your
proxy filters paths, let that prefix through, and do not rewrite request bodies.

Pin the tag, and do not run `0.1.x` or `0.2.0`: they have no sign-in gate at all, so an instance
running them is open to anyone who can reach the port. `0.3.0` is the first release with one.

<details>
<summary>Why changing the password restarts the console</summary>

Changing it from **Profile** signs out every other browser and restarts the console. That restart
is what makes "signed out everywhere" true rather than merely displayed: the gate reads its
signing key once at start-up and cannot be told about a change in place. A task that is mid-turn
runs straight through it.

</details>

## Moving to the hosted service

Self-host for control, or use **HarnessRouter Cloud** for managed deployment, maintenance, and
scaling. Cloud runs tasks in serverless, isolated sandboxes through the same public API contract
as Community Edition.

When a custom harness is working the way you want, save any pending changes in its **Settings**
and select **Upload to Cloud**.
Connect a destination with an API key created inside the target Cloud workspace. Built-in harnesses
cannot be uploaded directly; create a custom harness first.

The upload copies the harness configuration, including its skills and MCP configuration. It does
not transfer provider keys, sessions, generated files, or the local workspace. Configure the
required model providers in the destination separately.

Update your application's base URL, authentication, and harness ID to use the destination.
The shared API contract does not mean that local credentials or endpoint URLs work unchanged in
Cloud. See the [Cloud authentication](https://harnessrouter.ai/docs/authentication) and
[base URL](https://harnessrouter.ai/docs/base-url) guides.

This is a manual, one-way upload. Later uploads replace the same hosted copy in that destination,
so they can overwrite changes made in Cloud. Cloud edits are not pulled back into the local copy.

Destination API keys are stored encrypted on your local instance for repeat uploads. If you set
`HR_SECRET_KEY`, keep the same value across restarts and upgrades. You can remove a saved destination when it is no longer needed. See
[restarts, upgrades, and backups](#restarts-upgrades-and-backups) before changing container settings.

## Architecture

```
┌─ HarnessRouter container ─────────────────────────────────┐
│  Console :3000   ← only published port                    │
│       │ same-origin proxy                                 │
│       ▼                                                   │
│  Gateway :8080   Responses API + harness lifecycle        │
│       │ loopback                                          │
│       ▼                                                   │
│  Runner  :8081   runs harnesses in session workspaces     │
│                                                           │
│  /data volume   database · files · secrets · workspaces   │
└───────────────────────────────────────────────────────────┘
```

The gateway and the runner listen on loopback inside the container and are not publishable; the
console's port is the way in, which is why the login gate ships inside the image rather than in
whatever proxy happens to sit in front.

Sessions have separate workspace directories, conversation state, and checkpoints. Agent
processes run as per-session operating-system users inside the shared container; this is not
a separate sandbox or container per session. Turn concurrency defaults to the machine's core
count. This box cannot scale sandboxes on demand the way the hosted deployment does, so the
limit is what it can actually run.

Storage sits behind a small adapter interface for records, files, and secrets. This repo ships the
local implementations; the hosted deployment supplies its own against the same interface. That
seam is why this is genuinely the same codebase rather than a fork that drifts.

## Resources

- **[Documentation and Cloud](https://harnessrouter.ai)**: hosted service, guides, and pricing.
- **[Unified Harness Protocol](https://unifiedharnessprotocol.org)**: the open standard this repository implements.
- **[Starter Kit](https://github.com/HarnessRouter/starter-kit)**: runnable example applications built on Community Edition.
- **[Discord](https://discord.gg/nPcbwqVPb2)**: community for questions, integrations, and proposals.
- **[Contributing](../CONTRIBUTING.md)** and **[Security](../SECURITY.md)**: how to propose changes and report vulnerabilities.

## License

Apache-2.0, see [LICENSE](../LICENSE). Third-party notices are in [NOTICE](../NOTICE).

The agent CLIs are **not** redistributed here; they are installed on first run under their own
licenses. Review them before enabling a backend.


### Realtime Harness

The Realtime Harness talks: a person calls a setup from its page and speaks with it, or types. It is
installed and on by default. Add an Azure OpenAI key (for `gpt-realtime-2.1` and `gpt-live-1.2`) or a
Google AI Studio key (for `gemini-3.8-live`) under **Integrations**, and those models can be chosen. It is
not a coding agent: its tools are the harness's MCP servers' and `run_command`, one shell command in
the task's sandbox with no network (offered where the runner's sandbox and its network filter are on). See
[Realtime Harness setup and verification](realtime.md) for connections, installation, sessions
and what is not measured yet.

### Browser Use

Add `browser-use` to `HR_BACKENDS` and enable the session browser for the harness.
Choose an explicit model on a custom OpenAI-format Chat Completions connection
that supports tool calls. Browser Use has no default model while qualification
is in progress. The installer puts Browser Use 1.0.12 in its own Python environment.

Through the gateway, the agent can navigate, check the URL, take a page snapshot,
extract text, click, fill fields, press keys and scroll. You can disable these actions
individually. It can also write a CSV in the workspace with `write_csv`.
It cannot run Python against the browser. The browser closes at the end of
each turn. A follow-up can use earlier observations, but it must reopen the
page to check its current contents.

A setup can also use Streamable HTTP MCP tools through the runner relay. Each
appears as `mcp__server__tool`. Stdio and legacy SSE servers are not supported
by this driver. The `write_text` tool creates a new, small `.txt` file in the
workspace root and cannot replace an existing file.

Only install skills you trust. The driver reads the current bundle's SKILL.md.
On a sandboxed runner with network confinement it can run an installed Python
script by ID with `run_skill`. The script runs in the session workspace with
standard-library Python and can change workspace files. It cannot take a
model-supplied command or script body. Disable `run_skill` to withhold execution.

### TradingAgents

Add `tradingagents` to `HR_BACKENDS`. Choose an OpenAI, OpenRouter, Vercel AI
Gateway or custom OpenAI-format connection and a model that supports tool
calling over Chat Completions. The first start verifies the TradingAgents v1.0.4
source archive and builds the driver with the locked npm dependencies. The
upstream Apache-2.0 licence stays with the driver.

Without a Tauric key, you can use the calculator and write reports from
figures and sources you supply. Yahoo provides quotes and daily price history,
and Polymarket provides prediction markets. To retrieve filings and financial
statements with the built-in data tools, set `TAURIC_API_KEY` through a secret
reference in the harness environment. The model connection is separate. The
driver offers a specialist only when its required data tools are available.

Some models answer inline. To save a file, try "Use `write_file` to
save a report with dated sources as `alphabet.md` in the task workspace."
Compare a second company in the same task. The report is for research and
is not investment advice.

### ViMax

Add `vimax` to `HR_BACKENDS` to install ViMax, an agent that plans a short film from an idea or a
script and renders it. It is opt-in (656 MB in a venv of its own) and still qualifying. Its pictures
and clips come from the media server, which a new ViMax harness is given when it is made, so a film
spends from the session's media budget. See [ViMax setup and verification](vimax.md) for
connections, installation, the limits on spending, tools and what is not measured yet.

### DeepTutor

Add `deeptutor` to `HR_BACKENDS` to install [DeepTutor](https://github.com/HKUDS/DeepTutor) (Apache-2.0), a tutoring and
study agent: it explains a topic, writes study notes and practice quizzes, checks answers and keeps track of what was
learned. It is opt-in and gets an environment of its own.

- **What it brings.** DeepTutor's tutor with its question bank, spaced review and memory, next to the harness's own files,
  shell, skills and MCP servers. DeepTutor's own app isn't part of it: no knowledge bases, books or video lessons.
- **What it remembers** stays with the task for its next messages. A new task starts without it.
- **Questions.** It can stop and ask the person one, as other harnesses can, unless questions are switched off.
- **The web.** It searches with DuckDuckGo, and web pages are fetched only from public addresses. Commands it runs have no
  network.

### Dassi

Add `dassi` to `HR_BACKENDS` to install [Dassi](https://dassi.ai), an agent that works in a real web browser: it opens
pages, reads them, fills in forms and can hand back files it made. It is opt-in, because it brings a Chromium of its own.

- **Licence.** Dassi's standalone build is © Omnify Labs, free to use for any purpose and not open source. The HarnessRouter
  image doesn't contain it: your instance downloads it from Omnify Labs' release page, by version and checksum.
- **What it reaches.** Public web addresses. The browser can't open addresses on your own network, on this machine or a cloud's
  metadata service, whatever a page or the agent asks for.
- **Each task has a browser of its own.** What websites store there, a sign-in included, stays with the task for its next
  messages. Dassi itself starts new with every message; the conversation is handed to it again.
- **The agent can use every sign-in in its browser.** Sign in only where you'd let it act for you. A web page is written by
  somebody else and can try to talk the agent into sending on what it knows, as it can with any agent that reads the web.
- **What the browser may not open:** files on the machine, Chromium's own pages and other extensions. It has no printing,
  password store, camera, microphone or screen capture. Files the agent makes are handed over as the task's files; a
  website's own download isn't kept. Uploads use files the page makes.
- **A browser step that doesn't finish** within five minutes is ended, and the agent goes on in a new browser, once a message.
- **Memory.** A task needs about 1.6 GB while it works. With less, it ends with a sentence that says so.
- **Chromium's own sandbox** needs rights that a container usually doesn't have. Where it can't start, the browser runs
  without it, as the task's own user, and the log says so with the reason at every message.
- **What it runs without.** Dassi's standalone build takes no MCP servers and no skills, and has no shell. If its agent has
  memory, connected apps or tools of its own, the first reply of a conversation says which ones it can't use.
- **Switching tools off** is an instruction to the agent, not a lock: its scripts can call every tool Dassi has.
- **Every task needs a user of its own**, which is how this image runs. Started another way, without `HR_SESSION_UIDS=1`, a Dassi
  task ends with a sentence that says so.

### Z Code

Add `zcode` to `HR_BACKENDS` to install Z Code (`zai-org/ZCode`, Apache-2.0). It is opt-in for two
reasons worth knowing before you enable it. Upstream publishes no Linux release asset and nothing
usable on npm: the agent ships inside the Linux **desktop** package, so the installer downloads a
digest-pinned `.deb` (Z Code 4.2.0, whose CLI reports itself as 0.18.4) from the vendor's own
updater CDN (`cdn-zcode.z.ai`, not GitHub, and that CDN runs ahead of the newest GitHub tag) and
unpacks only the CLI subtree out of it — about 137 MB kept from a 212 MB download, with none of the
Electron runtime and none of the desktop libraries. Nothing in the package is executed while it is
installed.

It runs on the image's Node. The model is routed through the runner's loopback relay by a file the
runner writes per turn (`$HOME/.zcode/v2/provider_config.json`): this CLI has no `--model` flag and
no base-url or key environment variable, so that file is both the endpoint and the model. Anthropic
connections take its Messages wire, every other connection its chat/completions wire. Its own
session store keeps continuity across turns, a model switched mid-conversation keeps the whole
conversation (the relay asks the provider for the new model), and the workspace's `AGENTS.md` is
read on every turn. The CLI's own bundled plugins are switched off on every turn: a task gets the
tools and skills you configure, not extra ones of the vendor's.

It offers the same chat/completions model list as the other bases of that shape, with
`claude-sonnet-5.5` as its default. At start the CLI also asks `zcode.z.ai` for its client configuration (the app
version and the platform; no prompt, key or workspace content); a turn runs whether or not that
answers (measured with no network at all). What was measured on it, and what was not, is listed in
[support-matrix-notes.md](support-matrix-notes.md) under "0.44.0: Z Code and JiuwenSwarm, the release matrix" and
"Z Code qualification".
