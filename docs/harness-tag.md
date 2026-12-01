# Harness Tag: a harness in Telegram, Slack and WhatsApp

Harness Tag gives a harness its own identity in a chat app. You connect a bot to a harness, decide which people and
groups it serves, and from then on anyone you let in can @-mention it (or write to it directly) and the harness does
the job it was built for, in the chat:

- it acknowledges within seconds (a 👀 reaction, which you can change or turn off),
- keeps one progress message up to date while it works, with a **Stop** button,
- posts the answer, and deletes the progress message once the answer is in.

Every turn runs as the harness, with the tools and connections you gave it. The people in a chat are the harness's
users: they are never members of your organization and never get its access.

| | Telegram | Slack | WhatsApp |
|---|---|---|---|
| What you connect | A bot from @BotFather | Your own Slack app, made from a manifest we give you | Your own Meta app and WhatsApp Business number |
| Direct messages | Yes | Yes | Yes (approved people only) |
| Groups / channels | Yes, once you approve each group | Yes, once you approve each channel | No |
| Progress message | Edited in place | Edited in place | No (WhatsApp can't edit): "typing…", then one "Still working on it…" with a Stop button for a long task |

## How it behaves

- **One conversation per chat.** A direct message, a Telegram group and a Slack channel are each one persistent
  session for the harness. Each turn gives the harness only the messages since its last turn; who it is and how to
  read the chat is said on the first turn only, and its safety line again every 25 turns.
- **Slack threads branch.** A thread under a channel message is its own conversation, branched from the channel's
  conversation at the point where the thread's root was answered. What is said in the thread stays in the thread,
  unless someone also sends it to the channel.
- **Who may use it.** In direct messages, a stranger gets a pairing code that you approve in the console; or you add
  people ahead by Telegram ID or @username, Slack member ID or email, or WhatsApp phone number. A group or channel the
  bot is added to waits until you approve it. You can block a person or a group at any time.
- **Mentions.** In a group the bot answers when it is mentioned or replied to; in a direct message, every message.
- **Busy.** A message that comes while the harness is working on the same conversation gets ✍ and is answered by the
  next turn. At most 2 turns run at once in one chat and 5 per bot; past that the person is asked to send again.
- **Commands.** `/new` starts a fresh conversation, `/stop` stops the work, `/reset` ends a chat's open work (on
  Slack, the words `new`, `stop` and `reset` with a mention; on WhatsApp, the word `stop`).
- **Pause and Disconnect.** Pause stops the running work and the bot reads nothing until you Resume. Disconnect removes
  the bot's webhook (Telegram) or the number's callback (WhatsApp), its stored secrets, and every record Harness Tag
  kept for it: the people and groups, the chats' messages and the conversations. A Slack app can't remove itself:
  remove it from your workspace in Slack.
- **What is kept.** The messages a bot sees in the chats you let it into are kept 14 days, as the context a new
  conversation starts from, then swept. They live in the instance's own database on its data volume
  (`/data/control.db`), beside the rest of its state.

## Before you connect anything

Chat apps deliver messages to your instance over the internet, so the instance needs a public **https** address.

