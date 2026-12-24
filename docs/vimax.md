# ViMax

[ViMax](https://github.com/HKUDS/ViMax) is an agent that plans a short film from an idea or a
script and renders it. The `vimax` base runs ViMax 1.2.0 as it is published: its own loop,
prompts, tools and pipelines. What this repository adds is a driver around that loop
(`runner/vimax_driver.py`) and the two places where ViMax would otherwise call a provider
itself. No file of ViMax's is changed.

It is not a coding agent. Its shell tool is off on this base, and it is still qualifying: see
[What is not measured yet](#what-is-not-measured-yet).

## How a turn runs

The conversation is an agent loop: the model reads the message, calls a tool, reads the result
and decides what comes next. Each turn is one process, which ends when the turn does. ViMax asks
its model without streaming, so an answer arrives whole and there are no text deltas.

Between turns the conversation is kept as ViMax keeps it: each request and the answer to it, without
the tool calls in between. On its own that teaches the next model that a change is made by saying it
is: on the 0.46.0 family tour, four models answered "Updated tour.pptx …" with no tool called and
nothing changed. So each saved request carries a note of what its reply ran, for example
`[System note: the reply to this message ran: run_command ×3, load_skill ×1.]`, or that it ran no
tool and changed nothing. The note has tool names and counts only. A name that is not a plain
identifier is written as "a tool", so an MCP server cannot put words there. The note is on the
request rather than the answer: on 0.46.0-rc.8, with it after each answer, models wrote one of their
own, one with a wrong count and one copied from the turn before. The system prompt says once that
only a tool changes a file, a plan or a film, and never to write such a note. Anything in an answer
that looks like one, anywhere in it, is taken out before the person sees it. The person never sees
the saved conversation. A turn that was stopped keeps its own line instead.

A film is one tool call of that loop. Inside it ViMax runs a fixed pipeline: a script, a
storyboard, a first frame for each shot, a clip for each shot, and the cut. The loop does not
decide the order of those steps.

ViMax asks which workflow to run, `idea2video` or `script2video`, until the person names one.
That is its own rule and is left as it is. Its third workflow, from a novel, is not offered: it
needs an embedding model and a reranker on keys of their own, which no connection of an
instance serves. The system prompt says so.

### Asking before it spends

When the setup lets its agent ask (**Settings › Environment & limits › Allow asking user questions**, on by
default), ViMax settles what is open before it spends anything on pictures, video, voices or music. For a new
piece it asks one set of questions on the conversation's question card, and only about what the message
leaves open: what the piece is for and who will watch it, its length, the aspect ratio, the visual style, and
whether it needs a voice-over and music. Each question has two to four options with a line under each, and the
person can answer in their own words or skip. ViMax asks once per piece, and again on a revision only when the
change is unclear and costly. It does not ask which model to use: the media server picks the models when it
renders.

With the switch off, ViMax works on its own. It asks nothing, makes the choices itself, and says what it chose.

## Connections

- **Model calls** go through the runner's model relay, like every other base. ViMax holds no
  provider key, and the usage a turn reports is the relay's count: ViMax reports none, and the
  planning pipelines inside its tools call the model too.
- **The default model is `gpt-5.5`**, ViMax's own default and the model its prompts were written
  on (our call: the other bases that speak chat completions default to `claude-sonnet-5.5`). Any
  of the models below can be chosen instead. Measured on `gpt-5.5`: the support matrix's five
  scenarios, skills and `run_command` on two providers, and one film with its follow-up turns.
  The other films and follow-up turns below were made on `gpt-5.4`, the default until 2026-12-09.
  `gpt-6.1-sol` refused ViMax's request on the provider the first live runs used (400,
  `'reasoning_effort' does not support 'none'`). The connections that refuse the Sol line with
  function tools (OpenAI, Azure and TokenRouter, and the HarnessRouter API for `gpt-6.1-sol`)
  grey those models in ViMax's menu.
- **The models it offers** are 62 of the 68 that passed the support matrix's five scenarios on it
  first. `hunyuan-4-preview` was shut down by its vendor and left the catalogue, and 0.46.0 took
  five off: three for one recycle miss each in its matrix (`nemotron-3-super`, `claude-haiku-4.5`,
  `claude-fable-5-1`), `gpt-5.4-mini`, which stopped to ask the person on the family tour's second
  turn, and `nemotron-3.5-lightning`, which said a change was saved with no tool called in three
  tours, the last on the fixed driver. That matrix ran the 67 on every connection: Vercel AI Gateway 67 pairs, OpenRouter 66, the
  HarnessRouter API 64, TokenRouter 46, OpenAI 9, Anthropic 12, Google AI Studio 8 and Azure 9
  (docs/support-matrix-notes.md, "0.46.0: ViMax qualification"). Any of them runs the conversation
  and the planning; the pictures and clips are the media server's choice.
- **Changing a finished film.** The person asks for a change; the model revises the part of the
  film's plan that should change (ViMax's planning tool, with a revision target) and renders.
  ViMax marks what the revision makes stale and its own render does not look at the marks: it
  answers "completed" with the film that was there. The driver does what the marks say
  (`runner/vimax_revision.py`): the stale files are moved aside, the plan is completed for the same
  session, and the render makes again what is missing. Which parts are made again follows from
  which file was revised, by ViMax's own table; a revision inside one scene reaches that scene and
  the joined film, and the story, the script, the characters and their portraits are kept. A revision
  of one shot's description reaches that shot alone: its pictures and its clip are made again, the
  other shots are kept as they are, and only the one shot is paid for. One
  addition to that table: a revised story has the script written again from it, since ViMax's
  table leaves the script as it was and the film then comes out without the change. ViMax also
  keeps the requirement and the style of the first plan in the session and uses both for everything
  made later; a revision changes neither. After a revision the model is shown both and told how
  ViMax takes corrected ones; whether the change contradicts them is the model's to judge, and the
  driver writes neither. The film
  from before the change stays with the person as `films/<session>/earlier-<n>/final_video.mp4`.
  A change is paid for like a render: the same estimate at the end of the turn, the same ceilings.
  Not offered: another take of the same plan with nothing revised (`force` alone renders nothing and
  says so), and new portraits for a character whose name the change left as it was (ViMax marks
  nothing for them; a character the revision renames gets portraits under its new name). The
  files moved aside stay in the session's folder (`.superseded/`) and are not removed.
