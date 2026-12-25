# Usage summary receiver

The service behind `usage.harnessrouter.ai`. It takes the daily summary a self-hosted install sends when usage data
is on, checks it against the Gateway's own field list, and passes it on to a PostHog project in the EU. What a
summary holds, and how to turn it off, is in [docs/usage-data.md](../docs/usage-data.md).

It writes no sender's address anywhere, keeps no copy of a summary, and answers with a status and nothing else. A
summary with anything that is not in the list is refused whole.

- Run the tests: `python -m pytest usage-receiver/tests -q`
- It needs one setting, `HR_USAGE_POSTHOG_KEY`, given as a secret. No install has it.
- Deploy it before a Gateway release that adds a field, a model, a harness or a provider. A name in
  `gateway/usage_names.json` is never removed, because older installs still send it.
- `requirements.txt` holds every package with its hashes. Change `requirements.in`, then run
  `uv pip compile requirements.in --generate-hashes --python-version 3.12 --universal --no-header -o requirements.txt`.
- It takes a sender's address from the last entry of `x-forwarded-for`, so exactly one ingress of ours stands in
  front of it. Before it goes live, send a request with a made-up `x-forwarded-for` and see that it doesn't count.
- Turn off request logging in whatever runs in front of it, too. Before it goes live, send a summary from a known
  address and look for that address in every log on the way.