1. Put the instance on a public URL with TLS (see [Putting it on a public URL](self-hosting-guide.md#putting-it-on-a-public-url)).
2. Set `HARNESS_PUBLIC_BASE_URL` to the address the gateway is reached on from outside. Behind the console (the
   default image), that is the console's address followed by `/api/harness`:

   ```bash
   HARNESS_PUBLIC_BASE_URL=https://harness.example.com/api/harness
   ```

   Every webhook URL is built from it and nothing else: never from the address a request came in on. With it unset,
   or not `https`, connecting a chat app is refused with a message that says so.
3. Keep `HR_SECRET_KEY` (the image makes one at first start). Bot tokens and signing secrets are stored encrypted
   under it, in the same secret store as your provider keys, and never shown again. An instance that cannot encrypt
   refuses to connect a chat app.

### The webhook addresses

These are the only routes of the gateway that answer without a sign-in. Each one proves itself with its platform's
signature instead, checked over the exact bytes received before anything is read.

| Platform | Method and path (after `HARNESS_PUBLIC_BASE_URL`) | Proof |
|---|---|---|
| Telegram | `POST /v1/tag/hooks/telegram/{account}` | `X-Telegram-Bot-Api-Secret-Token`, a secret made for the bot and registered with Telegram |
| Slack | `POST /v1/tag/hooks/slack/{account}/events` | `X-Slack-Signature` and `X-Slack-Request-Timestamp` (v0 HMAC-SHA256 with the app's signing secret; a timestamp more than 5 minutes off is refused) |
| Slack | `POST /v1/tag/hooks/slack/{account}/interactivity` | the same |
| WhatsApp | `GET /v1/tag/hooks/whatsapp/{account}` | Meta's handshake: `hub.verify_token` |
| WhatsApp | `POST /v1/tag/hooks/whatsapp/{account}` | `X-Hub-Signature-256` (HMAC-SHA256 with the app's App Secret) |

`{account}` is `tacc_` and 32 hex characters, shown in the console. You don't need to type these: the console gives
you the exact URL for each connection, and for Telegram and WhatsApp the instance registers it for you.

If you put your own proxy in front, it must pass these paths through **without a sign-in**, with the **request body
byte for byte** (no re-encoding, no JSON re-serialising, no decompression changes), the **query string** (WhatsApp's
handshake), and these headers: `Content-Type`, `Content-Length`, `X-Telegram-Bot-Api-Secret-Token`,
`X-Slack-Signature`, `X-Slack-Request-Timestamp`, `X-Hub-Signature-256`. The console in the image does this for
`/api/harness/v1/tag/hooks/` and nothing else under `/api/harness`.

Each account's hooks take at most 10 requests a second, in bursts of 100; past that they answer `429` and the platform
delivers again shortly. A request body larger than 1 MiB (Telegram, Slack) or 3 MiB (WhatsApp) is refused with `413`.
An unknown account, an account with no secret yet, and a missing or wrong signature all get the same `403`, so nothing
about which bots exist can be learned from outside. The gateway itself only ever calls `api.telegram.org`,
`slack.com/api` and `graph.facebook.com`.

## Telegram

1. In Telegram, talk to **@BotFather**: `/newbot`, choose a name and a username, and copy the token
   (`123456789:AA…`).
2. For groups: `/setprivacy` → your bot → **Disable**, so the bot sees a plain @-mention in a group. (With privacy on,
   only commands and replies to the bot reach it; the console warns when it is still on.)
3. In the console, open the harness → **Publish** → **Telegram**, paste the token and connect. The instance checks the
   token with Telegram, stores it encrypted, registers the webhook with its own secret, and sets the bot's commands.
4. Add the bot to a group and approve the group in the console, or message it directly and approve the pairing code it
   replies with (or add people ahead by ID or @username).

## Slack

Each harness gets its own Slack app, made from a manifest, so it has its own name and its own bot.

1. In the console, open the harness → **Publish** → **Slack** and start. You get a manifest with this instance's event
   and interactivity URLs already in it.
2. At [api.slack.com/apps](https://api.slack.com/apps): **Create New App** → **From a manifest**, pick your workspace,
   paste the manifest, create it, then **Install to Workspace**.
3. Copy the **Bot User OAuth Token** (`xoxb-…`, under OAuth & Permissions) and the **Signing Secret** (under Basic
   Information), and paste both in the console. The token is checked with Slack before anything is stored.
4. In the app's **Event Subscriptions**, click **Retry** next to the Request URL. Slack sends a challenge signed with
   the app's signing secret; the instance answers it, and the connection goes live. (Slack doesn't check the URL when
   the app is created, and an unsigned challenge is never answered, so paste the secret first, then Retry.)
5. Invite the bot to a channel (`/invite @YourApp`) and approve the channel in the console, or DM it.

The manifest asks for these bot scopes: `app_mentions:read`, `chat:write`, `reactions:write`, `channels:history`,
`groups:history`, `im:history`, `mpim:history`, `channels:read`, `groups:read`, `im:read`, `mpim:read`, `users:read`,
`users:read.email`.

`users:read.email` is there only so you can add an approved person by their email in People: the address is looked up
once (`users.lookupByEmail`) and only the member ID and name that come back are kept, never the email. If you only add
people by member ID, the scope is never used.

## WhatsApp

WhatsApp goes through the WhatsApp Business Platform with your own Meta app and number. It answers approved people in
direct messages only.

You need, from [developers.facebook.com](https://developers.facebook.com) and Meta Business Suite:

- a Meta app with the **WhatsApp** product, and a phone number registered for the Cloud API;
- a **system user token** with `whatsapp_business_messaging` and `whatsapp_business_management`, given the WhatsApp
  Business account;
- the number's **Phone number ID** and the **WhatsApp Business account ID** (WhatsApp → API Setup);
- the app's **App Secret** (App settings → Basic).

Then:

1. In the console, open the harness → **Publish** → **WhatsApp**, say in a sentence what the number is for, confirm how
   it will be used, and start.
2. Paste the token, the two IDs and the App Secret. The instance asks Meta for the number with that token first (so
   the phone number ID is proven to belong to it), refuses a number another connection already holds, stores the
   secrets encrypted, subscribes your app to the WhatsApp Business account, and points the number's own callback at
   this instance (Meta checks it with a handshake). If Meta refuses that last step for a permission, the console shows
   the callback URL and verify token to paste in your app's **WhatsApp → Configuration**; the first signed delivery
   then makes the connection live.
3. Approve people: they message the number and get a code (at most once a day), or you add their phone number ahead.

WhatsApp's rules that shape what you see:

- **The 24-hour window.** A business can reply freely only within 24 hours of the person's last message. An answer
  that comes later is held and sent when they next write. A message older than an hour when it arrives (the instance
  was down) is kept but not started; the person is told once to send it again.
- **Replies go to the person's phone number** whenever Meta gave one, since some numbers (Meta's test numbers among
  them) refuse a reply to the user id alone.
- **Media** is named to the harness by its caption or kind; files are not opened yet.

## The console API

The console calls these through its `/api/harness` proxy, signed in as you. Only the person who connected a chat app
can change it; anyone else who reaches the harness sees it read-only. An API key can't manage chat connections.

| Method | Path | What |
|---|---|---|
| `GET` | `/v1/tag/harnesses/{harness}/accounts` | The harness's connections |
| `POST` | `/v1/tag/harnesses/{harness}/telegram` | Connect a Telegram bot: `{token, settings?}` |
| `POST` | `/v1/tag/harnesses/{harness}/slack` | Start a Slack app: answers the connection and its `manifest` |
| `POST` | `/v1/tag/accounts/{account}/slack-credentials` | `{bot_token, signing_secret}` |
| `POST` | `/v1/tag/harnesses/{harness}/whatsapp` | Start a WhatsApp number: `{use_text, attested, settings?}`; answers its `hook_url` |
| `POST` | `/v1/tag/accounts/{account}/whatsapp-credentials` | `{token, phone_number_id, waba_id, app_secret}` |
| `GET` | `/v1/tag/accounts/{account}` | One connection: live state, who waits, who is allowed (never a secret) |
| `PATCH` | `/v1/tag/accounts/{account}` | Settings: `dm_policy`, `group_policy`, `history_limit`, `ack_reaction`, `member_edits` |
| `POST` | `/v1/tag/accounts/{account}/pause`, `/resume` | Pause or resume |
| `DELETE` | `/v1/tag/accounts/{account}` | Disconnect, and erase what was kept |
| `POST` | `/v1/tag/accounts/{account}/pairing` | Approve a pairing code: `{code}` |
| `POST` | `/v1/tag/accounts/{account}/peers` | Allow or block a person or group: `{kind, external_id, state, title?}` |