- **`write_file`** is the base's addition for text files (ViMax writes JSON only). It does not write
  under `.working_dir/`, `.vimax/` or `.harness/`: a file there is not shown to the person.
- **Pictures and clips** go through the gateway's media server. The driver replaces ViMax's two generator
  builders (`runner/vimax_media.py`), so the session budget, the choice of provider and the
  stored copies are the media server's, and ViMax holds no media key either.
- **A new ViMax harness is given the media server when it is made.** Without it a ViMax harness
  plans a film and renders none of it. It is attached once, at creation: an owner who switches
  it off or removes it keeps it that way, and a render then fails with a sentence the model can
  pass on.

## Installation

ViMax is opt-in. Add `vimax` to `HR_BACKENDS`; `HR_BACKENDS=vimax` alone gives a ViMax-only
installation. It is not in the default set because its tree is 73 distributions (numpy, OpenCV,
FAISS, LangChain and MoviePy among them): 656 MB on disk, installed in 41 to 65 seconds in the
measured runs (0.46.0's fresh installs: 656 MB, 41 and 58 seconds).

- It is installed into a venv of its own from `docker/locks/vimax.lock.txt`: the PyPI release by
  version and sha256, and every other distribution by hash, at the versions ViMax's own lock
  names. Nothing is built on the volume.
- `chardet` (LGPL-2.1-or-later), which ViMax declares and imports nowhere, is left out of the
  lock.
- After the install the driver looks, by name, for everything it takes from ViMax
  (`vimax_driver.py --check`), and the venv is kept only when all of it is there and the package
  reports the pinned version. A failed install leaves no venv behind.
- `HR_VIMAX_VERSION` selects another release (a leading `v` is accepted). `HR_VIMAX_SPEC`
  overrides where pip takes the package from (a mirror, a fork, a local tree), unlocked.

A base the catalog lists and this instance has not installed is reported as not installed: the
console does not offer it, and a turn on an existing harness built on it is refused with that
reason.

## Limits on spending

A film is paid for by the shot, and a turn that rendered says what it asked for and what that was
estimated at. A clip is priced by its length ([Video models](video-models.md)):
a `kling-v3` clip of 5 seconds is estimated at 0.56 USD (0.112 USD a second). ViMax's own default
for an idea is 3 to 5 shots.

- A film of two shots rendered through the console (2026-12-06) asked for 10 pictures and 2 clips
  of 5 seconds, and the media server's estimates for them came to 1.50 USD. Its model calls are
  not in that figure and were not measured.
- The first measured film (2026-12-02) had two such clips, so 1.12 USD by today's estimate. Its
  run recorded 3.36 USD, at the 1.68 USD a clip the catalogue then gave every length. Its 15
  pictures and its model calls were not measured.

| Setting | Default | What it does |
|---|---|---|
| `HR_MEDIA_SESSION_BUDGET_USD` | `25` | What one session may spend on media. The driver also looks before it starts: if the clips a scene needs cost more than what is left, it starts none of them. |
| `HR_VIMAX_MAX_CLIPS` | unset, no cap | The most video renders one turn may start: clips and transition videos. |
| `HR_VIMAX_PICTURE_MAX_BYTES` | `200000` | The size over which a picture is handed to ViMax as a JPEG (below). `0` hands every picture over as it was made. |
| `VIMAX_SOUND` | unset, silent | `1`, `true`, `on` or `yes`: the film's clips are asked for with sound (below). A clip with sound can cost more. |

- **Sound is asked for, never assumed.** Told nothing, the video models differ: one's clip is
  silent and another's has a sound track (measured 2026-12-06), so a film cut from both had sound
  in some shots. The driver says which the film is to be, silent unless `VIMAX_SOUND` asks for
  sound, and the media server then uses only a model measured for it
  ([Video models](video-models.md)). The sound is the video model's own, made with the picture
  from the same prompt: ViMax writes what is heard into each shot's prompt and keeps a clip's
  sound track when it joins the clips. There is no voice-over and no music added.
  - With sound, a `kling-v3` clip of 5 seconds is estimated at 0.84 USD (0.168 USD a second)
    beside 0.56 USD silent, and the look before the start holds the film against that price.
  - `VIMAX_SOUND` is not an `HR_` name, so a setup can set it among its own environment
    variables, for that setup. Set in the instance's own environment it holds for every setup,
    whatever a setup says: that is how an operator keeps films silent, or gives every film sound.
  - To a media server whose model for the clip does not say what its clip has by itself, the
    driver says nothing about sound, as before, and says so in the turn when sound was asked for.
- **A film is not started when nothing can make its clips.** Before the first picture is asked for, the
  driver asks the media server whether any model there can make a clip from one. When none can, the
  turn stops with the reason each connected model gave, before it makes a picture or a clip.
- **Clips of two models are joined in one size.** The models do not give the same frame for the same
  picture ([Video models](video-models.md)). The film has the size most of its clips have, the larger
  one where as many have each. A clip of nearly that shape is cropped to it by a few pixels; a clip of
  another shape is put whole on black. None is stretched.
- **Joining takes one clip and one encoder thread at a time** (`runner/vimax_join.py`), so its memory does not
  grow with the film. Clips that are alike are copied and not encoded again. Clips of different sizes or
  formats are encoded, one after another, and the turn shows how far it is.
  - A film is made to fit what a reply can carry (`HARNESS_RESP_MAX_FILE_BYTES`, 64 MB by default): clips
    are copied up to 25/32 of that, and above it they are encoded at a rate that fits. A film too long for
    that keeps its clips as they are. One that is then too large for a reply stays in the task's files, and
    the turn says where. To keep more films uncompressed, raise the setting.
  - The join knows how long the turn has. When the clips cannot be joined in the time left, it says so and
    ends there. Every clip is kept, and the next message goes on with the join alone.
- The look before the start is by the scene. ViMax renders a film of several scenes one after
  another and counts a scene's shots when it reaches it, so each scene is held against what is left
  then. A later scene that does not fit is not started, and the scenes before it are kept.
- Where one camera follows another's shot, ViMax renders a transition video and cuts a frame out of
  it to draw from. It costs what a clip costs and is no clip of the film. `HR_VIMAX_MAX_CLIPS` counts
  it; the look before the start does not, because how many a film needs is not known beforehand.
- The price the driver holds a scene against is asked for at the length it asks clips at.
- One call at a time goes to the media server, so the calls of one session never share a budget
  window.
- A clip is started from its first frame only.
- At most 6 reference pictures go with a picture. More is refused, not dropped.
- When the media server has no model that takes several references just then (the ones that do
  are standing down after a failure, and every other one takes one picture), it refuses the
  picture without charging for it. The driver then asks once more with ViMax's first reference
  alone, and the turn says the picture was drawn from its first reference only. Any other
  failure is not asked again.

## Sessions, tools and skills

- **Sessions.** ViMax keeps its own state (its session index, its plan, what it rendered) in
  the task's workspace, under `.vimax/` and `.working_dir/`. It rides the normal checkpoint, so
  a second turn remembers the first and a film can be changed in a later turn. Those two folders
  are ViMax's own and are not among the files a turn hands back.
- **A large picture is kept as a JPEG.** ViMax puts the pictures it chooses among into one request
  to its model: up to eight references and a frame's candidates. Measured through one provider
  (2026-12-06), a request holding 2.9 MB of pictures was answered and one holding 4.4 MB was
  refused, in words about something else ("missing or empty model in request"); the pictures
  were 0.8 to 1.7 MB each and the film stopped at its first frame. So the driver hands ViMax a
  picture over `HR_VIMAX_PICTURE_MAX_BYTES` as a JPEG of the same width and height (a smaller
  picture only when no quality fits). Ten pictures at the default are 2.7 MB in a request.
  - The media server keeps what it made. A picture ViMax passes on, as a reference for the next
    picture or as a clip's first frame, is sent by its media id, so what a model draws from is
    the original and not the smaller copy.
  - That holds for the frame ViMax chooses too. ViMax opens the candidate it chose and saves it
    again as `first_frame.png`, a file with other bytes. The driver knows a picture by what it
    shows as well as by its bytes, so that file is passed on as the media it was made as and is
    not uploaded.
  - What ViMax's model looks at, and what `films/` holds, is the JPEG.
  - **Not covered: a frame ViMax saved again is a PNG of its full size** (measured: 1.09 MB at
    1344x768). ViMax puts earlier frames among the references of a later one, so a film of many
    shots may still send a request over the size a provider takes. A film of two shots does not.
  - This is our choice (the driver's, not ViMax's): ViMax writes a picture as it is handed over
    and does not resize it. Where the provider's limit lies was not measured, only that it is
    between those two sizes.
- **What a film leaves.** When a turn ends, however it ended, the driver copies what a person
  would look at into `films/<ViMax's session name>/`, in ViMax's own layout
  (`runner/vimax_products.py`):
  - the film (`final_video.mp4`), every clip, every picture (portraits, the candidates a frame
    was chosen among, the frames), and any transition video;
  - what was written on the way: `story.txt`, `script.json`, `storyboard.json`,
    `characters.json` and each shot's `shot_description.json`.

  A picture is copied under the extension of what it is: ViMax names every picture `.png`,
  and one that holds a JPEG (a provider's, or the one above) is `.jpg` under `films/`.

  ViMax's records of its own run stay where they are (`render_status.json`, `selection.json`,
  the selector's output, the camera tree, the portraits' registry). A scene's own cut of a
  one-scene film is left out, since the film is the same thing. A turn that renders nothing
  copies nothing, and a file ViMax writes again is copied again.
- **Instructions.** The harness's instructions are added to the system prompt ViMax builds, as
  one more part of it.
- **ViMax's own tools** are offered as they ship, apart from the shell tool and the novel
  workflow. A tool switched off on the harness is taken out of ViMax's registry before the
  turn, so the model is never told it exists.
- **Three kinds of tool are added**, through the registry's own `register`
  (`runner/vimax_tools.py`):
  - **MCP tools.** Every tool of every MCP server on the harness is offered as
    `mcp__<server>__<tool>`, over each of the transports the other bases take:
    - **A remote server (Streamable HTTP).** The driver speaks to the runner's relay address,
      so the server's credential stays in the runner.
    - **A server that runs as a command (stdio).** The driver starts it in the workspace, with
      its command and arguments as given and never through a shell, and ends it, and anything
      it started, with the turn. It does not inherit the driver's environment. It gets a short
      list of what a program needs to run (`PATH`, `HOME`, the locale, the temporary folder, the
      turn's environment), less anything shaped like a credential, plus the server's own `env`.
      If you set a proxy address that contains a password, your own MCP command servers receive it.
      Every answer is bounded in size and in time. As on the other bases, the server can reach
      the network, and a process it starts that detaches itself into a session of its own
      outlives the turn.
    - **A server on the older SSE transport.** It reaches the driver through the runner's bridge,
      as for the bases whose client has no SSE.

    A server that does not answer is named in the turn with the reason
    (`system/mcp_unavailable`), and the turn runs without it.
  - **`ask_user`.** A question for the person ends the turn as `incomplete` with the reason
    `input_required`; the answer is the next turn's message. It is shown in the trace as
    `mcp__harnessrouter__ask_user`.
  - **`write_file`** (File Write in the console). UTF-8 text, inside the workspace only, 1 MiB
    at most. ViMax itself writes JSON files only.
- **A render's requests are shown.** Each picture and clip asked of the media server is a tool
  call in the trace, `mcp__media__generate_image` or `mcp__media__generate_video`, opened when the
  request is sent and closed with the media server's answer (its model, its estimate, the id of
  what landed) or with the reason it failed. A video's row says what ViMax wanted it for: its
  scene, its shot, and whether it is a clip or a transition. Asking after a job is not shown.
  - These rows count against the harness's step budget like any tool call. By ViMax's code, a
    film asks for three portraits for each character, two candidate frames for each shot and a
    clip for each shot. Measured on a film of two shots and two characters (2026-12-06): 12
    rows, 10 pictures and 2 clips, beside ViMax's own two tool calls. The default
    budget is 400 steps; a budget set below what a film needs stops the render part way, with
    what was already made kept and paid for.
  - When the turn ends it says how many pictures and videos it asked for and the sum of the media
    server's estimates for them. An estimate is the catalogue's, not a bill.
    A request the media server answered with an error is counted as asked and named as such, so the
    count is the number of rows the trace shows.
- **Skills.** ViMax reads none itself, so the base takes them as the Realtime base does, with the
  same two modules (`runner/vimax_skills.py` around `realtime_skills.py` and `realtime_shell.py`):
  each skill's name and description are listed in the instructions, `load_skill` returns one
  skill's instructions, and `read_skill_resource` one of its reference files. A plugin's skills
  arrive the same way.
- **`run_command`** (Shell in the console) runs one shell command in the task's workspace. It is
  the Realtime base's tool, with its bounds: the command runs in the task's sandbox as the session,
  with no network, with none of the turn's credentials in its environment, for at most 300
  seconds and what is left of the turn, 30 a minute and 200 a turn. It is offered only where the
  instance runs tasks in a sandbox and can keep a command off the network; elsewhere the turn says
  why it has none. ViMax's own `run_shell` has none of these bounds and stays withheld (our call).
  - A skill that carries scripts runs them with `run_command`, from the skill's folder in the
    workspace. On a turn without `run_command` such a skill is not offered, and the turn names it
    with the reason (`system/skills_unavailable`). A skill that is only instructions is offered
    everywhere.
  - No network means a command works on the files in the workspace: a film can be cut, subtitled
    or converted with the image's `ffmpeg`, and nothing can be fetched or sent.
- **Environments.** A setup's environment is taken, for `run_command`: its interpreter and packages
  are what a command finds, and the instructions carry the environment's section. It adds no
  network and no credential. Nothing else of ViMax reads it; the pipelines run in the base's own
  venv.

## Known limits

- **A cut is visible between shots.** ViMax draws a first frame for each shot on its own, and
  each clip starts from its own first frame, so the video model does not know how the clip before
  it ended. In one measured film a boat changes shape and place at the cut. In another the picture
  matches and the motion does not: the water is rippled to the end of the first shot and calm from
  the start of the second. This is how ViMax makes a film, and the driver does not change it.
- **A change to a film reaches what the model revises and what the session holds, nothing else.**
  ViMax's revision rewrites the one file it is pointed at. A film whose storyboard was revised to
  night has a story and a script that still say daylight (measured 2026-12-09), and a later change
  that has the script written again starts from those. See
  "Changing a finished film" under [Connections](#connections) for what the driver adds.
- ViMax draws three portraits for everything it takes for a character, objects included: 9 of
  the 15 pictures of the measured film.
- A render is one tool call of ViMax's loop, and the two measured films' turns took 531 and 328
  seconds, most of it inside that call. What the trace shows meanwhile is every picture and clip the driver asks
  the media server for, each as a tool call of its own: see
  [Sessions, tools and skills](#sessions-tools-and-skills). The steps between them (the script,
  the storyboard, choosing a frame) are model calls and are not shown.
- A turn hands back at most 25 files (`HARNESS_RESP_MAX_FILES`), the newest first. A film of two
  shots and two characters left 21 (measured 2026-12-06), and the turn handed back all 21. A longer film leaves more: the film itself is always among those
  handed back, and the rest are in the workspace under `films/`.

## Verification

The base's tests:

```sh
python -m pytest runner/tests/test_vimax_route.py runner/tests/test_vimax_backend.py \
  runner/tests/test_vimax_media_relay.py runner/tests/test_vimax_products.py
python -m pytest gateway/tests/test_vimax_catalog.py gateway/tests/test_vimax_media_attach.py
```

The driver's own tests import ViMax, so they run with the base's venv:

```sh
/data/agent-tools/vimax-venv/bin/python -m pytest runner/tests/test_vimax_driver.py \
  runner/tests/test_vimax_media.py runner/tests/test_vimax_tools.py \
  runner/tests/test_vimax_revision.py runner/tests/test_vimax_skills.py
```

The relay and route tests import the runner and run on Linux only. `test_vimax_tools.py` runs
its MCP client against a real local HTTP server, in both forms a server answers in (JSON and
SSE), and starts real stdio servers: the plugin matrix's probe, one that never answers, one
that writes without end to stderr, one whose answer is too large, and one that leaves a child
running. None of these needs a provider credential or pays for anything.

Measured on a self-hosted instance (2026-12-02 to 2026-12-15):

- Text turns: the instructions reach ViMax's prompt, usage is reported, and a second turn
  remembers the first.
- One film of two shots in one turn: 531 seconds, 15 pictures, 2 clips of 5 seconds, a film of
  10 seconds at 1284x716.
- One film of two shots asked for in the console, in one turn (2026-12-06), with the model and the
  pictures through one provider and the clips through another: 328 seconds, 10 pictures, 2 clips
  of 5 seconds, `final_video.mp4`. Every request was answered. The second shot's frame was drawn
  from three pictures. 21 files were under `films/` and the turn handed back 21.
- The same film asked for again (2026-12-06): 372 seconds, 13 pictures, 2 clips, estimates of
  1.62 USD, and 24 files handed back, one under the limit of 25. In the console's page the film,
  a clip and a picture each open beside the conversation and play or show there, and each
  downloads. The instance's stores held 15 records of a render and none of an upload: the frame
  ViMax saved again was passed on as the media server's own.
- A film with sound (2026-12-06, `VIMAX_SOUND=1` among the setup's own environment variables):
  both clips were asked for with `audio: true` and came with a sound track, from `kling-v3`
  started from a first frame, and the joined film kept it (10.04 seconds of picture, 10.11 of
  AAC sound). ViMax wrote the sound into each clip's prompt itself. Listened to: water and light
  rain in both shots, no jump in the sound at the cut.
- A finished film changed in a later turn of the same chat (2026-12-09), four runs of the same
  four messages on a film of one shot: the film, a question about it, "the same shot at night",
  and the shot list as a text file.
  - Before the driver's part: the model revised the storyboard and rendered; ViMax answered
    completed in 18 seconds, asked for no picture and no clip, and every film kept its digest.
  - With the stale files moved aside: 2 pictures and 1 clip made again, the portraits kept, an
    estimate of 0.64 USD against 0.98 for the first film, the new film and the one before it both
    handed back. The model had revised the story, the script was not written again, and the film
    was still in daylight.
  - With the script written again from a revised story: the same, and still daylight, since the
    session's requirement said "Daylight."
  - With the session's requirement and style shown after a revision: the model revised the
    storyboard, stored a corrected requirement with one more call to the planning tool (which
    made nothing), and rendered. The film is the same shot at night under one street lamp, and
    the shot list written in the next turn is the night's.
  - The same four messages on `gpt-5.5` (the fifth run): the model revised the story, stored a
    corrected requirement, and rendered with `force`, in that order. The script was written again
    from the story, 2 pictures and 1 clip were made again, the portraits were kept, and the film
    is the same shot at night under one street lamp. The estimates were 1.01 USD for the first
    film and 0.63 for the change. It called no skill and no command in any of the four turns.
- The support matrix's five scenarios on one provider, 72 models run and 68 passing
  (docs/support-matrix-notes.md).
- The support matrix's five scenarios on every connection (0.46.0, 2026-12-15): Vercel AI Gateway
  67 pairs, OpenRouter 66, the HarnessRouter API 64, TokenRouter 46, OpenAI 9, Anthropic 12, Google
  AI Studio 8 and Azure 9. Every pair passed all five on its first run except seven: five recycle
  answers about the artifact turn or garbled (three models: `nemotron-3-super`, `claude-haiku-4.5`,
  `claude-fable-5-1`; the two re-runs that could run passed, and all three are off the list),
  `gpt-6.2-sol` on the HarnessRouter API on rc.1, whose switch went to a Sol model that connection
  refuses (re-run after the Sol line was greyed: 5 of 5), and Google's own 503 on one model's
  artifact turn. The columns found the
  three connections that offered no ViMax model and the Sol pairs offered where they fail
  (docs/support-matrix-notes.md, "0.46.0: ViMax qualification").
- Before that film, five console turns stopped part way, and each cause is fixed here or in the
  media server's catalogue: the rows ViMax's redirected output swallowed, the account's count,
  the size of the pictures in one model request, and image models that were sent one input
  picture where three were asked for.
- The UHP conformance suite, class `full`, with the fixture memory provider: 110 pass, 0 fail,
  1 skip, run twice. The skip is ME-11, which needs a memory provider that declares `holds`.
  - 2026-12-03, on `gpt-5.4`, with another base installed beside this one: the base then refused
    an environment, and the suite read EN-07's on the other base.
  - 2026-12-09, on `gpt-5.5`, with this base alone and the suite as main has it: EN-07 is this
    base's own answer. The agent read the file at the environment's mount and its write there
    was refused.

- Skills and `run_command` (2026-12-09), on `gpt-5.5`, on two providers one after the other, the
  same three turns on each:
  - The instance could run commands: the runner's network filter installed in the container.
  - A skill that is only instructions: the answer held a word only the skill's body holds, and
    the turn recorded one `load_skill` call.
  - A skill with a script: the answer held the line only the script prints (a digest), and the
    turn recorded `load_skill` and `run_command`.
  - A command that tried the network and listed the names of its variables: the request failed
    inside the command and succeeded from the container outside it; no name was the driver's key,
    its job or the instance's key, and none had a credential's shape.

- An environment (2026-12-09), on `gpt-5.5`: built on the instance with one script and one declared
  pip package, and named by a harness on this base.
  - The instructions carried its section: asked for the project's command, the answer was the
    environment's entry line.
  - A command ran the project's script on the environment's package (the line only that prints),
    with `PROJECT_ROOT` at the mount. Its write into the environment failed, and it could not
    reach the network.
  - The same command on a harness without the environment found neither the script nor the mount.
  - Asked in one command to run the script and to write into the project, the model declined the
    whole command: its instructions say the project is read-only.

- Prompt-cache reads on a Claude model (2026-12-10), `claude-sonnet-5.5` through Vercel AI Gateway.
  ViMax sets no cache breakpoint of its own, and on the support matrix's twelve Claude rows nothing
  was read from cache. The base's route now asks the relay for the breakpoints it sets for the
  other chat bases. The same short skill question twice: the first turn read 7,152 of its 14,525
  input tokens from cache, the second 14,519 of 14,525.
- The runner's internal key file (2026-12-10). A command sees the file's path among its variables
  and cannot read it: the folder is root's alone (mode 700) and so is the file (600), a command
  runs as the session's own user, and `test -r` from a command in a turn answered no.
- A plan on `gpt-5.5` through TokenRouter (2026-12-10), the workflow named: taken to the storyboard
  in one turn, nothing rendered, no question asked.

- A film of two scenes and three shots (2026-12-10), on `gpt-5.5`, asked for as exactly that, with
  `HR_VIMAX_MAX_CLIPS=3`. The film came out, 15 seconds, over two turns and not one:
  - ViMax's planning wrote three shots for each scene. The render began on that plan and started
    three clips.
  - The model then read the plan, saw six shots where three were asked for, rewrote the plan's
    files itself with `run_command`, and rendered again with `force`. That render needed a clip
    more than the turn's limit allowed, so the turn ended without a film. Its answer said so, named
    the limit and the missing file, and said the render can go on in a later turn.
  - The next turn that rendered finished the film and kept the first scene as it was.
  - No request was refused for its size.
  - The media server's estimates: 2.19 USD for the first turn, 1.92 USD for the one that finished.
- A change to one shot of three (2026-12-10), in that same film: the last shot's leaf replaced by a
  bottle. The first scene's film was kept byte for byte, the second scene was rendered and the
  whole film joined; the bottle is in the last shot. The second scene had not finished before the
  change, so this run does not show how much of a finished scene a change to one shot makes again.
- A change to one shot of two in a finished scene (2026-12-11), on `gpt-5.5`: a film of one scene
  and two shots, then the last shot's leaf replaced by a bottle. The model revised that one shot's
  description and rendered without `force`.
  - Both shots of the scene were made again, not the one: 6 pictures and 2 clips, an estimate of
    1.36 USD against 1.69 for the first film. The portraits, the story, the script, the storyboard
    and the first shot's description were kept. This is what "a revision inside one scene reaches
    that scene" comes to: the scene is the smallest part made again.
  - The bottle is in the last shot. The first shot, drawn again from the same description, does
    not look as it did: the street of the first film became a model of a kerb on a white ground,
    in both shots.
  - The earlier film was kept and handed back beside the new one. The model's answer said the
    frames, the clips and the film were made again and did not say that the first shot was one of
    them.
- The console's settings for a harness on this base (2026-12-11), looked at by hand: the added
  skill is listed under Skills with the three that were there, `run_command` is among the 17
  tools, and Environment offers an environment built before, takes it, and goes back to none.
- A film on an instance whose one provider is Vercel AI Gateway (2026-12-11), on `gpt-5.5`, behind
  the console, with a public `https` address ([Video models](video-models.md)): one scene, two
  shots, asked for in one message. The film came out in one turn of 7 minutes, 10 seconds long,
  with no sound track.
  - Both clips were `bytedance/seedance-2.5` from a first frame, 5 seconds each. The vendor
    fetched each first frame by its link, through the console's sign-in gate, with no session.
  - With a public address set, the turn reached the instance's own media server by that address
    too, with the turn's credential.
  - 13 pictures and 2 clips; the media server's estimate was 1.52 USD, and the answer said so.
- A turn stopped by its step budget part way through a render, and the render asked for again
  (2026-12-12), on `gpt-5.5`: a harness with a budget of 12 steps, a film of two shots.
  - The first turn ended `incomplete` (`max_steps`) after ten pictures, with no clip started. The
    console said it had reached its step limit and where to raise it. Estimate 0.38 USD.
  - "Go on" in the same chat finished the film in one turn: the nine portraits were the same
    bytes as before, and only the frames and the clips were made (6 pictures, 3 videos, 1.92
    USD). The tenth picture of the first turn, asked for as the budget ran out, is not in the
    film's tree.
- A change to one of a film's characters (2026-12-12), on `gpt-5.5`: a film of two shots, then
  "the paper boat is blue, not red". The model revised `characters.json` and rendered with
  `force`.
  - ViMax's revision renamed the character, and three portraits were drawn under the new name.
    The other characters' portraits and the old boat's are the same bytes as before.
  - Every frame and clip of the scene was made again: 11 pictures and 3 videos, an estimate of
    2.06 USD against 2.20 for the first film. The boat is blue in both shots.
  - The earlier film was kept and handed back beside the new one.
- A film asked for as two scenes of three shots each (2026-12-12), on `gpt-5.5`, with
  `HR_VIMAX_MAX_CLIPS=8`: not finished in its turn.
  - ViMax's planning wrote six shots for each scene, twelve where six were asked for. The model
    rendered the plan as written, as the message asked.
  - Where one camera follows another's shot ViMax renders a transition video first, and each
    counts as a clip: the eight the turn could start were four shots and four transitions, all
    in the first scene. The turn's answer named the limit, said no film was made and that the
    render can go on in a later turn. Estimate 5.38 USD (26 pictures, 8 videos).
  - The same two-shot film cost 3 videos on this day's plans (one a transition) and 2 on
    2026-12-11's: whether a shot needs a transition is the plan's.

## What is not measured yet

- A plan a model has rewritten with `run_command`, outside ViMax's own revision, whose files still
  agree with each other: it renders, and ViMax's stale marks know nothing of such an edit. One whose
  storyboard and camera tree disagree is refused in words before the render (since 0.46.0).
- A plan asked for without naming which of ViMax's two workflows to use. Asked that way once,
  `gpt-5.5` asked the person which one, and the turn ended there, waiting for the answer.
- This base's row of the memories matrix (`scripts/support-matrix/memories`): an agent on the
  base remembering and recalling on a real engine.
- The family tour and the benchmark dimension. (The support matrix now has a column on every
  connection: 0.46.0, above.)
- A render after a revision that failed part way and was asked for again. Covered by tests with
  stand-ins for ViMax's pipelines, not run on them.
- A finished film of more than three shots (the one asked for on 2026-12-12 was stopped by the
  clip limit, below), and what a film's model calls cost.
- Which video model served the clips of the films measured before 2026-12-06. Since then the
  trace records it with each request.
- A film on an instance whose one provider's image-to-video model takes its first frame as a
  link and which has no public address ([Video models](video-models.md)): by the catalogue such
  an instance draws every picture and has no model for a clip. Not run.
