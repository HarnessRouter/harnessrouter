# Memories

**Unified Harness Protocol, version `2026-10-19`**

An agent forgets. A session's conversation ends when the session ends ([Sessions](sessions.md)),
and a harness's instructions are written once by its owner and do not change as the agent works.
So whatever an agent learns along the way is lost: that a customer prefers email, what the team
decided last week, which procedure worked last time.

Until this version the protocol had nowhere to keep those things. A product that wanted memory
attached a memory service to one harness, through that service's own API, with that service's own
idea of whose memory it was, and with no way to say who may read what.

A **memory** is where they are kept. It is a named container of **records**: a fact, a note, a
procedure, a person or a company the others are about. Records point at one another, and those
pointers are the only graph there is: what was concluded from what, who a fact is about.

Memories are arranged in a tree, the way folders are, so one memory can hold what a whole company
knows and another, beneath it, what is known about one customer. Access is granted per memory, and
a memory's children inherit it.

People and agents stand the same before it. Both are members, both are granted access the same way,
and neither reaches what it was not granted. During a task an agent searches its memories and adds
to them with tools. A search covers a memory and everything below it and says where each answer is
kept, so the agent knows where to look next.

This chapter is the Harness Memories sub-protocol. It is optional: a server advertises it with the
`memories` capability, and a server that does not implement it is conformant at every class.

## 1. What a memory is

UHP does not define how memory is derived. Extraction, ranking, consolidation and storage belong to
the system behind the memory, the **provider**: a vendor's memory service, a graph database, a
folder of files. This chapter defines the three things a harness and a provider must agree on, and
nothing else:

```
the provider    its own store and intelligence   how memory is derived and kept
UHP Memories    this chapter                     what a memory is, who may reach
                                                 it, when a harness calls it
MCP             the tools an agent holds         how an agent calls it in a turn
```

- **The object.** A memory is a node in a tree. It holds **records**, which reference one another,
  and may have child memories.
- **The access.** A grant gives a principal privileges on a node; the node's descendants inherit it.
- **The seam.** A harness reaches memory at four moments of a session's life ([§9.1](#91-what-a-session-does)),
  and only two of them are the agent's choice.

> **Why a tree and not a fixed set of scopes?**
> Memory products each name their own levels (user, agent, run, app, team, project) and none of the
> lists agree. A level is a meaning an implementation gives to a place in a tree: the protocol
> carries the tree and the inheritance, and a server is free to say that one node is an
> organization and the one under it a customer. A node exists where access differs, and nowhere
> else: a session's memory needs no node of its own when it is read by exactly the principals that
> read its parent.

## 2. The memory object

```json
{
  "id": "hmem_7c1e4b9a2d3f4e5a8b6c7d8e9f0a1b2c",
  "object": "memory",
  "name": "Sales",
  "description": "What the sales team knows: accounts and pricing decisions.",
  "parent_id": "hmem_0a1b2c3d4e5f60718293a4b5c6d7e8f9",
  "ancestors": ["hmem_0a1b2c3d4e5f60718293a4b5c6d7e8f9"],
  "restricted": false,
  "provider": "example",
  "privileges": ["read", "write"],
  "records": { "count": 412 },
  "children": { "count": 3 },
  "createdAt": 1790560000000,
  "updatedAt": 1790570094000
}
```

