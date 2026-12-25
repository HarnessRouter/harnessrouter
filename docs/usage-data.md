# Usage data

A self-hosted install can send one summary a day to the HarnessRouter team. It holds counts, with no names
and no content. We use it to decide which harnesses, providers and models to test and fix first, and where the
Console gets in people's way.

Nothing is counted or sent until a signed-in admin has answered the notice in the Console. The first
summary leaves at least 24 hours after that, and you can turn it off at any time.

If you switched the Console's sign-in off (`HR_AUTH_DISABLED=1`), anyone who can reach the Console can answer the
notice and use the switch, including a program inside the container. Set `DO_NOT_TRACK=1` there if you want it to stay off.

## See it, or turn it off

Open the account menu in the Console and choose **Usage data**. It shows whether usage data is on, the next
summary exactly as it would be sent, and the last one that was sent.

You can also decide with an environment variable. The strongest comes first:

| Setting | What happens |
|---|---|
| `DO_NOT_TRACK=1` | Off. The notice is not shown. |
| `HR_USAGE_DATA=off` | Off. The notice is not shown. |
| `HR_USAGE_DATA=preview` | Each summary is written to the container's log, and nothing is sent. |
| The switch in the Console | On or off. |

No variable turns sending on or skips the notice. A value of `HR_USAGE_DATA` that is not in this table
counts as off, and so does a setting that can't be read.

Turning it off stops counting at once and deletes the counts and the install ID from your install.
Turning it on again makes a new ID.

## What is never collected

- Prompts, conversations, instructions, skills or their content
- Code, file names, file paths, workspace content or artifacts
- API keys, provider keys or connection strings
- Hostnames, domains, IP addresses, usernames or email addresses
- Custom model names, custom addresses, or the names and IDs of harnesses and workspaces
- Error text or stack traces

## Every field

This is the complete list. The code that builds a summary and the service that receives it both check it
against the same file, [`gateway/usage_schema.py`](../gateway/usage_schema.py), and a summary with
anything else in it is refused whole.

| Field | What it holds |
|---|---|
| `schema` | The version of this list |
| `install_id` | A random ID made when the notice is answered. It is not derived from the machine, the network or an account |
| `day` | The UTC day the counts are for |
| `version` | The released version, or `dev` |
| `os`, `arch` | `linux` or `other`; `amd64`, `arm64` or `other` |
| `deployment` | `docker`, `cloudron` or `other` |
| `tasks` | How many tasks `completed`, `failed`, were `cancelled` or ended `incomplete`. A task is one turn an agent ran |
| `api_tasks_completed` | How many completed tasks came in with an API key |
| `by_harness` | The same counts for each built-in harness |
| `by_model` | Tasks for each model in our public list. Any other model is `other` |
| `providers` | The connected providers in our list. Any other is `custom` |
| `harnesses`, `api_keys`, `workspaces` | How many there are: `0`, `1`, `2-5` or `6+` |
| `features` | Which of these a task used: `memories`, `mcp`, `skills`, `starter_kits`, `realtime` |
| `duration` | Tasks under 10 seconds, up to 1 minute, up to 10 minutes, and longer |
| `tokens` | Tasks under 10K tokens, up to 100K, up to 1M, and more |
| `page_steps` | How often people went from one Console page to another: `1`, `2-5`, `6-20` or `21+` |
| `actions` | How often each main action in the Console was used, in the same steps |
| `flows` | How often each step of five flows was reached |

The names in [`gateway/usage_names.json`](../gateway/usage_names.json) are the only harnesses, models and
providers a summary can name.

**Pages:** `start`, `studio`, `new_harness`, `harness`, `shop`, `kit`, `extensions`, `memories`, `memory`,
`providers`, `api_keys`, `settings`, `letter`, `other`.

**Actions:** `create_harness`, `duplicate_harness`, `run_task`, `stop_task`, `answer_question`, `start_kit`,
`connect_provider`, `add_plugin`, `add_tool_server`, `add_skill`, `create_memory`, `create_api_key`,
`copy_agents_guide`, `share_task`, `start_voice_call`, `upload_to_cloud`.

**Flows:**

| Flow | Steps |
|---|---|
| `first_setup` | `console_opened`, `provider_connected`, `harness_created`, `task_started`, `task_completed`. Each is counted once per install |
| `new_harness` | `page_opened`, `build_started`, `saved` |
| `starter_kit` | `kit_opened`, `start_pressed`, `set_up` |
| `connect_provider` | `form_opened`, `key_submitted`, `key_accepted` |
| `build_api` | `keys_page_opened`, `key_created`, `api_task_completed`. Each is counted once per install |

Single clicks, times of day, visit or person IDs, time spent on a page, page addresses and page text are not
collected. The Console adds up its counts in the browser's memory and hands them to your own install about
once a minute. Those requests are left out of the Gateway's access log. A proxy you run in front keeps its own log.

## How it is sent and kept

- Summaries go to `https://usage.harnessrouter.ai`, a service of ours in the EU. It does not store
  your IP address, and it sends no instructions back. Its code is in [`usage-receiver/`](../usage-receiver/).
- It passes each summary on to a PostHog project in the EU that holds nothing else. Your install never talks
  to PostHog and holds no key for it.
- Summaries are kept for 12 months and fully deleted within 3 months after that. Totals without an install ID stay.
- A summary that can't be delivered is tried three times and then dropped. Counting and sending run apart
  from tasks, so neither can slow one down or stop it.
- To have your summaries deleted earlier, copy the install ID from **Usage data** and send it to
  contact@harnessrouter.ai. Copy it before
  you turn usage data off, because that deletes it.

The numbers are estimates: an install that nobody opens in the Console never sends anything.
