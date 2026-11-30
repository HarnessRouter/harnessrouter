"""Harness Tag: a harness in a team chat as its own bot (docs/harness-tag.md).

Someone @-mentions the bot, or writes to it directly, and the harness does its job in the chat: it acknowledges,
shows its progress, posts the result and can be stopped. Telegram, Slack and WhatsApp.

  store.py              the records (accounts, bindings, people and groups, chats, messages, tasks), SQLite
  secret_store.py       where a connection's secrets are kept: the gateway's encrypted secret store
  core.py               channel-agnostic: admission, bindings, messages, tasks
  turns.py              a task's turns on the harness (POST /v1/responses, in process)
  console.py            who may, the views, the public address; routes.py the shared console routes
  hooks.py              what every public hook does first: rate, size, one refusal for everything unproven
  <channel>_bot_api.py, slack_web_api.py, whatsapp_graph_api.py   each platform, pure: parse, verify, send
  <channel>_console.py  a channel's connect routes and its public hook
  <channel>_inbound.py  a platform's updates → core
  <channel>_outbound.py core → the platform: progress, results, rate limits

Dependencies point one way: a channel module imports core and its pure adapter; core never imports a channel module.
"""