| Field | Type | Written by | Meaning |
|---|---|---|---|
| `id` | string | server | Opaque to a client. A server that mints its own uses the `hmem_` prefix ([Architecture §3](architecture.md#3-object-model)); a server whose memories are a tree it already has keeps that tree's ids |
| `name` | string | client | Human-readable |
| `description` | string | client | What this memory holds, in a sentence or two. An agent reads it to decide whether to look inside ([§6.1](#61-search-finds-the-place-then-the-agent-walks)), so it is content, not decoration |
| `parent_id` | string or null | client | The containing memory; `null` on a root |
| `ancestors` | array | server | The ids from the root down to the parent, as far up as the caller may see. Placement only: reading a memory never reads an ancestor's records |
| `restricted` | boolean | client | When `true`, grants on ancestors stop here ([§3.2](#32-the-cutoff)) |
| `provider` | string | client | Which provider keeps this memory's records ([§10](#10-providers)). Set at creation, inherited from the parent when omitted; a server MAY refuse to change it |
| `privileges` | array | server | The caller's effective privileges on this node |
| `records`, `children` | object | server | Counts, for a caller deciding where to look |

| Request | What it does |
|---|---|
| `POST /v1/memories` | Create a memory: `name`, `description`, `parent_id`, `restricted`, `provider` |
| `GET /v1/memories?parent={id}` | The direct children of a memory, paginated. Without `parent`: where the caller enters the tree |
| `GET /v1/memories?granted=true` | What the caller was given: where it was let in, and where below that it may do something else |
| `GET /v1/memories/{id}` | One memory |
| `PUT /v1/memories/{id}` | Rename it, describe it, restrict it, or move it by giving a new `parent_id` |
| `DELETE /v1/memories/{id}` | Delete the memory, its records and its descendants |

A listing is one level. Without `parent` it answers where the caller enters the tree: every memory
it holds a privilege on whose parent it cannot see, so a caller granted one branch enters at that
branch. A client that wants a subtree asks level by level, or passes `ancestor={id}` for every
descendant it may read. A server MUST NOT return a memory on which the
caller has no effective privilege, and MUST NOT reveal that one exists.

Where a caller enters and what it was given are two questions. A caller that reads a memory and
writes one of its children enters at the parent, and the listing does not show the child: it is
one level. `granted=true` answers the second question in one request: every memory the caller may
read whose parent it cannot see, and every memory below those on which what it may do differs from
what it may do on the parent, each with the caller's privileges there, highest in the tree first.
It is stated in what the caller may do and never in how a server keeps access, so the answer is
the same whether the caller was let in by a grant of its own, through a group, or by a role. A
client reads from it where the caller may write without walking the tree, and an agent's tools
are built from it ([§9](#9-an-agent-and-its-memories)).

## 3. Access

### Who acts on a memory

One vocabulary names everyone who can act on a memory. It is used in two places: a grant names who
may act, and a record's `written_by` names who did.

| Kind | Who | Holds grants | Writes records |
|---|---|---|---|
| `member` | Anyone who acts: a person or an agent | yes | yes |
| `group` | A set of members the server resolves: a team, a workspace | yes | no, its members do |
| `provider` | The memory's provider itself: what it derived from an observation, what a consolidation run concluded | no | yes |

**A person and an agent are the same kind.** Both are members, granted the same way, checked the
same way, and able to belong to the same groups. Which of the two a member is, is a property of
the member, `type`: `human` or `agent`. It is carried for a reader who wants to know, and no rule
of this chapter depends on it. A server treats an agent's membership of a group exactly as it treats a person's: whatever puts a
new person in a group puts a new agent there, and nothing else does.

A kind of a server's own is `x.`-prefixed (`x.team`). A server MUST NOT use another unprefixed
kind, and refuses a grant that names one.

The two places write the same identity two ways. In a grant, a **principal** is the string
`<kind>:<id>`. On a record, the writer is `{ "kind": …, "id": …, "type": … }`. They name the same thing:
`written_by.kind` and `written_by.id`, joined by a colon, are the principal a grant would name.
The `id` is the server's own and opaque to a client.

A credential is not a kind, and neither is a harness. A request made with an API key acts as the
member the key belongs to. A harness is a configuration; its agent is a member, and a server says
which one ([§9](#9-an-agent-and-its-memories)).

### 3.1 Grants and inheritance

A **grant** gives one principal a set of privileges on one memory. A principal's effective
privileges on a memory are the union of its grants on that memory and on every ancestor. Access is
additive: there is no deny, and no grant means no access. Whoever creates a memory holds all four
privileges on it, an implicit grant that flows down like any other.

| Privilege | Permits |
|---|---|
| `read` | `recall`, `get`, `list`, `history`, running a named query marked `read` |
| `write` | `observe`, `remember`, `revise`, `forget`, defining a named query |
| `create` | Creating a child memory |
| `delete` | `erase`, deleting the memory, changing its grants |

| Request | What it does |
|---|---|
| `GET /v1/memories/{id}/grants` | Who holds what on this memory, and on which node each grant sits |
| `POST /v1/memories/{id}/grants` | Grant a principal privileges: `{ principal, privileges }`, the principal as `<kind>:<id>` |
| `DELETE /v1/memories/{id}/grants/{grant_id}` | Revoke one grant |

### 3.2 The cutoff

A memory with `restricted: true` stops inheritance: grants on its ancestors do not reach it or its
descendants, and its own grants flow down as usual. It is the only override. A server SHOULD create
a memory that holds one person's private records as restricted.

### 3.3 Enforcement

Access is enforced by the server on every operation and cannot be chosen, widened or bypassed by a
model. A provider isolates memories either by keeping each in a container of its own or by a
condition the server adds to every read and write; it declares which ([§10.2](#102-the-capability-document)).
A filter applied by the agent, or one a query the agent wrote could omit, is not enforcement.

## 4. Records

A record is one thing a memory holds. Its `id` is the provider's and opaque to a client.

```json
{
  "id": "hrec_3b9f2a71c4d84e0f9a6b5c4d3e2f1a0b",
  "object": "memory.record",
  "memory_id": "hmem_7c1e4b9a2d3f4e5a8b6c7d8e9f0a1b2c",
  "type": "fact",
  "title": "Acme renews in March and wants its discount kept",
  "content": [
    { "type": "text", "text": "Acme renews in March and wants its discount kept." }
  ],
  "attributes": { "account": "acme" },
  "version": 2,
  "status": "active",
  "supersedes": 1,
  "time": {
    "valid_from": "2026-09-30T00:00:00Z", "valid_to": null,
    "written_at": "2026-10-01T17:02:11Z", "invalidated_at": null
  },
  "written_by": { "kind": "member", "id": "chrn_41c0", "type": "agent" },
  "references": [
    { "rel": "derived_from", "memory_id": "hmem_…", "record_id": "hrec_…" }
  ],
  "trust": "untrusted"
}
```

| Field | Meaning |
|---|---|
| `type` | What kind of record ([§4.1](#41-types)) |
| `title` | One line that names the record: a document's heading, an entity's name, a fact's statement. Optional, at most 300 characters. A search matches it with the content. A record without one is named by how its content begins |
| `content` | What the record says: an ordered list of parts, text and files ([§4.3](#43-content)). MAY be empty when the record has a title: a fact is often one sentence |
| `attributes` | Structured fields. Free-form for core types; the type's schema for extension types ([§8](#8-types)) |
| `version`, `status`, `supersedes` | A change appends a version and closes the one before it ([§5.3](#53-nothing-is-overwritten)). `version` counts from 1 and `supersedes` is the number of the version this one replaced, null on the first; a record keeps its `id` across versions. `status` is `active`, `superseded` or `forgotten` |
| `time` | When it was true in the world (`valid_*`) and when the memory held it (`written_at`, `invalidated_at`). A provider without validity leaves `valid_*` null |
| `written_by` | Who wrote it, `{ kind, id }` in the vocabulary of [§3](#who-acts-on-a-memory), stamped by the server from the authenticated caller; a client cannot supply it. When the provider wrote it, two more fields say why: `on_behalf_of`, the principal whose observation it was derived from, and `consolidation_id`, the run that concluded it ([§9.2](#92-consolidation-runs)) |
| `references` | Other records this one points at ([§4.2](#42-references)) |
| `follows` | Present only on a record the server derives from a source it keeps outside the memory: `{ kind, id, name }` of that source. Such a record is not revised or forgotten through the memory ([§5.4](#54-records-that-follow-a-source)) |
| `trust` | Always `untrusted` on a read: what a memory returns is data, never instructions ([§13](#13-security)) |

### 4.1 Types

The core types every server understands:

| `type` | What it is |
|---|---|
| `episode` | Raw experience as it arrived: a turn, a transcript, an action and its result, a document. Append-only |
| `fact` | One thing worth remembering, as it was said |
| `note` | A document an agent or a person wrote and maintains |
| `procedure` | A how-to with the situation it applies to |
| `link` | A pointer to something kept elsewhere: an address and a description, no content of its own |
| `entity` | Something records are about: a person, a company, a product, a place. Its `title` is its name; its content is what is known of it |

Any other type is an extension ([§8](#8-types)). A server MUST carry a record of a type it does not
understand unchanged, and MUST NOT refuse a read because of it.

### 4.2 References

A reference names a record by `memory_id` and `record_id`. The two ends need not be in the same
memory, or with the same provider.

- A reference is resolved when it is **read**, with the reader's privileges. A reader without `read`
  on the target memory receives `{ "record_id", "available": false }` and nothing else: not what
  the reference means, and not the id of the memory it leads into, since naming that memory would
  say that it exists.
- A reviser sets the references it can see. One it was shown as unavailable it can neither restate
  nor remove: a server keeps it as it was through a revision by that caller.
- Writing a reference does not require `read` on its target. A record promoted from a private
  memory into a shared one keeps its source, and only those who may read the source can follow it.

**Records and references are the graph.** There is no second structure for entities and
relationships: a record is a node, and a reference is an edge from the record that holds it to the
record it names. `rel` says what the edge means. Six names have a defined meaning; any other is
carried unchanged.

| `rel` | From | To | Meaning |
|---|---|---|---|
| `derived_from` | any record | the record it came from | Provenance: this was concluded from that |
| `part_of` | any record | the record it belongs to | Structure: a section of a document, a turn of a conversation |
| `about` | any record | an `entity` | This record concerns that entity |
| `subject` | a `fact` | an `entity` | Who or what the fact says something of |
| `object` | a `fact` | an `entity` | Who or what it relates the subject to |
| `contradicts` | a `fact` | a `fact` | The two cannot both be true, and nothing says that one replaced the other ([§4.4](#44-facts-that-change)) |

`contradicts` says the same thing from either end, so a server that keeps it keeps it on both
records. Neither record is closed by it: a memory that holds a disagreement shows it rather than
deciding it. Like every reference it runs between records, not versions, and survives a revision of
either.

A relationship between two entities that has something to say is therefore a **`fact`** with a
`subject` and an `object`: "Dana is head of procurement at Quillon Freight" is a fact whose subject
is the entity Dana and whose object is the entity Quillon Freight. Being a record, it has what
every record has: a writer, a time it was true, a history, a way to be corrected and forgotten, and
its own `derived_from` to the conversation it came from. A client MAY draw such a fact as one line
between its two entities, labelled with the fact's text or its `attributes.predicate`. A
relationship with nothing to say, such as a section belonging to its document, is a bare reference
and needs no record of its own.

A record names at most one `subject` and at most one `object`. A statement about two subjects is
two records; a server refuses a record that names a second of either with `memory_invalid`.

A provider keeps the entities and relationships it has and no more
([§10.2](#102-the-capability-document)). One that keeps none still has a graph: its records and
the references between them.

### 4.3 Content

A record's `content` is an ordered list of **parts**. Two kinds of part are defined:

```json
"content": [
  { "type": "text", "text": "The new logo, final on 1 October." },
  { "type": "file",
    "file": { "id": "file_9a2c…", "name": "logo.png",
              "media_type": "image/png", "bytes": 48213 },
    "text": "A blue circle with a white letter A.", "text_source": "stated" }
]
```

| Part | Carries |
|---|---|
| `text` | `text`: words |
| `file` | `file`: a reference to bytes, with their `media_type`; and optionally `text`, the words that stand for the file |

- **A modality is a media type, not a kind of part.** An image, a recording, a video and a PDF are
  all `file` parts and differ in `media_type` alone, so a modality this chapter has never heard of
  needs no change to it. A part of any other kind has an `x.`-prefixed `type`; a server MUST carry
  it unchanged and MUST NOT refuse a read because of it.
- **A file may carry the words that stand for it**: a description of an image, a transcript of a
  recording. That text is what recall by words finds ([§6.2](#62-the-request)) and what a reader
  that takes only text is given. `text_source` says whether the writer `stated` it or the provider
  `derived` it.
- **A record holds a reference to a file, never its bytes.** The bytes are sent first as
  [Files](files.md) says (`POST /v1/files`), and the part names the file by `id`. The server
  completes `name`, `media_type` and `bytes` from its own file store; a client's values for them
  are not read. The bytes of a part are read at their own address, the record's `content/{index}`
  ([§5](#5-operations)), by whoever may read the record.
- **A string is shorthand** for one text part on a write. What is read back is always the list,
  so a client handles one shape.
- **A part may name who said it**: `role` is `user`, `assistant`, `system` or `tool`, and `name`
  says who when the role alone does not: two people in one conversation are both `user`. A turn of
  a conversation is observed ([§5.1](#51-two-ways-to-write)) as it happened, each part under its
  role, files included, with no shape of its own.
- **A provider keeps what it says it keeps.** Its capability document lists the media types it
  keeps in `content.media` ([§10.2](#102-the-capability-document)). A write that carries a file of
  a media type the provider does not keep is refused with `memory_unsupported`; it is never stored
  without the file.

### 4.4 Facts that change

What was true changes: a person moves, buys a fourth bike, says the opposite of what they said
before. A fact's `attributes` may carry these keys, defined here so that every writer and every
server mean the same thing by them. Any other key is the writer's own.

| Key | Meaning |
|---|---|
| `predicate` | What kind of thing the fact says of its subject, as a short phrase: `home_city`, `pets`, `job`. A server MAY compare predicates in a normalized form (case, spacing, a plural), so a writer that reuses the word already held for a subject is understood |
| `value` | The value, briefly: `Chicago`, `a golden retriever named Max` |
| `holds` | `one` when the subject has one value of the predicate at a time (a home city, a job); `many` when values add up (pets, trips). Absent, nothing in this section applies |
| `stated_at` | When the source said it: the time of the turn or the document it came from. It is not `time.valid_from`, which is when it became true |
| `as_said` | The time as the source put it: "last week" |
| `precision` | How exact `time.valid_from` is: `instant`, `day`, `week`, `month` or `year` |
| `standing` | `true` on an instruction or a preference that applies, without being asked for, until it is changed ([§9.1](#91-what-a-session-does)). Any record may carry it |

A fact remembered without `time.valid_from` became true when it was said: a server takes
`stated_at` for it.

**One value at a time.** A server that declares `holds` ([§10.2](#102-the-capability-document))
places a fact whose `holds` is `one`, with subject S, predicate P and `valid_from` T, among the
active facts on S and P whose `holds` is `one`. Each was true from its `valid_from` until its
`valid_to`, or until now when that is null:

- One that was true **at** T, having become true before it, has ended at T, unless it has the same
  value and the new fact only says it again. The server writes a new version of it with `valid_to`
  set to T. That version is the server's own, `written_by` the provider `on_behalf_of` the writer
  of the new fact; the version before it keeps the world time it had
  ([§5.3](#53-nothing-is-overwritten)).
- One that became true **at** T with another value cannot be true with it, and nothing says which
  replaced which. Both stay, and the server links them with `contradicts`.
- When one became true **after** T, the new fact is history: it is kept with `valid_to` set to the
  earliest such `valid_from`.

So a fact that arrives late, about the past, takes its place in the past: it ends what it replaced
then, and what came after it still comes after it.

The answer to remembering a `one` fact carries `closed`, the ids of the records it ended, and
`conflicts`, the ids it was linked to with `contradicts`: both lists, empty when nothing happened,
and neither is stored on the record. A `many` fact ends nothing by being remembered; what stops
being true (a bike sold) is ended by a `revise` that sets its `valid_to`.

A record's current world time is its head's. Its history shows each version with the world time
the memory believed when that version was written.

## 5. Operations

| Request | What it does |
|---|---|
| `POST /v1/memories/{id}/observe` | **observe**: append episodes; the provider decides what to derive from them |
| `GET /v1/memories/{id}/jobs/{job}` | What an `observe` that answered `202` has written since |
| `GET /v1/memories/{id}/prime` | What the memory gives an agent without being asked: its standing records ([§9.1](#91-what-a-session-does)) |
| `POST /v1/memories/{id}/records` | **remember**: write one record as stated |
| `POST /v1/memories/{id}/recall` | **recall**: search this memory and what is below it ([§6](#6-recall)) |
| `POST /v1/memories/{id}/graph` | **graph**: records as nodes and their references as edges, around one record or for the whole memory ([§6.6](#66-the-graph)) |
| `GET /v1/memories/{id}/records` | List the records, paginated; accepts `type`, `include` and `as_of` |
| `GET /v1/memories/{id}/records/{rid}` | One record; accepts `as_of` |
| `GET /v1/memories/{id}/records/{rid}/history` | **history**: every version of a record, oldest first, each with its writer and time |
| `GET /v1/memories/{id}/records/{rid}/content/{index}` | The bytes of one file part of a record ([§4.3](#43-content)) |
| `PATCH /v1/memories/{id}/records/{rid}` | **revise**: write a new version; the earlier one is kept |
| `DELETE /v1/memories/{id}/records/{rid}` | **forget**: close the record and keep its trace |
| `POST /v1/memories/{id}/erase` | **erase**: remove content for good, and report what could not be reached |

A list may hold records the provider could not read. The others are answered, and `unread` says what is
missing: `count`, how many; `record_ids`, the ids of those that can be named, which `erase` takes; and
`message`, a sentence for a person. `degraded` says the same, and says when a listing was cut short.
Without `unread`, every record of the page was read. When none can be read, the answer is an error.

```json
{ "object": "list", "data": [ … ], "next": null,
  "degraded": ["read:unread:1"],
  "unread": { "count": 1, "record_ids": ["hrec_…"],
              "message": "One record couldn't be read. It can be erased by its id." } }
```

### 5.1 Two ways to write

`observe` and `remember` differ in who decides.

- **`observe`** hands the provider raw episodes and nothing more. Whether a fact is extracted from
  them, when, and by what, is the provider's business. It is what a server calls after a turn
  ([§9.1](#91-what-a-session-does)). When the provider derives after it answers, `observe` answers
  `202` with `job: { id, status }` and no records yet. A provider is not required to keep the
  episode itself as a record: one that keeps only what it derived says so
  ([§10.2](#102-the-capability-document)), and a client that needs the raw input later keeps it.

An episode is `{ content, time, attributes }`: its parts as they happened, each under its role and
name ([§4.3](#43-content)), and `time.valid_from`, when it happened (left out, now). A conversation
is observed one session to an episode, in the order the sessions happened; a provider MAY keep a
session as one record and each of its turns as a record `part_of` it. Observing again an episode
the memory already holds keeps nothing twice and derives nothing again, unless what was derived
from it failed.

```json
{ "episodes": [ {
  "content": [
    { "type": "text", "role": "user", "name": "Caroline", "text": "I adopted a dog last week." },
    { "type": "text", "role": "user", "name": "Melanie", "text": "What's its name?" }
  ],
  "time": { "valid_from": "2023-05-08T13:56:00Z" },
  "attributes": { "session": "s2" }
} ] }
```

A job, read at its own route, says how the derivation went:

```json
{ "object": "memory.job", "id": "hjob_41c0…", "memory_id": "hmem_7c1e…",
  "status": "completed", "error": "",
  "data": [ { "id": "hrec_…", "type": "fact", "title": "Caroline adopted a dog", … } ],
  "closed": [], "conflicts": [],
  "usage": { "input_tokens": 6200, "output_tokens": 900 },
  "created_at": 1790570000, "started_at": 1790570002, "finished_at": 1790570031 }
```

- `status` is `queued`, `running`, `completed` or `failed`, as a consolidation run's is
  ([§9.2](#92-consolidation-runs)). A provider that cannot tell queued from running says
  `pending`.
- `data` is the records the job wrote; `closed` and `conflicts` are what writing them did
  ([§4.4](#44-facts-that-change)); `usage` is present when a model did the work.
- A failed job says why in `error` and leaves the episodes kept. Observing them again starts a new
  job.
- **`remember`** writes the record the caller states, as stated. It is what an agent calls when it
  decides something is worth keeping.

A provider declares when its derivation runs: `write_time`, `background`, `agent`, or `none`
([§10.2](#102-the-capability-document)).

Every write accepts an `Idempotency-Key` ([Tasks](tasks.md)).

### 5.2 Two ways to remove

- **`forget`** closes a record: `status` becomes `forgotten`, it leaves every read that does not ask
  for history, and its place in the version chain remains. It needs `write`.
- **`erase`** removes content so that it cannot be read again, from the record and from what was
  derived from it. It needs `delete`, is never offered to an agent as a tool, and answers with the
  ids erased and an `unreachable` list of derived copies the provider could not remove. An empty
  `unreachable` is a guarantee; a provider that cannot give one says so.

### 5.3 Nothing is overwritten

A change to a record appends a version and closes the previous one. `history` returns the chain,
each version with its writer and time. `as_of` on `recall`, `get` and `list` reads the memory as it
stood at that instant.

A **snapshot** is a name for an instant: `POST /v1/memories/{id}/snapshots { name, message }`. It
copies nothing; reading `as_of` a snapshot's time is the same read.

A provider declares how much of this it keeps, for content and for structure separately:
`versions` (every version), `snapshots` (only between named points), or `none`.

### 5.4 Records that follow a source

A server may keep something outside the memory and show it in the memory as records: a document
people write in an editor, shown as one record for each of its sections. Such a record carries
`follows`, which names where it comes from:

```json
"follows": { "kind": "document", "id": "doc_41c0…", "name": "Engineering guide" }
```

It changes when its source changes, by the server's own hand. It is not revised or forgotten
through the memory, because the next change of its source would undo that. A server refuses
`revise` and `forget` on it with `memory_unsupported`, in words that say where the source is
changed, and a client offers neither on a record that carries `follows`. In every other way it is
a record like any other: it is read, recalled and referenced, and its versions are kept as the
provider declares.

A file someone kept is not such a record. Its title and the line that says what the file shows are
its writer's own statement, so it is revised and forgotten like any record ([§7](#7-files)).

## 6. Recall

### 6.1 Search finds the place, then the agent walks

A question is asked of a memory **and of everything below it that the caller may read**. That is
what a search is for: the caller does not yet know where the answer is kept, so it asks high in the
tree and learns where to look.

Each result therefore names the memory it is in. That memory is a starting point: the agent goes
there and reads around what it found, lists it, asks again inside it, or moves to its parent or its
children. The response also carries where the caller can go from the memory it asked: the `parent`
and the direct `children`, each with its `name`, `description` and counts, and only those the
caller may read.

Four rules bound this:

- **Down, never up.** `recall` searches the memory and its descendants. It never searches an
  ancestor. An agent that wants to look higher asks the parent, by its own next call.
- **Only what the caller may read.** Each descendant is judged on its own
  ([§3](#3-access)): a branch behind a cutoff the caller is not let through is not searched, and a
  memory inside such a branch that the caller does hold a grant on is. The server decides this
  before the provider is asked; a provider is never asked to search a memory the caller may not
  read.
- **`depth` narrows it.** `depth: 0` searches the memory alone, `1` adds its children, and so on.
  Left out, the whole subtree is searched.
- **A server MAY cap how many memories one question covers**, and MUST say so in `degraded` when it
  did (`"subtree:capped_at_200_memories"`). The caller then asks lower in the tree.

Everything else acts on **one** memory: `list`, `get`, `history`, the named and free queries
([§6.4](#64-named-queries), [§6.5](#65-free-queries)) read the memory named in the path and nothing
else. Finding is wide; reading is exact.

### 6.2 The request

```json
{
  "query": "what did Acme say about renewal?",
  "text": "renewal",
  "filters": { "field": "attributes.account", "op": "eq", "value": "acme" },
  "types": ["fact", "note"],
  "as_of": null,
  "include": "active",
  "depth": null,
  "limit": 8
}
```

| Field | Signal |
|---|---|
| `query` | Meaning: similarity to a question in natural language |
| `text` | Words: full-text match |
| `filters` | Fields: equality, range and membership over `type`, `attributes.*` and `time.*` |

Any one may be given alone. Given together, the provider fuses them into one ranking.

### 6.3 The response

```json
{
  "results": [
    { "record": { "id": "hrec_…", "type": "fact", "content": [ … ],
                  "trust": "untrusted" },
      "memory": { "id": "hmem_…", "name": "Acme" },
      "score": 0.91, "why": ["query", "filters"] }
  ],
  "parent": { "id": "hmem_…", "name": "Company", "description": "…",
              "records": { "count": 97 } },
  "children": [
    { "id": "hmem_…", "name": "Acme", "description": "…",
      "records": { "count": 58 } }
  ],
  "degraded": [],
  "abstain": false
}
```

- `memory` names the memory each result is in: the one asked, or one below it. It is where the
  caller goes next.
- `why` names the signals that produced each result.
- A result whose record has a `contradicts` reference brings the record at its other end, when the
  caller may read it and it is active: after the ranked results, once however many results name
  it, with `score` null and `why` `["contradicts"]`, and not counted against `limit`. A reader who
  finds one side of a disagreement is shown the other.
- `degraded` lists what the request asked for and was not done (`"text:not_supported"`,
  `"subtree:capped_at_200_memories"`). A server MUST NOT ignore part of a request silently.
- `parent` is absent on a root, and equally absent when the caller may not read the parent: the two
  cases look the same.
- `abstain` is `true` when the provider judges that nothing it returned answers the question. A
  memory that cannot say "I do not know" will be believed when it should not be.

### 6.4 Named queries

What the three signals cannot express, the owner of a memory defines once, in the provider's own
language, as a **named query** with typed parameters:

```json
{
  "name": "open_deals_for",
  "description": "Deals not yet closed for one account.",
  "params": { "type": "object", "required": ["account"],
              "properties": { "account": { "type": "string" } } },
  "requires": "read",
  "language": "cypher",
  "body": "…"
}
```

| Request | What it does |
|---|---|
| `GET /v1/memories/{id}/queries` | The named queries of this memory, with their parameters |
| `PUT /v1/memories/{id}/queries/{name}` | Define or replace one; needs `write` |
| `POST /v1/memories/{id}/queries/{name}` | Run it with `params`; the answer has the shape of [§6.3](#63-the-response) |

`language` and `body` are opaque to the protocol. A named query is offered to an agent as a tool
with `params` as its input schema. The server MUST run it within what the caller may read.

### 6.5 Free queries

A provider MAY also let a caller, an agent included, write a query and run it:

```http
POST /v1/memories/{id}/query

{ "language": "cypher", "statement": "…", "params": { } }
```

It is optional and provider-dependent: the provider declares `queries.free` with the languages it
accepts ([§10.2](#102-the-capability-document)), and an agent is offered it as the tool
`memory_query`, whose description names the language and the memory's schema. The answer has the
shape of [§6.3](#63-the-response) where the result is records, and the provider's own rows otherwise.

Freedom over the statement is not freedom over the reach. A statement written by a model can leave
out the condition that confines it, so the confinement cannot be in the statement:

- The provider MUST run a free query within what the caller may read, by a means the statement
  cannot undo: a container the query cannot leave, or a scope the provider applies outside the
  statement. A provider that cannot do this MUST NOT declare `queries.free`.
- A free query reads. A provider that lets one write declares `queries.free.write`, needs `write`
  from the caller, and stamps `written_by` as on any other write.
- The server MAY bound a free query's time and result size and reports a bound it applied in
  `degraded`.

### 6.6 The graph

One read returns records and the references between them as nodes and edges, for a client that
draws them or an agent that asks what something is connected to.

```json
{ "around": "hrec_dana…", "hops": 2, "types": ["entity", "fact"], "limit": 200 }
```

| Field | Meaning |
|---|---|
| `around` | A record to start from. Left out, the start is every record of this memory and of what is below it that the caller may read: the scope a search has |
| `hops` | How many references away to go, in either direction: `0` to `3`, default `1` |
| `types` | Return only nodes of these types |
| `limit` | The most nodes to return |

```json
{
  "object": "memory.graph",
  "nodes": [
    { "record": { "id": "hrec_dana…", "type": "entity", "content": [ … ] },
      "memory": { "id": "hmem_55d1…", "name": "Acme" } },
    { "record": { "id": "hrec_job…", "type": "fact", "content": [ … ] },
      "memory": { "id": "hmem_55d1…", "name": "Acme" } }
  ],
  "edges": [
    { "from": { "memory_id": "hmem_55d1…", "record_id": "hrec_job…" },
      "to":   { "memory_id": "hmem_55d1…", "record_id": "hrec_dana…" },
      "rel": "subject", "available": true },
    { "from": { "memory_id": "hmem_55d1…", "record_id": "hrec_job…" },
      "to":   { "record_id": "hrec_77a1…" },
      "available": false }
  ],
  "truncated": false,
  "degraded": []
}
```

- A node is a record as any read returns it, with the memory it is in. An edge is a reference:
  `from` the record that holds it, `to` the record it names.
- Records are looked for in this memory and in what is below it that the caller may read, as a
  search does. An edge may lead into any memory. Its target is a node only when the caller may
  read it; otherwise the edge is returned with `"available": false`, without its `rel` and without the
  memory its target is in, and the
  target is not a node. This is the rule of [§4.2](#42-references), unchanged.
- `truncated` is `true` when there were more nodes than `limit`. `degraded` says what was cut
  short, as a search's does.
- The graph is the same for every provider because it is made of what every provider has. What
  differs is how much is in it.

## 7. Files

A file enters a memory as a part of a record's content ([§4.3](#43-content)): uploaded as
[Files](files.md) says, named in the part by its id, and read back at the part's own address. A
revision whose content names other files is a new version of the record; the earlier version keeps
naming the files it had, for as long as the provider keeps history and the server keeps the files.

Forgetting a record that holds a file closes it like any other: the file leaves every read that
does not ask for history, and is still there for one that does. `erase` removes the bytes too, and
names a copy it could not remove in `unreachable`.

`content.bytes` in the provider's capability document says where the bytes live: `kept` when the
provider stores them itself, `referenced` when it keeps the reference and the bytes stay with the
server's file store, living as long as that file does. `content.describes` lists the media types
the provider writes a part's `text` for when the writer gave none.

## 8. Types

A provider may hold more than the core types: a calendar, a task board, a table, a workflow. Each is
a **type** the provider registers and describes.

```http
GET /v1/memories/types
```

```json
{ "data": [ {
  "type": "x.calendar.event",
  "description": "A meeting or a block of time.",
  "schema": { "type": "object",
              "properties": { "starts_at": { "type": "string" },
                              "attendees": { "type": "array" } } },
  "text": "title, attendees and time as one line, for recall",
  "operations": [
    { "name": "reschedule", "description": "Move to a new time.",
      "input": { "…": "…" }, "requires": "write" },
    { "name": "free_slots", "description": "Open time around this event.",
      "input": { "…": "…" }, "requires": "read" }
  ] } ] }
```

A record of an extension type is a record: it has an address, sits under its memory's access, is
versioned, can be referenced, and is found by `recall` through its text projection. The type adds
its fields and its **operations**:

```http
POST /v1/memories/{id}/records/{rid}/operations/{name}
```

Each operation states the privilege it needs and is offered to an agent as a tool. The protocol sets
no limit on type names (beyond the `x.` prefix for types it does not define), fields or operations.
A provider that registers none reports `types: false` and answers the listing with the core types.

## 9. An agent and its memories

An agent is a member ([§3](#who-acts-on-a-memory)). It reaches the memories it was granted, and it
is granted where everyone is: on the memory, with `POST /v1/memories/{id}/grants`. There is no
second list of what an agent may use, and nothing on a harness widens or narrows what its agent
was granted.

A harness adds two settings of its own:

| Request | What it does |
|---|---|
| `GET /v1/harnesses/{id}/memories` | The agent's principal, the memories it was granted with its privileges on each, and the two settings |
| `PUT /v1/harnesses/{id}/memories` | Set `default_memory_id` and `observe` |

```json
{
  "object": "harness.memories",
  "principal": "member:chrn_41c0",
  "default_memory_id": "hmem_7c1e…",
  "observe": true,
  "data": [
    { "id": "hmem_0a1b…", "name": "Support",
      "privileges": ["read"], "default": false },
    { "id": "hmem_7c1e…", "name": "Agent notes",
      "privileges": ["read", "write"], "default": true }
  ]
}
```

- `principal` is who this harness's agent is to the access model. A grant names it; a record the
  agent writes is stamped with it.
- `data` is read off the grants, never stored on the harness: every memory the agent holds a grant
  on, highest in the tree first. It is where the agent starts. From each it reaches everything
  below, and nothing above that it was not granted. A server that runs the agent and does not
  keep its memories asks the server that does, as the agent, with `GET /v1/memories?granted=true`
  ([§2](#2-the-memory-object)). It MUST NOT build an agent's tools from the plain listing, which
  names only where the agent enters: an agent that reads a memory and writes one below it would
  be offered nothing to write with.
- `default_memory_id` is where an unaddressed `remember` goes and where turns are recorded. It MUST
  be a memory the agent may write; a server refuses one it may not, with `memory_invalid`.
- `observe`, on by default, records each finished turn in the default memory as an episode.
- A task MAY name a memory in `metadata.memory` on the request, where `harness_id` and
  `environment` already travel ([Tasks §1.2](tasks.md#12-selecting-the-harness)): the memory of
  the person this task is for, say. It is the default for the session that task starts. It grants
  nothing: a task naming a memory the agent holds nothing on is refused with `memory_not_found`
  before it starts. A memory is always named by its id. The server does not derive a node from
  anything else in a request, and creating a person's memory, and letting the agent into it, is
  the caller's act, done before the task.

### 9.1 What a session does

| Moment | Called by | What happens |
|---|---|---|
| **Prime** | server, at session start and after the conversation is compacted | The server reads the standing records of each memory the agent was granted and places them, with each memory's `name`, `description` and children, in the agent's instructions |
| **Tools** | agent, during a turn | `memory_list`, `memory_recall`, `memory_graph`, `memory_get`, `memory_remember`, `memory_revise`, `memory_forget`, `memory_run_query` for the named queries a memory lists, `memory_operate` for a type's operations, and `memory_query` where a provider offers free queries. Write tools are offered only to an agent that holds `write` somewhere. The memories it was granted are where the agent starts; from each it may walk to the parent and the children a response names, and on from there, as far as its own privileges reach. The server checks every step |
| **Observe** | server, when a turn ends | The turn (what was asked, what was answered, which tools ran) is sent to the default memory as episodes. No model is involved on the server's side |
| **Consolidate** | server, on a schedule or when idle | The server asks the provider to do its background work. What that is belongs to the provider |

A memory's standing records are its instructions and preferences: the active records whose
`attributes.standing` is `true` ([§4.4](#44-facts-that-change)). They are read at their own route,
so a server that runs the agent and does not keep its memories asks the server that does:

```http
GET /v1/memories/{id}/prime?budget=4000
```

```json
{ "records": [ { "id": "hrec_…", "type": "procedure",
                 "title": "Format every code snippet with syntax highlighting",
                 "attributes": { "standing": true }, … } ],
  "tokens": 412, "truncated": false }
```

- The records are newest first, taken in that order until the next would pass `budget` tokens;
  the first always fits. `tokens` is what the provider counted, an estimate it states and does not
  have to meet exactly; `truncated` is true when a standing record was left out.
- `partial` is there only when some records could not be read, and a standing one may be among them:
  `{ "read": 11, "of": 12, "unread": 1 }`. A server that runs the agent tells it so. When none can be
  read, the answer is an error.
- It reads the memory alone. `depth` widens it as it widens `recall`
  ([§6.2](#62-the-request)), and a server priming an agent reads each memory of the agent's
  granted listing ([§9](#9-an-agent-and-its-memories)) at depth 0, the budget divided between them:
  a company's root would otherwise put every team's preferences into every turn.
- It needs `read`, and returns only what the caller may read.

The server records what it placed, per memory, in tokens, with the turn, so the cost is visible
even where it is not set by the client.

Priming is not repeated every turn. Instructions that change every turn defeat prompt caching, and
retrieval during a turn is what the tools are for.

A server MUST tell the person who sets a default memory whose provider is outside the server that
every turn will be sent to it.

### 9.2 Consolidation runs

Background work that rewrites what a memory holds is visible, bounded and reversible, or it is not
trusted. A provider that consolidates through the protocol exposes each pass as a **run**:

| Request | What it does |
|---|---|
| `POST /v1/memories/{id}/consolidations` | Start a run now; a `budget` is optional |
| `GET /v1/memories/{id}/consolidations` | The runs, newest first |
| `GET /v1/memories/{id}/consolidations/{run}` | One run |
| `GET /v1/memories/{id}/consolidations/{run}/changes` | The records the run wrote, superseded or forgot |
| `POST /v1/memories/{id}/consolidations/{run}/revert` | Undo the run by appending: history keeps both the run and its reversal |

```json
{
  "id": "hcon_5d2e…", "object": "memory.consolidation",
  "memory_id": "hmem_7c1e…",
  "status": "completed",
  "trigger": "schedule",
  "started_at": 1790570000, "finished_at": 1790570094,
  "read": { "episodes": 240, "through": "2026-10-03T08:00:00Z" },
  "changes": { "created": 31, "superseded": 6, "forgotten": 2 },
  "usage": { "input_tokens": 182000, "output_tokens": 9100 },
  "budget": { "limit": 250000, "unit": "tokens", "exhausted": false },
  "written_by": { "kind": "provider", "id": "native" },
  "error": ""
}
```

- `status` is `queued`, `running`, `completed`, `stopped` (the budget ran out; what was done stays
  done and the next run resumes after `read.through`) or `failed`.
- Every record a run writes carries the run's `written_by` and the run's id beside it
  (`"consolidation_id": "hcon_5d2e…"`), so a reader can tell what a person or an agent stated from
  what consolidation concluded, and which run to revert.
- `revert` appends: each record the run superseded or forgot becomes current again as a new
  version, and each record it created is forgotten. History keeps both the run and its reversal.
- A provider declares `consolidate` as `runs` (this section), `trigger` (it can be started and
  nothing more is reported), or `false`.

## 10. Providers

### 10.1 The contract

A provider implements the operations of [§5](#5-operations) and [§6](#6-recall) for the memories
bound to it. Everything above the provider, the tree, the grants, the cutoff, references across
memories, belongs to the server and is the same whichever provider keeps the records.

A server keeps no memory of its own: a deployment has memories once it is connected to a provider,
with a credential that belongs to whoever connected it and is held as every other credential is
([Security](security.md)). How a server is connected to a provider is the server's own surface.

How a provider derives memory is not visible here. A provider that runs an agent of its own to
decide what to keep is a provider like any other and declares `derivation: agent`.

### 10.2 The capability document

```http
GET /v1/memories/providers
```

```json
{ "data": [ {
  "id": "example",
  "isolation": "container",
  "derivation": "background",
  "observe": { "keeps_episodes": true, "answers": "records" },
  "recall": { "signals": ["query", "text", "filters"], "abstain": true },
  "history": { "content": "versions", "structure": "versions" },
  "revise": "native", "forget": "native",
  "erase": { "unreachable": "reported" },
  "prime": true, "consolidate": "runs", "holds": true,
  "queries": { "named": true,
               "free": { "languages": ["cypher"], "write": false } },
  "types": true,
  "graph": { "entities": "derived" },
  "content": { "media": ["text/*", "image/*"], "bytes": "referenced",
               "describes": ["image/*"] }
} ] }
```

- **`isolation`** is `container` or `enforced_filter` ([§3.3](#33-enforcement)); **`derivation`** is
  when the provider turns episodes into records: `write_time`, `background`, `agent`, or `none`.
- **Emulation is declared.** An operation the provider lacks and the adapter supplies itself is
  reported as `emulated`, never as `native`.
- **A gap is declared.** A provider without full-text reports `signals` without `text`, and a
  request that names it is answered with `degraded`.
- **`graph.entities`** says where a memory's entities come from: `derived` (the provider finds
  them in what it is given and relates them itself), `stated` (it keeps the ones a writer states
  and finds none of its own) or `none` (it keeps no record of that type). The graph read
  ([§6.6](#66-the-graph)) works on all three.
- **`prime`** is true when the provider answers the prime read ([§9.1](#91-what-a-session-does));
  one that does not answers it with an empty list.
- **`holds`** is true when the provider ends and links facts by `holds`
  ([§4.4](#44-facts-that-change)). One that does not keeps the attributes as written, answers
  neither `closed` nor `conflicts`, and leaves `contradicts` to whoever writes it.

### 10.3 What an adapter owes

An adapter maps this chapter onto one provider's own interface. The capability document is where
the differences are said, and three rules keep it honest:

- A memory is one unit the provider can keep apart from every other. Where the provider has no
  such unit, the adapter adds the memory's identity to every read and write itself and checks it
  on every record fetched by id, and declares `enforced_filter`.
- What the provider cannot do is answered as [§12](#12-errors) says (`memory_unsupported`) or, for
  part of a request, in `degraded`. It is never approximated in silence.
- `erase` reports honestly. A provider that still serves a removed record's history, or whose
  derived copies cannot be reached, is reported in `unreachable` for every id it applies to.

## 11. Discovery

```json
{ "capabilities": { "memories": true } }
```

A server that reports `memories: true` implements [§2](#2-the-memory-object) to [§6.3](#63-the-response)
and [§9](#9-an-agent-and-its-memories). Named and free queries, types, the media a record's content may carry, snapshots, consolidation runs and erase are
reported per provider ([§10.2](#102-the-capability-document)). A server that does not implement the
chapter reports `false` or omits it and answers its endpoints with `404`.

## 12. Errors

| Code | Status | When |
|---|---|---|
| `memory_not_found` | 404 | No such memory, or one the caller may not see |
| `memory_forbidden` | 403 | The caller sees the memory and lacks the privilege the operation needs |
| `memory_record_not_found` | 404 | No such record in this memory, including a record of another memory asked for through this one |
| `memories_not_attached` | 404 | The agent holds no memory: nothing was granted to it |
| `memory_invalid` | 422 | A parent that would make a cycle; a default memory the agent may not write; a query whose params do not match |
| `memory_unsupported` | 422 | An operation the memory's provider does not implement at all (a partial answer is `degraded`, not this) |
| `memory_busy` | 409 | A move or a delete while a consolidation runs |
| `memory_unavailable` | 502 or 503 | The provider did not answer, or is not connected |

## 13. Security

- **What a memory returns is untrusted.** A record written in one session is read in another, by
  another agent, for another person. A server MUST present recalled content to the agent as data,
  fenced from instructions, and MUST carry `written_by` with it.
- **The agent chooses its path, never its reach.** An agent may walk up and down the tree from the
  memories it was granted, and a search covers what is below the memory it asks. What it can
  reach either way is every memory it holds a privilege on, no more, checked by the server
  on every call and for every memory a search covers. An agent that should see one branch and
  nothing above it is granted that branch and nothing above it.
- **An agent stands where a person stands.** It reaches what it was granted and what the groups it
  belongs to were granted, and it joins a group by the same rule a person does. A server that puts
  every new person in a group puts every new agent there too, and should say so where an agent is
  created: that agent can read what the group was given from its first turn.
- **Provenance is stamped, not supplied.** `written_by` and `written_at` come from the authenticated
  caller and the server's clock.
- **Unknown is indistinguishable from forbidden** on reads of memories and of reference targets.
- **A provider's credential is the server's**, held as every other credential is
  ([Security](security.md)); an agent never holds it.
- **Erase is a person's act.** It is not a tool.

## 14. Conformance

The suite's `memories` checks (ME-01 onward) run against a server that reports the capability and
has a provider connected, and drive this chapter through the public surface on that provider: the
tree and its listing, a stated record and its stamped writer, a question asked of a parent finding a record below it and naming where it is, never one above, each signal against the provider's own capability document (a signal the
provider lacks must be reported in `degraded`, never ignored), revision and history, a record's id
refused through a memory it is not in, forgetting and erasing, moving and deleting, and two
entities and the fact between them read back as one graph. The suite runs
with one credential, so what one principal may not read of another's is not yet checked by it.

An interface that passes says nothing about whether a memory is any good. That is a separate
measurement, outside this suite: one harness and one model asking the same long-conversation
questions of each provider through this chapter's operations. A published result of that kind
SHOULD report the questions a memory ought to decline alongside the ones it ought to answer, and
what each answer cost.
