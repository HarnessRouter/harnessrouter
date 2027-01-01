# Support matrix notes, self-hosted instance, 2026-09-06

The tables in [support-matrix.md](support-matrix.md) were produced by `scripts/support-matrix` against the self-hosted test instance (a single container, owner trust, the runner beside the gateway), one provider at a time, three workers with one harness each (one worker for the free-tier key), five scenarios per harness x model pair: first turn, follow-up, model switch inside the column, artifact, recycle. A row that failed was re-run once and the first try is kept in its notes; nothing was inherited from the hosted run.

## 0.47.0: Dassi qualification (opt-in), the release matrix (2026-12-28)

Dassi (0.118.1, © Omnify Labs, opt-in: `HR_BACKENDS` must name `dassi`) was measured on this release's own candidates, rc.4, rc.5 and rc.7, on an instance of its own over one OpenRouter connection, five scenarios per model in one conversation. Its second scenario isn't a plain follow-up: the agent opens a public page in its browser and reads one value from it. Its fourth hands over a file it made. How files reach the person changed after rc.5, so the file turn was asked again on rc.7 for every model on the list; the other four turns keep the candidate they were asked on, which each row's note names.

### Columns

| Provider | Dassi |
|---|---|
| OpenRouter | 87 models measured; 81 pass all five and are offered |
| every other provider | not run |

**Off its list.** gpt-5.6-terra, gpt-6-luna, grok-4.3, grok-4.6, llama-3.3-70b and gemini-3.5-flash-lite failed on two candidates. step-5-preview and muse-ember-1.1 have no route on OpenRouter, so nothing measured them.

### The other steps (docs/harness-verification.md)

| Step | Dassi |
|---|---|
| 2. Custom harness | not applicable: its standalone build takes no MCP servers and no skills. Instructions reach every turn, and a tool switched off is an instruction to the agent, not a lock |
| 3. Plugin matrix | not applicable, for the same reason |
| 4. Family tour (one conversation, every family) | pass on 0.47.0-rc.5: 14 of 14 families |
| A real task | pass on 0.47.0-rc.5: a table from a public practice shop into a CSV, then, after a restart of the server, one more column in the same task |
| What the browser may open | pass on 0.47.0-rc.7, in the finished image: files on the machine, Chromium's own pages, this machine's and private addresses stay closed, a website's own download doesn't reach the task, and nothing of the browser is left after a turn |

### What this qualification does NOT cover

* Providers other than OpenRouter, and a custom endpoint.
* Pages behind a sign-in, and uploads to a real website.

## Kimi K3.2 Flash and Hunyuan Hy4.1 Flash (2026-12-25), measured on every base that offers them, on two connections

| Model | Id on OpenRouter and Vercel | List price per million tokens: in / out, cache read |
|---|---|---|
| kimi-k3.2-flash | `moonshotai/kimi-k3.2-flash` | $0.30 / $1.20, $0.006 |
| hunyuan-4.1-flash | `tencent/hy4.1-flash` | $0.07 / $0.281, $0.003 |

**Where they are offered.** On the 28 bases that offer Kimi K3.1 Pro and Hy4, just before them; not on ViMax. No default changed. TokenRouter's and LLMTR's lists carry neither. Kimi K3.2 Flash always thinks, so thinking Off runs it at Low.

**Live turns, 2026-12-25**, on a throwaway instance (the published 0.46.15 with this catalog change), one connection at a time, with claude-haiku-4.5 as the model switched to. The same five steps as for Claude 5.6 below.

| Connection | Passed, all five steps | Passed, without a tool step | Failed | Not run |
|---|---|---|---|---|
| OpenRouter | 54 | aider x both | none | none |
| Vercel AI Gateway | 54 | aider x both | none | none |

- cline's turns name no served model, so its four pairs passed without that check. On every other pair the record names the model asked for.
- One conversation per pair, without a repeat. Pictures and video as input were not tried.

## Claude Opus 5.6 and Sonnet 5.6 (2026-12-23), measured on every base that offers them, on three connections

**What was read.** On 2026-12-23: Anthropic's [models overview](https://platform.claude.com/docs/en/about-claude/models/overview), [pricing](https://platform.claude.com/docs/en/about-claude/pricing) and [data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention) pages, OpenAI's [models page](https://developers.openai.com/api/docs/models) and changelog, Google's [Gemini models](https://aistudio.google.com/docs/models) and pricing pages, and the lists of OpenRouter, Vercel, TokenRouter and LLMTR. Prices are list prices per million tokens, no markup.

| Model | Vendor's id | Released | List price: in / out, cache read | Cache write | Carried by |
|---|---|---|---|---|---|
| claude-opus-5.6 | `claude-opus-5-6` | 2026-12-21 | $4 / $20, $0.20 | $5 (5 minutes), $8 (1 hour) | Anthropic, Bedrock, OpenRouter, Vercel, TokenRouter, LLMTR |
| claude-sonnet-5.6 | `claude-sonnet-5-6` | 2026-12-21 | $2 / $10, $0.10 | $2.50 (5 minutes), $4 (1 hour) | Anthropic, Bedrock, OpenRouter, Vercel, TokenRouter, LLMTR |

Both cost what their 5.5 siblings cost. Both always think: a harness set to thinking Off runs them at Low, and Settings says so. Claude Opus 5.6 needs 30-day data retention turned on in the Anthropic account behind the connection; an account without it is refused, and the turn names the setting.

**Where they are offered.** On every base that offers their 5.5 siblings, just before them, and claude-opus-5.6 on goose too, which offers no earlier Opus 5. No default changed.

**Live turns, 2026-12-23**, on a throwaway instance built from this change, one connection at a time, each model on its own session with claude-sonnet-5.5 as the model switched to. Five steps: a first turn, a follow-up that had to run the shell and give back a value only the shell could produce, a switch of model, a file, and a recall after the sandbox was let go. A pass needs the right answer, the connection under test and the model asked for.

| Connection | Passed, all five steps | Passed, without a tool step | Failed | Not offered there | Not run |
|---|---|---|---|---|---|
| Vercel AI Gateway | 58 | aider x both | none | none | none |
| OpenRouter | 58 | aider x both | none | none | none |
| Anthropic | 51 | aider x both | agentzero x claude-sonnet-5.6, now not offered there | cheetahclaws x both, dcode x both, jcode x both | none |

- aider has no shell tool of its own, so it has no tool step.
- qwen and zcode with claude-sonnet-5.6 on Vercel failed the tool step once each (the model said its shell returned nothing), then passed 2 of 2 on the repeat, as claude-sonnet-5.5 did. The cause of the first failures is not known. Both passed on OpenRouter and Anthropic.
- agentzero with claude-sonnet-5.6 on a direct Anthropic connection: Anthropic declined the first turn 4 of 4 (`finish_reason content_filter`), while claude-sonnet-5.5 passed 2 of 2 in the same run and claude-opus-5.6 passed. The pair is not offered on that connection. It passes on Vercel and OpenRouter.
- jcode on a direct Anthropic connection runs only the Claude ids in its own list, and the pinned release lists neither model. cheetahclaws and dcode have no direct Anthropic connection. If you have another connection that serves the model, the turn runs there instead; the turn's record names it.
- Not measured here: Bedrock, TokenRouter and LLMTR. Those rows follow the providers' own lists.

**Not added.**
- OpenAI: gpt-6.2-cyber and the healthcare models are for approved organizations only, and chat-latest is not recommended for the API. The current general models were already here.
- Google: every current Gemini text model was already here. Gemini Live 1 is a voice model and needs a call test of its own.

## Versions

The run started on v0.13.5 and finished on v0.13.13. Every release between them came out of a finding below and was deployed on the instance behind a live-turn gate before the next column: 0.13.5 (local blob store lists by prefix), 0.13.6 (read caches, the word "refused" is not a key refusal), 0.13.7 (a Codex history kept whole under the same account, finished turns release their process handle), 0.13.8 (a Google key can be saved, qwen drops gpt-5.3-codex, a task reopened by URL keeps its model, the broker resends a Google request without the refused field, a self-hosted sandbox reaches the broker on loopback), 0.13.9 (opencode's base carries /v1), 0.13.10 (the relay's base carries its API version), 0.13.11 (the claude CLI strips it), 0.13.12 (a checkpoint that cannot be restored aborts the turn), 0.13.13 (owner trust normalises an Azure base like the broker).

## 0.46.0: ViMax qualification (opt-in), the release matrix (2026-12-15)

ViMax (1.2.0, MIT, opt-in: `HR_BACKENDS` must name `vimax`) was measured on this release's own candidates, rc.1 to rc.6, on instances seeded with the test instance's connections and holding one connection each (isolation by deletion), five scenarios per harness × model pair, setups made with no memory. Every scenario is a text turn; ViMax's films are measured on their own (below). Rows recorded on an earlier candidate stand where nothing that changed since could touch them: the fixes after rc.2 change which connections offer ViMax (4 below), how a picture is declared and asked for (2 and 6), the largest request the relay takes (3) and a plan's check before a render (5), and no text turn sends a picture or renders. Vercel AI Gateway and OpenRouter were measured on rc.1; the HarnessRouter API, TokenRouter and OpenAI on rc.2; Anthropic and Azure on rc.4; Google AI Studio on rc.4 and rc.5.

These columns replace #815's Vercel column ("vimax: the first provider column, Vercel (2026-12-08)" further down). Its 67 pairs that were in ViMax's list when this matrix ran were measured again; its five other records stay, as the record of why those models are off the list.

### Columns

| Provider | ViMax |
|---|---|
| Vercel AI Gateway | 67 pairs, 334 of 335 on the first run; the one row that failed, nemotron-3-super's recycle, answered a garbled sentence, and its re-run passed 5 of 5 |
| OpenRouter | 66 pairs, 329 of 330; claude-fable-5-1's recycle answered about the artifact turn ("The file `hello-vimax.txt` now actually exists …") instead of the first message's word. Not re-run |
| HarnessRouter API | 64 pairs, 317 of 320 on the first run. claude-haiku-4.5's recycle answered the artifact turn's `HELLO`, and its re-run passed 5 of 5. gpt-6.2-sol's first run, on rc.1, switched to gpt-6.1-sol, which this connection refuses with function tools (a 400 on the turn, fix 1), and its recycle then found that turn still running; re-run after fix 1, its switch went to gpt-6-sol and it passed 5 of 5 |
| OpenAI | 9 pairs, 45 of 45 |
| Anthropic | 12 pairs, 60 of 60, after fix 4, through Anthropic's OpenAI-compatible surface |
| Google AI Studio | 8 pairs. Seven pass 5 of 5 (35 of 35), after fix 4. gemini-4-hydrogen's artifact turn failed on Google's own 503 on three runs (below) |
| Azure OpenAI | 9 pairs, 45 of 45, after fix 4 |
| TokenRouter | 46 pairs, 228 of 230: claude-fable-5-1's and claude-haiku-4.5's recycle answered about the artifact turn. Their re-run stopped on its first turn because the test instance's TokenRouter key had no credit left (403 `insufficient_user_quota`); it measured nothing and is not recorded |
| LLMTR | not run: no LLMTR connection on the test instance |

### The other steps (docs/harness-verification.md)

| Step | ViMax |
|---|---|
| 2. Custom harness (own skill whose script must run, own MCP server, a tool switched off) | pass on 0.46.0-rc.6 (16 s): the setup's own skill reached the model and its script ran (`load_skill matrix-stamp`, then `run_command`; `stamp.txt` written), `todo_write` was switched off and never called, and the deepwiki MCP server was called (`mcp__deepwiki__read_wiki_structure`, 12 s) |
| 3. Plugin matrix (skill, stdio MCP, rows, SSE, HTTP) | on 0.46.0-rc.6, skills and HTTP pass (7.1 s each, each with its own probe token). stdio MCP, rows and SSE could not reach their server (`the MCP server "probe" could not be reached`): ViMax's driver spoke Streamable HTTP only. Fixed: a stdio client in the driver, and SSE through the runner's bridge. On 0.46.0-rc.7, rc.8 and rc.9, 5 of 5 (skills, stdio MCP, rows, SSE and HTTP) |
| 4. Family tour (one conversation, every family) | on 0.46.0-rc.6, 9 of 12 families in one conversation, each turn served by the family asked for: claude-sonnet-5, gemini-3.5-flash, grok-4.5, deepseek-v4-flash, kimi-k3, qwen3.8-flash, glm-5.3-flash, step-3.7-flash and hunyuan-4-flash. mistral-medium-3.5 and nemotron-3.5-lightning said the deck was saved and called no tool; gpt-5.4-mini stopped to ask the person. muse-spark-1.1 and llama-3.3-70b were skipped: not offered on this base. On 0.46.0-rc.7, with every family ViMax offers, 10 of 13: deepseek-v4-flash and kimi-k3, which had passed on rc.6, said the change was made and called no tool, and step-3.7-flash then ran eight tools and answered that the earlier claims of success were wrong. The cause was the driver's, not the models': ViMax keeps each earlier turn as the request and its final sentence, so a model saw answers with no work behind them. On 0.46.0-rc.8 each saved answer ended with the tools its turn ran, and models copied that line into their own answers, some with tools they had not run, so the person saw a false line. On 0.46.0-rc.9 the driver's note is on each saved request instead ("[System note: the reply to this message ran: run_command ×3.]"), a note a model writes is stripped before the person sees the answer, and the instructions say never to write one. There, 13 of 15 families in one conversation, each re-measured model right after a family that passed: kimi-k3, mistral-medium-3.5, deepseek-v4-flash, mimo-v2.6-flash and seed-2.1-turbo passed. nemotron-3.5-lightning said a change was saved and called no tool for the third time, after eight turns that each carried a true note, and is off ViMax's list. step-3.7-flash asked which footer text the tour meant: the tour's own edit said "Slide 1 of 1" while every turn also sets the footer to its marker. That edit is now a separate label. No answer the person saw carried a note (16 of 16). On 0.46.0-rc.10, with the corrected edit, 14 of 14 families passed in one conversation, step-3.7-flash among them |
| 6. A pass through the console (Playwright, four widths) | pass on 0.46.0-rc.6: ViMax's mark, the chip "Harness default (gpt-5.5)", 67 of 67 listed models runnable (before the removals below); on 0.46.0-rc.7, 61 of 61; on 0.46.0-rc.9, 63 of 63 (before nemotron-3.5-lightning left), `haiku.md` written and its card shown, and a switch to gpt-6.2-sol kept the thread: it named the file and said it could not verify the first line without opening it. Clean at 1024, 768 and 390 |
| Fresh volume (`HR_BACKENDS=vimax` only, no seed): install, second start, root boundary, licences, secret-canary gate | holds on rc.5 and rc.6: ViMax's venv is 656 MB on disk, installed in 41 to 58 s on the first start; the second start installs nothing; clean (1 of 1, not blind; the model and the MCP server reached) |
| Films: one very short film per model in ViMax's list, and one longer film changed round by round by a different model family | **Short films:** one scene, one shot, 5 s, silent, at most one clip. 37 of the 62 models in the list had made one when this was written: 36 on release candidates of 2026-12-15 (2 to 13 pictures each, estimated at $0.63 to $1.87, half of them under $0.83), and gpt-5.5 a 15 s film of three shots on 0.46.0-rc.11 and rc.12. The other 25 are named under "What this qualification does NOT cover". **Longer film:** 20 s, two scenes, four shots, changed in one conversation by four other families. claude-sonnet-5.5 made its change, after three answers that said the instance's limit of four clips had stopped it. grok-4.7 made its change and joined the shots itself. gemini-3.1-pro-preview stopped at the limit of tool calls, and deepseek-v4-pro had not finished after 40 minutes; both left the earlier film as it was. **One shot changed:** on 0.46.0-rc.12, with gpt-5.5, the files of the other two shots stayed the same byte for byte, and the estimate was $1.10 |

### What the matrix found and what was done

Product faults, each fixed in this release and pinned by a test built from the measured lines:

1. **The Sol line failed on the channels that refuse it with function tools.** ViMax sends its tool list with every request, and OpenAI direct, Azure and TokenRouter refuse gpt-6.1-sol and gpt-6.2-sol in that shape; the HarnessRouter API refuses gpt-6.1-sol. ViMax's model menu still offered those pairs, so the turn failed on send: the HarnessRouter API's switch from gpt-6.2-sol to gpt-6.1-sol answered 400 "'reasoning_effort' does not support 'none' with this model", while the same switch ran on Vercel. Those pairs are now greyed for ViMax, as they are for fx (`gateway/tests/test_vimax_catalog.py`).
2. **Claude refused ViMax's frames.** ViMax names its frames `.png`, and a frame large enough to be sent as a JPEG went out declared `image/png`. Every Claude model refused it ("The image was specified using the image/png media type, but the image appears to be a image/jpeg image"), so a film stopped at its first frame. Found by the film runs. The relay now declares an inline picture as the type its first bytes say (PNG, JPEG, GIF, WebP) when the two disagree, on ViMax's route only (`runner/tests/test_vimax_route.py`).
3. **A request body is capped before it is read.** Both of the runner's relays took a request's stated length at its word. A body over 32 MiB is now refused with 413 before a byte is read, far above a real request (ViMax's pictures and a long history are a few MB). Found in review, not by a turn (`runner/tests/test_relay_body_cap.py`).
4. **An Anthropic, Azure or Google AI Studio connection offered no ViMax model.** On an instance holding only one of them, the menu showed 0 of ViMax's 67 models, so a person with only one of those keys could not use the base at all. ViMax is now wired to all three, as kimi, JiuwenSwarm and fx are; the three columns above are the measurement (`gateway/tests/test_vimax_catalog.py`, `runner/tests/test_vimax_backend.py`).
5. **A plan edited by hand crashed the render.** Asked to fit the session's spending limit, gemini-3.5-flash-lite cut a storyboard to one shot with a shell command, leaving the camera tree and the shot descriptions naming the shots it had cut, and ViMax's render failed with "list index out of range". A plan whose files disagree is now refused in words before the render, naming the file and how to change a plan, and a revision call that also carries an idea now revises instead of planning afresh. Found by the film runs (`runner/tests/test_vimax_revision.py`).
6. **One failed picture could stop every film on an instance for 30 minutes.** ViMax draws a frame from several reference pictures (three in the films measured). Only two picture models take several, and the media server stands a model down for 30 minutes after a picture it charged for and did not return; every other model takes one. So once each of the two had failed, every frame with several references was refused until they came back. ViMax now asks once more with its first reference alone, and only on that refusal (nothing ran, nothing was charged); the reply says the picture was drawn from its first reference only. Any other failure, and the session's spending limit, end the picture as before (`runner/tests/test_vimax_media.py`).

Not this product's:

* **gemini-4-hydrogen, Google AI Studio, artifact.** Google answered 503 UNAVAILABLE, "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.", on the long artifact turn of three runs (08:13, 08:23 and 08:43 UTC). The first turn, the follow-up and the switch passed on each run, gemini-4-neon's switch to it passed, and it passed 5 of 5 through Vercel, OpenRouter and the HarnessRouter API. Read as Google's capacity for that model on that day.
* **The recycle misses.** Asked after a recycle for the first message's word, nemotron-3-super answered a garbled sentence (Vercel), claude-haiku-4.5 answered the artifact turn's `HELLO` (the HarnessRouter API and TokenRouter; #815's Vercel column saw the same on its first try), and claude-fable-5-1 answered about the file it had written (OpenRouter and TokenRouter). Each passed 5 of 5 on another connection, and the re-runs that could run passed. The saved conversation was not lost: the misses are the models' answers. A base offers only what runs every time, and a later pass does not erase a measured miss, so all three are off ViMax's list (`_NOT_OFFERED["vimax"]`, with each miss written beside it), as fx's three were. One more is off it after the family tour (step 4): gpt-5.4-mini, which stopped to ask the person on the tour's second turn. mistral-medium-3.5 and nemotron-3.5-lightning, which said a deck was saved and called no tool, stay offered: the same miss on two models that had passed showed it was the driver's (step 4), and a product bug is fixed and re-measured, never a reason to drop a model. nemotron-3.5-lightning missed a third time on the fixed driver and is off it too. ViMax offers 62 models.
* **TokenRouter's last re-runs.** The test instance's TokenRouter key ran out of credit during them; the provider answered 403 `insufficient_user_quota`.

**Prompt cache, Claude.** Through Vercel AI Gateway and OpenRouter all twelve Claude rows read prompt cache: the relay's breakpoints that ViMax's route now asks for (`vimax_backend.RELAY_FLAGS`) work there, which #815's column found missing. Through Anthropic (12 of 12), the HarnessRouter API (12 of 12) and TokenRouter (10 of 11, all but claude-haiku-4.5) they read none, the same as fx on those three connections; listed among each column's findings in docs/support-matrix.md.

### What this qualification does NOT cover

* A short film by 25 models of the list: gemini-4-neon, gemini-3.5-flash-lite, deepseek-v4-flash, kimi-k3, qwen4-max, qwen3.8-max, qwen4-35b-a3b, qwen3.8-flash, qwen3.8-omni-flash, qwen3.8-27b, qwen3.7-max, qwen3.7-plus, glm-5.4, glm-5.3, glm-5.3-flashx, glm-5.3-flash, mistral-large-4, mistral-medium-3.5, step-5, step-5-preview, step-3.7-flash, hunyuan-4, hunyuan-4-flash, mimo-v2.6-flash and seed-2.1-turbo. gemini-3.5-flash-lite tried twice and finished none (the limit of tool calls, then the limit of clips). gemini-4-neon answered once that it could not help. deepseek-v4-flash, kimi-k3, qwen4-max and qwen4-35b-a3b lost their one try to a picture provider that did not answer. The others were not tried. All 25 passed the five scenarios above.
* TokenRouter's claude-fable-5-1 and claude-haiku-4.5 were not re-run (the key's credit, above), and OpenRouter's claude-fable-5-1 was not re-run. All three models are off the list, so no re-run would put them back.
* A custom OpenAI-format connection was not measured.
* deepseek-v4.1-flash-1214, added in 0.45.3 after these columns ran ("Models added 2026-12-15" below), is not in ViMax's list: no ViMax column has measured it, and ViMax offers only what its own columns measured. Its 28 other bases offer it.
* mistral-5-flash and mistral-5-nano, added in 0.45.4 ("Models added 2026-12-17" below), are not in ViMax's list for the same reason. Their 28 bases offer them.

## 0.45.0: fx, the release matrix (2026-12-13)

fx (`vercel-labs/fx` 0.0.20, opt-in; its qualification against recording stand-ins is "fx qualification" further down) was measured on this release's own candidates, rc.1 to rc.10, on instances seeded with the test instance's connections and holding one connection each (isolation by deletion), five scenarios per harness × model pair, setups made with no memory. Rows recorded on an earlier candidate stand where nothing that changed since could touch them: the relay repairs below change only a stream fx was refusing outright, and the notice change only what a reply shows. Google, Azure and the HarnessRouter API were measured with rc.6's runner; rc.7 only takes three models off fx's list (below). TokenRouter was measured last, with rc.9's runner (its two repairs, 7 and 8 below), after the test instance's expired TokenRouter key was replaced; on rc.9 the test instance also ran fx once on each of the ten fx models it routes to TokenRouter, 50 of 50. rc.10 changes only which of fx's own notes a reply shows (9 below).

### Columns

| Provider | fx |
|---|---|
| Vercel AI Gateway | 77 pairs, 379 of 381 on the first run; the two rows that failed passed 5 of 5 on their re-run, and both models are off fx's list (below) |
| OpenRouter | 78 pairs, 385 of 386 on the first run; the one row that failed passed 5 of 5 on its re-run, and the model is off fx's list |
| HarnessRouter API | 77 pairs, 384 of 385; the one row that failed is muse-spark-1.1's recycle, and the model is off fx's list |
| OpenAI | 9 pairs, 45 of 45 |
| Anthropic | 12 pairs, 60 of 60, through Anthropic's OpenAI-compatible surface |
| Google AI Studio | 9 pairs, 45 of 45, after two relay repairs (below) |
| Azure OpenAI | 9 pairs, 45 of 45, after a relay repair (below) |
| TokenRouter | 49 pairs, 245 of 245, after two relay repairs (below). With the expired key the first turn failed with the product's own refusal naming the key, so the column waited for a new key |
| LLMTR | not run: no LLMTR connection on the test instance |

### The other steps (docs/harness-verification.md)

| Step | fx |
|---|---|
| 2. Custom harness (own skill whose script must run, own MCP server, a tool switched off) | pass: the script ran, `web_fetch` was withheld and never called, the deepwiki server was called |
| 3. Plugin matrix (skill, stdio MCP, rows, SSE, HTTP) | 5 of 5 |
| 4. Family tour (one conversation, every family) | 13 of 13 on a Vercel-only instance, each turn served by the family asked for; llama-3.3-70b is not on Vercel |
| 6. A pass through the console (Playwright, the test instance at four widths) | pass on rc.6, rc.7, rc.9 and rc.10: fx's mark, "Harness default (claude-sonnet-5.5)", every listed model runnable (80 of 80 on rc.6; 77 of 77 from rc.7, the three models below gone from the menu), a file written and its card shown, a switch to gpt-6.2-sol kept the thread. On rc.9 and again on rc.10, one task was switched through all sixteen of fx's model families and back to Claude, and the same one-slide deck was given a new colour theme at every switch. 17 of 17: each turn was served by the family asked for, each deck carried the colours asked for, and its card opened a preview in those colours |
| Fresh volume (`HR_BACKENDS=fx` only, no seed): install, second start, root boundary, licences, secret-canary gate | holds; clean (1 of 1, not blind) |
| What a session can read | as its session user: `/run/hr-secrets` and `/data/secrets` denied, `/data/secret-key` absent, the runner's key file root-only, no instance or provider secret among its environment's names |

### What the matrix found and what was done

Product faults, each fixed in this release and pinned by a test built from the measured lines:

1. **Google: every tool call failed.** fx's chat parser refuses a streamed tool-call delta that has no `index`, and Google's OpenAI-compatible surface sends none (measured straight at generativelanguage.googleapis.com: `tool_calls:[{extra_content, function, id, type}]`). The artifact turn, the first that calls a tool, failed after 176 s with "fx ended the run with InvalidChunk" while every plain turn passed. fx's route now asks for the relay's existing repair (`tool_index_fill`, vibe's).
2. **Google: the same turn then failed on its finish.** Google ends an answer that called a tool with `finish_reason: "stop"`; fx holds an answer with tool calls to finish `tool_calls` ("InconsistentFinishReason", 183 s). A new relay repair, `tool_finish_fix`, rewrites that `stop` on fx's route; a plain answer's `stop` is untouched. After both: 45 of 45, the artifact turn in 8 s.
3. **Azure: every turn failed, the first included.** Azure opens every chat stream with a chunk that has no choice and no usage (`choices: []` with its `prompt_filter_results`, measured straight at the resource), and fx refuses a choiceless chunk before the answer has finished (InvalidChunk, 157 s). A new relay repair, `choiceless_drop`, drops such a chunk on fx's route; the usage trailer and every chunk with a choice are kept.
4. **A note about fx's own prompt closed every reply.** "Note: [context] skill descriptions shortened: 3; source=compiled default" — fx's context notice, which its own interface shows only in its most verbose view (captured from the pinned binary). Those notices are no longer shown; a notice about the turn itself, such as a retry, still is.
5. **A resume id was joined into a path unchecked** (CodeQL): it is now held to the session identifier's token rule before any path is built.
6. **fx draws its own mark** in the console: the icon fx.sh serves (the repository ships none).
7. **TokenRouter: a Claude tool call after text failed.** TokenRouter numbers a Claude tool call by its place among the answer's content blocks, so a call that follows a sentence arrives as `index` 1 with no call 0 (measured straight at api.tokenrouter.com: claude-fable-5.2, 3 of 3; claude-sonnet-5.5 numbered the same call 0). fx refuses a gap in an answer's call numbering (InvalidToolName): claude-fable-5-2's artifact turn failed after 4 s, and claude-opus-5.5's the same. A new relay repair, `tool_index_dense`, numbers the calls from 0 in the order they came on fx's route; a stream already numbered so is untouched.
8. **TokenRouter: every Gemini tool call failed on what follows its finish.** After the chunk that carries the call and finishes `tool_calls`, TokenRouter's Gemini sends a choice with `content: ""` and then one finishing `stop`, both with `usage: null`, before its usage trailer (measured straight at api.tokenrouter.com: gemini-3.7-flash, 2 of 2). fx takes nothing after a finish but a chunk with usage (InconsistentFinishReason): gemini-3.7-flash's artifact turn failed after 188 s, 3.6-flash and 4-neon the same. fx's route now also asks for the relay's existing `plain_stream` repair (opensquilla's): after a finish, a chunk without usage is dropped and one with usage goes as the bare trailer.
9. **TokenRouter: every answer ended with a note about the model's name.** TokenRouter answers a routed id in its own spelling: `anthropic/claude-fable-5.2` comes back as `claude-fable-5-2`, and gemini-4-neon, grok-4.7 and glm-5.4 come back without their vendor prefix. fx warns about every such difference, so on rc.9 every answer on those four models ended with "Note: requested model "anthropic/claude-fable-5.2", but the server answered with "claude-fable-5-2"". That was measured on the test instance, in one task through every family. The runner now judges the pair by its own substitution rule. One model spelled two ways is not shown; a different model, however it is spelled, still is.

Through TokenRouter, Claude models other than claude-haiku-4.5 read no prompt cache on fx, as on JiuwenSwarm, docker-agent and fast-agent through the same connection: a trait of the provider, listed among the TokenRouter findings in docs/support-matrix.md.

Off fx's list, each failing on a first try (its re-run passed, and a base offers only the models that run every time):

* `muse-spark-1.1`: asked to reply with the literal `M1-muse-spark-1.1`, or after a recycle to repeat it, it answered `M1-claude-sonnet-4.1` or `M1-claude-spark-1.1`, a word nowhere in the request: Vercel, OpenRouter and the HarnessRouter API, once each (#876's own run saw the same). Z Code is off it for the same rewrite.
* `glm-5.3-flash`: asked after a recycle for the first message's word, it answered the artifact turn's `DONE` (Vercel), with the whole conversation in its input.
* `grok-4.20`: on the artifact turn it narrated the write ("Creating hello-fx.txt … Next: calling write_file tool") and called no tool, so there was no file, and the console said so (Vercel; #876's first run, the same).

"fx qualification" below is #876's own record of how each driver claim was measured against stand-ins. Its "What this qualification does NOT cover" is superseded by the columns above, except the custom OpenAI connection, which this release did not measure again.

## GPT-6.3 Astra (2026-12-11, the day OpenAI released it), measured on every base that offers it (24 of 24 turns; full matrix 120 of 120)

**What was read.** On 2026-12-12 (UTC): OpenAI's pricing page, its models page and its announcement, and the aggregators' own lists, OpenRouter's `/api/v1/models` and Vercel's `/v1/models`. `gpt-6.3-astra` is the 6.3 line's only model; there is no 6.3 Sol. OpenAI gives a 1.05M-token context, 128K output tokens and function tools, and says it is available through the Responses API. It publishes no dated snapshot id. OpenRouter's canonical id is `openai/gpt-6.3-astra-20261211`, its dated alias of `openai/gpt-6.3-astra`.

| Model | Released | List price: in / out, cached | Above 272K prompt tokens | Cache write | Carried by |
|---|---|---|---|---|---|
| gpt-6.3-astra | 2026-12-11 | $8 / $40, $0.40 | $16 / $60, $0.80 | $10 (30 minutes), $20 (12 hours) | OpenAI (`gpt-6.3-astra`), OpenRouter and Vercel (`openai/gpt-6.3-astra`) |

Prices are list prices per million tokens, Standard, no markup, the same as gpt-6.2-astra's. They are written beside the gateway's catalog and pinned by `gateway/tests/test_gpt_6_3.py`.

**Where it is offered.** On the 8 bases that offer `gpt-6.2-astra` (codex, hermes, pi, dsh, opencode, omp, kilo, mimo), just before it, and first in the OpenAI family's model order. It is Responses-only, as gpt-6.2-astra is, so no chat-only base lists it. No default changed. The vision and text-only sets, and the reasoning levels in `runner/reasoning.py`, wait for a measurement.

**Not carried.**
- Azure OpenAI: gpt-6.2-astra answered `DeploymentNotFound` in its measurement ("GPT-6.2 Astra and Sol", below), and no Azure catalog entry for 6.3 was read.
- TokenRouter: it answered gpt-6.2-astra with `404 model_not_found`, so 6.3 is held in `_TOKENROUTER_NO_CHANNEL`.
- LLMTR: its list was not read for 6.3.

6.3 was not measured on any of the three.

**Live turns.** 24 of 24 on 2026-12-12 between 01:15 and 01:19 UTC, on the test instance running 0.44.7-rc.1 (this branch). One real
turn per base and connection: the turn had to call its shell tool once to run `echo <codeword>` and reply with what it printed, and the
model the provider served, read back from the session's turn record, had to be the one asked for, with no fallback or substitution.
Every session was deleted by its id afterwards, and the model's route on the instance was restored to what it was.

| Base | OpenAI (`gpt-6.3-astra`) | OpenRouter (`openai/gpt-6.3-astra`) | Vercel AI Gateway (`openai/gpt-6.3-astra`) |
|---|---|---|---|
| codex | pass, 6 s | pass, 5 s | pass, 5 s |
| hermes | pass, 10 s | pass, 8 s | pass, 10 s |
| pi | pass, 4 s | pass, 4 s | pass, 4 s |
| dsh | pass, 6 s | pass, 6 s | pass, 6 s |
| opencode | pass, 9 s | pass, 9 s | pass, 8 s |
| omp | pass, 8 s | pass, 7 s | pass, 10 s |
| kilo | pass, 20 s | pass, 17 s | pass, 16 s |
| mimo | pass, 13 s | pass, 12 s | pass, 10 s |

Served model on every turn: `gpt-6.3-astra` on OpenAI, `openai/gpt-6.3-astra` on OpenRouter and Vercel. Each base used its own shell
tool (codex `Bash`, hermes `terminal`, mimo `exec`, the rest `bash`). mimo prefixed its answer with one sentence ("I'll run the command
once.") before the codeword, as it does for other models.

**Full matrix (2026-12-12 03:19-03:32 UTC, 0.44.7 on the test instance), 120 of 120.** The support matrix's five scenarios (first
turn, follow-up in the same session, switch model mid-session, artifact, recycle) for every pair: 8 bases x 3 connections, one column
per connection, with gpt-6.3-astra and its switch partner gpt-6.2-astra both routed to the connection under test. Every scenario
passed on every pair; every turn was served by the model asked for (`gpt-6.3-astra`, then `gpt-6.2-astra` after the switch; the
`openai/` slugs on OpenRouter and Vercel), no substitution, and no turn left the column's connection. The records are in
support-matrix-results.json under `openai|`, `openrouter|` and `vercel|` `<base>|gpt-6.3-astra`.

| Base | OpenAI | OpenRouter | Vercel AI Gateway |
|---|---|---|---|
| codex | 5/5 | 5/5 | 5/5 |
| hermes | 5/5 | 5/5 | 5/5 |
| pi | 5/5 | 5/5 | 5/5 |
| dsh | 5/5 | 5/5 | 5/5 |
| opencode | 5/5 | 5/5 | 5/5 |
| omp | 5/5 | 5/5 | 5/5 |
| kilo | 5/5 | 5/5 | 5/5 |
| mimo | 5/5 | 5/5 | 5/5 |

The rendered support-matrix.md was regenerated from these results with render.py against the current catalog. Besides gpt-6.3-astra's
rows it now also shows catalog changes since 0.44.0 that the rendered page had not caught up with: hunyuan-4-preview removed,
hunyuan-3 no longer on OpenRouter, and muse-ember-1.1 and ling-3.2-flash listed as not yet run in the columns that serve them.

## Nano Banana 3 in the image tools, and the image tool names a model (2026-12-11)

Google released Nano Banana 3 (`google/gemini-nano-banana-3`) on 2026-12-08: image generation and editing. It is in
`media_catalog.json` under `text_to_image` and `image_to_image`, through Vercel AI Gateway, SECOND in each chain and
never at its head. An image here is almost always a frame on the way to a video, and the chain is ordered by latency:
Nano Banana 3 takes 9-12 s a picture where the head takes about 4. So it is the quality pick for a cover, or an edit
that must keep a character, and an agent reaches it by naming it.

`generate_image` therefore takes `model` the way `generate_video` already did. That model runs or the tool refuses; it
never substitutes another, and it never echoes what the caller typed. A model named for the other input says which input
it takes. `list_capabilities` lists the image models a call can name, each checked at the tool's default size with its
estimate. With no model named, automatic selection is unchanged.

| model | route | estimate before the call | measured |
|---|---|---|---|
| google/gemini-nano-banana-3 (text to image) | Vercel | $0.043 | 2026-12-10, hosted service through Vercel: a 1024x1024 PNG in 9.36 s, Vercel's usage.cost $0.0402 |
| google/gemini-nano-banana-3 (edit) | Vercel | $0.045 | 2026-12-10, hosted service through Vercel: an edit of a 512x512 PNG, 1024x1024 in 11.82 s, $0.0425 |

**The estimate.** Google lists $1.50 per 1M input tokens (text and image), $7.50 per 1M text output and thinking, and
$30 per 1M image output; Vercel lists the same for this id. A 1K picture is 1,120 tokens ($0.0336). Nano Banana 3 always
thinks first, and the thinking is billed. So the estimate is a 1K picture, plus the most thinking measured (1,125 tokens)
and a 500-token prompt, plus one starting picture for an edit. Vercel reports each render's own cost, and that is what
a job records.

**Opaque only on this route.** The route is told the shape (9:16, 16:9 or 1:1) and never a background: Vercel refused a
transparent request before making any call (HTTP 400, nothing billed). Nano Banana 2.1 is not added, because it was
never measured.

## OpenRouter stopped serving hunyuan-3, 2026-12-11

OpenRouter's `/api/v1/models` no longer lists `tencent/hy3`, and its endpoints list for the id is empty (read 2026-12-11), so a request for `hunyuan-3` there would be rejected. Vercel still lists `tencent/hy3`. So `hunyuan-3` stays in the catalog and comes off OpenRouter's table only, through `_OPENROUTER_NO_CHANNEL`: a setup on it runs through a Vercel AI Gateway connection. `hunyuan-4` and `hunyuan-4-flash` still run through either.

## Models changed 2026-12-22

**ling-3.0-flash.** OpenRouter no longer lists `inclusionai/ling-3.0-flash`, and its endpoints route for the id answers 404 (read 2026-12-22 19:08Z). It is off OpenRouter's table and stays in the catalog through Vercel, which still lists it.

## 0.44.5: skills from a git source, the Cloudron community package, a shared web search recipe (2026-12-11)

No base, model or provider changed, so the matrix is the same as 0.44.4's.

- **Skills from a git source (#23, from #861):**
  - A harness skill may name `source: {url, ref?, path?}` in place of files.
  - The gateway classifies the address as it classifies an environment's git import, and the runner clones it through the same path (`_fetch_repo`, with its caps, pin and no-link checkout).
  - The stored skill is the folder's files plus the commit the ref resolved to. A turn never fetches.
  - Tests: gateway/tests/test_skill_source.py and runner/tests/test_skill_git_source.py.
- **Docs (#618 and #709, from #852 and #848):**
  - The README lists the Cloudron package under "Community packages": unofficial and not an endorsement. It was checked on 12-11: it tracks 0.44.1, is Apache-2.0 and runs broker mode.
  - The self-hosting guide gains a recipe that attaches Parallel's search MCP server to a Codex and a Claude Code harness. The recipe was run as written on the test instance, and both harnesses called the server's web_search tool.
  - The recipe no longer says a harness without the entry has no search tools: Codex has its own web search, and used it in the same turn.
- **Three privately reported issues, fixed (advisories published with this release):**
  - GHSA-wg53-345p-g3x8 (critical): a key held to one workspace could read and replace the instance's model connections and its Deploy to Cloud destinations.
    - The integrations admin check and every /v1/admin and /v1/cloud-upload route now refuse such a key, in any identity mode.
    - The batch Deploy to Cloud route also skips another workspace's harness as "not found", and a new route scan keeps these routes guarded.
  - GHSA-v5g2-v776-6jgm (high): an upload is now stamped with its workspace. Deleting it, or attaching it to a task by file_id, follows the workspace rule (_scope_keeps). An upload made before this release carries no workspace, so it counts as the Default Workspace's.
  - GHSA-8672-mm27-qr34 (low): a media id is a name, never a path, so the media key refuses anything else. A scene write can no longer change what an existing media element points at.
  - Tests: gateway/tests/test_scope_instance_files_media.py, 17 checks that all fail on 0.44.4's code. `file_id` joins the id scan in test_workspace_scope.py.
- **The console refuses the published password everywhere (#878):**
  - The image was already safe. Its entrypoint never accepts `harnessrouter`, set or unset: it writes a random initial password (root-only, 0600) at first boot, and the session key derives from that.
  - The console's own code still fell back to `harnessrouter` when nothing set a password, so a console started without the entrypoint accepted it, and a cookie signed with it verified.
  - Now an unset or published password signs nobody in, the session key falls back to a random per-process one, and the profile page refuses to set the published password.
  - Test: ui/src/app/api/selfhost/login/route.default.test.ts (6 of its 7 checks fail on 0.44.4's code).
- **Held:** the model-provider PRs, AI/ML API (#840 and the provider code under #848), OrcaRouter (#860) and Opper (#731). Model providers are not being added for now.

## npm advisories in the Cline, Pi, Pi MCP adapter and MiniMax locks and the console, again (2026-12-24)

Dependabot listed 34 open alerts. No base changes version. As in 0.44.4 the locks move the flagged packages through
`overrides`, to the newest fixed release of the same line at least a week old, and nothing else moves
(`scripts/lock-npm.sh <base> --keep --before 2026-12-17`). 7 alerts close:

| Lock | Moved |
|---|---|
| cline | axios 1.21.0 → 1.22.0, hono 4.13.17 → 4.13.27 |
| minimax | axios 1.21.0 → 1.22.0 |
| pi | semver 7.8.5 → 7.8.6 |
| pi-mcp-adapter | hono 4.13.17 → 4.13.27 |
| console | postcss-selector-parser 6.1.5 → 6.1.6 (build only); dev only: axios 1.21.0 → 1.22.0 |

axios 1.22.0 no longer needs proxy-from-env, nor postcss-selector-parser 6.1.6 cssesc, so both leave the trees.
MiniMax loads the Lark SDK, and with it axios, from its tree, so that move reaches what runs. Cline's and Pi's
programs carry their own copies (see 0.44.4), which change only with a release of theirs.

Not moved, 27 alerts:

| Alerts | Package, lock | Why |
|---|---|---|
| 4 | simple-git 3.36.0 and @simple-git/argv-parser 1.1.1, cline | As in 0.44.4. The newest Cline, 3.0.77, still pins simple-git 3.36.0, so a newer Cline doesn't fix it either. An override would only change files beside the program, not the program's own copy. |
| 19 | undici 5.29.0 (16), @fastify/busboy 2.1.1 (2), zod 3.25.76 (1), cline | As in 0.44.4, all under dify-ai-provider 1.1.1, which has no newer release. Nothing here runs that tree, and no harness here uses Cline's Dify provider. An override of undici there also moved another package's undici from 7 down to 6. |
| 3 | css-what 6.2.2, console | As in 0.44.4. It only reads the selectors of the editor's own schema, never a record's text. |
| 1 | pillow 13.0.0, gateway | No fixed release yet. The advisory is in ImageMath, which the gateway never imports. |

Checked: `npm ci --ignore-scripts` on each lock pair (Node 22, npm 10.9), and Cline, MiniMax Code and Pi start and say
their version, and the Lark SDK loads. On the console, with Node 20 as CI runs it: `npm ci`, the type check, jest,
`next build` and the third-party licence list.

## 0.44.4: npm advisories in the Cline, Pi, Pi MCP adapter and MiniMax locks and the console (2026-12-10)

Dependabot listed 59 open alerts, all npm: 41 on packages inside four bases' locks (none on a base's CLI itself)
and 18 in the console's lock. No base changes version (Cline 3.0.60, Pi 1.5.0 with pi-mcp-adapter 3.1.0, MiniMax Code 0.5.4). Each
lock moves the flagged packages through `overrides` in docker/locks/npm/<base>/package.json, to a fixed release of
the same major line at least a week old (the newest such release, unless noted below), and nothing else in any lock
moved. 27 alerts close:

| Lock | Moved |
|---|---|
| cline | cross-spawn 7.0.6 → 7.1.2, ws 8.22.2 → 8.23.4, node-forge 1.4.3 → 1.4.4, @opentelemetry/core 2.6.1 → 2.12.0, @ai-sdk/provider-utils 5.0.0 → 5.0.1 |
| pi | cross-spawn 7.0.6 → 7.1.2, minimatch 11.0.3 → 11.0.10, ws 8.22.2 → 8.23.4 |
| pi-mcp-adapter | cross-spawn 7.0.6 → 7.1.2 |
| minimax | ws 8.22.2 → 8.23.4 |
| console | next 15.5.28 → 15.5.29 (with @next/env and @next/swc-*); dev only: cross-spawn 7.0.6 → 7.1.2, uuid 8.3.2 → 11.1.1 under jest-junit, minimatch 10.2.6 → 11.0.10 under typescript-eslint (8.66.0 → 8.74.0; on minimatch 11 since 8.73.0) |

- @opentelemetry/core: the six copies the 0.214.0 OTLP exporters pin at 2.6.1 now use the 2.12.0 the tree already
  held (the fix is 2.8.0).
- @ai-sdk/provider-utils 5.0.1 only under @ai-sdk/otel 1.0.2, Langfuse's copy of the AI SDK, where `ai` 7.0.2 and
  `@ai-sdk/gateway` 4.0.2 pin 5.0.0; 5.0.1 has the same dependencies. The other copies (3.0.45, 4.0.65, 5.0.76) are
  outside the advisory.
- cross-spawn's three advisories, and the behaviour changes in 7.1.x, are Windows only.
- uuid: ui/package.json has asked for uuid ^11.1.1 under jest-junit since #627, but the lock still held 8.3.2
  (`npm ls` called it invalid). It now resolves to the 11.1.1 already in the tree.

The locks were regenerated with `scripts/lock-npm.sh <base> --keep --before 2026-12-03`. `--keep` is new: it starts
from the committed lock, so npm resolves only what an override moves. A cutoff alone can't do it: npm refuses an
override published after the cutoff, and regenerated from nothing as of 2026-11-30, the earliest cutoff
cross-spawn 7.1.2 allows, pi-mcp-adapter's lock moved ten more packages. The console's lock was moved by npm from
its own lock, with the same cutoff.

What the CLIs run: pi-mcp-adapter imports cross-spawn from its own tree, and MiniMax loads the Lark SDK, which
uses ws, from its tree, so those moves reach what runs. Cline's CLI is a compiled binary (`@cline/cli-<platform>`,
built with Bun) and Pi's is a self-contained bundle (`dist/bundle`). Each carries its own copies of these packages,
which change only with a release of the CLI. For those two bases the overrides move the trees npm installs beside
the CLI. A volume that holds any of the four bases installs it again from its new lock.

Checked: `npm ci --ignore-scripts` and `npm ls` on each lock pair (Node 22, npm 10.9); each CLI starts, and the moved
packages and the ones that depend on them import. On the console, with Node 20 as CI runs it: the licence check,
`npm ci`, the type check, jest (189 suites, 2,009 tests), `next build` and the third-party licence list.
gateway/tests/test_npm_locks.py has a new test that every override is in its lock (it fails on main's locks with
these package.json files).

Not moved, 32 alerts:

| Alerts | Package, lock | Why |
|---|---|---|
| 4 (2 critical) | simple-git 3.36.0 and @simple-git/argv-parser 1.1.1, cline | Fixed only in simple-git 4.0.1 and argv-parser 2.0.1. @cline/core 0.0.81 pins simple-git 3.36.0 and imports its default export, which 4.0 removed, and Cline's binary carries its own 3.36.0. This needs a Cline release on simple-git 4. |
| 19 | undici 5.29.0 (16), @fastify/busboy 2.1.1 (2), zod 3.25.76 (1), cline | All under dify-ai-provider 1.1.1, the Dify provider: its @ai-sdk/provider-utils 3.0.45 declares undici ^5.29.0 (so does 3.0.48, the newest 3.x), it declares zod ^3.25.76 itself, and busboy is undici 5's. The fixes are undici 6.29.1, busboy 3.2.2 and zod 4.6.6, majors none of them accept, and 1.1.1 is the newest dify-ai-provider 1.x. |
| 3 | css-what 6.2.2, console | Fixed in 8.1.0, which is ESM only. zeed-dom 0.15.1 declares ^6.1.0, @tiptap/html 2.27.3 (the newest 2.x) declares zeed-dom ^0.15.1, and the newest zeed-dom is on css-what 7. This needs Tiptap 3. |
| 5 | sharp, console | Not installed. ui/vendor/no-sharp is the console's empty stand-in named sharp, version 0.0.0 (it serves images unoptimized), and Dependabot reads it as sharp 0.0.0. There is nothing to move; the alerts can be dismissed as not used. |
| 1 | glob 7.2.3, console (dev) | Fixed only in 14.0.6, and jest 29 declares ^7.1.3. Tests only, not in the image. This needs jest 30. |

ws 8.23.2 (2026-12-09) fixes two more advisories, GHSA-rx28-c24h-x234 and GHSA-w7p6-25gg-jppr, that Dependabot
doesn't list yet. It is a day old, so it waits for the next round.

## 0.44.3: pypdf 7.3.1 in the bases that read PDFs, nanobot included (2026-12-09)

openhands, opensquilla and systemone (#868) and nanobot read the PDFs an agent is handed or a page downloads with
pypdf, and every pypdf before 7.3.1 has open memory-exhaustion advisories on crafted PDFs; the three pypdf published on
2026-12-08 (GHSA-q6rc-4jr6-xr5p, /ToUnicode CMaps on `extract_text`'s path; GHSA-qhwx-25gm-r8w7; GHSA-cqgj-xrgp-fjxw)
are fixed only in 7.3.1. nanobot-ai 0.3.5 declares `pypdf<6`, so nanobot takes 7.3.1 through `nanobot.overrides`.

Measured on the test instance (0.44.3-rc.2): each of the four bases' installed environment reports pypdf 7.3.1, and
two real nanobot turns on claude-sonnet-5.5 were handed a one-page PDF and asked for its sentence. Each called
`read_file` on it and answered the sentence exactly, served by the model asked for (2 of 2).

Not changed: JiuwenSwarm's environment holds `pypdf2==3.0.1` (through skillnet-ai). GHSA-4vvm-4w3v-6mr8, an infinite
loop on a malformed PDF, has no fixed PyPDF2 version, the package being abandoned; the worst case is a JiuwenSwarm task
that hangs until its turn's timeout.

## 0.44.0: Z Code and JiuwenSwarm, the release matrix (2026-12-07)

Both bases were measured on the release's own candidates, not on the builds their pull requests were written
against: rc.1 to rc.6 of this release, on instances seeded with the test instance's connections and holding
one connection each (isolation by deletion), five scenarios per harness × model pair, setups made with no memory
(see "The matrix's own fault" below). Rows recorded on an earlier candidate stand where nothing that changed
since could touch them; every row a later fix could touch was measured again on the fixed build.

### Columns

| Provider | Z Code | JiuwenSwarm |
|---|---|---|
| Vercel AI Gateway | 77 pairs, 384 of 385 | 77 pairs, 384 of 385 |
| OpenRouter | 79 pairs, 388 of 395 | 79 pairs, 394 of 395 |
| TokenRouter | 52 pairs, 260 of 260; qwen3.8-max served as another model (a finding, now off TokenRouter) | 52 pairs, 260 of 260; the same finding |
| HarnessRouter API | 58 pairs, 287 of 290 | 58 pairs, 288 of 290 |
| OpenAI | 9 pairs, 45 of 45 | 9 pairs, 45 of 45 |
| Google AI Studio | 9 pairs, 45 of 45 | 9 pairs, 45 of 45 |
| Azure OpenAI | 9 pairs, 45 of 45 | 9 pairs, 45 of 45 |
| Anthropic | 12 pairs, 60 of 60 | 12 pairs, 60 of 60, through its own Anthropic client (wired in this release) |
| LLMTR | not run: no LLMTR connection on the test instance | not run, the same |

Every row that failed was re-run alone. What failed twice the same way is not offered (below); what passed on its
re-run is kept and its first try is in the notes of its row. Not one row failed because of the harness: each
failure was read down to the request the CLI sent (Z Code's own rollout, JiuwenSwarm's own record of each model
call), and in every one the whole conversation was there.

### The other steps (docs/harness-verification.md)

| Step | Z Code | JiuwenSwarm |
|---|---|---|
| 2. Custom harness (own skill whose script must run, own MCP server, a tool switched off) | pass | pass |
| 3. Plugin matrix (skill, stdio MCP, rows, SSE, HTTP) | 5 of 5 | 5 of 5 |
| 4. Family tour (one conversation, 14 families) | 14 of 14 | 14 of 14 |
| 6. A pass through the console (Playwright, the test instance at four widths) | pass | pass |
| Fresh volume: root boundary, secret-canary gate | holds; clean | holds; clean |

### What the matrix found and what was done

Product faults, each fixed in this release and each pinned by a test:

1. **An install could hang the instance for good.** No installer's curl had a timeout; two of three fresh
   instances sat 27 minutes on Z Code's package with the vendor's connection open and silent, the server never
   starting. Every install's curl now gives up on a stalled or unreachable transfer and tries again.
2. **The newest Sol skipped the person's skill script.** On the custom-harness step gpt-6.2-sol read the script
   and answered with the line it would print without running it (Z Code 2 of 4, JiuwenSwarm 0 of 4) where
   claude-sonnet-5.5 ran it 4 of 4: both bases default to claude-sonnet-5.5 (never gpt-5.4).
3. **A tool call id reused across a conversation ended it for a strict provider.** The relay renamed duplicates
   only inside one message and only on Mistral's wording; it now does so across the conversation and on the
   Responses API's ("Duplicate function_call_output …").
4. **JiuwenSwarm's instruction file was handed back as the person's file** on every turn. The gateway hides it,
   and a test holds the hidden names to the runner's own list.
5. **vibe could not read its own prompt** when the runner removed the file between its two opens (three release
   gates). It reads the turn's descriptor through /dev/stdin.
6. **TokenRouter serves qwen3.8-max-vl when asked for qwen3.8-max**: off TokenRouter for every base.

The matrix's own fault: its setups were made with the platform's default memory, so a recycle question could
be answered from memory rather than from the restored conversation (seen once: the previous pair's word, read
from AGENTS.md's recalled memory). The runner now makes its setups with no memory; every recycle row recorded
before it was measured again.

Not offered, each failing the same way twice (a model the route serves that will not do what the turn asks):

| Base | Model | Where | What it did |
|---|---|---|---|
| Z Code | grok-4.5 | every route | a cached follow-up answered with nothing (Vercel, HarnessRouter API) |
| Z Code | muse-spark-1.1 | every route | a recall answered with a word nowhere in the request (OpenRouter, HarnessRouter API) |
| Z Code | llama-3.3-70b | every route | a recall answered "DONE" (HarnessRouter API, OpenRouter) |
| Z Code | claude-fable-5 | OpenRouter | declined the first turn (content_filter) |
| Z Code | grok-4.20 | OpenRouter | two different instructions missed in two runs |
| JiuwenSwarm | llama-3.3-70b | every route | wrote its tool call into the answer as text |
| JiuwenSwarm | nemotron-3.5-lightning | every route | a recall answered with a later turn's word |

Also measured on the HarnessRouter API for the seven older chat bases this release un-greys gpt-6.2-sol on
(kimi, qwen, cline, cheetahclaws, vibe, docker-agent, fast-agent): 35 of 35 scenario runs, every turn served by
that connection (the test instance's model map pointed there for the run and restored after). cline's turns
carry no served model on any provider, as its recorded rows never have: not this release's.

Off TokenRouter, by decision: hunyuan-4, hunyuan-4-flash and hunyuan-4-preview. TokenRouter's route to Tencent
refused every turn on billing (sweep 1 and all six rows here), so they could never be measured there; OpenRouter
and Vercel serve all three and ran them on both bases, so TokenRouter stops offering them for every base and their
TokenRouter rows are gone from the results.

Not measurable here, and why: Azure has no gpt-6.2-sol deployment.

The Anthropic column (2026-12-08). Every Claude model both bases offer, on an instance holding only the Anthropic
connection: 60 of 60 each, every turn served by Anthropic. It waited on the test key's workspace, whose configured rate
limit was 1 input token per minute (Anthropic's own 429 says so; a lone small call passes after the workspace is idle,
so a probe could answer while every real turn was refused) until the limit was raised. JiuwenSwarm could not run on
Anthropic at all before this release: the runner gave it only its OpenAI-compatible client, so an instance whose only
connection is Anthropic offered it 0 of 78 models. Its runtime has an Anthropic client of its own (`client_provider:
Anthropic`, `/v1/messages`), which an Anthropic connection now drives, at the relay's origin as hermes and Z Code are;
with it the same instance offers 12 of 78, and all twelve passed.

The ten chat bases' new default (0.44.0-rc.10, 2026-12-08). openhands, cheetahclaws, cline, jcode, opensquilla,
nanobot, zeroclaw, vibe, docker-agent and fast-agent defaulted to gpt-5.4, and GPT 5.4 is never a default; they now
default to claude-sonnet-5.5, as the two new bases do. All ten ran it through the five scenarios on the test
instance, every turn served by its Vercel connection: 50 of 50. Seven had no Vercel row for it and have one now; vibe,
docker-agent and fast-agent already passed it on five connections. Two things to know about the change. Through
Vercel these bases read no prompt cache on Claude models (cheetahclaws, cline, nanobot, opensquilla and zeroclaw here,
as on every Claude row of the column), so each call pays full input price. And OpenAI and Azure do not serve
claude-sonnet-5.5: a harness on one of these bases with no model of its own, on an instance that connects only those,
needs a model set (the release notes say so).

## The jiuwenswarm backend: JiuwenSwarm (workswarm 0.2.10; first measured on 0.2.8), its columns and its dimensions

**Superseded by the 0.44.0 columns.** Every column, count and table in this section below the
0.2.10 part was measured on workswarm 0.2.8, on a build of 2026-11-18. The release that ships this
base pins 0.2.10 and re-measures each column on its own build; those runs replace this base's rows
in [support-matrix.md](support-matrix.md) and `support-matrix-results.json`. What follows the 0.2.10
part stays as the record of what 0.2.8 measured and of why the runner is shaped as it is.

### workswarm 0.2.10 (2026-12-07): what the bump changed

Measured through this branch's own builder, the runner's relay and the real CLI from the installed
lock (the image's Python 3.12, amd64), against a recording stand-in for the provider: every request
the CLI sent was kept, so a tool list or a call count below is read off the wire, not off the docs.

- **The lock.** 262 distributions and 2.1 GB installed (0.2.8: 244 and 1.9 GB); openjiuwen 0.1.20 to
  0.1.22, and new beside it JiuwenMemory, openjiuwen-computeruse, -e2a, -agent-gateway,
  -runtime-foundation and -security. One of them, jieba 0.42.1 (MIT, through JiuwenMemory), is
  published as an sdist only, so the installer builds it from its hashed archive with the hashed
  setuptools of `build.lock.txt` (`install_locked_venv … jieba`).
- **Unchanged, and checked:** the machine protocol (schema 0.1, revision 1, a superset of the
  features the runner needs), the session store (`agent/sessions/<id>/metadata.json`), the skills
  root, `JIUWENSWARM.md` reaching the system prompt, the template's `${API_BASE}`/`${MODEL_NAME}`
  placeholders (no key on disk), and a resumed turn carrying the earlier messages.
- **Both MCP crashes are still there.** `agent.tools` beside a declared server, and `max_turns`
  beside one, each end the run with `'McpServerConfig' object has no attribute 'name'` before the
  first model call (`tool_allowlist.py`'s `limited_list`, `interface_deep.py:14466`). Both guards
  stay.
- **Fixed here: the allowlist is sent on every turn that can carry it.** A run with no `agent.tools`
  declares 21 tools: this base's fourteen, `ask_user` and the six `subagent_*`. The runtime means to
  hide `ask_user` from a client that cannot answer it, and does not. So the runner now sends the
  fourteen-name allowlist on every turn without an MCP server, not only when a tool is switched off,
  and the wire holds exactly those fourteen.
- **Fixed here: no second model call per turn.** 0.2.10 ends every turn with a next-message
  suggestion: the whole context again (a 33,652-character system prompt and every tool) to fill a
  composer chip this product never shows, on by default. A one-reply turn made two requests. The
  config the runner writes sets `recommendation.prompt_enabled: false` (and `topic_enabled`), and the
  same turn makes one.
- **Fixed here: an `ask_user` call says what happened.** On an MCP turn, where the allowlist cannot
  go, a call to `ask_user` raises a permission prompt the machine path auto-denies
  (`chat.ask_user_question`, then `interaction.auto_denied`), and the run ends `RUNTIME_FAILED:
  Runtime operation failed.`. The turn now fails with "the agent stopped to ask a question mid-turn,
  which a one-shot run cannot answer". A prompt for another tool's approval, after which the run can
  still finish, is kept only as the reason for a run that then fails. The agent's instruction also
  tells it never to ask.

| stand-in turn on 0.2.10 | what the wire and the record showed |
|---|---|
| nothing switched off, no server | 14 tools, no `ask_user`, no `subagent_*`; one request; the answer |
| the same session resumed | the earlier user and assistant messages in the request; one request |
| `fetch_webpage` off, a skill, a turn budget | 13 tools; the skill named in the request; its script run through `bash` wrote `stamp.txt` |
| a stdio server, `fetch_webpage` off, a budget asked | `fetch_webpage` withheld in the config; the budget left off; the server's tool reached through `tool_search` and `tool_call` and run |
| a stdio server, `bash` off | refused before the run, naming `bash` and the reason |
| a stdio server, `ask_user` called | failed with the sentence above, not "Runtime operation failed" |

Two captures of 0.2.10 streams are fixtures beside the 0.2.8 one
(`runner/tests/fixtures/batch5/jiuwenswarm-0.2.10-*.ndjson`), replayed through the normaliser.

**Not fixable from here, and worth an upstream issue each:** the two `.name` walks over an ability list
that holds `McpServerConfig`; `ask_user` declared on a non-interactive machine run; and the user
message's timestamp, which the machine path always renders in `Asia/Shanghai` (`user_turn.py`
`_resolve_timezone` takes a zone only from request metadata, and `--run-json` has no field for it),
so the model reads the right instant under a zone the person may not be in. The repository's
`docs/assets/images/logo.svg` also names a mask it does not define, which is why the console's mark is
the browser extension's `icon-128.png` instead.

**Where the six-step order stands** (the order itself is in
[harness-verification.md](harness-verification.md)): step 1 the Vercel column, 58 pairs / 290 of 290;
step 2 the custom-harness dimension, a pass after the two faults it found were fixed; step 3 the
plugin matrix, 5 of 5 columns after two more; step 4 the family tour, 13 of 13 families in one
conversation; step 5 a second column, 13 pairs / 65 of 65, on a bring-your-own endpoint rather than
Google, whose key this machine cannot use; step 6, the hand pass through the console, which found
the answer language and checked the tool switch from the person's side. The environments column passes; the browser column is not
run here and the reason is the rig. Four product faults came out of steps 2 and 3, and a fifth —
a scripted custom connection's model rows being ignored — out of bringing step 5 up; each one is
written up below where it was found.

Added 2026-11-18. Everything below was measured against the published PyPI wheel — against the
Vercel AI Gateway through a recording proxy, then through the runner's own builder and relay, and
then as **step 1 of the six-step order in [harness-verification.md](harness-verification.md): the
support matrix on the first provider**, against a locally built image of this branch.

**The column: 58 pairs, 290 of 290 scenario runs passed** (Vercel, `EXPECT_CONNECTION=vercel`,
2026-11-18, one worker, about 85 minutes). Every rule had a non-empty input, which is what makes the
verdict mean anything:

| | |
|---|---|
| pairs / scenario runs | 58 / 290, all passed |
| rule 1, ran where you said | `connections = ['vercel']` on every row; `foreign` empty on all 58 |
| rule 2, ran what you asked | `substituted` empty, `unlabelled` **0 turns**, and the `served` list is **2 entries on every one of the 58 rows** — the pair's own model and the switch partner, which is what proves the chip's move reached the provider rather than being echoed back |
| rule 3, cards are the stored files | the artifact row passed on all 58 |
| recycle | passed on all 58: the sandbox was let go and the follow-up still recalled the first message |
| tokens | 5,574,252 input with 2,429,085 cache reads (44%) |

**The strongest single line of that column**: across all 290 turns the only files ANY turn handed
back were `JIUWENSWARM.md` (the instruction file the product itself writes) and
`hello-jiuwenswarm.txt` (the artifact scenario's deliverable). The machinery described below —
`daily_memory/`, `logs/`, `memory.db{,-shm,-wal}` — never appeared once, so the `.git/info/exclude`
door holds through the product's own collection path and not merely in a rig.

**One row was retested once**, which the table records: `hunyuan-4-preview`'s FIRST try answered
without the scenario's token and said instead that "当前模型是 `tencent/hy4-preview`, so I cannot
print a model identifier that disagrees with it" — the turn completed, the served model was
`tencent/hy4-preview` (the same model under the provider's own name, per `samemodel.py`), and the
model simply refused to echo a string that looked like a claim about its identity. The retest passed
all five. **Not reproduced, so the cause is unmeasured** — and not simply a property of the prompt
either: the same model's first turn passed on 36 other base x provider rows already in
`support-matrix-results.json`. What is specific to this base is the size and content of its own
system prompt (~31k tokens, and its own `context.usage` names the configured model), which is the
suspect a second occurrence should start from.

**Three more facts the column produced, none of them failures:** `gemini-3.1-pro-preview` and
`nemotron-3-super` read no prompt cache at all on this channel (every other id did); the slowest
scenario in the column was 77 s (`gemini-4-argon`'s artifact turn), well inside the budget; and the
console menu showed 58 of the 60 ids the catalog offers, the other two not being served to this
account.

**Step 2, the custom-harness dimension: a pass, after the two faults it found were fixed.** The
dimension builds one harness carrying a skill whose script must run, one inherited tool switched off
and one public MCP server, then asks for the build stamp. Its first turn failed with
`'McpServerConfig' object has no attribute 'name'`, and the tool policy was only half the reason.
Six runs of the same fixture against workswarm 0.2.8, one variable at a time (every "completed" row
below also wrote `stamp.txt` carrying the harness's env nonce, which is the proof the skill's script
ran rather than being read):

| the document sent (same config, same server, same skill) | outcome |
|---|---|
| `max_turns` + `mcp` | failed before the first model call: `AttributeError` at `interface_deep.py:11790`, `existing_names = {card.name for card in manager.list()}` |
| `max_turns`, no `mcp` | completed |
| `agent.tools` allowlist + `mcp` | failed the same way one frame over, in `tool_allowlist.py`'s `limited_list` |
| `agent.tools` allowlist + `max_turns`, no `mcp` | completed, and the withheld tool was absent from the runtime's own resource registry |
| `permissions.tools: {fetch_webpage: deny}`, with or without `mcp`, with or without a budget | completed with NO script: the skill's `python3 …/stamp.py` came back `用户拒绝` and `stamp.txt` was never written. Naming the other thirteen tools `allow` in the same block changed nothing |
| config `modes.code.tools` minus `web_fetch_webpage` + `mcp`, no budget | completed; skill, script and MCP call all ran, and `fetch_webpage` was absent from the registry |

**The second fault is the one worth stating plainly: the runner always sent `max_turns`, so every
turn that declared an MCP server was dead on arrival** — and the 58-pair column could not see it,
because not one of its five scenarios declares a server. The fifth row corrects what this file said
before it: the deny door does refuse the named tool, which is all the first measurement looked at,
and it also costs the shell, because any run permission puts the permission rail in the path of a
`--run-json` run that cannot answer it (the CLI sends `supports_user_interaction: false`).

So the policy now travels through `agent.tools` when no server is declared, through the config when
one is, and a tool the config cannot reach is REFUSED with its reason rather than reported as off
while it is callable. **The row, on the fixed build (two consecutive runs, 23 s and 19 s):** skill
stored, tool policy stored and server stored; the answer carried the bundle's token; `stamp.txt`
carried the env nonce; the withheld `fetch_webpage` was uncalled — and, read off the live turn's own
diagnostic log rather than from the absence of a call, **not in the runtime's resource registry at
all**, while the same log from a column session (no tool switched off) has it. The MCP half is the
dispatcher chain this base's catalog warns about: `tool_search`, then `tool_call
{mcp_deepwiki_read_wiki_structure}`, then the server's own tool. The turn's produced files were
`stamp.txt` and `JIUWENSWARM.md` and nothing else, so the machinery door holds here too.

**Step 3, the plugin matrix: 5 of 5 columns, after two more faults in the same writer.** The
package is an Agent Plugins 1.0.0 unit and the harness carries nothing else, so what each column
measures is the plugin path. Two of the five could not have worked before this batch, because the
config writer kept only servers that had a `url` and wrote every one of them as `streamable-http`:

* **a plugin's server is a COMMAND**, and an entry without a url was skipped entirely — a declared
  server that is simply absent. The runtime takes stdio (`build_mcp_server_config` reads
  `command`/`args`/`env` when the transport says so, and returns None for a transport it cannot
  read, which is how an entry gets dropped);
* **an SSE server was relabelled.** Measured as a one-variable A/B against the public probe's `/sse`
  end, same config and same prompt: with `transport: sse` the turn called the server's tool and
  answered `PROBE-SSE-…`; with `transport: streamable-http` the model ran `tool_search` twice, found
  nothing, and said "No suitable tool is available in this session" — **no error anywhere, just zero
  tools**, which is the shape this file keeps calling declared-is-not-enabled.

| column | what it proves | result |
|---|---|---|
| skills | the package's Skill is loaded | pass, `PLUGIN_SKILL_OK`, 11 s |
| mcp | its stdio server is spawned and its tool called | pass, `PLUGIN_MCP_OK`, 15 s |
| rows | a list of free-form objects arrives whole through that tool | pass, `PLUGIN_ROWS_OK first=1 second=2`, 15 s |
| sse | an SSE server is reached | pass, `PROBE-SSE-ef8e44614954`, 15 s |
| http | a streamable-HTTP server is reached | pass, `PROBE-HTTP-ef8e44614954`, 15 s |

The `rows` column is worth one line of its own: this is the argument shape that arrived as `[{}, {}]`
on two other bases, and here both rows arrived with both fields.

**Step 4, the family tour: 13 of 13 families in one conversation.** One session, one deliverable
(`tour.pptx`), the composer's model moved family after family, each turn asking for one more change
to the same deck and for a footer naming that family. Every turn completed, produced the deck again
and was served by the family it asked for: `openai/gpt-5.4-mini`, `anthropic/claude-sonnet-5`,
`google/gemini-3.5-flash`, `spacexai/grok-4.5`, `meta/muse-spark-1.1`, `deepseek/deepseek-v4-flash`,
`moonshotai/kimi-k3`, `alibaba/qwen3.8-flash`, `zai/glm-5.3-flash`, `mistral/mistral-medium-3.5`,
`stepfun/step-3.7-flash`, `tencent/hy4-preview`, `nvidia/nemotron-3-super-120b-a12b`. 15 s to 64 s a
turn, every turn with at least one tool call, and the produced list stayed `tour.pptx` alone
(`JIUWENSWARM.md` on the first turn) — the machinery never appeared here either. **Thirteen and not
fourteen**: this connection serves no llama id for this base, so that family has no row to run
rather than a failing one, and `nemotron-3-super` stands in for the nemotron family the way the
column has it. `hunyuan-4-preview` passed first try here, writing the footer string it was asked
for, which is a fact beside the column's one retest rather than an explanation of it.

**The environments column: 1 of 1, 3 of 3 tasks, nothing installed.** The environment carries
`tabulate` (pip), `qrcode` (npm) and `jq` (apt) and mounts at `/env/matrix-packages`. Each task
answered from the environment's own copy — the module's path under the mount, `require.resolve`'s
path, jq's version — with `installs=0` in the trace on all three and 15 s each.

**Step 5, the second column: 13 pairs, 65 of 65, on a BRING-YOUR-OWN endpoint — and it is a second
CONNECTION, not a second vendor.** The order asks for a fresh connection of a second provider, and
the provider meant here was Google. That column cannot be run on this machine: the Google key is
refused by Google itself — 401 `ACCESS_TOKEN_TYPE_UNSUPPORTED` on
`generativelanguage.googleapis.com`'s native endpoint and 401 "API key not valid" on its
OpenAI-compatible one, both measured directly with curl, so the refusal is the key's and not this
product's. (`check.sh` reports that key as "set", which is presence, not validity.) The honest
substitute is a different connection TYPE on an instance of its own: a `custom` endpoint in the
OpenAI format, declaring thirteen canonical -> wire rows of its own, which reaches the runner through
`openai-api` rather than the `tokenrouter` path the first column used, and whose model ids are the
operator's rows rather than a vendor table. The write-up says so rather than calling it Google.

| | |
|---|---|
| pairs / scenario runs | 13 / 65, all passed (one pair retested once) |
| rule 1, ran where you said | `connections = ['byok']` on every row, `foreign` empty on all 13 |
| rule 2, ran what you asked | `substituted` empty, `unlabelled` **0 turns**, and every row's `served` list is the pair's own model plus its switch partner, in the operator's own wire spelling (`anthropic/claude-sonnet-5`, `nvidia/nemotron-3-super-120b-a12b`) |
| rule 3, cards are the stored files | the artifact row passed on all 13 |
| tokens | 941,797 input with 877,890 cache reads (48%) |

**The retest, recorded in the table:** `gpt-5.4-mini`'s artifact turn completed, the trace shows it
created and read a file, and then the model answered "I'm unable to comply with that request" with
no file handed back. The retest passed all five in 32 s. Not reproduced, so the cause is unmeasured;
what is worth noting is that this is the second model-side refusal in this base's runs (hunyuan's, in
the first column), both on turns whose prompt asks for an exact string.

**This column is also what the custom-connection fix was measured on.** Before it, the same
connection offered all 60 ids of the base's catalog as available instead of the 13 it declared, and
sent the canonical id on the wire instead of the operator's; both halves are in the commit that
fixed it, and the `served` column above is the evidence the rows now reach the provider.

**Step 6, one pass through the console by hand** (2026-11-19, the local rig in a browser). What the
five scripted steps cannot judge, because each of them reads a token, a file or a tool name:

* **every answer came back in Chinese, whatever language the task was written in.** The package's
  own template ships `preferred_language: zh` and its code rail turns that into an instruction to
  reply in that language; this runner starts from that template, so an English task got a Chinese
  reply ("缺少 fetch_webpage 工具。"). No judge here could see it: a token is the same string in
  either language, and the family tour's deck is a file. The runner now writes `en` by default — the
  console, this base's system prompt and JIUWENSWARM.md are English — with `HR_JIUWENSWARM_LANGUAGE`
  for an operator who wants the upstream behaviour. Measured after the change, in the same
  conversation: the English task answered "I created hello-browser.txt containing exactly HELLO."
  and a Chinese follow-up ("用中文回答：…") still answered in Chinese, because the rail is an
  instruction and the person's own words win.
* **the tool policy, end to end, as a person does it.** The Capabilities panel lists this base's 14
  tools with On switches and the human labels the catalog carries ("Used Fetch webpage" is how the
  trace names a call). Switching `fetch_webpage` off and running the same task twice: with it on,
  the trace shows the call and the answer is the page's own title ("Example Domain", 16.4 s); with
  it off and SAVED, there is no tool row at all and the agent answers "缺少 fetch_webpage 工具"
  (9.8 s), which is the hard allowlist from the person's side. Worth knowing for the next base: a
  tool toggle is a DRAFT until Save — the server holds no `disabledTools` until then, which reads
  like a policy that did not take if the panel's own "Unsaved changes" mark is missed.
* **what else the console gets right on this base**, checked rather than assumed: the picker offers
  it by its label, the model menu lists the 58 ids this connection serves with gpt-5.4 marked
  default, the harness card falls back to the generic brick illustration rather than a broken image
  (no logo is shipped for this base on purpose), the instruction file reads `JIUWENSWARM.md`, and a
  produced file arrives as a card with a diff ("Created hello-browser.txt +1 −0") and a download.
* **one thing that is not this base's**: on an instance that installs one base only, the
  harness-BUILDER flow ("What should it do for your users?") answers "Connect a model key first.
  Your setup is built with one of your models." The instance has a key; what it lacks is the
  `hermes` base the builder runs on (`setup_builder.BASE`). The message blames the key for a
  missing base — left alone here, since it belongs to that flow and not to this batch.

Every column and dimension above was run BEFORE the language default changed, and they stand: each
one is judged on a token, a produced file or a tool name, and none of those is language-bound (the
scenario answers were Chinese at the time and passed; the fix only makes the prose match the console).

**The browser column is NOT RUN here, and the reason is the rig, not the base.** That column needs
`BROWSER_USE_API_KEY` in the instance's environment; this machine has no such key, and the operator's
own browser (`HR_BROWSER_CDP_URL`) takes the vendor's place with "no vendor session, no live view, no
charge", while the column's own pass rule requires the stop row the vendor's meter writes
(`unit: browser.usd`). A run on that path would therefore record a refusal about this rig. What the
column would have asked of THIS base — whether its MCP client will talk to a server on a loopback
address, the class that left nanobot with no browser at all — is already answered twice above: the
custom-harness turn's own config carried the gateway's broker at `http://127.0.0.1:<port>/…` and the
server's tool was called through it, and the captured fixture in the runner's tests is a turn that
answered from a loopback server. What is unmeasured is the browser plane itself on this base.

The 58-pair column above does not need re-running for any fix in this batch: no scenario in it
declares an MCP server or switches a tool off, so none of them can touch a recorded row.

**What it is.** A general agent platform whose code work mode is a coding agent over a workspace;
its other surfaces (web, TUI, desktop, chat channels) are not driven here. The turn runs through its
own machine protocol — `jiuwenswarm-process --run-json <file>`, one JSON request in, versioned JSONL
out, one terminal `result` — which starts no Gateway, AgentServer or resident service.
`protocol.capabilities` reports session_resume, run_model, run_skills, run_mcp, run_permissions,
empty_tools and cancel, all true.

**The model is ours, through the environment alone.** With no `models:` block in config.yaml the
model entry is built from `API_BASE` / `API_KEY` / `MODEL_NAME` / `MODEL_PROVIDER`, so the relay's
token is never written to disk — and the environment is where `_relay_served_model` and
`_relay_usage` find the route. Measured ids: **claude-haiku-5.5 and gemini-3-flash**, each asked for
and each served as itself, including across a mid-session switch (its session pins nothing, unlike
jcode's and vibe's). Every other id in its catalog is offered so the matrix can measure it here and
has not been measured on this base.

**Continuity.** `run.session_id`, with the store at `<data>/agent/sessions/<id>/`. A second PROCESS
continued the conversation and answered a question only the conversation carried; an unknown id
fails `SESSION_NOT_FOUND` before any model call, which is the resume probe.

**A failure reads as a failure.** `status: "failed"`, exit code 1 or 2, and
`error: {code, message, retryable, details}` carrying the provider's own sentence — a 401 came back
as `RUNTIME_ERROR` with the gateway's own text. Nothing is narrated as assistant prose, so there is
no error prefix to strip here. Its stderr is one short line naming a per-run diagnostic log under
`<data>/agent/process_cli_logs/`, which is kept for the failures that carry no reason of their own.

**It writes its own machinery into the workspace.** Its machine entrypoint chdirs into
`workspace.cwd`, so the memory store's `memory.db` and the log handlers' `logs/` resolve inside the
directory the user collects: a turn asked to write NOTHING left `daily_memory/`, `logs/` (nine files)
and `memory.db{,-shm,-wal}` there. Pointing the process cwd elsewhere does not help — measured, the
private cwd stayed empty and the machinery followed `workspace.cwd`. `.git/info/exclude` hides them
from the produced-files list (nanobot's and opensquilla's arrangement), and both halves were
measured through `git status --porcelain -uall`, which is what `/produced` runs: write-nothing → no
task file, write-one-file → exactly that file.

**The tool policy, and the upstream defect that decided which door it uses.** `agent.tools` is a
real, exact, hard allowlist: `[]` produced zero tool calls, no file and an answer saying it had no
tools, while the same turn with the tool present wrote the file. It cannot be used here, because on
0.2.8 it is mutually exclusive with an MCP server:

```
runtime/tool_allowlist.py:43  limited_list
  return [card for card in original_list() if card.name in allowed]
AttributeError: 'McpServerConfig' object has no attribute 'name'
```

`ability_manager.list()` returns tool cards AND `McpServerConfig` objects, whose field is
`server_name`, so every turn declaring both dies before its first model call. Measured as a
single-variable A/B: same config, same server, with the agent object the turn failed; without it the
turn called the server and answered. **Worth filing upstream.**

`permissions.tools: {<tool>: "deny"}` was chosen next and is ALSO wrong, which step 2 found and this
paragraph used to get wrong (see "Step 2" below): the named tool is indeed refused
(`[PERMISSION_DENIED] run policy`), but any run permission at all puts the permission rail in the
path of a run that cannot answer it, and the first call it would ASK about — bash, every time — comes
back `用户拒绝`. So the door in the shipped build is the `agent.tools` allowlist for a turn with no
MCP server, and `modes.code.tools` in the config (the only door that reaches `fetch_webpage` while a
server is declared) otherwise; any other tool switched off beside a server is refused with its
reason.

**21 tools declared, 14 offered.** Read off a turn's own request body, not from the host permission
registry (`permission.get` lists 52 names, a different set) and not from the model's narration.
`ask_user` is declared and not offered — a one-shot run has nobody to answer it. The `subagent_*`
family is not offered because a custom agent definition, which is how the runner drives this base,
does not declare those six at all. `tool_search` and `tool_call` ARE offered and are the whole of the
MCP path: with progressive tool exposure on (the shipped config's default) an MCP server's tools are
not declared, and the model reaches them through those two, as `mcp_<server>_<tool>`.

**A partial config of our own breaks the skill path silently.** With a hand-written config.yaml
holding one `mcp:` block the wire carried 29 tools and no `skill_tool` at all, so a declared skill
could not be reached; with the package's own scaffolded config it carried the stable 21 and the
skill ran. The builder therefore starts from the package's own `resources/config.yaml` and patches
it. `jiuwenswarm-init` is not used for that: it IGNORES `JIUWENSWARM_DATA_DIR` and scaffolded 368
files into the real home directory while the variable pointed elsewhere.

**Skills and MCP, in one turn.** `skill_tool` → `tool_search` → `bash` → `tool_call` →
`mcp_deepwiki_read_wiki_structure`, with `stamp.txt` carrying the harness's env nonce (so the
script really ran) and the answer carrying the bundle-only token.

**The loopback-MCP class does not apply.** Its `StreamableHttpClient` dials a loopback host: a
one-tool MCP server on 127.0.0.1 was initialized and its tool answered on a real turn, on the same
transport the public probe uses. So this base is not in `_BRIDGE_LOOPBACK_BACKENDS`. Not yet
confirmed against the product's own `plugs` server, which is what the browser column injects.

**Cost facts, not failures.** Its own system prompt and tool schemas are ~31k input tokens before
the task's own words (a one-sentence prompt measured 30,929), and a three-call turn reached 97k.
`result.usage` is ACCUMULATED across the turn's model calls (97,521 = 31,184 + 32,457 + 33,880), so
unlike jcode's `done.usage` it can be read as the turn's own total. The relay's prompt cache is read
on this base (24k cache-read tokens on a 48k-input turn).

**Install.** 244 distributions and **1.9 GB** installed in the image (linux/arm64, measured on a
fresh volume: about four minutes), 1.6 GB on macOS arm64 — more than twice the largest
base of the default set, so this base is **opt-in**: add `jiuwenswarm` to `HR_BACKENDS`. The lock
(`docker/locks/jiuwenswarm.lock.txt`) carries the sha256 of the wheel this work measured and of
every dependency; the installer then runs what it installed, compares the distribution's version and
requires the five capabilities above, because `jiuwenswarm-process --version` is not a recognised
argument.

**A direct Anthropic connection drives its Anthropic client** (since 0.44.0). The runtime has an Anthropic
dialect (`client_provider: Anthropic`, `/v1/messages`); the row was left out until a turn had run on it, and the
0.44.0 Anthropic column ran all twelve Claude models on it (above).

## durable-harness reviewed, not supported (2026-11-18)

[vercel-labs/durable-harness](https://github.com/vercel-labs/durable-harness) was reviewed at
`durable-harness@0.0.2` (commit badd648) on the same day and is **not a base here**, for a reason
that is a property of the product rather than a version of it: it is a durability and orchestration
layer around the agent CLIs this product already runs — its own description names Claude Code,
Codex, OpenCode, Pi and fx, and four of those are in `HR_BACKENDS` already. It ships no turn surface
of its own: its one published bin takes `vercel-json` and `sandbox prepare` and nothing else, a turn
is started by calling a TypeScript API from inside a Next.js/Node app, and for its two
Claude-family harnesses that turn runs only in a Vercel Sandbox (`sandbox_required` otherwise).
The model is fixed on the agent at module scope, `StartOptions` and `SendOptions` carry none, and
Codex's `model`, `base_url` and `env_key` are reserved keys that throw if an app sets them — so the
matrix's switch scenario has no API to drive. There is no skill loader, no instruction-file
convention (Claude runs with `settingSources: []` on purpose) and no per-invocation MCP
configuration. Apache-2.0, alive (320 stars, pushed 2026-11-11), and explicitly experimental on
`0.0.x`.

What would reopen it: a one-shot turn subcommand on its own published bin —
`durable-harness run --session <id> --model <gateway-id>` writing NDJSON to stdout, on a `virtual()`
workspace under `WORKFLOW_TARGET_WORLD=local`. Even then it would be a durability VARIANT of the
claude, codex, opencode and pi rows rather than a new base, which is a maintainer's call.

Its row, with the twenty other harnesses reviewed and not supported and the one concrete artifact
that would reopen each, is in [harness-candidates.md](harness-candidates.md).

## Models added 2026-12-19

**What was read.** On 2026-12-19: Google's Gemini API model, pricing and changelog pages, Meta's model and pricing pages, and the aggregators' own lists (OpenRouter's `/api/v1/models`, Vercel's `/v1/models`, LLMTR's `/v1/models` and TokenRouter's public `/api/pricing`). Two chat models with tool calling are new since 2026-12-17. Prices are per million tokens, no markup. The same figures are written beside the gateway's catalog and pinned by `gateway/tests/test_models_2026_12_19.py`.

| Model | Vendor's id | Released | Price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| gemini-helium | `gemini-helium` | 2026-12-18 (generally available) | $1.50 / $7.50, $0.075 (Google's list price) | [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) | Google (`gemini-helium`), OpenRouter and Vercel (`google/gemini-helium`) |
| muse-glimmer-1.5 | open weights | listed 2026-12-18 | $0.30 / $1.20, $0.04 (OpenRouter's and Vercel's price; Meta's own API serves no Glimmer model) | [Meta models](https://dev.meta.ai/docs/models) | OpenRouter and Vercel (`meta/muse-glimmer-1.5`) |

**gemini-helium** is the successor to `gemini-4-hydrogen`, at the same price: one tier, implicit caching only. It takes text, images, audio, video and PDFs, with a 1M-token context and function calling. Google gives `gemini-4-hydrogen` no shutdown date, so it stays.

**muse-glimmer-1.5** is the newest model in Meta's open-weight Glimmer line. It takes text, images and video, with a 1,048,576-token context, and both aggregators list it with tools.

**Where they are offered.**
- `gemini-helium`: on the 29 bases that offer `gemini-4-hydrogen`. It leads the Google family in the model order. As with the rest of the family, the HarnessRouter API's Responses route does not carry it for dcode and roder.
- `muse-glimmer-1.5`: on 28 bases, the 26 that offer `muse-glimmer-30b` plus dcode and jcode. `muse-glimmer-30b` is off those two because of its own measured results there, and another model doesn't inherit them.
- Neither is on TokenRouter's list, so both are held in `_TOKENROUTER_NO_CHANNEL`.
- LLMTR lists `gemini-helium`, but its table here names no Gemini 4 model, because none has been measured there, so it is left off.
- No default changed. The vision and text-only sets and the reasoning levels wait for a measurement.

**Not added.**
- `prime-intellect/intellect-4` (OpenRouter and LLMTR) and `nex-agi/nex-ic` (OpenRouter only): families not carried here.
- `langchain/raven-1`: an evaluation model.
- `meta/muse-realtime-voice-1.0` (realtime voice), `bytedance/seedance-2.6` and `klingai/kling-4.5-preview` (video): not chat models.
- The `-fast`, `:batch`, `:tee`, `:free` and `-honey` entries: serving variants of models already listed.

**Measured on 2026-12-19,** on a test instance running 0.45.8-rc.1. Each turn asked for a hash the model could only get by running a command in its shell. A pass needed three things: the right hash, a tool call, and the requested model, read back from the turn's own record.

| Model | Route | Hermes | Pi | OpenCode | Served as |
|---|---|---|---|---|---|
| gemini-helium | OpenRouter | 2 of 2 | 2 of 2 | 2 of 2 | `google/gemini-helium` |
| gemini-helium | Vercel | 2 of 2 | 2 of 2 | 2 of 2 | `google/gemini-helium` |
| muse-glimmer-1.5 | OpenRouter | 2 of 2 | 2 of 2 | 2 of 2 | `meta/muse-glimmer-1.5` |
| muse-glimmer-1.5 | Vercel | 2 of 2 | 2 of 2 | 2 of 2 | `meta/muse-glimmer-1.5` |

Each pair of turns is a first turn and a follow-up in the same conversation. Not yet measured: the other bases, Google's own route, image input and reasoning levels.

## Models added 2026-12-17

**What was read.** On 2026-12-17: Mistral's announcement, model pages and pricing page, and the aggregators' own lists (OpenRouter's `/api/v1/models`, Vercel's `/v1/models`, LLMTR's `/v1/models` and TokenRouter's public `/api/pricing`). Two models users can call are new since 2026-12-15, both released by Mistral that day in public preview. Prices are list prices per million tokens, no markup. The same figures are written beside the gateway's catalog and pinned by `gateway/tests/test_models_2026_12_17.py`.

| Model | Vendor's id | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| mistral-5-flash | `mistral-5-flash` | 2026-12-17 | $0.21 / $0.60, $0.025 | [Mistral pricing](https://docs.mistral.ai/inference/pricing) | OpenRouter (`mistralai/mistral-5-flash`), Vercel (`mistral/mistral-5-flash`) |
| mistral-5-nano | `mistral-5-nano` | 2026-12-17 | $0.105 / $0.30, $0.0125 | [Mistral pricing](https://docs.mistral.ai/inference/pricing) | OpenRouter (`mistralai/mistral-5-nano`), Vercel (`mistral/mistral-5-nano`) |

[Mistral's announcement](https://mistral.ai/news/mistral-5/) and model pages give, for both:
- open weights, as a mixture of experts: 422B parameters with 24B active (Flash), 95B with 7B active (Nano);
- a 1M-token context and up to 256K tokens of output;
- text and image input;
- function calling.

Vercel charges Mistral's list price. OpenRouter listed half of it on the day, and none of Mistral's pages names a promotion, so the list price here is Mistral's own.

**Both always reason.** OpenRouter's list calls reasoning mandatory for them and gives the efforts `low`, `high` and `max`. No level has been measured on them here, so a turn that asks for one gets the model's default, and says so.

**Where they are offered.** On the 28 bases that offer `mistral-large-4`, just before it: the newest first in the Mistral family. TokenRouter's and LLMTR's lists carry neither, so both are held in `_TOKENROUTER_NO_CHANNEL` and LLMTR's table does not name them. No default changed, and the vision and text-only sets wait for a measurement.

**Not added.**
- `juice/juice-1`: no tool calling.
- `scaledown/toolcall-fast:free`: a free model on OpenRouter only.
- `google/gemini-live-1` and `google/gemini-live-duplex-1` (realtime voice), `google/lyria-4` (music), `meta/muse-image-2.0` and `meta/muse-video-2.0` (media): not chat models.
- `typesafe-ai/jev-1.16.0` and `google/gemini-decision-2`: evaluation models.

**Measured on 2026-12-17,** on a test instance running 0.45.4-rc.1. Each turn asked for a hash the model could only get by running a command in its shell. A pass needed the right hash, a tool call and the model asked for, read back from the turn's own record.

| Model | Route | Hermes | Pi | OpenCode | Served as |
|---|---|---|---|---|---|
| mistral-5-flash | OpenRouter | 2 of 2 | 2 of 2 | 2 of 2 | `mistralai/mistral-5-flash` |
| mistral-5-flash | Vercel | 2 of 2 | 2 of 2 | 2 of 2 | `mistral/mistral-5-flash` |
| mistral-5-nano | OpenRouter | 2 of 2 | 2 of 2 | 2 of 2 | `mistralai/mistral-5-nano` |
| mistral-5-nano | Vercel | 2 of 2 | 2 of 2 | 2 of 2 | `mistral/mistral-5-nano` |

Each pair of turns is a first turn and a follow-up in the same conversation. The other 25 bases, image input and reasoning levels have not been measured.

## Models added 2026-12-15

**What was read.** On 2026-12-15: DeepSeek's own change log, release news and pricing page, and the aggregators' own lists. Those are OpenRouter's `/api/v1/models`, Vercel's `/v1/models`, LLMTR's `/v1/models`, and TokenRouter's public `/api/pricing` (its `/v1/models` needs a key). One model users can call is new since 2026-12-09: `deepseek-v4.1-flash-1214`, which DeepSeek released on 2026-12-14. OpenRouter and Vercel list tools for it; TokenRouter's price list names no capabilities. Prices are list prices per million tokens, no markup. The same figures are written beside the gateway's catalog and pinned by `gateway/tests/test_models_2026_12_15.py`.

| Model | Vendor's id | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| deepseek-v4.1-flash-1214 | `deepseek-flash` (DeepSeek-V4.1-Flash-1214) | 2026-12-14 | $0.30 / $1.20, $0.006 (peak; off-peak half of that) | [DeepSeek: models and pricing](https://api-docs.deepseek.com/quick_start/pricing) | OpenRouter, TokenRouter, Vercel (`deepseek/deepseek-v4.1-flash-1214`) |

DeepSeek's [change log](https://api-docs.deepseek.com/updates) has an entry dated 2026-12-14, "DeepSeek-V4.1-Flash-1214 Update", and its [news post](https://api-docs.deepseek.com/news/news261214/) ("More Autonomy, Less Effort") gives:
- stronger agentic capabilities;
- parallel tool calls;
- computer use;
- a 1M-token context.

DeepSeek's own API serves it as `deepseek-flash`, and "the API calling method and pricing remain unchanged". Peak hours are 01:00–04:00 and 06:00–10:00 UTC, Monday to Friday. The list price is the peak price, the same as `deepseek-v4.1-flash`'s.

OpenRouter lists it with tools (canonical `deepseek/deepseek-v4.1-flash-20261214`), and Vercel tags it tool-use. TokenRouter's public list carries `deepseek/deepseek-v4.1-flash-1214`, the shared slug, so it is not held in `_TOKENROUTER_NO_CHANNEL`. A price listing does not prove a channel; the real turns decide. LLMTR's list does not carry it: under `deepseek/` it lists `deepseek-v4.1-flash-1017` and `deepseek-flash`, so LLMTR's table does not name it, as it does not name `deepseek-v4.1-flash`.

**`deepseek-v4.1-flash` stays as it is.** OpenRouter's plain `deepseek/deepseek-v4.1-flash` is the 2026-09-10 snapshot (canonical `deepseek/deepseek-v4.1-flash-20260910`), a different model from 1214.

**Where it is offered.** On 28 bases: the 27 that offer `deepseek-v4.1-flash`, just before it, and vibe. It comes first in the DeepSeek family in the model order. `deepseek-v4.1-flash` is off vibe for its own answer there: it refused its follow-up's word ("I'm Vibe, built by Mistral AI, …"). 1214 is another checkpoint, and a measured exclusion is that model's own answer, so 1214 does not inherit it (the rule of 2026-11-29). No default changed, and the vision and text-only sets wait for a measurement.

**Not added.**
- `quiverai/arrow-2.5` and `quiverai/arrow-2.5-telos` (Vercel only): QuiverAI's SVG-generation models, a family not carried here.
- `klingai/kling-4.0` and `klingai/kling-4.0-flash` (video) and `klingai/kling-image-4.0` (image): media models, not chat.
- `nace-ai/drex-max-v2` and `subquadratic/subq-snap-1.3`: evaluation models.
- OpenRouter's `z-ai/glm-5.3:free`: a free variant of a listed model.
- `deepseek-v4.1-flash-1017`: an earlier dated snapshot that the catalog never carried; 1214 supersedes it.

**Not yet measured.** No live turn has run on it yet.

## Models changed 2026-12-09

**What was read.** On 2026-12-09: Meta's and Ant's own pricing pages, Tencent's notice, and the aggregators' own lists. Those are OpenRouter's `/api/v1/models` and Vercel's `/v1/models` (both read at 18:47Z), and TokenRouter's public `/api/pricing` (its `/v1/models` needs a key). One model users can call is new since 2026-12-05: `muse-ember-1.1`, which Meta released on 2026-12-08. One comes back, `ling-3.2-flash`, and one goes, `hunyuan-4-preview`.

| Model | Change | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| muse-ember-1.1 | added | 2026-12-08 | free until 11:59pm Pacific 2026-12-15 (150 RPM / 3M TPM while free), then $0.07 / $0.35, $0.002, one rate at any context length, Standard mode only | [Meta: pricing and rate limits](https://dev.meta.ai/docs/pricing-rate-limits) | Vercel (`meta/muse-ember-1.1`) |
| ling-3.2-flash | back | 2026-11-05 | $0.30 / $0.90, $0.06 for its OpenRouter listing; CNY 2 / 6, 0.40 on Ant's own API | [Ant Ling pricing](https://developer.ant-ling.com/en/docs/models/price/) | OpenRouter (`inclusionai/ling-3.2-flash`) |
| hunyuan-4-preview | removed | | | [Tencent's notice](https://www.tencentcloud.com/document/product/1300/81489) | none |

**muse-ember-1.1.** Meta's page gives a 1,048,576-token context, tool calling, structured output, image and document input, and six reasoning levels. Vercel lists it with tools, at $0 while it is free. OpenRouter lists only `meta/muse-ember-1.1:free`, a free variant, and no paid id, so the model is held in `_OPENROUTER_NO_CHANNEL`. TokenRouter's list names `meta/muse-ember` (1.0) and not 1.1, so it is held in `_TOKENROUTER_NO_CHANNEL` too, as muse-ember-1.0 is. It is offered on the 26 bases that offer `muse-ember-1.0`, just before it, and comes before it in the model order.

**ling-3.2-flash.** OpenRouter delisted it on 2026-12-02, and it came out of the catalog then. OpenRouter has listed it again since 2026-12-07 (read again 2026-12-09): one endpoint, DeepInfra, with tools, at the price Ant's own page gives for that listing. OpenRouter is still its only route, so it stays in Vercel's and TokenRouter's no-channel sets. It is offered again on hermes and goose, beside `ling-3.0-flash`.

**hunyuan-4-preview.** Tencent discontinued `hy4-preview` on 2026-12-07 and names `hunyuan-4` (`hy4`) as its replacement. OpenRouter no longer lists `tencent/hy4-preview`. Vercel still does, but the vendor no longer serves it. It is removed from the catalog, every base, the model order and the console's lists. `hunyuan-4` and `hunyuan-4-flash` stay.

No default changed, and the vision and text-only sets wait for a measurement.

**Not added.** `gemini-nano-banana-3`, an image model. OpenRouter's `:free`, `:tee` and `:batch` variants of models already listed.

**Live turns, measured 2026-12-09** on the test instance, running this change as 0.44.2-rc.1, with each model measured alone. Each turn had to run the shell tool and repeat what it printed. A pass means the turn completed with the right output, recorded the asked model, carried no `requested_model` or `model_fallback`, and was served as the model itself:

| Model | Connection: base | Result | Shell tool the base used | Served as |
|---|---|---|---|---|
| muse-ember-1.1 | Vercel: hermes | pass | `terminal` | `meta/muse-ember-1.1` |
| muse-ember-1.1 | Vercel: pi | pass | `bash` | `meta/muse-ember-1.1` |
| ling-3.2-flash | OpenRouter: hermes | pass | `terminal` | `inclusionai/ling-3.2-flash` |
| ling-3.2-flash | OpenRouter: goose | pass | `shell` | `inclusionai/ling-3.2-flash` |
| hunyuan-4 (the replacement, a control) | OpenRouter: hermes | pass | `terminal` | `tencent/hy4` |

OpenRouter and TokenRouter carry no muse-ember-1.1 and Vercel and TokenRouter no ling-3.2-flash, so those rows do not exist.

## Models added 2026-12-05

**What was read.** On 2026-12-05: Alibaba's own model page, and the aggregators' own lists. Those are OpenRouter's and Vercel's `/v1/models`, LLMTR's `/v1/models`, and TokenRouter's public `/api/pricing` (its `/v1/models` needs a key). One model users can call is new since 2026-12-03: `qwen4-35b-a3b`, the first open-weight Qwen 4, which Alibaba released on 2026-12-04. Every list that carries it lists tools for it. Prices are list prices per million tokens, no markup. The same figures are written beside the gateway's catalog and pinned by `gateway/tests/test_models_2026_12_05.py`.

| Model | Vendor's id | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| qwen4-35b-a3b | `qwen4-35b-a3b` | 2026-12-04 | $0.06 / $0.36, $0.003 (explicit cache write $0.075) | [Model Studio: qwen4-35b-a3b](https://www.alibabacloud.com/help/en/model-studio/qwen4-35b-a3b) (Singapore, international; page last updated 2026-12-04) | OpenRouter, LLMTR (`qwen/qwen4-35b-a3b`), Vercel (`alibaba/qwen4-35b-a3b`) |

Alibaba's page gives:
- a sparse MoE with 35B parameters, about 3B active per step;
- a 1M-token context;
- text, image and video in;
- function calling, structured output and thinking.

The China (Beijing) and US (Virginia) regions list $0.057 / $0.339, cached $0.003. TokenRouter's public list carries no Qwen 4 model, so `qwen4-35b-a3b` is held in `_TOKENROUTER_NO_CHANNEL`, as `qwen4-max` is.

**Where it is offered.** On the 25 bases that offer `qwen3.8-2.4t-a95b`, just before it, so it leads the open-weight Qwens on each. In the model order it comes after `qwen3.8-max`. No default changed, and the vision and text-only sets wait for a measurement.

**Not added.**
- Claude Mythos 5, 5.1 and 5.2, on OpenRouter's list since 2026-12-03. OpenRouter describes them as the same models as Claude Fable 5, 5.1 and 5.2 (offered here), for organizations Anthropic has verified.
- gpt-5.6-cyber: OpenAI's cybersecurity model, for vetted security teams only.
- A stealth model on both aggregators' lists, which names no vendor and no price.

**Live turns, measured 2026-12-05** on the test instance, running this change as 0.43.19-rc.1, with the model measured alone. Each turn had to run the shell tool and repeat what it printed. A pass means the turn completed with the right output, recorded the asked model, carried no `requested_model` or `model_fallback`, and was served as the model itself:

| Model | Connection: base | Result | Shell tool the base used | Served as |
|---|---|---|---|---|
| qwen4-35b-a3b | OpenRouter: hermes | pass | `terminal` | `qwen/qwen4-35b-a3b` |
| qwen4-35b-a3b | OpenRouter: qwen | pass | `run_shell_command` | `qwen/qwen4-35b-a3b` |
| qwen4-35b-a3b | OpenRouter: pi | pass | `bash` | `qwen/qwen4-35b-a3b` |
| qwen4-35b-a3b | Vercel: hermes | pass | `terminal` | `alibaba/qwen4-35b-a3b` |
| qwen4-35b-a3b | Vercel: qwen | pass | `run_shell_command` | `alibaba/qwen4-35b-a3b` |
| qwen4-35b-a3b | Vercel: pi | pass | `bash` | `alibaba/qwen4-35b-a3b` |

LLMTR's row was not measured here, because the test instance has no LLMTR connection. The row follows LLMTR's own list, which names the model with tools.

## Models added 2026-12-03

**What was read.** On 2026-12-03, each vendor's own model and pricing pages, and the aggregators' own lists: OpenRouter's and Vercel's `/v1/models`, TokenRouter's public `/api/pricing` (its `/v1/models` needs a key, and a price listing does not prove a channel) and LLMTR's `/v1/models`. Two models are new since 2026-12-01: `glm-5.4`, which Z.ai opened on its API on 2026-12-02 (on 2026-11-29 it was in Z.ai's GLM Coding Plan only, so it was not added then), and `minimax-m4`, which MiniMax launched on 2026-12-03. Every list that carries one lists tools for it. Prices are list prices per million tokens, no markup; the same figures are written beside the gateway's catalog and pinned by `gateway/tests/test_models_2026_12_03.py`.

| Model | Vendor's id | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| glm-5.4 | `glm-5.4` | on Z.ai's API 2026-12-02 | $1.40 / $4.40, $0.26 (the same as GLM-5.3) | [Z.ai pricing](https://docs.z.ai/guides/overview/pricing), [GLM-5.4](https://docs.z.ai/guides/llm/glm-5.4) | OpenRouter, TokenRouter (`z-ai/glm-5.4`), Vercel, LLMTR (`zai/glm-5.4`) |
| minimax-m4 | `MiniMax-M4` | 2026-12-03 | $0.80 / $3.10, $0.05 (one tier) | [MiniMax pricing](https://platform.minimax.io/docs/pricing/overview), [MiniMax models](https://platform.minimax.io/docs/guides/models-intro) | OpenRouter, TokenRouter, Vercel (`minimax/minimax-m4`) |

Z.ai's pricing page had no GLM-5.4 row when it was first read on 2026-12-03, so the price was read from Z.ai's own endpoint on OpenRouter ($1.40 / $4.40, $0.26 cached), the same as GLM-5.3's row on that page; by 18:53 UTC the page carried a GLM-5.4 row with the same figures. Z.ai's model page gives `glm-5.4` 1M context, 128K output and function calling. MiniMax's gives MiniMax-M4 1M context, and now lists MiniMax-M3 among its legacy models, with no shutdown date.

`glm-5.4` is offered on the 25 bases that offer `glm-5.3`, just before it. `minimax-m4` is offered on the 3 bases that offer `minimax-m3` (hermes, goose and minimax), first in the MiniMax family as its newest: just before `minimax-m3` on hermes and goose, and before `minimax-m3.1-flash` on the minimax base, the only base that offers that one. No no-channel set holds either: OpenRouter, Vercel and TokenRouter list both, and LLMTR lists `glm-5.4` but not `minimax-m4` (LLMTR's table names only what its list carries). `glm-5.3` and `minimax-m3` stay. No default changed; the minimax base's stays `minimax-m3`.

**Not added.** ling-3.2-air (inclusionAI, open weights, 2026-11-25): OpenRouter serves it through a single host, and there is no vendor list price.

**LLMTR's table, re-checked.** Every row was checked against LLMTR's `/v1/models` on 2026-12-03 (19:20 UTC). Two had moved: `glm-5.3` from `z-ai/glm-5.3` to `zai/glm-5.3`, and `glm-5.3-flash` from `z-ai/glm-5.3-flash` to `zai/glm-5.3-flash`. One had left: the list no longer carries `deepseek/deepseek-v4-flash` (DeepSeek retired the model on 2026-09-10; the list's `deepseek/deepseek-flash` is DeepSeek V4.1 Flash, another model), so `deepseek-v4-flash` is off LLMTR's table and runs through OpenRouter and Vercel. The other 40 rows are on the list as they were, with tools. Pinned by `gateway/tests/test_llmtr_list_2026_12_03.py`, which holds the list as read.

**Live turns, measured 2026-12-03** on the test instance (its running build plus this change), the model measured alone, one hermes turn per connection that had to run its shell tool and repeat what it printed. Each turn completed with the right output, recorded the asked model, carried no `requested_model` or `model_fallback`, and was served as the model itself:

| Model | Connection: bases | Result | Served as |
|---|---|---|---|
| glm-5.4 | OpenRouter: hermes | pass | `z-ai/glm-5.4` |
| glm-5.4 | Vercel: hermes | pass | `zai/glm-5.4` |
| glm-5.4 | TokenRouter: hermes | pass | `glm-5.4` |
| minimax-m4 | OpenRouter: hermes | pass | `minimax/minimax-m4` |
| minimax-m4 | Vercel: hermes | pass | `minimax/minimax-m4` |
| minimax-m4 | TokenRouter: hermes | pass | `MiniMax-M4` |

LLMTR's glm-5.4 was not measured here (the test instance has no LLMTR connection); its row follows LLMTR's own list, which names it with tools.

## OpenRouter stopped listing step-5-preview, 2026-12-03

OpenRouter's `/v1/models` no longer lists `stepfun/step-5-preview`; it lists `stepfun/step-5`, StepFun's general release of it (2026-11-30). Vercel still lists `stepfun/step-5-preview`. So `step-5-preview` stays in the catalog and comes off OpenRouter's table only: a setup on it runs through a Vercel AI Gateway connection, and `step-5` runs through either.

## Model retired 2026-12-01

| Model | What the vendor announced | Runs on now | Source |
|---|---|---|---|
| gemini-4-argon | Google's deprecation notice, effective 2026-12-15: every `gemini-4-argon` request is redirected to `gemini-4-carbon`, which has the same price ($4 / $20, $0.20 cached per 1M from 2026-12-01), the same API, context window and tools | gemini-4-carbon | [Gemini deprecations](https://ai.google.dev/gemini-api/docs/deprecations) |

It is offered nowhere from 2026-12-01: off every base's list, off Google's, OpenRouter's and Vercel's tables (TokenRouter and LLMTR never carried it), and off the console's lists. No base defaulted to it. A setup, task or conversation that still names it runs on gemini-4-carbon, the redirect Google makes: the gateway resolves a retired id to its successor (`_RETIRED_MODELS` in `gateway/app.py`) where a turn's model is resolved and where a setup's default is checked, so the turn's served model and its bill both say gemini-4-carbon. gemini-4-carbon is offered on fast-agent, where gemini-4-argon was off for its own measured answer (2026-10-27), so a fast-agent setup saved on argon runs there too. Its rows in [support-matrix.md](support-matrix.md) are kept as the record of what was measured.

## Models added 2026-12-01

**What was read.** On 2026-12-01, StepFun's own pricing page and the aggregators' own lists (OpenRouter's and Vercel's `/v1/models`, TokenRouter's public `/api/pricing`). One model is new since 2026-11-29: `step-5`, StepFun's general release (2026-11-30) of `step-5-preview`. Both aggregators list it with tools and 1M context at StepFun's price; TokenRouter's list carries neither `step-5` nor `step-5-preview`, so the gateway holds it in TokenRouter's no-channel set.

| Model | Vendor's id | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| step-5 | `step-5` | 2026-11-30 | $1 / $2.70, $0.10 (cache writes at the input price) | [StepFun pricing](https://platform.stepfun.ai/docs/en/guides/pricing/details) | OpenRouter, Vercel (`stepfun/step-5`) |

It is offered on the 25 bases that offer `step-5-preview`, just before it. `step-5-preview` stays: StepFun has announced no shutdown date. No default changed.

**Live turns, measured 2026-12-01** on the test instance (its running build plus this change), through its Vercel AI Gateway connection, the model measured alone on each base:

| Model | Connection: bases | Result |
|---|---|---|
| step-5 | Vercel: opencode, hermes | 10 of 10, every step-5 turn served as `stepfun/step-5` |

## Models added 2026-11-29

**What was read.** On 2026-11-29, each vendor's own model and pricing pages, and the aggregators' own lists: OpenRouter's and Vercel's `/v1/models`, and TokenRouter's public `/api/pricing` (its `/v1/models` needs a key, and a price listing does not prove a channel). Every list that carries one of these lists tools for it. Prices are list prices per million tokens, the vendor's standard tier, no markup; the same figures are written beside the gateway's catalog and pinned by `gateway/tests/test_models_2026_11_29.py`.

| Model | Vendor's id | Released | List price: in / out, cached | Read on | Carried by |
|---|---|---|---|---|---|
| gemini-4-neon | `gemini-4-neon` | 2026-11-18 | $3 / $15, $0.15 (one tier) | [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) | Google, OpenRouter, Vercel, TokenRouter |
| gemini-4-hydrogen | `gemini-4-hydrogen` | 2026-11-12 | $1.50 / $7.50, $0.075 (one tier; free tier too) | [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) | Google, OpenRouter, Vercel |
| gemini-4-carbon | `gemini-4-carbon` | 2026-11-10 | $2 / $10, $0.10 through 2026-11-30; $4 / $20, $0.20 from 2026-12-01 | [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) | Google, OpenRouter, Vercel |
| gpt-6.1-terra | `gpt-6.1-terra` | 2026-10-26 | $1 / $5, $0.05, cache write $1.25; above 272k prompt tokens $2 / $7.50, $0.10, write $2.50 | [OpenAI pricing](https://developers.openai.com/api/docs/pricing) | OpenAI, OpenRouter, Vercel |
| grok-4.7 | `grok-4.7` | 2026-09 | $2 / $6, $0.50; from 200k prompt tokens $4 / $12, $1 | [xAI models](https://docs.x.ai/developers/models) | OpenRouter, Vercel (`spacexai/`), TokenRouter |
| mistral-large-4 | `mistral-large-4-0` | 2026-10-05 | $0.70 / $2.10, $0.07 | [Mistral pricing](https://docs.mistral.ai/inference/pricing) | OpenRouter (`mistralai/mistral-large-4-0`), Vercel (`mistral/mistral-large-4`) |
| muse-ember-1.0 | `muse-ember-1.0` | not stated (aggregators 2026-11-09) | $0.10 / $0.50, $0.004; above 200k input tokens $0.30 / $1.50, $0.012 | [Meta pricing](https://dev.meta.ai/docs/pricing-rate-limits) | OpenRouter, Vercel (`meta/muse-ember`) |
| kimi-k3.1-pro | `kimi-k3.1-pro` | not stated (aggregators 2026-10-23) | $2 / $10, $0.20, cache write $2 (5 min) | [Kimi pricing](https://platform.kimi.ai/docs/pricing/chat) | OpenRouter, Vercel, TokenRouter |
| qwen3.8-2.4t-a95b | `qwen3.8-2.4t-a95b` | 2026-08-12 | $2 / $6, no cache price published | [Model Studio pricing](https://www.alibabacloud.com/help/en/model-studio/model-pricing) | OpenRouter, Vercel (`alibaba/`) |
| qwen3.8-omni-flash | `qwen3.8-omni-flash` | 2026-09-17 | $0.15 / $0.47, $0.016 | [Model Studio pricing](https://www.alibabacloud.com/help/en/model-studio/model-pricing) | OpenRouter, Vercel (`alibaba/`) |
| glm-5.3-flashx | `glm-5.3-flashx` | not stated (aggregators 2026-09-18) | $0.37 / $1.25, $0.075 | [Z.ai pricing](https://docs.z.ai/guides/overview/pricing) | OpenRouter, Vercel (`zai/`), TokenRouter |
| hunyuan-4 | `hy4` | aggregators 2026-11-03 | $0.834 / $2.501, $0.042; billed at half until 2026-12-31 23:59:59 Beijing time | [TokenHub pricing](https://www.tencentcloud.com/document/product/1300/78937) | OpenRouter, Vercel, TokenRouter (`tencent/hy4`) |
| hunyuan-4-flash | `hy4-flash` | aggregators 2026-11-16 | $0.07 / $0.281, $0.003; billed at half until 2026-11-30 04:00 UTC | [TokenHub pricing](https://www.tencentcloud.com/document/product/1300/78937) | OpenRouter, Vercel, TokenRouter (`tencent/hy4-flash`) |
| mimo-v2.6-pro | `mimo-v2.6-pro` | 2026-09-22 | $0.435 / $0.87, $0.0036 | [MiMo pricing](https://mimo.mi.com/docs/en-US/price/pay-as-you-go) | OpenRouter, Vercel, TokenRouter (`xiaomi/`) |
| mimo-v2.6-flash | `mimo-v2.6-flash` | 2026-09-22 | $0.14 / $0.28, $0.0028 | [MiMo pricing](https://mimo.mi.com/docs/en-US/price/pay-as-you-go) | OpenRouter, Vercel, TokenRouter (`xiaomi/`) |
| seed-2.1-turbo | `dola-seed-2-1-turbo` | version 260628 | $0.50 / $2.50, $0.10 (up to 256k) | [ModelArk pricing](https://docs.byteplus.com/docs/en/modelark/model-pricing.md) | OpenRouter (`bytedance-seed/seed-2-1-turbo`), Vercel (`bytedance/seed-2.1-turbo`) |
| seed-2.0-lite | `seed-2-0-lite-260428` | version 260428 | $0.25 / $2, $0.05 up to 128k; $0.50 / $4, $0.10 above | [ModelArk pricing](https://docs.byteplus.com/docs/en/modelark/model-pricing.md) | OpenRouter (`bytedance-seed/seed-2.0-lite`), TokenRouter (`seed-2-0-lite-260428`) |
| seed-2.0-mini | `seed-2-0-mini-260428` | version 260428 | $0.10 / $0.40, $0.02 up to 128k; $0.20 / $0.80, $0.04 above | [ModelArk pricing](https://docs.byteplus.com/docs/en/modelark/model-pricing.md) | OpenRouter (`bytedance-seed/seed-2.0-mini`), TokenRouter (`seed-2-0-mini-260428`) |
| step-5-preview | `step-5-preview` | not stated (OpenRouter 2026-10-08, Vercel 2026-09-20) | $1 / $2.70, $0.10 | [StepFun pricing](https://platform.stepfun.ai/docs/en/guides/pricing/details) | OpenRouter, Vercel |
| ling-3.2-flash | `Ling-3.2-flash` | 2026-11-05 | ¥2 / ¥6, ¥0.40 on Ant's own API (CNY only); Ant's USD price for its OpenRouter listing $0.30 / $0.90, $0.06 | [Ant Ling pricing](https://developer.ant-ling.com/en/docs/models/price/) | OpenRouter |

A provider not named in the last column does not carry the model: the gateway holds it in that aggregator's no-channel set. LLMTR was not read for any of these, and Azure Foundry not for gpt-6.1-terra, so neither is offered them.

**Where each is offered (candidates).** Beside its closest sibling, on every base whose list names that sibling, newest first in its family. Where a sibling is off a base for its own measured answer, the new model is offered there, as Qwen4-Max was on fast-agent: so hunyuan-4 and hunyuan-4-flash are on dcode, fast-agent, jcode, mimo and opensquilla, where hunyuan-4-preview failed; kimi-k3.1-pro on jcode, mimo and nanobot; the Gemini 4 ids on fast-agent; mistral-large-4 on mimo; qwen3.8-omni-flash on mimo and zeroclaw; qwen3.8-2.4t-a95b on fast-agent.
- gemini-4-neon, -hydrogen, -carbon: the 26 bases that reach gemini-4-argon, the Gemini CLI included (its pinned ids carry them), and Google AI Studio's own table.
- gpt-6.1-terra: Responses-only, on the 8 bases that offer gpt-6-astra (codex, hermes, pi, dsh, opencode, omp, kilo, mimo). OpenAI's model page says tool calling needs the Responses API.
- muse-ember-1.0: the 24 bases that offer Muse Spark and Wonder (cheetahclaws offers only Glimmer of that family).
- ling-3.2-flash: hermes and goose, where ling-3.0-flash is. **Removed 2026-12-02:** OpenRouter, its only route, delisted it. **Back 2026-12-09:** OpenRouter lists it again (see "Models changed 2026-12-09").
- mimo-v2.6-pro, mimo-v2.6-flash, seed-2.1-turbo, seed-2.0-lite, seed-2.0-mini: no sibling in the catalog, so the 25 bases that offer every cross-vendor family (those with step-3.7-flash), the mimo base among them.
- every other one: the 25 bases of its sibling (grok-4.6, mistral-medium-3.5, kimi-k3, qwen3.8-27b, qwen3.8-flash, glm-5.3-flash, hunyuan-4-preview, step-3.7-flash).

No default changed. Reasoning levels, vision and text-only input wait for the measurement; Alibaba's page lists qwen3.8-2.4t-a95b as text in only.

**Live turns, measured 2026-11-29** on the test instance (main 0.41.31 plus this change), with its own connections. A pair is a
model on a base, five scenarios each (first turn, follow-up, model switch, artifact, recycle), passing only when the served
model is the one asked for and the turn's codeword comes back. Each model was measured on the connection the instance routes it
to; where that connection failed, the model was routed to another one and measured again.

| Model | Connection: bases | Result |
|---|---|---|
| gemini-4-neon | TokenRouter: opencode, gemini | 10 of 10 |
| gemini-4-hydrogen | Vercel: opencode; Google AI Studio: gemini | 10 of 10 |
| gemini-4-carbon | Vercel: opencode; Google AI Studio: gemini | 10 of 10 |
| gpt-6.1-terra | Vercel: pi, codex | 10 of 10 |
| grok-4.7 | TokenRouter: opencode, hermes | 10 of 10 |
| mistral-large-4 | Vercel: opencode, hermes | 10 of 10 |
| muse-ember-1.0 | Vercel: opencode, pi | 10 of 10 |
| kimi-k3.1-pro | TokenRouter: opencode, kimi; Vercel: opencode, kimi | TokenRouter: the first turn, the follow-up and the switch pass, then every turn that carries tool history answers `400 Bad request` (artifact, recycle; on both bases), so TokenRouter does not offer it. Vercel: 10 of 10 |
| qwen3.8-2.4t-a95b | Vercel: opencode, qwen | 10 of 10 |
| qwen3.8-omni-flash | Vercel: opencode, qwen | 10 of 10 (see the recycle note) |
| glm-5.3-flashx | TokenRouter: opencode, pi | 10 of 10 |
| hunyuan-4 | TokenRouter: opencode, pi; OpenRouter: opencode | TokenRouter: `402 Payment required` (`401008`) on the test account, whose balance holds no cash for Tencent's models; not a model failure, so the TokenRouter row stays for accounts that can pay. OpenRouter: 5 of 5 |
| hunyuan-4-flash | TokenRouter: opencode; OpenRouter: opencode | as hunyuan-4: TokenRouter `402` on the test account; OpenRouter 5 of 5 |
| mimo-v2.6-pro | TokenRouter: opencode, mimo | 10 of 10 |
| mimo-v2.6-flash | TokenRouter: opencode, pi | 10 of 10 (see the recycle note) |
| seed-2.1-turbo | Vercel: opencode, pi | 10 of 10 (see the recycle note) |
| seed-2.0-lite | TokenRouter: opencode, pi | 10 of 10 (see the recycle note) |
| seed-2.0-mini | TokenRouter: opencode, pi | 10 of 10 (see the recycle note) |
| step-5-preview | Vercel: opencode, hermes | 10 of 10 |
| ling-3.2-flash | OpenRouter: hermes, goose | 10 of 10 |
| nemotron-3.5-lightning (re-measured on Vercel) | Vercel: opencode | 5 of 5, tool arguments intact (on 2026-10-08 Vercel had returned them garbled in 4 of 4), so Vercel offers it again |

**The recycle note.** In the first run several models were measured one after another on the same harness, which a new
harness gives a memory by default. Nine recycle turns then answered with the codeword of the model measured just before on
that harness, recalled from the memory rather than from the restored conversation. Measured alone (seed-2.1-turbo on opencode,
mistral-large-4 on hermes, and kimi-k3.1-pro, hunyuan-4, hunyuan-4-flash and nemotron-3.5-lightning), every recycle passed, and
each of those nine pairs passed its other four scenarios, so they are counted as passing.

**Not added.** GLM-5.4 (Z.ai, 2026-11-23): Z.ai serves it in its GLM Coding Plan only. Its page says "The Model API will be made available upon completion of the security assessment" ([GLM-5.4](https://docs.z.ai/guides/llm/glm-5.4)), and no aggregator lists it.

**Removed.** grok-build-0.1: xAI says it "reached end of life on November 19, 2026 and is no longer served on the API", and its alias `grok-build-latest` now resolves to grok-4.5. OpenRouter dropped it on 2026-11-20 and Vercel no longer lists it. No base defaulted to it. Its rows in [support-matrix.md](support-matrix.md) are kept as the record of what was measured.

**OpenRouter's names, checked.** grok-4.20 is asked for as `x-ai/grok-4.20`, muse-wonder-1.0 as `meta/muse-wonder` and qwen3.8-max as `qwen/qwen3.8-max-0902` (the only Qwen3.8-Max on OpenRouter's list). The gateway already sent these; the shared table holds TokenRouter's or Vercel's name by design (`x-ai/grok-4.20-beta`, `meta/muse-wonder-1.0`, `qwen/qwen3.8-max`).

**Retiring, still offered.** Each vendor's announced dates, read 2026-11-29:

| Model | What the vendor announced | Replacement | Source |
|---|---|---|---|
| gemini-3.5-flash | Deprecated on the Gemini API 2026-10-08 (Google answers it with gemini-3.6-flash, so it is off Google's own table); Vertex AI retires it May 19, 2027 or later | gemini-3.6-flash, where the API sends it | [Gemini deprecations](https://ai.google.dev/gemini-api/docs/deprecations) |
| gemini-3.7-flash | Deprecated on the Gemini API 2026-10-08 (answered by gemini-3.8-flash); Vertex AI retires it 2027-01-28 | gemini-4-hydrogen | [Vertex model versions](https://cloud.google.com/vertex-ai/generative-ai/docs/learn/model-versions) |
| kimi-k2.7-code | Closed to new users since 2026-10-31; retirement planned for the end of December 2026 | none named (current: kimi-k3.1-pro, kimi-k3) | [Kimi models](https://platform.kimi.ai/docs/models) |
| hunyuan-4-preview | To be discontinued on TokenHub 2026-12-07 | hunyuan-4 (`hy4`) | [TokenHub](https://www.tencentcloud.com/document/product/1300/81489) |
| mistral-medium-3.5 | Deprecated 2026-10-31, retired 2027-04-30 (OpenRouter's listing says it expires 2027-01-31) | mistral-large-4 | [Mistral models](https://docs.mistral.ai/models) |
| gpt-5.3-codex | Deprecated (notice 2026-10-01), shut down 2027-04-01 | gpt-6-sol | [OpenAI deprecations](https://developers.openai.com/api/docs/deprecations) |
| deepseek-v4-flash | Retired 2026-09-10; DeepSeek's own API answers the name with V4.1-Flash-1017 at the Flash price for now | deepseek-v4.1-flash | [DeepSeek updates](https://api-docs.deepseek.com/updates) |

**Back on Vercel, to be re-measured.** nemotron-3.5-lightning (`nvidia/nemotron-3.5-lightning`) is on Vercel's list and back on the gateway's Vercel table. It was off since 2026-10-08, when Vercel returned its tool arguments garbled (4 of 4 raw calls) and hermes and pi failed 3 of 3 turns, so this is the re-measure's candidate, not a measured pass. An instance whose Vercel integration comes before its OpenRouter one now routes it to Vercel. If the re-measure garbles again, it goes back off.

**Price dates to re-read.** gemini-4-carbon and gemini-4-argon double on 2026-12-01. hunyuan-4-flash's half price ends 2026-11-30 04:00 UTC and hunyuan-4's on 2026-12-31; OpenRouter, Vercel and TokenRouter list both at the half price.

## Qwen4-Max (2026-11-22, six days after Alibaba released it)

**What it is.** The first and so far only model of the Qwen 4 family (released 2026-11-16): closed weights, 1M-token context, text, image and video in, tools. Alibaba Cloud Model Studio names no preview, snapshot or `-latest` alias beside `qwen4-max` (its model and pricing pages, updated 2026-11-21). List price $1.50 in / $4.50 out per million tokens, cached input $0.075, one tier up to 1M; thinking is on by default at the provider and its tokens bill as output.

**Which connections serve it.** On the test instance (main 93994cfc plus the qwen4-max placement), a real turn per pair on qwen, pi and hermes. A turn passed only if the served model was the one asked for and the turn echoed a unique codeword.

| Connection | qwen | pi | hermes |
|---|---|---|---|
| OpenRouter (`qwen/qwen4-max`) | pass | pass | pass |
| Vercel AI Gateway (`alibaba/qwen4-max`) | pass | pass | pass |
| TokenRouter | `404 model_not_found` | `404 model_not_found` | `404 model_not_found` |

TokenRouter's list leaves it out (`_TOKENROUTER_NO_CHANNEL`). LLMTR publishes `qwen/qwen4-max` with tools and is offered from that list; the test instance has no LLMTR connection, so it was not called, as for the GPT-6.2 line.

**The Vercel and OpenRouter columns.** All five scenarios on every base that offers it: the 24 bases that offer Qwen3.8-Max, and fast-agent. 25 of 25 pairs pass on Vercel and 25 of 25 on OpenRouter, every turn on the column's own connection and served as Qwen4-Max itself. cline passes every scenario with its record `unlabelled`, because cline's turns don't report a served model (as for every model there). fast-agent offers it although it does not offer Qwen3.8-Max: that exclusion is for Qwen3.8-Max's own measured answer there, and Qwen4-Max passed. No default changed.

## GPT-6.2 Astra and Sol (2026-11-17, the day OpenAI released them)

**Which connections serve them.** On the test instance (main 8b204a6a plus the 6.2 placement), a real turn per pair on codex and pi (both models) and qwen (Sol, chat-only). A turn passed only if the served model was the one asked for and the turn echoed a unique codeword.

| Connection | codex · Astra | codex · Sol | pi · Astra | pi · Sol | qwen · Sol |
|---|---|---|---|---|---|
| OpenAI | pass | pass | pass | pass | pass |
| OpenRouter | pass | pass | pass | pass | pass |
| Vercel AI Gateway | pass | pass | pass | pass | pass |
| Azure OpenAI | `DeploymentNotFound` | `DeploymentNotFound` | `DeploymentNotFound` | `DeploymentNotFound` | n/a |
| TokenRouter | `404 model_not_found` | `404 model_not_found` | `404 model_not_found` | `404 model_not_found` | n/a |

**The Vercel column.** All five scenarios on every base that offers each model: Sol on the 25 bases that offer gpt-6.1-sol, Astra on the 8 that offer gpt-6-astra. 32 of 33 pairs pass. Two notes:
- **cline** passes every scenario, and its record is `unlabelled`. cline's turns don't report a served model, and gpt-6.1-sol's Vercel row reads the same.
- **openhands** passed its first turn, then every later turn failed with `401` from the runner's MCP relay, and gpt-6.1-sol failed the same way on the same day. The cause was the base, not the model: OpenHands keeps its first turn's relay address for the whole session (#714). With #716 the address stays the same for the session, and openhands passes all five scenarios on gpt-6.2-sol and gpt-6.1-sol (re-measured the same evening).

The chat-only bases keep gpt-6.1-sol's channel refusals for 6.2-sol until that path is measured on its own. No default changed.

## dsh on the runner's relay (2026-10-27, #382)

#382 takes the DeepSeek Harness driver's own relay away: every model call dsh makes now goes through a
route on the runner's relay (`tool_call_deltas_no_empty`, `exact_base`). That changes every call this
base makes, so its columns were measured again on the branch before it ships, and each one REPLACES the
column that was there: a column holding pairs from the driver's relay (main) beside pairs from the
runner's would describe software nobody shipped.

The build: `fix/382-dsh-one-relay` at 3b4d6d8, rebased on #596, the image built from a clean clone, one
self-hosted container with `HR_BACKENDS=dsh` (DeepSeek Harness 0.1.2rc1), owner trust. `run.mjs` ran in
`mcr.microsoft.com/playwright:v1.63.0-noble` on the container's network, one provider at a time, the
instance holding that provider's integration and nothing else.

- **OpenRouter 61/61** (305 of 305 scenario runs), every Claude, GPT, Gemini, Grok, Muse and Llama id
  on the menu, eight of them not on main's OpenRouter column (gpt-6-luna, gpt-6-sol, gpt-6.1-sol,
  claude-haiku-5.5, claude-opus-5.5, claude-sonnet-5.5, gemini-4-argon, muse-wonder-1.0).
- **Vercel 58/58** (290 of 290). gemini-3.1-pro-preview missed its recycle once: asked for the word of
  its first message, it answered `DONE`, the reply to the turn before. The kept session had all four
  earlier turns restored, so the history survived and the model answered the wrong turn; the retest
  passed, and the first try is on the row.
- **TokenRouter 38/38 outside Claude** (190 of 190). Claude is NOT measured on this column. The first
  Claude pair, claude-haiku-4.5, was refused on its first turn: `You have reached your specified API
  usage limits. You will regain access on 2026-11-01 at 00:00 UTC.` A direct call to
  api.tokenrouter.com with `anthropic/claude-haiku-4.5`, the instance not involved, answered the same,
  so it is this account's Claude channel and not the route. The other nine Claude ids were left out
  rather than spent on the same refusal, and their rows from main go with the column. Claude on the
  runner's relay is measured on OpenRouter (12 of 12) and Vercel (11 of 11); TokenRouter's ten are
  re-run once the quota resets.
- deepseek-v4-flash is not on the TokenRouter column: TokenRouter has no channel for it today (`No
  available channel for model deepseek/deepseek-v4-flash`, a direct call). It passes on OpenRouter and
  Vercel.

**Not run**, by name: the custom-harness dimension, the plugin matrix and the family tour
(docs/harness-verification.md steps 2 to 4), and the Anthropic, Azure OpenAI E2, Google and OpenAI
columns. Those four columns' dsh rows are still the ones from main, measured on the driver's relay, as
are the dsh rows in every other column that carries some (the multi-harness columns and the Gemini
family's).

What the run itself got wrong first, each fixed before a row was kept:

- An image built from a Windows checkout with `core.autocrlf` carries CRLF scripts and the container
  dies at once (`env: 'bash\r': No such file or directory`). Build from a clone with LF endings.
- `EXPECT_CONNECTION` is the connection id the turns carry (`integration:tokenrouter`), not the
  integration's name. Started with the name, the first four pairs listed their own connection as
  foreign; recomputed against the id, none was served by another.
- `samemodel.py` reads the gateway's vendor tables at `../../gateway/app.py`, so the suite needs the
  whole tree, not `scripts/support-matrix` alone. Mounted alone, TokenRouter's own names for two models
  (`tencent/hy4-preview`, `nvidia/nemotron-3-super-120b-a12b`) read as substitutions; judged again with
  the tables, both are the model asked for, and every later run mounted the tree.

## `max_output_tokens` is reported, not applied (2026-10-18, #470)

A request's `max_output_tokens` is accepted and named in `metadata.ignored_fields`; no base receives
it. That is a decision, not a gap (GOVERNANCE, "A declined field is not a pending one"): a UHP turn
is many model calls, and a cap on each call's output changes what an agent can do, since it can cut
a tool call off in the middle of its arguments. A turn's budgets here are `max_step` and
`timeout_seconds`.

## hermes and Codex on Azure name the model that served them (2026-10-15)

The open item from 0.33.0-rc.15: hermes switching into gpt-5.5 on Azure finished with no served
model, four of four, and Codex the same, so the same-model rule could not judge those turns. Neither
CLI reports one; the relay reads it, and both bases called Azure directly (Codex also OpenAI's own
endpoint). Both now ride the relay at the connection's own base. Found on the way: the turn's route
was the first placeholder in the environment, and hermes registers its image question route first,
so a hermes turn whose image questions ride the relay read its served model, usage and finish
reason off the image model.

Measured on 0.34.0 in a side container on the test VM (codex and hermes only, a fresh volume), one
turn each straight to the runner, gpt-5.5 on the instance's Azure resource, "Reply with exactly the
word: pong", the hermes turn with its image questions routed through the relay. Then the same image
with this change's runner, then the stock one again with the provider's cache warm:

| Turn | 0.34.0 | with the change | 0.34.0, cache warm |
|---|---|---|---|
| codex (exec) | no model; 11,637 in | gpt-5.5; 1,525 in + 10,112 cached | no model; 11,637 in |
| codex (app-server) | no model; 12,372 in | gpt-5.5; 1,236 in + 11,136 cached | no model; 1,236 in + 11,136 cached |
| hermes | no model; 421 in | gpt-5.5; 421 in + 10,240 cached | no model; 421 in |

So the usage changes too. Codex's exec stream counts cached input as input (every cached token at
the full price) and hermes's counters leave cached input out; the provider's own split, read by the
relay, replaces both, as it already did on every relayed route. Codex's app-server already split
its own count and gains only the served model. Codex compacts a long thread locally behind the
relay; on an Azure URL it had used the provider's /responses/compact (0.154.0). It sends
`store: false` either way.

## Muse Wonder (2026-10-14 and 15)

Meta announced two models. Muse Wonder Full has no API: Meta serves it only inside its own Muse Code
subscription, so no connection can reach it and it is not in the catalog. Muse Wonder is, as
`muse-wonder-1.0` (Meta's own API id), read off each vendor's own list and then called with a tool,
streamed and not:

| Provider | Id | Result |
|---|---|---|
| Vercel AI Gateway | `meta/muse-wonder-1.0` | answers as itself, tool arguments whole |
| OpenRouter | `meta/muse-wonder` | answers as itself, tool arguments whole ($4 / $20 per million) |
| TokenRouter | either name | "No available channel" |
| LLMTR | | not listed |

It cannot be turned off. OpenRouter refuses `none` ("Reasoning is mandatory for this endpoint") and
Vercel accepts it and thinks anyway. One question that needs work, two samples a level, the
provider's own reasoning-token count:

| Level | OpenRouter | Vercel |
|---|---|---|
| none | refused | 606, 661 |
| minimal | 474, 313 | 706, 502 |
| low | 1082, 922 | 531, 457 |
| medium | 1149, 1782 | 1181, 1360 |
| high | 1419, 1245 | 1085, 1321 |
| xhigh | 1517, 1425 | 1563, 826 |

So its levels are minimal to xhigh, and a turn that asks for none gets minimal.

Measured on the review instance (0.34.0-rc.7) on every base that offers the Meta family (21), one
provider column at a time with the instance's route for the model pointed at that integration:

| | OpenRouter | Vercel AI Gateway |
|---|---|---|
| five scenarios (first, follow-up, switch, artifact, recycle) | 21 of 21 | 21 of 21 |

Then the plugin package (skill, stdio MCP, rows, SSE, streamable HTTP), the browser column and a
one-slide deck carrying a stamp, on the instance's own route (Vercel). Seventeen bases passed all
three. Four failed, each on every turn that met the failure, and do not offer it:

- **agentzero:** "Agent stopped after 5 consecutive unusable model responses", on the skill turn, both
  browser tries and the deck.
- **aider:** the model writes the command it means to run behind its sentence, the code fence opened
  mid-line ("as directed.```bash"), so aider finds nothing to run: all five plugin turns, both
  browser tries, and no deck.
- **openhands:** its next request carries two outputs for one tool call, and the provider refuses it
  ("Duplicate function_call_output for call_id ..."): the four MCP transports, both browser tries and
  the deck. Every other model passes on the same base and route.
- **cheetahclaws:** the five scenarios, the plugin package and the browser passed, but no deck came
  within the ten-minute limit, twice.

## Gemini 4 Argon (2026-10-14, the day Google announced it)

Read off each vendor's own list that day: Google AI Studio `gemini-4-argon` (generateContent,
1,048,576 input tokens, thinking), OpenRouter and Vercel `google/gemini-4-argon` ($2 / $10 per
million; Vercel also lists flex and priority tiers). TokenRouter and LLMTR do not list it. A one-line
completion through each of the three came back as `gemini-4-argon` itself.

Thinking levels, by `reasoning_effort` on Google's OpenAI-compatible surface: none, low, medium and
high answered; minimal ("Thinking level MINIMAL is not supported") and xhigh were refused. OpenRouter
refuses none ("Reasoning is mandatory"), as for every Gemini; Vercel took every level.

Measured on the review instance (0.34.0-rc.5), on every base that offers the Gemini family (22,
zeroclaw included), one provider column at a time with the instance's route for the model pointed at
that integration:

| | Google AI Studio | OpenRouter | Vercel AI Gateway |
|---|---|---|---|
| five scenarios (first, follow-up, switch, artifact, recycle) | 22 of 22 | 22 of 22 | 22 of 22 |

Every Argon turn was served by `gemini-4-argon` (Google) or `google/gemini-4-argon` (the aggregators).
Gemini CLI runs on a Google connection only, so its OpenRouter and Vercel rows ran on Google; goose and
cheetahclaws cannot be driven by a Google connection, so their Google row ran on OpenRouter. On the
instance's own route (Vercel), every one of the 22 also passed the plugin package (skill, stdio MCP,
rows, SSE, streamable HTTP), the browser column and a one-slide deck carrying a stamp. Offered on all 22.

## After 0.33.0: three Qoder ids taken off, two fixes from the hosted service's column (2026-10-14)

The hosted service measured the five bases of 0.33.0 on its own connections: first turn, follow-up
and a one-slide `.pptx` for every offered model (failures retested once), then a deck tour, the
plugin package and the browser per base. mimo, jcode, opensquilla and nanobot passed on every
offered model, the same lists as here.

- **qoder offers 12, not 15.** efficient, kmodel and qmodel_latest built the deck in Qoder's sandbox
  and answered without delivering it. `DeliverArtifacts` is the only way a file comes back from
  Qoder, so the person got no file: qmodel_latest on both tries, efficient and kmodel on one of two.
  Qoder serves these ids to every instance alike, so they are off here too.
- **jcode's browser calls were refused by the runner's MCP bridge** (#458). jcode's model writes its
  own `intent` argument into a remote tool's call, and the bridge's input check refused it against
  the browser's closed schemas. On 0.33.0 a jcode browser turn on gpt-5.4 lost three calls before
  the model corrected itself. With the fix: three turns (gpt-5.4 twice, claude-sonnet-5.5), no
  call refused.
- **Hermes probed the runner's relay as a local model server** (#457): 16 requests and about 1.3 s
  before every Hermes turn's first model call. The relay answers them now.
- Checked and not needed here: Gemini tool declarations through Vercel (the runner's relay already
  normalises them once the channel's validator names the problem, measured 2026-10-07 on the same
  nanobot argument), and the model catalog route (0.6 s here, the same as the bases route; hosted's
  slowness came from its remote secret store).

## zeroclaw reviewed on the review instance (2026-10-14, 0.34.0-rc.1 to rc.5)

Every model zeroclaw offered went through the five console scenarios, the plugin package (skill, stdio
MCP, rows, SSE, streamable HTTP), the browser column and a one-slide deck carrying a stamp; on top, the
family tour (13 of 13 families in one conversation), the environments column (3 of 3), the
custom-harness dimension, and the five-turn PDF conversation (5 of 5). Each fix below was measured
before and after on the same instance; the section further down (2026-10-13) is the contributor's own.

- **Paths.** zeroclaw's risk profile defaults to `workspace_only = true` and a denylist holding /etc
  and /usr: `head /etc/os-release`, `ls /env` and a python3 under /usr were refused as "forbidden
  absolute paths outside the workspace". Both are opened; the session's OS user is the boundary.
- **Skills with scripts were skipped** ("script-like files are blocked by skill security policy"):
  the Office skill, for its install.sh. `[skills] allow_scripts = true`.
- **The shell starts empty** and passes only the names it is given: the image skill's `HR_IMAGE_*`
  ("image generation is not configured for this Harness") and `OFFICECLI_RESIDENT_FLUSH` (seven
  decks handed back empty: officecli wrote on idle, after a ten-second turn had ended) are named now.
- **The step budget read as success.** zeroclaw summarises and stops with `end_turn` at
  `max_tool_iterations`; its note in the answer now ends the turn as `max_steps`.
- **34 tools, not 20.** Captured from the request zeroclaw sends (a fake chat/completions server):
  cron and schedule, channel and session messaging, pushover, git_forge, backup, canvas, weather,
  and none of the memory tools the first list named. `allowed_tools` is the measured set of 14
  (MCP tools are admitted on top of it); `delegate` fails ("Missing 'agent' parameter"); `llm_task`
  takes a model override and `deliver_file` hands back a copy the driver drops, so both are never offered.
- **"You are hr".** zeroclaw names the agent after its config alias in the persona it seeds; the
  alias is `zeroclaw` now.
- **State in the checkpoint repo**, every turn (three SQLite stores, the trace log, persona files,
  copied skills): `.harness/zeroclaw/` rides the tar (#460 did the same for nanobot, opensquilla, goose).
- **Not offered:** grok-4.20 (no deck twice: "invalid semantic completion", no text and no tool call);
  nemotron-3-super (no deck; off every sibling base already); qwen3.8-flash (answered the follow-up
  with the first turn's codeword, and provider errors on the artifact after an outage had cleared).
- **Known and left:** zeroclaw keeps a turn's messages only when the turn succeeds, so after a cancel
  the next turn does not know what the cancelled one did.
- **The PDF conversation's first turn** ("follow your instruction: say hi" under an instruction to make
  a PDF): GPT models answer "hi" without a PDF on zeroclaw, pi and opencode alike (32 of 55 zeroclaw
  models, every family represented). It is a property of the prompt, not of a base, and was not used
  to take models off; the rest of the conversation passes on every model tried.

## The four new bases offer only what they run reliably (2026-10-12, 0.33.0-rc.5 to rc.11, the review instance)

The rule from here on, for every base: a base offers the models it was measured to run reliably on
every dimension, and one failure that is the model's own and repeats (on its retest, or in the same
dimension on another base) takes the model off that base. A failure whose cause was the product is
fixed and measured again instead, never used to drop or to keep a model.

**What was measured, per base and per model.** Every model each base could reach went through the
five console scenarios twice (0.33.0-batch3.3 and batch3.7, seven connections) and the family tour.
Then each model left on a base ran, through the API on the review instance: the plugin skill, an
MCP tool over stdio, the free-form rows tool, SSE and streamable HTTP (the row passes only when the
model asked for served it), the browser plug (navigate and click, the answer naming the page), and a
one-page deck with a stamp no other turn could make, downloaded, opened and checked for the stamp.
Every first failure was retested once.

**What each base offers.** mimo 47, jcode 50, opensquilla 51, nanobot 51. Every offered model passed
every dimension above on the build that ships, with one exception named below.

**Taken off, with what each did** (the same text is above `_NOT_OFFERED` in gateway/app.py):
- mimo: claude-opus-4.7 (refuses the scenario prompt, twice), llama-3.3-70b (answers something
  else), llama-4-maverick (writes the tool call as text, twice), qwen3.8-flash (mixes up its
  replies), gpt-5.6-luna (overruns the turn), hunyuan-4-preview (no deck in the tour),
  nemotron-3-super, kimi-k3 (tool call as text), mistral-medium-3.5 (`<use_skill>officecli</use_skill>`
  as text, no deck, two of three), gemini-3.5-flash and gemini-3.6-flash (a blank deck and the turn
  ends, twice each), gpt-5.4-mini (runs the plugin's skill when asked for a named MCP tool).
- jcode: grok-build-0.1 and hunyuan-4-preview (loop on tools to the cap), kimi-k3 (no file, twice),
  gemini-3-flash-preview (degenerates on its first turn), nemotron-3-super, llama-3.3-70b (writes
  deck.pptx as a file that is not a deck, twice).
- opensquilla: claude-opus-4.7 (refuses the prompt, twice), grok-4.20 and llama-3.3-70b (no file),
  hunyuan-4-preview (answers something else), nemotron-3-super.
- nanobot: grok-build-0.1 (loops on exec), kimi-k3 and llama-3.3-70b (no file), grok-4.5 (stream
  stalls), nemotron-3-super.
- nemotron-3-super, on all four: does not follow a skill (mimo twice, jcode, opensquilla) and makes
  a deck without the asked-for text or none (mimo, jcode, nanobot).

**Product defects the measurement found, each fixed and measured again** (all in this release, eleven in all):
- jcode's tool calls reached the console with no arguments: the runner sent each call at
  `tool_start` and dropped the `tool_input` pieces that carry them. Held until complete now; a
  console check (scripts/support-matrix/ui-tool-rows.mjs) opens the Bash row and finds the command.
- A turn waiting for a slot on a busy single-container instance read `failed`, then `completed`: the
  orphan sweep took a `starting` session with no heartbeat for a dead one. The accept-time write
  stamps the heartbeat and `_turn_slot` renews it while the turn waits.
- mimo could reach providers other than the turn's connection: a model's `actor` subagent named
  `xiaomi/mimo-v2.5`, MiMo's service refused the key, and a finished deck turn failed as "your key
  was refused". opencode and mimo configs now set `enabled_providers: ["hr"]`.
- mimo's 23 built-in skills competed with the harness's: its pptx/docx/xlsx/pdf-official need
  python-pptx and the like, which no sandbox here can install. `MIMOCODE_DISABLE_BUILTIN_SKILLS=1`.
- jcode's own `browser` needs a Firefox extension bridge that never connects in the sandbox; a
  model that picked it looped for two hours (459 tool calls). Off on every jcode turn, with
  `macos_computer_use`, `gmail` and `maintainer_feedback`.
- A file the agent committed on a session's first turn was never handed back (the collection
  cursor was set at that turn's collection, after the commit). Set at the turn's start now.
- A LibreOffice profile inside the workspace (a model checking its deck by rendering it) filled the
  25 files a turn hands back and pushed the deck out. A profile's `user/` tree is not a deliverable.
  gpt-6.1-sol, briefly taken off opensquilla for this, is offered again and passes.
- opensquilla's tool rows had no arguments while the turn ran (its progress events carry none).
  The runner's relay now keeps each call's arguments as the model sends them, by call id, and the
  row opens with them; the transcript fills any call the relay did not see when the turn ends.
  Checked in the console mid-turn (scripts/support-matrix/ui-tool-rows-live.mjs).
- opensquilla answered English prompts in Chinese, French or Spanish on GPT models (gpt-5.4: 8 of 8
  in Chinese): its own system prompt's three reply-language rules. The runner takes them out of the
  installed template; English prompts then got English answers (8 of 8) and Chinese prompts Chinese.
  Its `cron` tool, whose scheduler never runs in a one-shot turn, is off too.
- Every opensquilla answer replayed the conversation so far: the transcript of a resumed session
  holds every turn and the end-of-turn replay read all of it. It starts at this turn's prompt now,
  and the suite's follow-up fails an answer that repeats the first turn's.
- A hermes turn the provider refused said only "↻ Resumed session …": the relay keeps the provider's
  refusal on the route, and the turn's error is that refusal when hermes said nothing else.

**The exception.** nemotron-3.5-lightning is the one offered model these bases reach through
OpenRouter on the review instance, and that instance's OpenRouter key reached its spending limit
during the re-measure on rc.9: its deck there could not run. It passed every dimension on rc.7.

## Claude Haiku 5.5 (2026-10-07)

Added in 0.31.12 beside Haiku 4.5 on every base that offers Haiku 4.5 except aider, with every
provider naming its own id, read off the vendors' lists that day: Anthropic `claude-haiku-5-5`,
OpenRouter and Vercel `anthropic/claude-haiku-5.5` (OpenRouter serves it as
`anthropic/claude-haiku-5.5-20261007`, the same model), Bedrock `us.anthropic.claude-haiku-5-5`
(from Anthropic's Bedrock id and the inference-profile form of the other 5.5 models; no Bedrock
connection was measured). TokenRouter and llmtr do not list it, so it is in
`_TOKENROUTER_NO_CHANNEL`. The same reading found Opus 5.5 on TokenRouter's and llmtr's lists; both
now route it.

Its price is set by prompt length (Anthropic's pricing page): up to 100,000 prompt tokens $0.10
input, $0.01 cache read, $0.125 and $0.20 cache writes, $0.50 output per million tokens; over
100,000, five times each. This instance keeps no price table of its own.

Measured through the console of a side container (0.31.11 with this change), one column per
connection, Haiku 4.5 as the switch partner:

- Anthropic: 15 of 16 bases pass all five scenarios. aider failed the recycle scenario (after the
  recycle it answered a word that was never asked for) in two of three runs, so Haiku 5.5 is left
  out of aider's catalog. Claude Code runs it on the CLI the image pins (2.1.280); no bump.
- Vercel AI Gateway: 17 of 17 bases pass all five.
- OpenRouter: 16 of 16 pass all five (Claude Code could not use an OpenRouter connection then; it
  can since 2026-10-13, through OpenRouter's Anthropic-shaped /api/v1/messages, and is not yet
  measured on it).
- Findings that are not about Haiku 5.5 and appear for Haiku 4.5 on the same bases: through the
  Anthropic connection agentzero, aider, cline, grok, kimi, minimax and qwen read no prompt cache
  (they do not ask Anthropic to cache, so every call pays the full input price); cline and dsh report
  no served model, so the same-model rule cannot judge their turns.

Thinking. The probe (`scripts/support-matrix/thinking/probe.py`) on Vercel and OpenRouter, chat
and Messages: every level is accepted, `none` included (OpenRouter refuses to turn Opus and Sonnet
5.5 off, not this one), and high and xhigh think more than medium; low thought as little as none on
the probe's question. On Messages OpenRouter refuses `thinking: between_tools` for it by name and
both routes accept `disabled`, so the runner now sends `between_tools` only for Opus and Sonnet 5.5.
The thinking column on OpenRouter, where the provider counts thinking tokens: hermes, pi, opencode
and goose pass (none spends nothing, low less than high). Through the Anthropic connection, which
reports no thinking count, hermes passes, Claude Code and opencode record every level applied and
fail only the output-token stand-in check (adaptive low spends about what none does), and pi records
no level applied; pi does the same with Sonnet 5.5 there, so that is pi on an Anthropic connection,
not this model. The same probe found Opus 5.5 through TokenRouter refuses every way of turning
thinking off (`disabled`, `between_tools`, a budget), so `none` is not offered for it there.

## Claude Sonnet 5.5 (2026-09-30)

Added in 0.26.18 beside Sonnet 5 on every base that offers Sonnet 5, with every provider naming
its own id (Anthropic `claude-sonnet-5-5`, Bedrock `us.anthropic.claude-sonnet-5-5`, OpenRouter,
Vercel, TokenRouter and llmtr `anthropic/claude-sonnet-5.5`, all read off the vendors' lists that
day). Measured on hr-test (0.26.18-rc.1) through the console, on the instance's TokenRouter
connection, which is where the effective model map sends it:

- 13 of 13 bases pass all five scenarios (first turn, follow-up, model switch, artifact, recycle):
  claude-code, cline, dsh, hermes, opencode, pi, qwen, aider, kimi, openhands, cheetahclaws, goose,
  omp. Claude Code runs it on the CLI the image pins (2.1.280); no bump.
- Family tour on claude-code: one deck conversation handed from the base's default model into
  Sonnet 5.5 and on to Sonnet 5 completed both turns with the deck produced; the other families of
  the default list are not offered on Claude Code and were skipped as such.
- A finding about the switch partner, not about Sonnet 5.5: with the column's partner forced to
  `claude-opus-5`, omp's switch turn on TokenRouter failed with the provider's own sentence
  ("Claude Code 2.1.257 does not support this model; version 2.1.280 or newer is required"), the
  same channel limit Opus 5.5 met on 2026-09-22. Retested with Sonnet 5 as the partner, omp passes
  all five. Sonnet 5.5 itself served on every base.
- TokenRouter reports the served id in its dashed form (`claude-sonnet-5-5`) for a request of
  `claude-sonnet-5.5`; the runner marks that as a substitution by string, and it is the same model.

## Columns

- **tokenrouter** (the instance's own TokenRouter integration, 26 models): 169 pairs, 832 of 840. opencode with gemini-3.6-flash is refused on its tool schema (`Unknown name "$schema"`); qwen with gpt-5.3-codex answers text turns and fails its tool turn (a Responses-only model on a chat/completions harness; qwen no longer lists it since 0.13.8); Codex refuses gpt-5.3-codex after another model by design.
- **vercel** (the instance's Vercel AI Gateway integration, 31 models): 174 pairs, 857 of 859. Hermes refuses kimi-k2.7-code and ling-3.0-flash on the 32k context window Vercel declares for them, below its 64k minimum.
- **azure-openai** (the instance's own Azure integration, user-interview resource, 8 deployments): 55 pairs, 267 of 271 after the gpt-5.3-codex deployment was added and the Codex same-account rule shipped in 0.13.7. Before it, Codex could not continue a thread after a model switch on Azure (a reasoning item minted by one deployment is not resolvable by another). Remaining: the Codex family rule for gpt-5.3-codex; qwen's chat/completions call to a Responses-only model.
- **openai** (the org key, 8 models): 55 pairs, 267 of 273. Remaining: the same two by-design rows, and gpt-5.6-luna answering with the second message's word instead of the first after a recycle (its history was intact).
- **anthropic** (the org key, 7 models): 49 pairs, 245 of 245 (opencode's haiku first turn answered a capabilities blurb once and the word on the next try) after three fixes the column found: opencode's Anthropic client needs the base to carry /v1 (0.13.9), the loopback relay that carries cline and qwen needs the same (0.13.10), and the claude CLI needs it stripped again (0.13.11). A base stored either way now serves every harness.
- **openrouter** (a new key, 31 models): 134 pairs, 669 of 670. qwen with gpt-5.6-luna answered without the first word after a recycle. The key reached its spend limit later that day; any OpenRouter failure after about 13:00Z is the key, not the product.
- **azure-e2** (an Azure OpenAI resource, 8 deployments): 54 pairs, 267 of 270 after the base was stored with /openai/v1. Stored as the bare portal endpoint, text turns answered and every tool turn was "Resource not found": the broker's normaliser did not run in owner trust (0.13.13). Remaining: Codex refuses gpt-5.3-codex after gpt-5.5 as well, so that model takes no switch partner from now on; gpt-5.6-luna's recycle answer miss.
- **google** (a Free-tier AI Studio key, gemini-3.6-flash): no row measured. The daily quota was spent between the hosted run and this one (429 on opencode and hermes); pi and dsh got Google's unknown-field refusal ("400, no body" as the harness reports it), which the broker resends without the field since 0.13.8 but which owner trust, where pi and dsh talk to Google directly, never sees. Open: route pi and dsh through the loopback relay or keep the fields out of their configs; re-run when the quota resets.

## What the run itself taught

- A self-hosted instance runs one runner for the container's life; the hosted pool recycles them per session. Every leak that the pool hid showed here: two pipe descriptors per turn (0.13.7), the local blob store walking all 15,628 blobs on every list (0.13.5).
- Every base normalisation the broker does must also happen where owner trust hands the sandbox its base; three columns each found one.
- The runner judges a turn by the server's own record (session detail, then the turns feed), never by the task pill or the file cards, which lag it; the message must appear in the transcript and open a new turn record before it is judged; the switch partner comes from the column's own table; a finished pair deletes its session, since 170 sessions per provider filled a 62 GB disk.
- Cold recall (a session idle past the sandbox cooldown, reopened by URL): see the section below.

## Cold recall

One session per harness on the instance's own map (TokenRouter, Azure, Vercel), a first turn with a marker word, 35 minutes idle past the sandbox cooldown, then reopened by URL and asked for the word. All eight came back with it, on the model the task ran with: claude-code (claude-opus-4.8) 8 s, codex (gpt-5.5) 10 s, hermes (gpt-5.5) 14 s, pi (gpt-5.4) 6 s, dsh (deepseek-v4-pro) 8 s, opencode (gpt-5.4) 18 s, qwen (qwen3.7-max) 16 s, cline (gpt-5.4) 8 s. The sessions were created and reopened one at a time, so this is the restore path without a burst; the hosted run's burst losses (a failed restore that did not abort the turn) are the case 0.13.12 makes visible and 0.13.13 carries.

## Totals

695 pairs over eight columns; every failing row carries the provider's own text in the table.

## TokenRouter's Gemini channels refuse JSON-schema keys (2026-09-06)

TokenRouter's Gemini channels forward a harness's JSON-schema tool declarations to Google's native
API as sent, and Google's function-declaration validator refuses what its own OpenAI-compatible
endpoint, OpenRouter and Vercel normalise away: `Unknown name "$schema"` (opencode),
`Unknown name "exclusiveMinimum"` and `schema didn't specify the schema type field` (cline). The
first turn of a task fails on the ids those channels serve natively (gemini-3.8-flash for one; the
same declaration passes on 3.7-flash, 3.5-flash and 3-flash-preview), so it is per channel, not
per model. Until TokenRouter normalises them itself, the broker and both loopback relays normalise
tool parameters to Google's Schema subset for that channel and Gemini models only (keys outside the
subset dropped, oneOf to anyOf, const to a one-value enum, exclusive bounds to bounds, a type list
to one type plus nullable, a type on every node, items on every array, required limited to existing
properties, an empty declaration dropped). The report is with TokenRouter; when their channel
normalises, this comes out of both trees.
## The gemini backend (Gemini CLI) serves every Gemini id as itself (2026-09-06)

gemini-cli speaks Google's native API with the raw key, so the backend runs in owner trust only and
on Google's own ids. On the API-key auth path the CLI's resolver rewrites every id ending in "-flash"
to gemini-3.5-flash (0.58.0, 0.59.0-preview.0 and the 2026-09-06 nightly alike), 3.1-pro-preview to
its customtools variant, and its default resolution table retargets 3-flash-preview, 3.5-flash and
2.5-flash by context. The first measurement on the instance (all five scenarios on each of the
eleven ids, org holding only the Google integration, 55 of 55 runs passed, artifact turns included on
every Gemini 3.x id) showed gemini-3.8-flash, 3.7-flash, 3.6-flash and 2.5-flash served by
gemini-3.5-flash on every turn. Richard's rule: the models are honest, no fallback. So the runner
turns on gemini-cli's `experimental.dynamicModelConfiguration`, under which `-m` resolves through the
CLI's resolution table, and writes a `modelConfigs.modelIdResolutions` entry with no contexts for
every id the backend lists and the turn's own model, pinning each to itself (the settings deep-merge
a user entry into the default one, so a plain default alone left 2.5-flash rewritten; the contexts
must be emptied). Measured on the pinned 0.58.0 with those settings, all eleven served as themselves.
And a turn the CLI ran on another model than the one asked for now fails with the reason on the
record ("the CLI ran X instead of Y"), never completes: the matrix's served-model rule, enforced for
the user. The backend lists all eleven; the instance column on 0.14.0 with the served-model rule as
judge is below. The backend's default is gemini-3.8-flash, the newest flash, since 0.14.1.

## The Gemini family, one provider at a time (2026-09-06)

The eleven Gemini ids main serves on google (gemini-3.8-flash, 3.7-flash, 3.6-flash, 3.5-flash,
3.5-flash-lite, 3.1-flash-lite, 3.1-pro-preview, 3-flash-preview, 2.5-pro, 2.5-flash,
2.5-flash-lite) were measured on every chat harness with the org holding ONE integration at a time
(plus two that serve no Gemini id), the snapshot restored after each column. Columns: google
(the sponsored Google AI Studio key), OpenRouter, Vercel, TokenRouter (its seven Gemini ids), and
the gemini backend on its own column. A pair served by a connection other than the one under test,
or as a model other than the id asked for, is a finding, never a pass; the columns run before
0.13.21 carry the session's last connection per pair (the per-turn stamp landed with #103), the
later ones the connection of every turn record.

- google, 0.13.16 then the opencode rows on 0.13.20: 65 pairs, 324 of 325 after the re-run. The
  thought-signature fix (#96) made every Gemini 3.x artifact turn pass on pi, dsh, qwen, cline and
  hermes; opencode reached Google directly until #97 routed its OpenAI-shape turns through the
  loopback relay, after which its eight 3.x ids pass every scenario. The one open miss is opencode
  on gemini-2.5-flash, which passed its retest in the family run and failed artifact and recycle on
  the single-try re-run: flaky on the smallest 2.5 flash through opencode, not a fix regression.
- OpenRouter, 0.13.16: 65 pairs, 324 of 325. hermes on gemini-2.5-flash-lite answered "DONE" (its
  last word) instead of the first message's word after a recycle, twice. Every Gemini 3.x artifact
  turn passed: the aggregator carries the thought signatures itself.
- Vercel, 0.13.16: 65 pairs, 323 of 325. dsh on gemini-2.5-flash-lite declined its own write tool
  on the artifact turn ("the available tools lack the functionality to create files"), twice;
  hermes on gemini-3.6-flash made the same recycle recall miss as on OpenRouter.
- TokenRouter, 0.13.20 then the qwen and cline rows on 0.13.22: 41 pairs, 205 of 205. Its Gemini
  channels forward tool declarations to Google's validator as sent; the three schema rules (#101,
  #102, #104) took the column from 195 to 205: `$schema` and `exclusiveMinimum` and a property
  without a type (opencode, cline), a nullable choice without a type (cline's read_files), and an
  anyOf with siblings (qwen's fork_turns), each refused by a different channel.
- gemini backend (Gemini CLI, PR #72), on 0.13.18-rc.1 built from that branch: 11 pairs, 55 of 55,
  with four served-as findings (gemini-3.8-flash, 3.7-flash, 3.6-flash, 2.5-flash served by
  gemini-3.5-flash on every turn, the CLI's own rewrite); the backend lists the seven ids served as
  themselves.

## The gemini backend through TokenRouter (2026-09-07)

TokenRouter serves Google's native API when the model carries its vendor prefix:
`POST https://api.tokenrouter.com/v1beta/models/google/gemini-3.8-flash:generateContent` (and
`:streamGenerateContent?alt=sse`) with the key in `x-goog-api-key` answers in Google's own shape;
without the prefix, and for the ids it has no channel for (gemini-3.1-flash-lite, 2.5-pro, 2.5-flash,
2.5-flash-lite), it refuses "No available channel". So the seven Gemini ids in TokenRouter's table run
on the Gemini CLI through the platform key. In owner trust the CLI reaches the provider itself, so a
TokenRouter connection points GOOGLE_GEMINI_BASE_URL at the loopback relay, which owns the vendor
prefix and the key; the CLI keeps its own model id, so the pinned resolutions and the served-model
check are unchanged. OpenRouter and Vercel expose only the OpenAI shape and cannot drive the CLI
without a translating relay. The TokenRouter column for the gemini backend follows below.

## The Gemini CLI's helper calls run on the turn's model (2026-09-07)

A long Gemini CLI turn (a deck written over five minutes on gemini-3.8-flash, on both trees) ended
failed with its own answer shown as the reason, and its record named a second model. The CLI's
housekeeping calls (model routing, plan mode, context compression, the next-speaker and loop checks)
go to a "flash" or "pro" classifier tier that defaults to gemini-3-flash-preview or
gemini-3-pro-preview, and those calls land in the turn's stats beside the answer model; the served-
model check read them as a switch. Headless gemini-cli has no fallback handler, so the fallback chains
suspected first were never the switch. Both classifier tiers now pin to the turn's own model, so every
model the CLI calls in a turn is the one asked for; the gemini backend takes the canonical id from the
gateway and the relay names it for the provider on the native path (TokenRouter's google/<id>); and a
failed turn's reason is the runner's error before its result.

## The omp backend (Oh My Pi), pi's lineage (2026-09-07)

Oh My Pi is pi's lineage: it speaks pi's `--mode json` event stream unchanged (measured on 18.1.13:
session, message_update, message_end, tool_execution_start/end, agent_end, the same fields) and
shares pi's normaliser; its OpenAI-shape turns ride the loopback relay as pi's do, so it reaches what
pi reaches and its list is pi's. Every assistant message names the model omp ran, which is the
served model on the record; a turn omp ran on another model than the one asked for fails with the
reason, never completes. The binary is pinned to 18.1.13 and verified against the release's
SHA256SUMS. Per-provider columns follow below as they are measured, one integration on the org at a
time, the served-model rule as judge.

## omp (Oh My Pi), one provider at a time (2026-09-07)

The omp harness (PR #68, omp 18.1.13, pi's lineage) was measured on the pre-release 0.14.3-rc.1 built from
its branch, one column per provider with the org holding only that provider's integration, every id the
provider serves that the omp catalog lists, all five scenarios, one retest for a failed row. 705 of 705
scenario runs passed: Google AI Studio 55/55 (11 ids; gemini-3.1-flash-lite failed its first try and passed
on retest), OpenRouter 184/184 (37), Vercel AI Gateway 184/184 (37), TokenRouter 164/164 (33), Anthropic
40/40 (8), OpenAI 39/39 (8), Azure OpenAI E2 39/39 (8). Every turn ran on the column's own integration and
no id was served as another model. The switch scenario has one run fewer per column because the switch
partner, gpt-5.6-sol, is not switched to itself.

omp reports the model it ran on every assistant message, so its columns are the first where a provider's
own name for a model reached the judge: OpenRouter, Vercel and TokenRouter serve claude-fable-5 as
anthropic/claude-fable-5, gemini-3.8-flash as google/gemini-3.8-flash, mistral-medium-3.5 as
mistralai/mistral-medium-3-5, qwen3.8-max as qwen/qwen3.8-max-0902; Anthropic serves claude-haiku-4.5 as
claude-haiku-4-5-20251001 and claude-opus-4.7 as claude-opus-4-7. The exact rule counts each as a served
model other than the id asked for. Beside it the tables now apply the same-model rule the hosted gateway
uses (scripts/support-matrix/samemodel.py, identical in both trees): a vendor prefix an aggregator adds
or drops and a dated or versioned suffix a provider appends are the provider's alias of the same model,
noted in the row and counted; a different family, number or tier under any prefix (google/gemini-3-flash-
preview for gemini-3.8-flash, gemini-2.5-flash-lite for gemini-2.5-flash) stays a finding and is not
counted. A turn that ran on several models is an alias only when every one of them is the same model.

Two things the run itself taught. A snapshot that holds an integration whose key only its owner knows
cannot be restored after a deletion-level column, because the instance masks stored keys; the restore
now restores everything it can and names the rest instead of aborting whole. And a column's isolation
deletes every other integration on the org, so nobody can test on the instance while a column runs;
the org comes back between columns and at the end.

## What the artifact row measures, and what the earlier columns were judged by (2026-09-07)

Until this date the artifact scenario asked only whether SOME rendered file card carried the expected
filename. That question cannot see a file rendered twice, and the console did render one produced file
as two identical cards until a reload, in every harness that produces files. The row now requires the
rendered cards to BE the turn's stored files, the same names and the same count, and fails with both
lists side by side otherwise; the record is read after its files are attached, which the settle does a
few seconds after the turn goes terminal.

Every column in the tables above was measured before that change and was judged by the older rule. Their
scenario counts stand as measured, and none of them is evidence either way about duplicate cards. The
duplicate itself is fixed in 0.15.1, verified on the release across gemini, cline, qwen, dsh, opencode
and omp: one stored file, one rendered card in each.

## dsh on the 0.1.2rc1 runtime (2026-09-08)

The pin moved from 0.1.0rc7 to 0.1.2rc1 because rc7's runtime does not carry the MCP client at all
(zero `dsh-mcp-client` strings in its binary), which is why the custom-harness dimension found dsh never
calling a configured server. The new runtime composes an `sdk` profile that the driver overlays with a
`--patch` file: the stock JSON-RPC server row disabled and the resume-or-create server inserted (a patch
cannot rename a row), one `dsh-mcp-client` row per server, and the pi-ai route merged into the stock
`llm-pi-ai` row. Measured locally through the real driver against TokenRouter with
`deepseek/deepseek-v4-flash`: `mcp__deepwiki__read_wiki_structure` called and answered in 10 s, a second
process resumed a session and recalled its codeword, and a bash call carried its name through the relay.
The sdk profile also offers more tools than rc7 did (glob, grep, str_replace_editor, web_search,
web_fetch, skill, subagent_fork, workflow); the catalog lists them. Every dsh column before this date
was judged on rc7.

### dsh columns on 0.15.6-rc.3 (2026-09-08)

The full dsh column on the 0.1.2rc1 runtime with the final composition (no sandboxing executor):
Vercel 189/189 (two one-off misses passed on retest), TokenRouter 169/169, Anthropic 40/40, OpenAI 44/44,
Azure OpenAI E2 44/44, Google 55/55. OpenRouter ran as a partial that morning (the shared account was empty:
four cheap pairs measured, gpt-6-astra refused 402 before anything ran) and was rerun in full on 0.15.7 after the
top-up, 2026-09-10: 189/189, nothing retested, no substitution. Two earlier candidates on the same runtime were rejected by their own columns: rc.1's profile sandbox
refused every bash command on the container (no bubblewrap, no Landlock), and rc.2's still-mounted sandboxing
executor advertised `sandbox_permissions` and `justification` on every file tool, which GPT models filled on
every write and the runtime then refused (five artifact misses on the Vercel column). The custom-harness
dimension on the same candidate: ten of ten bases, MCP called on each.

## codex through its app-server (0.15.9, 2026-09-10)

Hosted runs codex through its app-server and the open source image ran `codex exec`, the same code on a
flag the image never set; 0.15.9 sets it on, so every codex column before this date was measured on
`codex exec`. The column rerun on the app-server path, per provider: Vercel 43/44, TokenRouter 43/44,
OpenAI 44/44, Azure OpenAI E2 44/44, OpenRouter 43/44. The misses: gpt-5.6-luna's recycle recall on
Vercel and OpenRouter, the same wrong word ("DONE", the end of its artifact turn) it gave on `codex exec`
on 2026-09-06, a model wobble that survives a retest; and one deterministic refusal on TokenRouter, a
gpt-5.4 thread switched into gpt-6-astra, "The encrypted content for item rs_... could not be verified",
while six other gpt-5.x threads made the same switch on the same key and passed and the same switch
passed on Vercel: TokenRouter serves gpt-5.4 from more than one upstream account, and OpenAI's encrypted
reasoning items are opened only by the account that produced them (hosted saw the same refusal on a
same-model cold restore of gpt-5.4 on 2026-09-08). 0.15.10 says that refusal in words instead of the
provider's JSON. The custom-harness dimension's codex row on the app-server path: skill script ran, tool
policy held, `deepwiki.read_wiki_structure` called by name (the item-spelling fix of 0.15.8).

### The results file (2026-09-10)

`docs/support-matrix-results.json` is the merged record the table is rendered from (`python3
scripts/support-matrix/render.py docs/support-matrix-results.json`), committed beside it from this date so a
render is reproducible. The provider-wide `tokenrouter` and `vercel` columns of 2026-09-06 are not in it:
their result files were lost with the scratchpad, and their sections in the table are carried from the
render of that date until the columns are measured again.

## goose columns (2026-09-12/13, candidate 0.17.0-rc.3, goose 1.50.0, codex 0.154)

Seven columns for the goose harness (PR #164), five scenarios per model, two workers per column,
the served model read by the relay (goose's CLI never reports one): TokenRouter 154/155, Vercel
199/200, OpenRouter 200/200, OpenAI 35/35, Azure OpenAI e2 35/35, Anthropic 35/35, and the hosted
HarnessRouter door 155/155 through the official key ($2.35 for its 155 checks). Zero substitutions.
The two misses: gpt-5.6-luna's recall after recycle on TokenRouter (the codex column's class), and
qwen3.7-max's artifact turn on Vercel, which now reads FAILED with Vercel's own "Upstream stream
ended before terminal chunk" (a provider error goose renders as prose; the runner fails the turn). Five ids only Vercel and OpenRouter serve (hunyuan-3, ling-3.0-flash,
minimax-m3, nemotron-3-ultra, qwen3.7-flash) were measured on those two after the first pass
(all five scenarios each), so goose's list is 40. claude-opus-5 was measured on the first pass and left off goose's list: once a session holds a turn by
another model (the switch scenario), Anthropic answers every further opus-5 request from goose with
an empty stream and finish_reason content_filter (reproduced through the relay against Anthropic
directly); the same session without the switch completes the tool task. The relay now records that
finish and the turn fails with the provider's reason. gemini-3.5-flash-lite answered one recall with a tool call on Vercel only.
The custom-harness dimension for goose needs `MCP_URL=https://mcp.context7.com/mcp` (deepwiki cannot
handshake with goose, reproduced through goose's own extension flag); on Vercel all six claims pass.

## The seven ids of the 2026-09 model sweep (2026-09-13, candidate 0.17.0-rc.5, hermes on Vercel re-run on rc.9)

deepseek-v4.1-flash, qwen3.8-flash, qwen3.8-27b, qwen3.7-plus, hunyuan-4-preview, nemotron-3.5-lightning
and nemotron-3-super, on every provider that serves them, across hermes, dsh, opencode, pi, omp, qwen,
cline and goose (the harnesses whose catalogs carry them), five scenarios each. qwen3.8-27b has no
TokenRouter channel and is not run there.

- TokenRouter: 48 pairs, 240/240. Vercel: 56 pairs, 280/280. OpenRouter: 56 pairs, 280/280. Zero foreign
  connections. Served names are the providers' own ids for the model (tencent/hy4-preview,
  nvidia/nemotron-3-super-120b-a12b, nvidia/nemotron-3.5-lightning, qwen/qwen3.7-plus, qwen/qwen3.8-flash)
  and DeepSeek's own name for v4.1-flash, "deepseek-flash", measured with one request per id through
  TokenRouter (v4-flash answers "deepseek-v4-flash", v4-pro "deepseek-v4-pro"); the judge knows it.
- hermes on Vercel failed the first turn for deepseek-v4.1-flash and nemotron-3-super on rc.5 ("has a
  context window of 32,768 tokens, which is below the minimum 64,000 required by Hermes Agent"). Root
  cause, read in the image: hermes treats the loopback relay as a local server and takes the window from
  GET /v1/models/<id> as max_model_len, context_length or max_tokens; Vercel names the window
  context_window, so hermes took the output cap. The relay now carries the window as context_length on
  model listings (runner cf85581). Re-run on rc.9: both pairs 5/5, and the two catalog ids the same
  misread had blocked on Vercel, kimi-k2.7-code and ling-3.0-flash, 5/5 each (their rows are in the
  vercel column as the proof). One hermes qwen3.8-27b recycle missed the recall on rc.5 and passed on its
  single re-run.
- The 0.17.0 no-regression sample (two models per harness on TokenRouter, rc.3) is folded under the
  tokenrouter and per-harness tokenrouter labels.

## xAI and Meta (2026-09-13, candidates 0.17.0-rc.10 and rc.11)

Thirteen ids went in after one tool-bearing chat request per id on each aggregator that lists it:
grok-4.6, grok-4.5, grok-4.3, grok-4.20, grok-4.1-fast, grok-build-0.1, muse-spark-1.3, muse-spark-1.2,
muse-spark-1.1, muse-glimmer-30b, llama-4-maverick, llama-4-scout, llama-3.3-70b. The list that ships is
what measured across hermes, dsh, opencode, pi, omp, qwen, cline and goose, five scenarios each, every miss
re-run once.

- TokenRouter serves the five Grok ids (grok-4.1-fast is listed but answered by grok-4.3, a substitution,
  so it is off that table; no Meta id is listed): 40 pairs, 199/200. The miss: qwen on grok-4.20 replies
  DONE without writing the file, twice.
- Vercel: 104 pairs. Grok 240/240 plus grok-4.1-fast 25/28 (qwen, omp and cline end the first turn with
  "Stream error occurred", twice; the other five harnesses pass). Muse Spark 1.3, 1.2, 1.1 and Muse
  Glimmer 30B 160/160. Llama 4 Maverick and Llama 3.3 70B 0/16: Vercel's Llama route refuses tools in
  streaming mode (HTTP 405 "Tool calling is not supported for model: meta-llama/Llama-4-Maverick-17B-128E-
  Instruct-FP8", HTTP 400 "This model doesn't support tool use in streaming mode") and caps output at
  8192, so no harness can drive a turn there; both ids are off Vercel's table. Llama 4 Scout 28/40: seven
  of eight harnesses failed the artifact or the recall scenario twice; it is not in the catalog.
- OpenRouter serves the five Grok ids, Muse Glimmer 30B, Llama 4 Maverick and Llama 3.3 70B (grok-4.1-fast
  is not listed; llama-4-scout has no endpoint; the three Muse Spark ids answer HTTP 403 until the
  account confirms 18+ on openrouter.ai): 64 pairs, 315/320. Misses, each twice: llama-4-maverick under
  qwen writes the tool call as prose; llama-3.3-70b fails the recall under goose, writes output.txt
  instead of the asked file under pi, and under hermes failed the artifact and recall once and a switch
  on the re-run.
- A pair that failed twice on the one aggregator serving the id is not offered on that harness
  (gateway _NOT_OFFERED): grok-4.1-fast on qwen, omp and cline; llama-4-maverick on qwen; llama-3.3-70b
  on goose, hermes and pi. Zero foreign connections; every served name is the aggregator's own id for
  the model (spacexai/ on Vercel, x-ai/grok-4.20-beta on TokenRouter).
- Found on the way: Vercel's table was derived from OpenRouter's already-edited copy, so an id OpenRouter
  lacks vanished from Vercel too (rc.11 derives every aggregator from the shared slugs).
- Addendum (2026-09-13): grok-4.1-fast is not offered after all. xAI retired grok-4-1-fast-reasoning on
  2026-05-15 and serves the slug with grok-4.3 at grok-4.3's price (docs.x.ai, May 15 retirement
  notice); TokenRouter's answers named grok-4.3, Vercel's echoed the asked id. A retired id answered by
  another model is a substitution whatever the aggregator reports, so its Vercel passes are not a
  measurement of grok-4.1-fast. Eleven ids ship.
- Addendum (2026-09-13, rc.14): Muse Spark on OpenRouter after the account's 18+ attestation
  (settings/preferences; the gate is on the account, not the key): 24 pairs, 118/120 first pass. Two
  recall misses on muse-spark-1.1; hermes passed its re-run, opencode missed twice. muse-spark-1.1 stays
  on opencode because the same pair passes on Vercel; the miss is recorded. OpenRouter's no-channel set
  is empty.

## The kimi backend: Kimi Code CLI 2.0.0 (2026-09-17)

0.18.0 wired this base to MoonshotAI/kimi-cli 1.50.0. That is the predecessor: its own README opens
with "Kimi CLI is evolving into Kimi Code CLI", and the product, the one kimi.ai/code points at, is
the TypeScript rewrite in MoonshotAI/kimi-code. The base now runs the product itself. Everything
below was measured on the 2.0.0 binary, first on the test VM host and then through the product on a
candidate image; the section after this one is the predecessor's record and no longer describes what
the base runs.

**The surface, as measured.**

- Headless is `kimi -p <prompt> --output-format stream-json`, one JSON message per line: a version
  line, assistant text (`content` a string), assistant tool calls (no `content` key, `arguments` a JSON
  string), tool results, and LAST a `session.resume_hint` line, the only place the session id appears.
  No usage and no result event: usage is the relay's, the process exiting ends the turn.
- The model is defined from the environment alone (`KIMI_MODEL_NAME` and its family): a provider
  synthesised in memory, no config file, no key at rest. After a full session the data home
  (`KIMI_CODE_HOME`, under the workspace so a resume survives a recycle) held no trace of the key.
  Telemetry and the self-update preflight are switched off by environment.
- Resume is `-r <id>`. An id the store does not hold is a hard failure, exit 1 with `Session "<id>"
  not found`, where the predecessor silently started over; the builder asks the store first and a lost
  conversation is reported through the resume-lost note instead of failing the turn.
- Failures are exit 1 and one stderr line, `error: failed to run prompt: <class>: <reason>`
  (`provider.auth_error: 401 …`, `loop.max_steps_exceeded: …`), followed by a `See log: <path>` note
  that is trimmed from the reason. The step budget is `KIMI_LOOP_MAX_STEPS_PER_TURN`; unset is unlimited.
- Tool policy is an agent file (Markdown) whose `disallowedTools` match by exact NAME and are enforced
  again before execution. The 26 names are the `tools` array of a live request captured at a stub.
  The agent is bound when the session is created, so a policy change reaches the next conversation,
  not the open one.
- MCP is `$KIMI_CODE_HOME/mcp.json`: a `command` entry is stdio (args, env, cwd honoured), a `url` is
  streamable HTTP, and a legacy server says `transport: "sse"` explicitly. Tools are named
  `mcp__<server>__<tool>`. Skills come from `--skills-dir`; AGENTS.md is honoured.

**Two things the product run found, both fixed before merge.**

- With only Bash disallowed, kimi-k3 said it had no shell of its own "but I can dispatch a subagent
  that does", and did: a built-in subagent carries its own tool list. The agent file now empties the
  subagent allowlist whenever a tool is withheld; the same prompt then calls nothing and says it has
  no shell.
- An MCP server that cannot be reached is skipped in SILENCE: no stream line, nothing on stderr,
  exit 0, where the predecessor failed the turn. The only trace is one line in the CLI's log. The
  runner reads this turn's lines and the reply now ends with a note naming the server.

**Measured through the product** on the candidate image (hr-test, 2026-09-17): a volume first started
by 0.18.0 was upgraded from the old binary in place (`kimi, version 1.50.0` to `2.0.0`, digest
checked); first turn, a follow-up that remembered, an artifact; a person's own skill with its script
plus an MCP tool in ONE round, twice in one session (`Skill`, `Bash`, `mcp__probe__probe_http`), the
script's value one that can only come from running it; the four plugin columns (skill, stdio, SSE,
streamable HTTP).

**Every id on the five console scenarios, through a real browser** (first turn, follow-up, switch to
another model and back, an artifact checked on the file cards, a recycle that must recall the first
message after the sandbox is let go): 50 ids across six connections (TokenRouter 38, Vercel 6,
Anthropic 2, a custom OpenAI endpoint 2, Azure OpenAI 1, OpenRouter 1), **248 of 250**, taking the
latest run of each id. The first full pass was 217 of 250, and all but two of its misses were one
cause with two faces:

- **The CLI sends request fields nobody configured**, captured at a stub across ten model families:
  `max_tokens: 131072` on every request (as `max_completion_tokens` for a gpt or o name), an output
  budget sized for a Kimi window, and `reasoning_effort: "high"` whenever the model NAME looks like a
  reasoning model. OpenAI, Anthropic and Google refuse the first outright, each naming its limit
  ("supports at most 128000 completion tokens", "131072 > 128000", "range is from 1 to 65537
  (exclusive)"); on llama-3.3-70b the budget alone overflows the 131k window ("requested about
  154972 tokens ... 131072 in the output"); TokenRouter turns the second into `thinking.type.enabled`,
  which claude-fable-5-1, claude-fable-5, claude-opus-4.8, claude-opus-4.7 and claude-sonnet-5 refuse
  ("Use thinking.type.adaptive"). The relay route this base registers is born dropping all three, so
  the provider's defaults apply as on every other base. `prompt_cache_key`, the one other extra,
  is harmless and stays. The CLI also retries a failing step ten times, a flat 400 included (143 to
  178 s to surface a refusal); the base sets three attempts.
- **claude-opus-5, artifact and recycle, three runs of three:** "Provider safety policy blocked the
  response". Isolated through the API: the scenario's own words trip it. After the switch turn has
  gpt-5.6-sol answer `M3-gpt-5.6-sol`, the next claude-opus-5 turn is blocked; the same shape with
  neutral words (a text turn, a switch turn answering `SW-1`, then the file) passes every time, as
  does the artifact prompt on a fresh session. It is the provider's policy meeting the test's
  vocabulary, not the wiring, and the id stays listed.


## The kimi backend's first wiring: Kimi CLI 1.50.0, the predecessor (superseded, kept as the record) — behaviour measured, columns NOT yet run

No column has run for this harness. Everything below was measured against the pinned 1.50.0
artifact — its source, its bytes on the wire, and two live turns through Vercel — and none of it is
a substitute for a column. `docs/support-matrix.md` is rendered from
`docs/support-matrix-results.json` and is deliberately untouched by this change.

**Verified by running the real image, not only by reading the CLI.** `docker build` of this tree,
then a container with `HR_BACKENDS=kimi`: `install_kimi` downloaded the pinned archive, the digest
check passed, and the container reported `backends available: kimi` with
`/data/agent-tools/bin/kimi --version` answering `kimi, version 1.50.0`. The two pinned digests were
also compared against upstream's own published `.sha256` files and match character for character.

**One real turn was run end to end in that image**, against Vercel, with the argv and the
`config.toml` the runner generates — not a hand-written approximation. It is an A/B that settles the
`reasoning_effort` question: the same command sent straight to Vercel answers
`Error code: 400 - {… 'param': 'reasoning_effort' …}`, on ONE stdout line (so the `COLUMNS=400`
mitigation for rich's 80-column wrapping works); sent through `_normalize_openai_chat_body`, the turn
completes and prints `{"role":"assistant","content":"PROBE-OK"}` with exit 0. That line is also the
shape `_kimi_to_claude` expects — `content` a plain STRING, not a list of blocks.

Two more things that turn settled, from the state it left behind rather than from the notes:

- `Connection error.` really does exit **75**, observed when the relay was not yet listening.
- The `_resume_lost` probe matches kimi's own store: `md5("/tmp/ws")` is `59fa73ff…`, which is
  exactly the directory kimi created, and `context.jsonl` is in it — so the probe reports the
  session PRESENT for the id that ran and LOST for one that never existed.

**A failed turn reads as failed, by exit code rather than by prose.** kimi classifies provider
failures itself (`Print._classify_provider_error`): 75 (EX_TEMPFAIL) for connection, timeout and
empty-response errors and for HTTP 429/500/502/503/504; 1 for every other status error and for the
catch-all. The reason arrives as a bare non-JSON line on stdout (`Error code: 401 - {…}`,
`Connection error.`), which the runner already collects and `_failure_reason` already prefers. This
is the first backend here that needs no error-prose regex at all — contrast claude's `API Error: …`
and goose's `Ran into this error: …`, both of which are narrated as assistant text.

**The CLI reports no served model anywhere**, so every kimi row is substitution-checked from the
relay (`_relay_served_model`), the same path goose, cline and qwen use. Measured: a live turn's
upstream SSE carried `"model":"openai/gpt-5.4-nano"`, which `_served_model_in` matches. Separately,
kimi does not rewrite the id it is given — the value reaches the provider verbatim, and its only
alias machinery raises `KeyError` on a miss rather than substituting, so the gemini `resolveModel`
class of silent substitution is absent.

**`reasoning_effort: null` is on every kimi request and Vercel's AI Gateway answers it with HTTP
400** ("Invalid option: expected one of \"none\"|\"minimal\"|…", reproduced twice in one live turn).
Without the relay dropping that key, every kimi turn on Vercel fails before it begins. The drop is
in `_normalize_openai_chat_body`, so it applies to any backend that sends the same shape.

**An unreachable MCP server KILLS the turn on this backend** — `Unknown error: Failed to connect
MCP servers: {…}` and exit 1, verified live against a dead server — it does not degrade. That is
the opposite of goose (warns on stderr, continues) and of hermes (disables HTTP MCP with a log
line), and it means the visibility UHP §4.1 asks for is satisfied loudly here, at the cost of a
flaky third-party server taking every turn with it. The matrix probes the server once before a run
and skips the MCP half when it is unreachable, so the custom-harness dimension is unaffected; a
user-configured server that dies mid-session is the real exposure.

**A resumed session that is gone is silent.** `--session <unknown-id>` does not error: kimi mints a
session with that id and answers from an empty history, with no stdout line and no change of exit
code. `_resume_lost`'s kimi arm therefore asks the store — `sessions/<md5(work_dir)>/<id>/context.jsonl`,
kimi's own predicate — rather than reading argv, where the id is present either way.

**Tool policy is real but path-keyed.** `exclude_tools` matches tool PATHS
(`kimi_cli.tools.shell:Shell`), not the names the model sees; a bare name is a silent no-op.
Measured in one probe: excluding `kimi_cli.tools.web:FetchURL` removed it from the tools array,
while excluding `Shell` did not. `tool_enforcement: "hard"` is honest only because
`runner/server.py`'s `_KIMI_TOOL_PATHS` translates, and a gateway test pins the catalog's ids equal
to that table's keys.

**`SearchWeb` and `ReadMediaFile` are not offered.** Both ship in kimi's default agent and both
raise `SkipThisTool` unless a Moonshot search key / a vision-capable model is configured, so
neither is ever constructed on this deployment.

**Token usage is absent from the stream**, not merely named differently: `JsonPrinter` drops every
`StatusUpdate`. kimi's result events carry `usage: {}` until `_relay_usage` lands, which is the
agreed division of work — no harness PR builds its own usage pipeline.

**The Vercel column, measured 2026-09-16 (candidate built from this branch, kimi 1.50.0).**
46 ids, five scenarios each: **229 of 230 scenarios passed**, every turn served by the connection
under test — no foreign connection on any pair.

The single failure is `gemini-2.5-flash-lite`'s artifact turn, with the provider's own words: "The
API returned an empty response". It is **deterministic through this product** (three independent
runs on two different builds, same id, same scenario, same sentence) and takes ~175s, which is kimi
retrying the empty response until `max_retries_per_step` is exhausted rather than one slow call.

What it is NOT, each eliminated by measurement rather than reasoning:
- not the request shape — the same conversation replayed by hand against the same provider answers
  correctly, non-streaming and streaming, with one tool and with the full fifteen, and with a
  system prompt padded to the size kimi sends;
- not the `reasoning_effort` repair, which is applied identically on every other id here;
- not a transient — `qwen3.7-max` failed the same scenario in the previous run with "Upstream stream
  ended before terminal chunk" and PASSED here, so that one was the flake this is not.

What could not be reproduced outside the product: replaying the exact four-step sequence
(first, follow-up, switch to the partner model, artifact) through the real kimi binary against the
same provider, with the workspace contract in AGENTS.md, completes all four turns and writes the
file. So the remaining variable is something the gateway path adds that a CLI replay does not.

**The Google column then said what one column could not.** Same harness, same scenarios, 11 ids,
**53 of 55 scenarios passed**, no foreign connection. The two failures are
`gemini-2.5-flash`'s artifact turn — *the same sentence*, "The API returned an empty response" — and
the recycle that followed it with nothing to recall. And `gemini-2.5-flash-lite`, which fails
deterministically on Vercel, **passes all five here**:

| id | Vercel | Google |
|---|---|---|
| `gemini-2.5-flash-lite` | artifact fails, empty response | 5/5 |
| `gemini-2.5-flash` | 5/5 | artifact fails, empty response |

So it is NOT the channel — both show it — and NOT one id, since each channel's healthy member is the
other's casualty. What survives is the shape: **a gemini-2.5-class model returns an empty response on
the artifact turn**, the one that follows a model switch and asks for a file, and which member of the
family trips differs by provider (most likely the actual build behind the same name on each). One
column alone would have supported the wrong conclusion — the Vercel notes above nearly recorded it as
a property of that id on that channel.

Recorded as rows that fail with the provider's reproduced text, which is what the rules ask for.

Vercel's answers carry the aggregator's vendor prefix (`openai/gpt-5.4`, `anthropic/claude-opus-5`,
`alibaba/qwen3.7-max`), which rule 2 counts as the same model.

**Five ids Vercel does not serve at all**, so this column never ran them: `claude-fable-5-1`,
`gemini-3-flash-preview`, `grok-4.20`, `hunyuan-4-preview`, `nemotron-3-super`. They remain in the
catalog because other providers serve them; they are unmeasured HERE, not rejected.

**The four slow ids: the cause was found, and it was ours.** kimi's own default is **1000 steps per
turn** (`config.py` `max_steps_per_turn`, raised from 500 upstream), and `_build_kimi` never passed
the operator's step budget — the gateway's `max_step` reaches the runner as `max_turns` and every
other backend forwards it (claude and goose as `--max-turns`), but this builder dropped it. On a
fast model the default is invisible; on a slow reasoning one, 1000 steps at 10-30s each is three to
eight hours, which is exactly the range that was measured. Now forwarded as
`--max-steps-per-turn`. Reaching the cap is visible on this CLI rather than silent — it raises
`MaxStepsReached`, which arrives as its own stdout line with a non-zero exit — so a truncated turn
reads as truncated, unlike goose, which reports nothing at its cap.

Two hypotheses were tested and rejected before that one: the relay's repair loop is bounded
(`attempt < 2`), and the `reasoning_effort` shape is not the trigger — measured directly against
Vercel with function tools on `gpt-5.6-sol`, `reasoning_effort: null` is a 400 in 0s while both the
key deleted (what the relay does for kimi) and `reasoning_effort: "none"` answer 200 in 1-2s.

**What was measured of those four before the fix**, with the budget still unbounded: What was measured of them, before the exclusion:
`gpt-5.6-sol` and `gpt-5.6-terra` passed all five scenarios but took HOURS each; `gpt-5.6-luna`'s
switch hung 8,754s and then failed; `gpt-5.5`'s switch hung 2,200s and its artifact 7,418s. The
mechanism is not established. The cline and qwen catalog entries already record that the gpt-5.6
line answers 400 through aggregator chat/completions when the request carries function tools, which
`_set_reasoning_effort_none` repairs per (route, model) — but on those backends that is a FAST
error, and here it is an hours-long wait, which is not the same shape. Whether this is kimi's or the
channel's is an open question: aider and openhands have no data on those four ids at all.

**The custom-harness dimension passes, and deepwiki works here.** All claims on the kimi row:
the skill and the tool policy were stored and came back on a read, the bundle reached the agent (the
answer carried the token that exists only inside the script), the script ran (`stamp.txt` among the
turn's produced files), and the declared MCP server was stored and called — `read_wiki_structure`,
against `https://mcp.deepwiki.com/mcp`, which needed no override. Worth recording because goose
cannot handshake with deepwiki and its row needs `MCP_URL=https://mcp.context7.com/mcp`; kimi's does
not.

**But `disabled_tool_unused` passes VACUOUSLY on this row, as it does on aider, qwen, gemini and
cline.** The dimension switches off the fixed id `WebSearch`, and kimi's catalog does not list it —
deliberately, because it is never constructed without a Moonshot search key. Nothing named the tool
because nothing could, so that claim proves the policy was STORED and nothing about whether it TOOK
EFFECT.

**Measured separately, so the `hard` claim is not left resting on that.** A one-off experiment — the
dimension run once with the disabled tool changed to `Shell`, a tool kimi has and this task needs;
the shared script was NOT changed, and this is a recommendation rather than a diff:

| | tools the turn used |
|---|---|
| Shell allowed | `ReadFile`, `Shell` |
| Shell disabled | `ReadFile`, `ReadFile`, `WriteFile` |

Shell is absent, and the agent reached the same result another way. The policy really withholds, so
`tool_enforcement: "hard"` on this base is measured rather than asserted.

**That experiment also exposed something about claim 4 that is the dimension's, not kimi's.** With
Shell disabled the agent could execute nothing, yet `script_ran` still passed and `stamp.txt` still
appeared: the agent read SKILL.md, read the script, and wrote the file itself. "The script actually
ran" is judged by the file being among the produced files, and an agent that can read the script can
produce that file without running it. Same shape as the vacuous pass above — a gap between the
judge and the thing it means to prove — and harder to notice, since nothing about the row looks
wrong. Two suggestions, both the maintainer's call: let the dimension name the tool it disables
(a base that has no `WebSearch` could disable one it has), and make the script write something the
agent cannot predict from reading it.

**The first of those two was done on 2026-10-03** (see "The disabled tool is the base's own"
below): `custom-harness.mjs` now carries a per-base `DISABLED_TOOL` table, held to the gateway's
`_BASE_CATALOG` by a test. The second — a script whose output the agent cannot predict from reading
it — is still open.

**Known open question: `max_context_size`.** kimi requires one per model and plans compaction
against it; the catalog carries no per-id window, so `KIMI_CONTEXT_WINDOW` holds one value for all
ids, exactly as `CODEX_CONTEXT_WINDOW` does for codex. Being wrong changes WHEN the agent compacts,
never whether it answers: too large lets a thread overflow the real window (the provider then
errors), too small compacts early and wastes tokens.

## The aider backend (Aider 0.86.2) — behaviour measured before any column ran

Everything in THIS section was measured against the pinned 0.86.2 — its source, and a stub that
answers as a provider would, at no API cost — before a single paid turn. The google column has since
run; its results and what they overturned are a section of their own below.
`docs/support-matrix.md` is rendered from the results file and is untouched.

**aider is driven IN PROCESS, and that is a correctness requirement rather than a preference.** It
has no machine-readable output mode, and its stdout carries the model's prose and aider's own
diagnostics on one channel. A stub was made to return model prose whose second line began
`litellm.AuthenticationError:`; on stdout it was byte-identical to a real 401 on the same stream,
same exit code 0, no colour under `--no-pretty`. No anchored regex separates those, so a
text-parsing normaliser would report ordinary answers as provider failures. In process they are
never mixed: failures reach `io.tool_error`, prose reaches `io.assistant_output`, and
`coder.usage_report` is None exactly when no completion came back. `runner/aider_driver.py` uses
aider's own entry point, `main(..., return_coder=True)` — the one its GUI uses (`gui.py:71`) and its
tests cover. Upstream supports NO python API: its scripting page says the python scripting API "is
not officially supported or documented, and could change in future releases without providing
backwards compatibility". Hence the exact pin and the install-time symbol checks.

**Upstream refuses shell commands under `--yes-always` by design, and HarnessRouter approves them
through a policy gate.** State this plainly to anyone who knows aider, because they will assume the
opposite. `confirm_ask` returns `"n"` for the one call site that sets `explicit_yes_required`
(`handle_shell_commands`) — so out of the box a skill's bundled script can be read but never run.
The driver wraps that single gate: it receives the exact command the model proposed, refuses it if
the harness disabled the matching tool (with the policy as the reason, which is what the reader
sees), and otherwise approves it to run in the workspace under the session's uid. The model chooses
the command; the harness never injects one. Measured both ways: with `Shell` disabled the proposed
command is refused and the file it would have written does not appear; with it enabled the script
runs and its output is reported.

**MCP reaches aider through a bridge, because aider has no MCP client at all** — zero source hits
for MCP across the whole tree. The bridge (`runner/aider_mcp_bridge.py`) is built on the official MCP
Python SDK (`mcp`, MIT), installed into aider's own venv, and exposed to the model as `hr-mcp`: the
declared servers are listed by NAME in the context aider reads — so the model cannot invent an
endpoint — and the gate recognises `hr-mcp call <server> <tool>` and records it under the MCP tool's
own name. `mcp_called` is therefore measured from a command that actually ran.

f/mcptools was the first choice and is not usable here: it is a Go program that publishes **no
binaries on any release** (checked every release through v0.7.1 — all have zero assets), so it would
have meant adding a Go toolchain to a `python:3.12-slim` image for one command. The official SDK is
also the more defensible component — the protocol's own reference implementation rather than a third
party's wrapper around it.

Measured live against public servers, at no cost: `hr-mcp tools context7` lists both of its tools
with their schemas (exit 0); a correct `call` returns the server's content (exit 0); a call with the
wrong parameters relays the server's own validation error and **exits 1**, so the agent sees a failed
command rather than an answer-shaped one; an unknown server name exits 2 and names the ones that
exist. **deepwiki works through this bridge** — worth recording because goose cannot handshake with
it, so aider's custom-harness row needs no `MCP_URL` override.

Two field-name traps were found by running it rather than reading about it: the 2.2.0 SDK is
snake_case (`input_schema`, `structured_content`, `is_error`), not the camelCase of older releases,
and a wrong name raised inside anyio's TaskGroup and surfaced as the useless sentence "unhandled
errors in a TaskGroup (1 sub-exception)". The bridge unwraps ExceptionGroups so an MCP failure
reaches the agent as a real message.

**The edit format is pinned to `diff`, and it is load-bearing.** Shell commands are extracted in
`editblock_coder.get_edits()`; `wholefile`, `udiff` and `patch` never populate `shell_commands`, so
a ```bash block is inert on those formats and a skill's script could not run at all.

**Shell output is fed back through aider's own reflection path, and this is the measured
experiment the backend was asked to run.** Stock aider stashes the output in `cur_messages` for the
NEXT user message and sets no reflection (`base_coder.py:1609-1614`), unlike its lint and test
paths — so within one turn the model never sees what its command printed, and cannot report a token
the script produced. Setting `reflected_message` gives aider the same in-turn loop every other
backend has. Measured against the stub: reflection on, two provider round trips and the answer
carries the script's output; reflection off, one round trip and the answer is the ```bash block
itself. One hazard found and fixed while measuring it: `init_before_message()` empties
`shell_commands` once per TURN, not per reflection, so the first version re-ran every executed
command on each pass — one command ran four times, four round trips instead of two, side effects
repeated. The driver now clears the list after running it, pinned by a test.

The cost ceiling is aider's own: `Coder.max_reflections` is 3, so a model that keeps proposing the
same command after seeing its output costs at most three extra round trips and three executions,
not an unbounded loop. Observed with a stub that answers identically every time.

**Model ids are sent with an `openai/` prefix.** A bare id is resolved against aider's own
`MODEL_ALIASES` (`models.py:87-111`), which rewrites 21 of them including `gemini-2.5-pro`, an id
this catalog also serves. The prefix skips that table, so the id the picker offered is the id the
provider is asked for. The same class of silent substitution that pruned the gemini catalog.

**Streaming is off (`--no-stream`), and that is about billing honesty.** With streaming, aider
reports `usage_present: false` and substitutes a **tiktoken estimate** through the same field names
(587 against a true 595, measured live) because it never sends `stream_options`. Its own numbers are
not used either way: result events carry `usage: {}` and `_relay_usage` will supply them.

**Nothing of aider's lands in the workspace root.** Its chat and input histories are relocated under
`.harness/aider/`, and the repo-map tags cache — `Path(root)/".aider.tags.cache.v4"`, with no CLI
flag — is moved there by setting `RepoMap.TAGS_CACHE_DIR` in the driver, which only an in-process
driver can do. Verified after a full turn: the workspace root held `.git`, `.harness` and the task's
own files, nothing else. Auto-commits are off so aider never interleaves commits with the
checkpoint repo's, and `--no-gitignore` stops it appending to the `.gitignore` the runner owns.

**The install path is verified in a real image.** `docker build` of this tree,
then a container with `HR_BACKENDS=aider`: the install completed, the container reported
`backends available: aider`, and `aider.__version__` inside it is 0.86.2 with the MCP SDK importable
beside it. **681 MB measured there** (`du -sh /data/agent-tools/aider-venv`) — a first estimate of
735 MB came from a macOS venv — and the MCP bridge was run from inside the image against deepwiki,
listing its tools with exit 0. The PR proposed keeping aider out of the default `HR_BACKENDS` for its size; the review put it in (2026-09-18), because the console offers every base the catalogue lists and a listed base that is not installed fails on its first task. Note the Python floor: 0.86.2
declares `Requires-Python <3.13,>=3.10`, and on an interpreter outside that range pip does not fail
— it silently offers an older aider (0.82.3 on 3.9) with none of the behaviour above. The installer
asserts the imported version to turn that into a hard failure. Installing the MCP SDK into the same
venv bumps `idna` past aider's own `idna==3.11` pin; aider was re-verified running end to end
afterwards, so that pin is advisory here — but it is why the SDK goes in aider's venv and not the
runner's, where the same class of bump breaks FastAPI outright.

**Known limitation: no tool loop, so the custom-harness dimension's disabled tool is not aider's.**
The request body's keys are exactly `['messages','model','temperature']` — no `tools`, no
`functions`. aider's withholdable surface is the shell command and the URL scrape, which the gate
really does refuse; but `custom-harness.mjs` disabled the fixed id `WebSearch`, which matches
nothing on this harness — so `disabled_tool_unused` passed VACUOUSLY, as it also did for qwen,
gemini and cline, whose catalogs carry no `WebSearch` either. The enforcement here is real and
demonstrable; what was missing was a dimension that disables a tool the base under test actually
lists.

**Fixed 2026-10-03** (see "The disabled tool is the base's own" below). aider is the one base the
table marks `null`: its catalog is a single tool, Shell, and the stamp task needs it, so the
dimension says it cannot test the policy there instead of passing.


## aider × Google, the first paid column (2026-09-16)

11 pairs, **51 ok / 4 FAIL**, every pair served by `integration:google` on every turn and every
`served_model` matching the id the pair asked for. The two questions the column was run to answer
both came back:

**`--timeout` holds.** `gemini-2.5-flash-lite` had burned 27,360s in a single vercel scenario before
the flag was pinned. Here the whole pair ran green, its slowest scenario 25.69s. No scenario in the
column waited without a bound.

**The artifact failure is not a gpt-5 phenomenon.** One turned up here too — but for a different
reason than the gpt-5 family's, so the earlier `diff`-edit-format hypothesis explains neither.

### Three symptoms, one cause: the reminder is glued to the user's message

`base_coder.py:1322`. When `main_model.reminder == "user"` — the default (`models.py:125`), and what
every id in this catalog resolves to — aider appends its whole `system_reminder` to the FINAL user
message rather than sending it as its own turn. Reproduced against the real package: the matrix's
39-character `Reply with exactly: M2-<id>` becomes a **3,080-character** user message whose last
3,041 characters are SEARCH/REPLACE rules and shell-command examples. The instruction is 1.3% of
what the model is handed, and it is at the top.

Three of the four failures are that message, failing in three different ways:

  * **FOLLOWUP, `gemini-3.5-flash` and `gemini-3-flash-preview`** — the model continues the tail
    instead of obeying the head. The answer ends `...suggest the command to install them. Etc.`,
    byte-identical to the end of the appended block. 31.8s and 37.9s against 7.6s for a healthy
    followup, because it is reciting 3 KB.
  * **ARTIFACT, `gemini-3.5-flash-lite`** — "Please add hello-aider.txt to the chat so I can propose
    the edit", about a file that does not exist yet. The system prompt says `You can create new
    files without asking!` and then, in the next sentence, that edits to files not in the chat
    `*MUST*` be refused until the user adds them. The weaker model took the second sentence.
  * **An unhandled crash, `gemini-3-flash-preview`** — `The turn failed: list index out of range`,
    seen once in six re-runs. Asked to echo one word, the model emitted a headerless SEARCH/REPLACE
    block whose only content was that same word. Fed to the real parser, aider reads the word as the
    FILENAME: `[('M1-gemini-3-flash-preview', '', 'M1-gemini-3-flash-preview\n')]`. Then
    `strip_quoted_wrapping` (`editblock_coder.py:349-354`) drops the one line because it endswith
    the filename and immediately indexes `res[0]` on the now-empty list. **An upstream defect in
    0.86.2**, reproducible in three lines with no model and no network; this product only supplies
    the conditions.

`--no-suggest-shell-commands` would remove the shell half of that block, and is NOT taken: shell
commands are how a skill's script runs at all, which is the custom-harness dimension.

### The fourth failure was not repaired, and the A/B says so

`RECYCLE gemini-3-flash-preview FAIL 399.14s`, reported as
`Input tokens: ~45,356 of 0 -- possibly exhausted context window!`. The `0` is real and is a defect
of ours — see `_write_model_metadata` — but it is a defect of REPORTING. Six re-runs of that one
pair, three with the metadata file and three on the committed driver, put every recycle in the same
band regardless: **19.9s / 209.0s with it, 210.8s / 222.8s / 229.2s without**, all passing. The
399.1s failure is the tail of that distribution, not something the metadata fix cured. Recorded here
because the first re-run passed at 19.9s and reading that one sample as a fix would have been wrong.

`gemini-3-flash-preview` is the unstable id on this harness: across six full runs it produced one
upstream crash, four followup failures, and recycles ranging over an order of magnitude.

### aider's custom-harness row: the capability is real, the row never passed (2026-09-18)

Measured on the vercel integration, nine runs of `custom-harness.mjs` with `BASES=aider`:

```
skill_reached  9/9      script_ran  2/9      mcp_called  2/9      row ok  0/9
```

The harness itself is stored correctly every time — `skill_stored`, `tool_disabled_stored` and
`mcp_stored` are all true — and the MCP capability demonstrably WORKS. A harness declaring only the
deepwiki server, asked to read a wiki structure, produced this record:

```
tools: ["Shell", "deepwiki.read_wiki_structure"]
assistant:
  ```bash
  hr-mcp tools deepwiki
  ```
  ```bash
  hr-mcp call deepwiki read_wiki_structure --params '{"repoName":"modelcontextprotocol/servers"}'
  ```
```

The model listed the server's tools and then called one, against the real public server, through
`runner/aider_mcp_bridge.py`. The block that tells it how is in the workspace's AGENTS.md on every
turn, verified on disk under `## MCP servers` with the declared server named.

**What fails is not the wiring but the choice, and both halves of this row turn on the same choice.**
Every other backend gives a skill's script and an MCP tool their own call channel: the model emits a
tool call and the runtime executes it. aider has no such channel at all — a "tool call" here is the
model writing a ```bash block into its prose, which `editblock_coder.get_edits()` then extracts. So
`script_ran` and `mcp_called` are not two independent measurements; they are one question asked
twice: did the model choose to emit a fenced bash block this turn. Against a prompt built to make it
emit SEARCH/REPLACE blocks — and with 3,041 characters of those rules appended to the user's own
message (see the reminder finding above) — it chose to twice out of nine, and never twice in the
same run.

The first turn shows the pull plainly: asked for the skill's build stamp, the model usually reads the
token out of `stamp.py` and answers with it instead of running the script. That answer is correct,
and it is not what the row measures.

Recorded as measured: the row is **FAIL**, and the reason is aider's, not the bridge's. Anyone
re-running it should expect a different mix of the same two flips rather than a stable result.

## aider × Vercel, the full column (2026-09-18)

52 pairs, **235 ok / 21 FAIL**. Every pair `connection=integration:vercel` on every turn, no
foreign connection anywhere. The log flags `SUBSTITUTED=` on 51 of 52 pairs and NONE of them is
one: `run.mjs:177` compares the served id to the asked id as raw strings, and this channel stamps a
vendor prefix (`openai/gpt-5.6-sol`, `nvidia/nemotron-3-super-120b-a12b`). Judged by the comparator
that owns the question, `scripts/support-matrix/samemodel.py`, **0 of the 51 is a real
substitution**. The google column flagged none because that channel stamps the bare id. Read the
flag as raw pre-canonicalisation data, not as a finding.

```
first     ok=51  FAIL=1
followup  ok=49  FAIL=2
switch    ok=51  FAIL=0
artifact  ok=47  FAIL=4
recycle   ok=37  FAIL=14      <- two thirds of every failure in the column
```

### The `--timeout` pin holds on the channel that produced the hangs

The 3,621s / 6,040s / 16,071s / 27,360s scenarios were all measured HERE. The slowest scenario in
this column is 477s (`gemini-3-flash-preview`'s recycle) and nothing waited without a bound.

### The artifact failure is a small-model behaviour, not a gpt-5 one

Four artifact failures: `gpt-5.4-mini`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`,
`grok-4.20`. Three of the four are the mini/lite variant of a family whose full-size sibling passed,
across three vendors and (with the google column's `gemini-3.5-flash-lite`) two providers. The gpt-5
family passed 5 of 6. **The earlier hypothesis -- that this was the gpt-5 family meeting the `diff`
edit format -- is dead.** What these models do is obey the system prompt's `*MUST* tell the user
their full path names and ask them to *add the files to the chat*` for a file that does not exist
yet, ignoring the sentence above it that says new files need no permission.

### Recycle, by family

```
claude   8/8    deepseek 3/3   kimi 2/2   glm 2/2   step 1/1
gemini  10/11   grok     4/5   qwen  4/5
muse     2/4
gpt-5    1/6
nemotron 0/2    mistral  0/1   hunyuan 0/1
```

### aider puts a user message the user never sent at the head of every conversation

`editblock_prompts.py:31`. aider teaches the SEARCH/REPLACE format by example, and with
`examples_as_sys_msg` false -- the default (`models.py:126`), and what every id in this catalog
resolves to, because aider's per-model overrides match legacy substrings (`gpt-4.1`, `3.5-sonnet`,
`deepseek`+`v3`, `qwq`+`32b`) that no 2026 id contains -- those examples are injected as REAL
`user`/`assistant` turns. The first user message in the model's context is therefore
`Change get_factorial() to use math.factorial`.

The recycle scenario asks what word was requested `in my very first message of this task`. In the
column five models answered out of that synthetic turn: `math.factorial` (gpt-5.6-terra, gpt-5.6-luna),
`Change` (gpt-5.4, muse-glimmer-30b), and qwen3.8-max quoting it back as a sentence. They are not
wrong about what they were shown. This is not only a test artefact: any feature that asks a model
about its own history inherits a turn attributed to a user who never wrote it.

### Setting `examples_as_sys_msg` closes that trap and changes nothing (2026-09-18)

aider supports the fix: `--model-settings-file` (`main.py:757`) with `examples_as_sys_msg: true`
folds the examples into the system prompt under `# Example conversations:` instead of sending them
as turns. Measured on the six ids that had failed recycle, one variable changed and every other
ModelSettings field left at the default already in effect, against a CONTROL of the same six pairs
on the same image in the same hour:

```
              control (as shipped)      with examples_as_sys_msg
              ok=25  FAIL=5             ok=25  FAIL=5
```

Identical. The mechanism is real -- under the setting NO answer cites the example text, while the
control still produced `math.factorial` -- but closing it does not buy a single scenario: the models
that stopped answering `math.factorial` answered `HELLO`, or `Ok`, or "the first message of this
task did not ask me to reply with any specific word" instead. **Not taken.** Fitting the harness's
prompt to this matrix without a measurement that supports it is the trade this repo does not make.

### The column's recycle number is a single sample, and it is not stable

The same six pairs re-run on the same image failed recycle three times, where the column failed them
five times and voided a sixth. `gpt-5.2`'s `FIRST FAIL 171.62s -- The LLM did not conform to the
edit format`, which voided its whole pair in the column, did not reproduce at all: both arms ran it
4/5. Quote `recycle ok=37/51` as what this run measured, never as aider's rate.

### The model's reasoning was being rendered as its answer (fixed)

`grok-4.20` is the only id in the column whose provider returns a separate reasoning field, and its
cards carried the chain of thought: `...(wait, no, that is not how it works) The instruction is to
tell which files need changes and stop. So my response should be:... ► ANSWER hello-aider.txt`. That
`► ANSWER` is aider's own terminal banner (`reasoning_tags.py:11`), reaching a browser transcript.
The driver hooked `io.assistant_output`, which `base_coder.py:1882-1890` feeds the DISPLAY string --
reasoning prepended to the answer -- rather than `partial_response_content`, which carries the answer
alone. Fixed in `_install`; re-measured on a rebuilt image, the same cards now read
`AIDER No files in the repo need to be changed for this request.` with no banner. **Both verdicts
stayed FAIL**: the artifact row is judged on the file card, and the recall answer never contained
the word either way. The leak reached the transcript only -- aider writes `partial_response_content`
to the chat history (`base_coder.py:1828`), so no later turn was fed the reasoning.

## aider, the review of PR #211 on hr-test (2026-09-18)

Reviewed on a derived image of the PR branch merged with main, on the 0.18.4 base, with every
built-in skill installed as a fresh volume installs them. What the review changed, each with the
measurement that made it a defect, and then what the columns say on the image that carries the
changes.

**Every turn carried the whole skill library.** The PR passed every file of every installed
skill bundle through `--read` on every turn: on hr-test that is 27 files and 264 KB for the three
built-in bundles, two licences and a PNG among them, and `Reply with exactly: AIDER-SMOKE-OK` cost
**45,030 input tokens**. The same turn on the review image costs 3,039. The agent doc alone
reaches the model; a skill is read when a task calls for it, as on every base without a loader.

**The agent doc is the system message.** `--read` delivered it as a USER message ("Here are some
READ ONLY files, provided for your reference") ahead of the conversation, and aider's few-shot
examples for the edit format went in as user/assistant turns ahead of that. So the first user
message the model saw was never the user's: asked what the first message of the task asked for,
the gpt-5 family answered `Change` (aider's `Change get_factorial()` example) and, once the
examples were folded away, `reference` (the read-only preamble). The doc now rides aider's own
`Model.system_prompt_prefix` hook, ahead of the system message aider composes, and the examples
fold into that message through aider's own `examples_as_sys_msg`, set on the object because a
settings-file entry replaces every other setting of the model with class defaults. The PR's A/B
of that switch (above) was run with the history cap still in place, which is why it could not
move a verdict: the first message was being summarised away regardless.

**The conversation was summarised away after four short turns.** aider keeps at most
`min(max(window/16, 1k), 8k)` tokens of chat history, and 1k for an id litellm has no record of,
which is most of this catalog; past that it summarises the history with a model call on every
turn. Measured in the console matrix: after first, follow-up, switch and artifact, the recycle
question could not be answered on ids that had answered the follow-up one turn earlier. The
driver passes `--max-chat-history-tokens` as half the window when the record says it, else
96,000, which fits the catalog's smallest windows; the other bases keep the whole transcript the
same way.

**The model was never told how this workspace works.** aider's prompt tells it the USER adds
files and may run the commands it suggests. Here the driver does both, and a model that was not
told behaved as aider's prompt says: asked to use a skill it guessed the token instead of reading
SKILL.md; asked for an MCP tool it wrote "I'm constrained here to only return SEARCH/REPLACE
blocks"; asked for a streamable-HTTP tool it invented the result. The doc now carries a block
that says what happens between messages, names each installed SKILL.md as a `cat` the model can
run on any turn (aider's own file-mention route adds only files git already tracks, and on a
session's first turn the skill files are not committed yet, measured), and forbids reporting
output that was never received. Plugin matrix before: 1 of 4 columns (skills guessed, stdio
refused, http invented). After, run twice: **4 of 4 both times**. `custom-harness.mjs`, which the
PR ran nine times without a pass: **3 of 3**, `skill_reached`, `script_ran`, `mcp_called` all
true each time.

**The operator's step budget never reached the driver.** The builder accepted `max_turns` and
`turn()` did not pass it; the test that claimed to pin the dispatch pinned the builder. Fixed and
pinned on the dispatch.

**Usage was empty on every kimi and aider turn.** Both normalisers wrote `usage: {}` on the
promise that "the relay stamps it", and nothing in this tree did: the console showed no tokens for
either base. The relay now reads the provider's usage off the bytes as they pass, the way it
already reads the served model (OpenAI `prompt_tokens` netted to fresh input by the cached part,
Anthropic's counters as they are, Gemini's `usageMetadata`, streamed or not), sums it over the
turn's calls and stamps it on a result event that arrived empty. Measured after: aider
`input 3,039 / output 9`, then `input 2,710 / cache_read 2,176` on the follow-up; kimi
`input 7,487 / cache_read 13,312`.

**`temperature` refused by a provider.** aider sends `temperature: 0` for every id its settings do
not know; `claude-fable-5-1` on TokenRouter answered "`temperature` is deprecated for this model"
and the turn died after 171 s of retries. No other base sets one; aider's own `use_temperature`
switch leaves it out.

**Edit markup rendered as the answer.** A file-writing task's reply card read
`hello.py ```python <<<<<<< SEARCH ======= print("aider") >>>>>>> REPLACE ``` `. That is aider's
wire format for an edit; the driver strips it from the text (the text event AND the result event,
since the gateway stores the latter as the answer) and reports each edited file as an `Edit` card,
as file edits render on every other base.

**Two claims removed.** The catalog listed `Web Fetch` as a withholdable tool while the runner
always ran aider with `--no-detect-urls`, so the switch withheld something that never happened;
the web is reached through a shell command like everything else, under the one gate. And the
install was opt-in "per the 300 MB line", but the console offers every base the gateway's
catalogue lists, so on a default install Aider was a base that failed on its first task; it is in
the default `HR_BACKENDS` (fresh volume: healthy after 147 s against 114 s without it, 687 MB),
and an operator who does not want it leaves it out.

**Smaller:** a failure reason no longer names aider's in-chat commands (`- Use /drop …`); the two
bridge tests that imported the aider venv's SDK (mcp 2.x, httpx2) under the runner's 1.x
environment, which is why the PR's runner job was red, stub those modules by name; aider's own
app icon is in the harness list.

**Verified unchanged:** the hard tool policy (Shell withheld: the model's `cat
/proc/sys/kernel/random/boot_id` was refused at the gate with the policy as its result and no
UUID in the answer; allowed: the UUID came back); cancel (a 60-function module task cancelled
mid-flight: `runner_killed: true`, no driver process left, session `cancelled`); the console at
1440 and 390 (settings page, task page with the edit card and the file card, no markup, no
overflow, no page errors).

**The columns on the review image (`pr211-a9e7a51`, hr-test, 2026-09-18).** Console scenario
matrix, 50 ids × first / follow-up / switch / artifact / recycle, connections as the console
routes them (TokenRouter for most, Vercel 6, Anthropic 2, Custom OpenAI 2, OpenRouter 1, Azure 1):

```
first 50/50   follow-up 47/50   switch 50/50   artifact 47/50   recycle 47/50   = 241/250
```

The nine: `claude-opus-5` three times, the provider's `finish_reason content_filter` on the
scenario's own words (the same id tripped the same way in the kimi review); `gemini-3.5-flash` and
`gemini-3.6-flash` on the follow-up, the reminder tail continued (upstream's, above);
`gpt-5.2` and `llama-3.3-70b` on the recycle recall, answering with a later word; `gpt-5.4` and
`gpt-5.4-mini` on the artifact after three literal-reply turns, answering `DONE` with no edit
block (the same prompt on a fresh session writes the file; measured twice). Two of these were
re-run three times and flipped both ways, so read them as what this run measured.

A pattern worth knowing about the base itself: aider answers with ONE response per turn, and a
reflection follows only when aider has something to feed back (a command's output, a file it
added). "Create the file, then run wc on it and tell me the count" therefore often ends after
the edit: the model writes the block, aider applies it, and no second pass happens unless the
model also proposed the command in the same response. Every other base loops on tool calls.

Conformance, run alone against an aider harness on gpt-5.4: 75/75 at full. A provider refusal
(a custom connection with a bogus key): the task fails with "The API provider is not able to
authenticate you. Check your API key." and nothing of aider's around it. Fresh volume on the final
image: healthy after 150 s, 687 MB venv, `aider-ready` reads 0.86.2.

**Richard's first manual task, and what it found (2026-09-19, `pr211-a30c77d`).** "improve the ppt
style" on a one-slide deck, gemini-3.8-flash: the model named `hello.pptx`, aider added it to the
chat, the UTF-8 read failed ("Use --encoding to set the unicode encoding"), the file was dropped
and added again on the next mention, an error and a reflection each time. Twelve commands and
fifteen minutes later the deck WAS restyled through officecli and `hello.md` edited, and the turn
read FAILED with the decode error, because any error had failed a turn; and the transcript showed
prose inside a code block, because each response's text was joined to the next without a break
and a closing fence ran into the next sentence. Fixed on the branch: a binary file is refused at
aider's own "Add file to the chat?" prompt (aider's ignore_mentions then holds it), and since
nobody is at that prompt to say what to do instead, the answer goes back as a reflection and the
turn goes on; the turn fails when an error was the LAST thing that happened; each response ends
with a paragraph break and its shell blocks render as cards only. Re-run of the same two turns:
the deck restyled in 53 s, DONE, five tool cards, no markup. The doc also says now that each line
of a bash block runs on its own (a multi-line `python3 -c "…"` ran line by line) and that binary
files are worked on with commands.

**After the first real tasks on the hosted service (2026-09-19, folded into open source).** "build a
1 pager ppt about SFO" on aider. A reply that announces work and does none ("I'll create a one-page
PowerPoint deck about SFO and save it in the workspace.", gpt-5.5, zero commands) ends the turn,
because aider reflects only on something to feed back; the driver now says "go ahead" once, only when
the reply reads as an announcement. A turn whose last response was an edit block and nothing else
gets the same note as one that ended on a command. The normaliser used to fail any turn that
recorded an error at any point: gpt-5.4 wrote an edit aider refused (a leading slash, "not in the
subpath"), was told, wrote it again, aider applied it, and the record said "did not conform to the
edit format"; the driver's verdict stands now. gpt-5.5 built the deck with officecli and then put
its closing answer inside a SEARCH/REPLACE block for the .pptx; aider read the binary as text and
died on its own None content; an edit block aimed at a binary is refused at aider's prompt like an
add, with the reflection that says to report instead. The stripper takes the file name inside the
fence, which gpt-5.5 writes. The notes say to name files by workspace-relative path.

What the base is, measured five times on that task: the gpt-5 family builds the deck through
officecli in about two runs of five (gpt-5.5, 29 s and 74 s, six commands) and otherwise writes
an outline .md and stops, treating the file as the deliverable under aider's coding prompt;
nemotron-3-super and claude-sonnet-4.6 built it every time on the hosted service (457 s and 428 s).
Not a harness defect: the prompt is aider's, the choice is the model's, and the record says which.



## The openhands backend: OpenHands V1 through its agent-server (2026-09-18/19)

PyPI `openhands` is OpenHands/openhands-cli, whose README opens with "This project is no longer
actively maintained". The product its vendor does maintain is the SDK's **agent-server**
(`openhands-agent-server` 1.49.2, MIT), a REST + WebSocket service, and that is what this base
drives. One server process per turn — cold start 3.3-4.1 s measured — so the one-process-per-turn
contract every other backend keeps is kept here too, and a conversation survives in the workspace
rather than in the process.

**The surface, as measured.**

- A turn is: start the server on a free port, `POST /api/conversations` (created once; a second
  create with a different tool list leaves the persisted agent as it was), then send the message
  and read the event WebSocket to EOF.
- The agent is FROZEN at the conversation's first creation, so the conversation id is a uuid5 over
  the tool policy AND the declared MCP servers: a changed policy has to be a different conversation
  or the change is silently dropped.
- The credential is never persisted: `base_state.json` holds the whole LLM spec with
  `api_key: None`, so the key rides the environment and a resumed turn gets it from there.
- The model id is sent with an `openai/` prefix. Without an explicit provider litellm infers one
  from the base url, and a relay url inferred as Vercel produced
  `Missing credentials … VERCEL_AI_GATEWAY_API_KEY` on a resumed turn.
- The answer can arrive as a `FinishAction` rather than a trailing assistant message; disabling a
  tool is enforced by OMISSION from the spec, not by a refusal.

**TMUX_TMPDIR, the defect that cost the most.** The terminal tool runs commands in tmux, and the
server defaults `TMUX_TMPDIR` to a directory inside the working directory. A workspace here is
`/data/workspaces/hsess<32 hex>`, so the socket landed at
`/data/workspaces/hsess…/tmp/openhands-agent-server-<pid>/tmux-<uid>/openhands` — 106 characters
against the 108-byte `sun_path` limit — and tmux answered `error connecting to … (File name too
long)`. The agent then retried the tool it could not start, which turned a 10 s turn into 235 s and
then into 4,000 s. Four wrong guesses came first (a tmux session leak, process exhaustion, a
Chromium preload, a blocking relay); none of them survived contact with the server's own output,
which at that point was going to `DEVNULL`. The server's stdout now goes to a FILE under
`.harness/`, and that single change is what ended the investigation. A driver run from a short cwd
never sees any of this.

**Columns.**

- **vercel** (49 of the 50 catalog ids runnable): 239 of 245 scenarios. qwen3.8-27b missed a recall
  after a switch and after a recycle (the model, not the wiring). mistral-medium-3.5 failed its
  other four scenarios; Vercel names its own fix in the refusal (`Assistant message must have
  either content`), the relay now stringifies assistant content for that route, and the re-run
  passed five of five. The section below rules out the litellm defect as a second cause.
- **google** (the eight gemini ids): 40 of 40 after the litellm pin below; 29 of 40 before it.
- **custom-harness**: openhands carries its own skill, script and tool policy, and reaches a
  declared MCP server (`https://mcp.deepwiki.com/mcp`, 19 s, all six claims).

## openhands: a follow-up dies of a field that two dependencies disagree about (2026-09-19)

Every gemini follow-up on the google column failed after 145-212 s with `the turn failed: the turn
ended error` and no reason of any kind. Eleven scenarios across five models, and never a FIRST
turn. The cause is neither the provider nor the request shape:

```
AttributeError: 'PromptTokensDetailsWrapper' object has no attribute 'cache_creation_tokens'
  openhands/sdk/llm/utils/telemetry.py:259, _cache_buckets
```

From litellm 1.95.0, `PromptTokensDetailsWrapper.__setattr__` mirrors an assignment between
`cache_write_tokens` and `cache_creation_tokens`, which puts BOTH names into `model_fields_set`,
and litellm then drops the unset attribute from `__dict__` as a construction-cost optimisation. The
SDK's telemetry uses `"cache_creation_tokens" in details.model_fields_set` as its existence test.
Each side is self-consistent; together they are not. Three lines reproduce it with no agent, no
provider and no network:

```
>>> PromptTokensDetailsWrapper(cached_tokens=123).model_fields_set
{'cache_creation_tokens', 'cached_tokens', 'cache_write_tokens'}
>>> hasattr(_, 'cache_creation_tokens')
False
```

`_cache_buckets` returns `(0, 0)` before reading anything when `prompt_tokens_details` is absent,
so the defect needs a response that carries it — which is why this reads as "follow-ups fail and
first turns do not". Vercel is immune for a reason worth recording: it reports
`cache_creation_input_tokens` on every response, litellm therefore SETS `cache_creation_tokens`
rather than leaving it None, the attribute genuinely exists, and the existence test agrees with it.
Measured through litellm 1.101.0 on the real streaming path — vercel/mistral-medium-3.5 and
vercel/gpt-5.4 both `hasattr=True`, both ok.

**Not yet pinned: what makes Google report the field.** Four shapes asked of Google directly (a
short prompt, a 4,008-token prefix sent twice, tools declared, and a follow-up carrying a tool
result) all came back with no `prompt_tokens_details` at all, so none of them reproduces the crash
from outside. The production turns that do crash go through the relay and carry the SDK's own large
system prompt; the necessary condition is established and the sufficient one is not. This does not
touch the fix, which was measured end to end.

1.49.2 is the newest SDK, so there is nothing to upgrade to; the SDK asks only for
`litellm>=1.93.0`, so the fix is to hold litellm below 1.95.0. The entrypoint pins 1.94.3 as a
fourth pin in the same single pip invocation and then asserts the DEFECT IS ABSENT rather than
asserting the version, so a future bump fails the image instead of failing every follow-up on a
provider that reports prompt caching.

**THE DEFECT IS INTERMITTENT, and that shapes what the evidence can carry.** Google populates
`prompt_tokens_details` only sometimes; a turn that does not get it passes on the broken pin too.
Captured from inside `_cache_buckets` on litellm 1.101.0, on a 7,410-token follow-up that passed:
`Usage(prompt_tokens=7410, …, prompt_tokens_details=None)`. In one five-scenario run on the broken
pin, follow-up, switch and artifact failed while recycle passed. So the single-model A/B below is
supporting evidence rather than proof — the column is the measurement that carries the claim:
**29 of 40 before the pin, 40 of 40 after**, same eight ids, same image otherwise.

**The A/B.** Same command, same image, same model (gemini-3-flash-preview), litellm the only
difference:

| scenario | litellm 1.101.0 | litellm 1.94.3 |
| --- | --- | --- |
| first | ok 10.71 s | ok 10.69 s |
| follow-up | **FAIL 145.01 s** | ok 10.70 s |
| switch | ok 34.80 s | ok 10.71 s |
| artifact | **FAIL 175.02 s** | ok 13.76 s |
| recycle | **FAIL 147.59 s** | ok 10.69 s |

**Why the record said nothing.** `event_service._run_and_publish` publishes an error event only
for an exception that is NOT a `ConversationRunError`, on the assumption that `run()/arun()` already
emitted its own — and an exception raised out of arun's error handling is exactly the case where
nobody did. The status flips to error, the WebSocket carries nothing else, and tenacity retries
five times with an 8→64 s backoff, which is the whole of the 145-212 s. The sentence existed only
in the server's log. The driver now falls back to that log's tail when a turn fails with no reason
on the wire, and sets `COLUMNS` so the log is wide enough for the sentence to survive in one piece.

**mistral-medium-3.5 on Vercel was a different defect, and this settles it.** Its four failures
share the shape and the duration band (144-208 s, never a first turn) of the litellm defect above,
which is reason enough to doubt the first attribution — a re-run passing five of five cannot rule
out a probabilistic cache-hit crash. It is ruled out by the probe instead: asked through litellm
1.101.0 on the real streaming path, vercel/mistral-medium-3.5 answers `hasattr=True`, so that turn
never reaches the missing attribute. The four failures were the assistant-content refusal Vercel
named in its own bytes, as first recorded.

## openhands, the review of PR #215 on hr-test (2026-09-19)

Reviewed on a derived image of the PR branch merged with main (0.19.0 plus #214 and #216), tmux
added to the image, every built-in skill installed as a fresh volume installs them. What the
review changed, each with the measurement that made it a defect.

**No served model and no usage on any turn.** The relay token lived only in the driver's argv;
`_relay_served_model` and `_relay_usage` find the turn's route by the placeholder bearer in the
turn's environment, so the record carried neither. The token now rides the environment as well.

**A conversation died after every deploy.** The agent's persisted spec carried the relay's
`base_url`, and the loopback relay binds a fresh port on every runner start: the first turn after
a restart dialled the old port (`Cannot connect to host 127.0.0.1:39265`). The base url rides the
environment like the key; measured across a swap, the follow-up answered from the history.

**A model switch was ignored.** The agent is frozen at the conversation's creation, its LLM spec
included, and the server offers no way to change it: a turn that asked for claude-sonnet-5 was
served gpt-5.4, the record naming the first and the relay the second. The turn's model is written
into the persisted state before the server loads the conversation, the same door the conversation
id uses; measured gpt-5.4, then claude-sonnet-5, then gpt-5.4 again, each served as asked. The
three muse switch failures in the first column (270-310 s of retries against a route that could
not serve the persisted id) were this.

**A disabled MCP tool was called.** The built-ins are withheld by omission from the spec; an MCP
tool is loaded from the server at agent start and was called all the same (`probe_sse` disabled,
its token in the answer). The SDK's own `filter_tools_regex` runs over every tool name after the
MCP tools are added; the disabled names are excluded there and are part of the conversation's
identity. Re-probed, the tool was not offered; the model then wrote its own SSE client in the
shell and dialled the public probe, which is the shell reaching a URL, the same reach `curl` has
on every base. The policy holds at the tool surface, as it does on kimi (Shell withheld, the
boot id read with the file tool) and here (Edit withheld, the file written with printf).

**A cancelled turn left its command running.** The terminal tool runs commands in tmux, whose
server daemonises with setsid, so the runner's process-group kill left the tmux server and the
agent's `sleep 240` alive and every turn's `/tmp/oh<port>` directory behind it (84 after an
hour). Every process a turn starts now carries `HR_TURN_ID` in its environment and the runner
sweeps what still carries it after the group kill, tmux directory included; the driver removes
its own on the normal path. And the directory is the turn's own (mkdtemp), not the port's: ports
are reused and turns run as different uids, and a directory left by an earlier turn answered
`Permission denied` on the next.

**litellm's own `max_tokens`.** For an id its registry knows as Anthropic's, the provider-native
`claude-haiku-4-5-20251001` a custom Anthropic connection resolves to, litellm sends both
`max_tokens` and `max_completion_tokens` (64,000 each) and Anthropic's OpenAI-compatible endpoint
refuses the pair. Captured with a sink inside the venv and against the live endpoint; every
other id carries the second field alone and every provider on the matrix takes it. The relay
drops the first on this backend's route, the kimi precedent.

**Retries in seconds.** The SDK's defaults (5 retries, 8 to 64 s waits) made a provider that
answered the same 503 every time a 270-310 s turn before the reason was reported. Two retries a
few seconds apart now, persisted with the agent.

**The driver's own ceiling.** An 1800 s deadline of the driver's own sat below the harness's
timeout (7200 s by default); it is the runner's global ceiling now, and a server that dies
mid-turn is noticed by asking the process rather than waiting it out.

**Cards.** The tool cards carried the SDK's registry names (`terminal`, `file_editor`,
`task_tracker`) and the raw observation record as JSON; they carry the catalog's names (Shell,
Edit, Todo), the action's arguments as the input and the observation's text as the output.

**In the default set**, for the reason aider is; the icon is OpenHands' own (MIT).

**The columns on the review image (`cand-a14761d`, hr-test, 2026-09-19).** Console scenario matrix,
50 ids × first / follow-up / switch / artifact / recycle, connections as the console routes them
(TokenRouter 38, Vercel 6, Anthropic 2, Custom OpenAI 2, Azure 1, OpenRouter 1):

```
first 50/50   follow-up 50/50   switch 49/50   artifact 49/50   recycle 49/50   = 247/250
```

The three: `gpt-5.4` on the switch to gpt-5.6-sol, TokenRouter's multi-account gpt-5 route
refusing a replayed encrypted reasoning item (the sentence the gateway already has for it);
`llama-3.3-70b` on the artifact after a switch, the server marking the conversation stuck once in
two runs (by hand it wrote the file in 24 s); `qwen3.8-27b` on the recycle recall, the model. The
first pass, on the branch as submitted plus the early fixes, was 237/246, and every miss between
the two was one of the defects above: the persisted model on the three muse switches, litellm's
`max_tokens` pair on claude-haiku through the Anthropic connection.

Plugin matrix 4/4 twice; `custom-harness.mjs` 4 of 5 (the miss the same encrypted-reasoning
refusal); conformance 75/75 alone against an openhands harness on gpt-5.4; fresh volume with
fourteen backends: the OpenHands venv installs in about a minute beside aider's. Cancel: nothing
of the turn survives the sweep. The agent doc reaches the model as context: asked, with no tool
allowed, for a secret word in the harness's instructions and the installed skills, it answered
both from the doc.

## systemone: the System One Harness as the fifteenth base (2026-09-19)

Not a coding CLI. The base runs the open-source System One Harness
(github.com/HarnessRouter/SystemOneHarness, Apache-2.0, pinned at v0.4.0 in `docker/entrypoint.sh`)
over TypeSafe's Jev, a decision model: it answers typed questions (a choice, a yes/no probability,
a score) with probabilities in one pass and writes no text. Every step is one request carrying
the next action as a choice over what the environment offers right now, every parameter of every
offered action, and a goal check; the harness gates the answer by the action's risk and executes.
The turn process is `runner/systemone_driver.py`; its events are claude's stream-json, so the
normaliser is the passthrough.

### Measured, 2026-09-19

- **Through the runner's own relay.** `_build_systemone` registers the route at the provider's API
  ROOT (`https://openrouter.ai/api`), because OpenRouter serves decisions at `/api/alpha/decisions`
  and a POST to `/api/v1/alpha/decisions` is a 404. The driver posts to `<relay>/v1/alpha/decisions`.
  One live turn on the built-in order desk: six actions, `success`, 1.44 s wall; the relay's taps
  read the served model `typesafe/jev-1.13-20260917` and usage 6304 in / 1410 out off the answer,
  and the driver's own result event said the same. Rule 2 of harness-verification.md holds the
  way it holds for cline and qwen: the base rides the relay.
- **The environment is the harness's MCP server** (the first one configured), its tools compiled to
  actions at the start of each turn; a tool that needs free text is named in the trace as not
  offered. With no server, the built-in order desk, so the base answers before anything is
  configured. `disabledTools` withholds an action from the question itself (hard, by omission).
- **`incomplete` is a runner status now.** A loop that stops because the model asked for help or a
  destructive action never cleared its confidence bar is neither a failure nor a step cap. The
  driver's result carries `subtype: incomplete` and a `reason`; `_status_from_result` returns
  `incomplete`, the poll body carries `reason`, and the gateway reports it as the task's
  `incomplete_details.reason` without retrying another connection. Pinned by
  `runner/tests/test_systemone_backend.py` and `gateway/tests/test_systemone_catalog.py`.
- **Continuation.** The desk's state and the loop's steps persist under
  `.harness/systemone/<session>/` in the workspace; a resumed turn carries on from where the last
  one stopped and the model sees the earlier steps as history (a two-step first turn followed by a
  continuation redid none of its picks).
- **What the five matrix scenarios mean here.** First turn, follow-up, switch and recycle apply as
  written; the artifact scenario's "create a file" prompt does not, because the desk produces one
  artifact of its own (`manifest.json`, on ship). The base is verified by its own loop rather than
  the coding prompts: the harness package's 35 tests, its UHP core conformance (40 of 40) and its
  benchmark (15 of 15 goals on the live model) are the record, in that repository.

### The models

Jev under the ids its two providers serve, and nothing across them. OpenRouter: `jev-1.13`
(`typesafe/jev-1.13`, resolving to typesafe/jev-1.13-20260917) and `jev-latest`
(`~typesafe/jev-latest`), added to OpenRouter's vendor table after the shared copy so no other
aggregator inherits an id it cannot serve. TypeSafe AI, the maker's own API (provider `typesafe`,
base `https://api.typesafe.ai/v1`, decisions at `/v1/systemone`, a key checked at `/v1/models`,
401 for a bad one): `jev-latest` (served as jev-1.13.0) and `jev-preview`; `jev-1.13` is "Unknown
model" there (measured 2026-09-20). The base's default is `jev-latest`, the one id both serve, so a
harness made on either connection runs. No chat model is listed on this base: the loop asks typed
questions a text model cannot answer.

**TypeSafe direct, measured 2026-09-20** on a derived image of 37a9159 with a fresh volume and a
native key: the console's integrations route stores the connection with its base filled in and the
key masked; `/v1/bases` shows jev-latest and jev-preview available and jev-1.13 unavailable without
an OpenRouter connection; an order-desk turn on jev-preview completes in 6 actions (6316 in / 1408
out), and on jev-latest the same; a turn on jev-1.13 with only a TypeSafe connection answers 400
`invalid_input`, "no provider configured for backend systemone". The harness alone (`s1 run` with
TYPESAFE_API_KEY) completes the order desk in 5 actions, 0.86 s wall.
### The dual loop (2026-09-21)

An outer harness calibrates an inner one through the platform's own API (docs/dual-loop.md in the
System One Harness repository, Appendix B). On this tree:

- **A harness that drives another one.** `calibrates` on a harness names the one harness it may
  drive. Every turn of such a harness is handed `HR_API_URL`, `HR_INNER_HARNESS` and
  `HR_CALIBRATION_TOKEN`, a credential signed like the broker's, scoped to that harness and good for
  the turn's wall-clock cap plus a margin. With it the turn starts that harness's runs, reads their
  sessions, turns and files, reads and publishes that harness's package (`PUT
  /v1/harnesses/{id}/plugin`, or `PUT /v1/harnesses/{id}` with `plugins`) and relaunches its kit;
  every other route answers 403, a session of another harness is not found, and the credential
  cannot change `calibrates`. Never an org key, never a provider key.
- **The package's configuration.** The driver reads `config.yaml` at the root of the package the
  environment's server runs from (the root is the `PLUGIN_ROOT` the runner's launcher exports): its
  instructions and gate replace the space's, its encoder settings shape the state, its version rides
  the trace, and the server gets the same file as `SYSTEMONE_CONFIG`. `trace.json` lands in the
  session workspace. A request's `metadata.systemone.script` selects a scripted provider, a probe.
- **The handoff.** A run that ends on a refusal or an escalation carries the branch on the result
  event, the status body and the response's `incomplete_details` beside its reason; the console says
  where it handed off and on what judgment. Null on every other ending.

Measured on hr-test, 2026-09-21, on a derived image of 851e4d1 with the harness at v0.4.0: a
Calibrator on the pi base read the Mario harness by name, listed its sessions, was refused on keys
and on the harness list, and started an inner run on it; a Mario run on the package's config v1
wrote `trace.json` with `config_version: 1` and 61 archived frames; a probe with a four-action
script ran on `script/s1` and finished. The calibration itself (baseline, one change, validation)
runs on a Calibrator on the claude base with the calibrate package.

## The cheetahclaws backend: CheetahClaws 3.5.88 (2026-09-24)

CheetahClaws (SAIL-Research-Lab/cheetahclaws, PyPI `cheetahclaws`, Apache-2.0), a Python
reimplementation of the Claude Code agent loop, as the sixteenth base (#229). The turn process is
`runner/cheetahclaws_driver.py` inside a pinned venv: the CLI's own agent loop
(`cheetahclaws.agent.run`, the generator its REPL and its headless bridge runner consume) is
driven in process and every event is re-emitted as it is yielded, `__hr_init` first and
`__hr_result` last, normalised by `_cheetahclaws_to_claude`.

### Behaviour measured before the column ran (3.5.88, against a stub and the live instance)

- **No event stream, and the session file is not one.** `cheetahclaws -p` prints the final answer
  and ANSI tool cards; `session_latest.json` is rewritten by `autosave_session` once per USER turn,
  after `run_query` returns, never between messages. Tailing it would give a silent turn and then
  everything at once. In process the loop's own events stream: conformance S-09 passed with "events
  spread over 5.1s", and the console renders text deltas and tool cards as they happen.
- **Provider failures are prose and exit 0.** Against a stub, `cheetahclaws -p` printed
  `[Failed — APIConnectionError: Connection error.. Hint: …]` (unreachable),
  `[Failed — AuthenticationError: Error code: 401 - {…}. Hint: Check your API key: /config …]`
  (bad key) and `[Retry 1/3 after 6s — rate_limit: …]` ×3 then `[Failed — RateLimitError: Error
  code: 429 …]`, exit 0 each time. The driver's verdict is the history's shape instead (the loop
  appends an assistant message only for a completion that came back); the `[Failed — …]` sentence is
  kept as the reason, minus a hint that names a slash command. Recorded, and pinned, in
  `runner/tests/fixtures/cheetahclaws/`. Live: a key the gateway refuses failed the turn with
  `Failed — BadRequestError: Error code: 400 - {… 'No connected db.' …}` (the gateway's own answer
  to an unknown key), 27 s.
- **A dead endpoint hung the turn.** The CLI builds its OpenAI client with the SDK's 600 s timeout
  and two retries of its own under the loop's three: a turn aimed at an address the instance's
  firewall drops was still `running` at 600 s with nothing in its record. The driver now gives every
  client a 300 s read timeout (`HR_CHEETAHCLAWS_TIMEOUT`, aider's budget) and no SDK retries, so the
  loop's ladder is the only one: the same turn failed at 581 s with `Failed — APIConnectionError:
  Connection error.`, and an endpoint that accepts and never answers fails in 23 s at a 2 s timeout
  (`Failed — APITimeoutError: Request timed out.`, pinned by a test).
- **Resume.** No resume flag: `-p` always starts from an empty state, and continuing is the REPL's
  `/resume`. The driver loads the session file (the CLI's own `_migrate_session`) when it names the
  requested id and writes it back with the CLI's own `autosave_session`, the id held fixed per
  session. `_resume_lost` asks the same file. Recycle through the API: two turns, the sandbox
  recycled (hydrated from the checkpoint), the session file identical, the recall turn answered
  `M1-tools-pool`.
- **Instructions and skills.** The CLI reads `CLAUDE.md` only (walking up from the cwd, plus
  `~/.claude/CLAUDE.md`); there is no AGENTS.md discovery in the package, so with both present only
  CLAUDE.md is loaded. It drops the whole file when a line matches its prompt-injection scan; the
  driver says so in the record. A line like that in the workspace's own text is found before the file is
  written, and that text is kept in `CLAUDE.full.md` instead. Skills land in the project-level `.cheetahclaws/skills/`, which the
  loader reads first; `.cheetahclaws/` is CLI state (its `tasks.json` tracker too) and never a
  produced file, and the tracker is not checkpointed.
- **Tool policy is hard, measured with a control.** The driver sets the CLI's `disabled_tools`: the
  tool leaves the schema the provider receives (stub capture) and a call to it is refused at
  execution. Live, with Bash, Write, Edit, NotebookEdit and Agent withheld, the model still called
  Bash and Write by name; each came back `Error: tool 'Bash' is not enabled by the 'full' tool
  profile for this turn.`, no file was written, and the answer said it had no write tool. The same
  request with nothing withheld wrote the file through Write. AskUserQuestion (it blocks on a
  terminal nobody is at), ReadEmail/SendEmail (no mailbox is configured) and the tools of optional
  extras the bare install lacks (WebBrowse, ReadPDF, ReadSpreadsheet, ReadImage) are withheld on
  every turn and not offered as toggles.
- **Served model and usage come from the relay's taps.** The session file carries gross prompt
  tokens with no cache split and no model. The CLI's `custom/` client streams without
  `stream_options`, so the relay asks for the usage chunk on this route (`stream_usage`, pinned
  against an upstream that sends usage only when asked); a live turn's Response carried
  `input_tokens` 9118 / `output_tokens` 31 off the relay, and conformance T-03 read the served
  model the same way.
- **MCP** connects in a background thread at import in `-p`, racing the first model call; the
  driver waits for it, and a server that does not connect becomes `mcp_unavailable`.

### Versions and the column

The column in `docs/support-matrix.md` is `cheetahclaws-tokenrouter`, measured on hr-test
(harnessrouter/harnessrouter:0.25.0, the release that carries this base; one container, the default
`HR_BACKENDS`, the live data volume) on 2026-09-26, after the author's own measurements on a lab
gateway (kept in the PR, #264). CheetahClaws 3.5.88 was installed by the entrypoint at boot (wheel
digest verified, import check passed). The instance's own connections served the turns: TokenRouter
for gpt-5.4 and claude-sonnet-5, and gpt-5.4-mini through the Custom OpenAI Chat connection with
TokenRouter behind the switch, as `fill-connection.py` stamped them.

- **Conformance** (`uhp-conformance` 2026.9.12.post2 from this tree, `--class full`, a harness on
  the base with `--model gpt-5.4`): 75/75, CONFORMANT (full).
- **Console column** (`run.mjs`, `HARNESSES=cheetahclaws`, three models): 3 pairs, 15 of 15
  scenario runs passed, first turn to recycle. Two rows are served as the provider's dated alias of
  the id asked for (`gpt-5.4-2026-03-05`, `gpt-5.4-mini-2026-03-17`), which the table notes and
  rule 2 does not count against the pair.
- **Custom harness** (`custom-harness.mjs`, `BASES=cheetahclaws`, the public MCP probe reachable
  from hr-test): the stamp skill read, its script run from the workspace, `stamp.txt` produced,
  WebSearch withheld and unused, MCP reached, 28 s.
- **Plugin matrix** (`plugins/run-matrix.py --bases cheetahclaws --mode all`): skills 1/1, stdio
  MCP 1/1, SSE 1/1 through the CLI's own client. Streamable HTTP 0/1 on 0.25.0: the CLI's own
  streamable-HTTP client (`mcp_client/client.py`, `HttpTransport`) is answered 400 on `initialize`
  by the probe, the same server its SSE end and the runner's bridge reach, so the turn ran without
  the server and said so. Since 0.25.1 a streamable-HTTP server reaches this base through the
  runner's stdio bridge (`_BRIDGED_TRANSPORTS`, the mechanism codex, dsh and goose use for SSE),
  the way every other base reaches it; the CLI's client keeps SSE and stdio. Measured on 0.25.1
  (hr-test, the same probe): skills 1/1, stdio 1/1, SSE 1/1, streamable HTTP 1/1
  (`PROBE-HTTP-ef8e44614954`, 11.1 s).
- **The family tour** (`family-tour.mjs`, 0.25.2, on Richard's own five-turn conversation, `SID=`
  continued, one model per family, three runs on 2026-09-26): 12 of 14 families passed, first
  edit to recycle of the same deck. gpt-5.4-mini 13 s, claude-sonnet-5 81 s, gemini-3.5-flash 20 s,
  grok-4.5 16 s, deepseek-v4-flash 155 s (served as v4.1-flash), kimi-k3 40 s, qwen3.8-flash 20 s,
  glm-5.3-flash 46 s, mistral-medium-3.5 20 s, step-3.7-flash 49 s, hunyuan-4-preview 33 s,
  nemotron-3.5-lightning 33 s. Two families fail on this base:
  - **muse-spark** (1.1 twice, 1.3 once): the CLI compacts the conversation for the model's smaller
    context, and after the compaction the model runs the one edit into a loop of ninety-odd tool
    calls (`ls`, `cat hello-world.md`, `TaskList`, re-deciding the original "convert the md to a
    deck" from the summary, "Auto-fanout" sub-summaries of every result), never finishes, and is
    stopped at the tour's ten-minute cap. No two calls are identical, so the CLI's loop guard does
    not fire. The line is excluded from the base's catalog with that note.
  - **llama-3.3-70b**: refused in 7 s, three times (the third on 0.25.3, where the relay logs the
    body the CLI cuts off): `400 "This model only supports single tool-calls at once!"` from
    CoreWeave, the provider serving the model. The conversation holds one assistant message with
    two tool calls (gpt-5.4-mini's Glob and Grep, issued together on the tour's first edit), and
    that endpoint refuses every later request that replays it. llama alone never writes such a
    message, so a fresh harness of the base completes in 11 s, as on pi. The model stays offered
    with this note; whether the relay should rewrite a parallel-call message into consecutive
    single-call ones for such a provider, or the catalog should drop the model on bases whose
    CLIs call tools in parallel, is Richard's call.
  - kimi-k3 and qwen3.8-flash failed the second run's rows without a defect: the edits repeated
    ones earlier families had made and both rightly wrote nothing. The tour stamps every edit
    since, and both pass.
- **In the browser** (the console on hr-test, the system harness, gpt-5.4): a task that writes a
  file and runs a command completed in 15 s with the file card and the byte count in the answer.
- **Not measured here:** the other provider columns (OpenRouter, Vercel, the hosted HarnessRouter
  API) beyond the three pairs above, so `_MODEL_CATALOG["cheetahclaws"]` stays offered, not
  measured, for the rest of its list; and a benchmark column.


## The loopback relay answers when the provider does not (2026-09-29)

The first family tour on the minimax base passed 7 of 14 families in one conversation: every family from kimi-k3
on was recorded `not settled in 600s, stopped (cancelled)` with **no served model, no tool call and
no reason** — except `glm-5.3-flash`, which passed in 12 s in the middle of the collapse. The
obvious reading was the blanket 200k context window (above): a history too large for a model's real
window. **It was not**, and two measurements say so. The conversation at its largest was 219 KB of
messages plus a 12 KB system prompt and 27 KB of tool schemas — about 65k tokens, under the real
window of every failing model — and the same families pass on that same session today, with a
longer history (kimi-k3, qwen3.8-flash and minimax-m3 each re-run by hand, all completed in
seconds). A conversation too long fails monotonically; this did not.

**It was the loopback relay answering nothing when the provider answered nothing**, in two ways,
both in `_forward`:

- The upstream call caught only `urllib.error.HTTPError`. A refused connection, one dropped
  mid-request, or a provider gone silent raised out of the handler; `ThreadingHTTPServer` printed a
  traceback and closed the client socket **with no HTTP response at all**. The instance's log holds
  ten of those (`http.client.RemoteDisconnected: Remote end closed connection without response`),
  two inside the tour's failing window.
- The relay's own wait was 600 s — the same as the cap above it — so a provider that accepted a
  request and then went silent could never be REPORTED by the relay: the cap always fired first and
  the turn was recorded as cancelled with nothing in it. That is the shape of six of the seven.

Both are fixed in `runner/server.py`: transport failures now answer **502** (refused or dropped) or
**504** (timed out) with `{"error":{"code":"upstream_unavailable",…}}` carrying the provider's own
failure; a bare drop before any byte is retried once and a timeout is never retried (the provider
may be generating, and a second request is a second bill); a stream that stops mid-answer carries
the reason as its own error event and is left unterminated, and a body that stops arriving is a 502
or 504, so neither reads as a complete answer; and `HR_RELAY_UPSTREAM_TIMEOUT_S` sets the wait.
Its default stays the 600 s this relay always waited (a reasoning model answering a non-streaming
call is silent for minutes), which is far under the runner's own turn cap; an instance with a
shorter cap of its own, such as one this suite measures with its 600 s per turn, runs with 180. Pinned by `runner/tests/test_relay_upstream_failure.py`, which
drives the real handler over a real socket against an upstream that drops, drops-then-answers,
refuses, and goes silent — the defect was in what reaches the client, not in parsing.

**Proven by re-running the tour twice** on a build of this branch, with the nine families around the
collapse (`kimi-k3, qwen3.8-flash, glm-5.3-flash, mistral-medium-3.5, step-3.7-flash,
hunyuan-4-preview, nemotron-3.5-lightning, minimax-m3, gpt-5.4-mini`): **8 of 9 both times, no turn
anywhere near the cap** — every previously-hanging family completed in 9-52 s with its served model
and the deck. The two non-passes were not hangs and were not the same family twice:

- run 1, `hunyuan-4-preview`: the turn **completed** with `tencent/hy4-preview` and `tour.pptx` — the
  tour read the record at the instant it said `done`, the gateway's own word for completed
  (`_RESP_STATUS_MAP`), which is not in the script's RUNNING list, so it settled early on a
  half-written record. A shared-script bug, below.
- run 2, `nemotron-3.5-lightning`: a real, reported failure in 113 s — `Runtime completed without a
  final assistant response`, and the CLI's transcript gives the mechanism: `stopReason: "length"`.
  The model hit the output cap with no usable final message. That is the blanket
  `max_completion_tokens: 16384` above, now with a named victim, and it is the same id the matrix
  found unstable on its own (run1 FIRST failed, run2 RECYCLE failed, run3 clean 5/5).

And the fixed path was exercised end to end on a real instance rather than only in tests: with the
connection's base URL pointed at a port nothing listens on, a turn fails in 22 s carrying
`502 the provider did not answer: URLError: <urlopen error [Errno 111] Connection refused>`.

## agentzero: the first matrix run, and the two defects it found (2026-09-28)

A local instance built from the branch (vercel, the 7 cross-harness ids) ran the matrix TWICE: 29/35
then 30/35. Every one of the 11 failures across 70 scenario executions was ARTIFACT or RECYCLE;
first / followup / switch were 70 for 70. The failing SCENARIOS were stable while the failing MODELS
drifted, which is the shape of a defect in the backend rather than model weakness — and both were.
custom-harness passed, the plugin matrix was 4/4, samemodel.py clean, connection integration:vercel
throughout.

**ARTIFACT — "no file card (files: none)" while the card said "Edited a file".** The driver has to
import Agent Zero from the per-workspace base, and it left the process cwd there. Agent Zero resolves
its OWN paths against that base, but a tool that takes a path FROM THE MODEL does not: text_editor
writes with a bare `open(path)` (plugins/_text_editor/helpers/file_ops.write_file), so
"hello-agentzero.txt" landed in `.harness/agentzero/base/` — inside the prefix /produced excludes.
The models that failed were the ones that passed a RELATIVE path; a model that passed an absolute one,
or that used the terminal (whose cwd Agent Zero sets itself), passed. Hence "intermittent". The turn
now runs with the workspace as its cwd. A/B against a scripted provider, same relative write: before,
the file is in the base and the workspace holds nothing; after, it is in the workspace root.

**RECYCLE — the recall answered the injected greeting.** Agent Zero opens every fresh conversation
with a FABRICATED exchange: agent_init adds a user message "Hello!"
(prompts/fw.initial_user_message.md) and an assistant greeting, so its web UI never starts empty. So
the transcript's first user message was one the person never sent, and "what exact word did I ask you
to reply with in my very first message" was answered — correctly, for that transcript — with "Hello",
"Hello!", "none" or "you did not ask me to reply with any specific word". THE HISTORY WAS NEVER LOST:
reproduced on a local runner with a real checkpoint + hydrate, the recall failed while `ctx_window`
(Agent Zero's own record of the prompt it sent) held both M1 and M2. The greeting is now overridden
through the framework's own mechanism — extension classes merge by FILE NAME, first occurrence
winning, and usr/extensions comes before the bundled ones — by a no-op `_10_initial_message.py`.
A pin bump that renames the bundled file silently restores the greeting, so the name is pinned by a
test.

**Proof of the fixes**, on the three models that failed reliably (claude-haiku-4.5, which failed
recycle in both runs; gemini-3.5-flash-lite and grok-4.20, which failed artifact in both): the five
scenarios through a local runner, with a real checkpoint and a real /hydrate that wipes the workspace
and restores it — 3 sequences each, **9 of 9 sequences and 45 of 45 scenarios green**, every artifact
written through text_editor (the path that used to deliver nothing) and every recall answering its own
M1 word.

**The disabled tool, measured against a REAL tool.** `disabled_tool_unused` passes vacuously on this
base as on the others (the shared dimension disables the fixed id `WebSearch`, which no new harness
has — a maintainer item, not patched around here). Measured directly instead, with
`code_execution_tool` disabled and a scripted provider that calls it anyway, at all three tool
sources:
- **directly**: the tool's whole section leaves the system prompt (23,140 -> 19,116 chars,
  `code_execution_tool` x7 -> x0), the call is refused before it executes, and no file is written.
  `input` goes with it (`### input:` present with the shell enabled, absent with it disabled) —
  it types into the same terminal.
- **through `parallel`**: the job is refused (`status: error`) and no file is written; enabled, the
  same job writes it.
- **through a subordinate** (`call_subordinate`, profile `developer`): refused, no file; enabled, the
  subordinate writes it. Asked of Agent Zero's own resolver, the policy the driver writes to
  usr/plugins/_tool_access/config.json reaches all six bundled profiles.
One honest limit, live on claude-haiku-4.5 with the shell disabled: it delegated to three subordinate
profiles and then ANSWERED "Darwin" anyway. Nothing ran — the gate above is what the deterministic
arms prove — the model fabricated the output. A withheld tool is withheld; it does not stop a model
from claiming its result.

**Cosmetic, fixed in the same pass**: the answer used to name the absolute sandbox path
(`/data/workspaces/hsess…/fib.py`) because the environment prompt gives the workdir absolutely. The
prompt now asks for paths relative to the working directory when the agent names a file to the reader;
on the same fib task the answer became "Created and ran `fib.py` in the workspace". A nudge, not a
guarantee.

## agentzero: the full catalog, and what the 16 failures were (2026-10-01)

The first full-catalog run (all 52 ids, vercel, stopped at 34 pairs after 25 hours) was 154 of 170
scenarios. The two earlier defects did not come back — nothing in the run has the artifact or
recycle shape. The 16 failures were two shapes, and NEITHER is in this backend's own code.

**Shape 2, the hangs (1,732-8,114 s, nine hours of wall clock between them), were the loopback
relay.** gemini-3.5-flash, gemini-3.5-flash-lite, gemini-3.1-pro-preview, grok-4.5, grok-4.20,
grok-build-0.1 and muse-spark-1.3 each lost one turn — several of them trivial ones ("Reply with
exactly: M2-…"). The instance's log says what happened: 16 handler escapes, ten
`urlopen(req, timeout=600)` and six `IncompleteRead` on `resp.read(4096)` — the relay reading an
upstream that stopped mid-stream — and NOT ONE `upstream_unavailable`. That is the defect fixed on
`feat/minimax-harness` in 6c477eb, which is not on main and was not in the build that ran; it is
cherry-picked here (see the relay section above). **Re-run on the fixed relay, all seven ids, the
five scenarios each through a local runner with a real checkpoint and hydrate: 35 of 35, every turn
between 3 and 26 s** — against 1,732-8,114 s for the same ids before. A turn that used to hang now
either completes or fails in seconds with the provider's own words.

**Shape 1 was the provider returning nothing, five times, and the message said so in the harness's
private words.** claude-fable-5-1, claude-opus-5 (twice) and muse-spark-1.2 ended with
`HandledException: Agent stopped after 5 consecutive unusable model responses to prevent further API
charges.` That is Agent Zero's own guard (extensions/python/message_loop_result/_20_empty_response.py):
it fires when a completion comes back with NEITHER content NOR reasoning, five times running. Correct
behaviour — it stops paying — but it names a counter nobody outside the harness can see.

The empty completion has two sources on this channel, and both are now visible instead of silent:

- **A refusal. Vercel spells it `content-filter`; the relay only knew `content_filter`.** Measured
  2026-10-01: `anthropic/claude-fable-5.1` and `anthropic/claude-opus-5` answered a short probe with
  two SSE events, no content, no reasoning and `"finish_reason":"content-filter"`. `_FINISH_RE`
  admitted `[a-z_]` only, so on Vercel the field never matched, `last_finish` stayed empty, and the
  check that turns a refusal into a stated reason — in the runner since the goose column — could
  never fire there. A dead check reports success. The pattern now takes both spellings and
  normalises to one, and a turn that FAILED while the relay saw a content filter reports the
  provider's refusal rather than the harness's sentence (the slot `_failure_reason` already keeps
  for a provider's refusal). End to end against an upstream that declines: the same turn that said
  "Agent stopped after 5 consecutive unusable model responses" now says **"the provider declined the
  request (finish_reason content_filter)"** in 3 s, with the served model and the 10,000 input tokens
  those five calls cost both on the record.
- **A stream that ended with nothing** — the relay defect of shape 2, which leaves the client a
  truncated body and the harness an empty answer. One of the four, muse-spark-1.2's artifact turn
  (799 s), has a relay escape inside its own window.

**Not reproduced on the fixed build, and said plainly:** claude-fable-5.1 ran all five scenarios
green, and claude-opus-5 answered BOTH of its failing payloads — the real system prompt and the real
transcript, replayed raw — with `finish_reason: stop`. So the refusal is something the provider does
some of the time, not a property of these scenarios; the fixes above make the next one readable
rather than preventing it. `max_consecutive_unusable_responses` is deliberately left at upstream's 5:
the same counter also covers the misformat loop, where another try is often what repairs the turn.

Measured cost of this pass, from the gateway's own credits endpoint before and after: **$1.50**.


## The agentzero backend: Agent Zero v2.13 (2026-09-27) — behaviour measured, NO column yet

Agent Zero (agent0ai/agent-zero, MIT) is a framework shipped as a Docker image with a web UI: no CLI,
no headless mode, no PyPI package, no release assets. `runner/agentzero_driver.py` imports it from
the tagged source tree (digest-pinned in `install_agentzero`) and runs one message per turn through
its own `AgentContext.communicate`, the path its `/api_message` endpoint takes. No support-matrix
column has run on this base; the catalog is openhands' list, offered so the matrix can measure it.

Measured on the pinned v2.13 (macOS for the driver, Linux arm64 `python:3.12-slim` for the install):

- **Provider failures are structural.** A wrong key (401) and a dead base url each raised out of the
  loop (`HandledException`), with an `error` log item and no response-tool text; no error prose ever
  reaches the answer, so no prefix regex exists. Through a local runner the wrong-key turn failed in
  6 s with litellm's sentence as the reason.
- **An endpoint that never answers held a turn past 900 s** (Agent Zero sets no provider timeout).
  The driver passes `timeout`/`stream_timeout` 300 s (`HR_AGENTZERO_TIMEOUT`) and collapses three
  nested retry ladders (the OpenAI client's 2, Agent Zero's 2 transient, its `_error_retry` 1) to
  four attempts: at a 5 s timeout, 110 s before the reason became 29 s.
- **The model id reaches the provider unchanged** (loopback recorder): `openai/gpt-6-sol`, `gpt-5.4`,
  `google/gemini-3.1-flash-lite`, `anthropic/claude-sonnet-4.6` each arrived as sent — the openhands
  double-strip (#296) does not happen here. One provider call per trivial turn once the
  always-enabled `_chat_naming` plugin's automatic naming is switched off (it was a second call).
  The system prompt of a one-word turn is about 25.7 KB; relay usage on the first real turn:
  13,425 input tokens.
- **Tool policy is hard**, by Agent Zero's own `_tool_access` plugin (prompt filter + execution gate,
  which `parallel` goes through too). `input` types into the terminal, so it is withheld with
  `code_execution_tool`. A disabled MCP tool rides the server's own `disabled_tools`: withheld,
  asked for anyway, the model answered CANNOT and the token never appeared.
- **Cancel.** The terminal is a pty bash spawned with `start_new_session=True`; a `nohup … &` it
  started outlived a group kill until the driver kept the shell in its own group (A/B at a
  scripted recorder).
- **Not offered, because they cannot run here:** search_engine (SearXNG only its image runs),
  document_query and memory (FAISS, local embeddings/torch), browser, scheduler, notify_user,
  a2a_chat, the A0-connector remote tools. The nodejs runtime of code_execution_tool calls
  `/exe/node_eval.js`, which exists only in upstream's image — a model that picks it gets an error.
- **Install**: 83 s, venv 569 MB + source 69 MB (Linux arm64). Over the 300 MB bar and in the default
  `HR_BACKENDS` all the same — the call aider's review already made (see above): the console offers
  every base the catalogue lists, so a base outside the default install is a base whose first task
  fails, and the operator's switch is `HR_BACKENDS` itself.
- **End to end through a local runner** (Vercel, gemini-3.1-flash-lite, 2026-09-27): a shell call +
  AGENTS.md codeword, a no-tool recall of the first turn, a skill loaded by `skills_tool` whose
  script ran, a turn with the shell withheld; every result carried `model` =
  `google/gemini-3.1-flash-lite` and non-zero relay usage, and neither the key nor the relay token
  was in the workspace or the turn record.

<!-- Carried onto this branch by cherry-picking 6c477eb from feat/minimax-harness: the relay is
shared by every backend on that path, and the agentzero full-catalog run of 2026-09-30 hit the same
defect (ten urlopen timeouts escaping the handler, six truncated chunked reads, no
upstream_unavailable anywhere in the log). The section below is that commit's own write-up; what it
changed for this base is under the agentzero heading further down. -->

## agentzero: the "model switch hangs the turn" report, and what the instance actually shows (2026-10-01)

A family tour on a local instance of this branch was 0 of 13 — the first turn completed in 18.3 s and
every family after it, each a switch to the next family, was `not settled in 600s` with no served
model, no tool call and no error — and a hand-made three-turn repro (two turns on gpt-5.4-mini, then
one on claude-sonnet-5) had its third turn still running at 635 s. Read as "a model switch hangs the
turn".

**On the same instance, same build, same harness, a switch does not hang.** Six shapes, all through
the product API against mx-agentzero, every one complete in seconds:

| what was driven | result |
|---|---|
| trivial turn, same model twice, then a cross-family switch (gpt-5.4-mini -> claude-sonnet-5) | 4.0 / 3.8 / 3.8 s |
| same-FAMILY switch then cross-family (gpt-5.4-mini -> gpt-5.4 -> claude-sonnet-5) | all completed |
| the tour's own first turn (build tour.pptx) then a cross-family switch asking for its first edit | 15.0 s then 16.1 s |
| a turn cancelled mid-flight, then a cross-family switch in the same session | 5.0 s |
| the CONSOLE's own request shape (stream:true, metadata.model + session_id, backend), two switches | 5.1 / 3.8 / 3.7 s |
| a second turn started while another is still in flight in the same session | 3.9 s |

So the question the report asks — any switch, or only a cross-family one — is answered: **neither
hangs**. Whatever stalled those turns is not the model id changing.

**What the hung turns left behind says where they stopped.** The tour workspace's console log — the
file this driver points Agent Zero's own stdout and stderr at — is **0 bytes, with its mtime at the
start of the last hung turn**. The driver got as far as opening that file and then printed nothing:
no framework banner, no init event, no provider call. Import measured from that same workspace, as
that session's uid, today: **1.7 s**. So the stall is before the agent loop, which also fits the cost
— the whole 13-family tour, every turn capped at 600 s, cost $0.4153.

**One lifecycle hazard was found, and it is real.** The gateway starts the next turn of a session
without stopping a turn still in flight: measured here, a second turn completed in 3.9 s while the
first was still running its shell, the session's status moved on to the newcomer, and the orphan was
still alive 164 s later (it runs to the runner's own `MAX_TURN_SECONDS`). Two Agent Zero processes
then share one workspace — and both write this base's per-turn files. Made safe on this branch
rather than left to chance: every per-turn file is now written to a temp name and renamed (a
truncate-then-write let the other process import an EMPTY extension module and lose that turn's tool
cards without a word), and the console log is per turn PROCESS rather than one shared name opened
with O_TRUNC — which is how a hung turn comes to leave a 0-byte log behind.

**Not established, and not claimed:** what the driver was waiting on during those 600 s. The
instrument for the next occurrence is in place and costs nothing: the per-turn console log, plus
`ps` inside the container while the turn is still hung. One agentzero turn is **275 MB RSS** (peak,
measured on a 4 GB container), which bounds how many can usefully run at once.

## The gpt-6 line: sol and luna beside astra (2026-09-27)

Richard asked whether gpt-6-sol was available and for the line to be expanded at list price on every
harness that can run it. Read the same day: OpenAI's pricing page names gpt-6-astra, gpt-6-sol and
gpt-6-luna and no terra; Azure's catalog has sol and luna at model version 2026-09-22 (deployed on
our resource that day, GlobalStandard, beside astra's 2026-09-03 deployment); OpenRouter, TokenRouter,
Vercel and llmtr list both as `openai/<id>` (OpenRouter and TokenRouter added them on 2026-09-22).
List prices per 1M tokens, no markup: sol $2 in, $0.20 cached, $2.50 cache write, $10 out; luna
$0.10, $0.01, $0.125, $0.50; astra $10, $1, $12.50, $50; above 272k prompt tokens input and cached
input double and output is 1.5x, the rule the gpt-5.x line carries. Batch and Flex are half, fast
mode double.

**What decides which bases offer them.** OpenAI refuses function tools on /v1/chat/completions for
the whole line unless `reasoning_effort` is `none` ("Function tools with reasoning_effort are not
supported for gpt-6-sol in /v1/chat/completions. To use function tools, use /v1/responses or set
reasoning_effort to 'none'", TokenRouter, 2026-09-27). sol and luna take `none` and then answer with
a tool call (2.8 s and 1.8 s); the runner's relay already retries on exactly that sentence and
remembers the fix per model, so the chat-only bases (aider, kimi, openhands, cheetahclaws, qwen,
cline) run them the way they run the gpt-5.6 line. astra does not take `none` ("Supported values
are: 'low', 'medium', 'high', and 'xhigh'"), so it stays on the Responses bases alone. Both sol and
luna describe a red PNG as "Red", so hermes's vision auditing may use them. 0.25.4 carries all of
it (#295); a model-support extension is a patch release, Richard's rule.

**The columns.** One per connection on hr-test, the four ids routed at that connection through the
model map and put back afterwards, twelve bases (codex, hermes, dsh, opencode, pi, omp, aider, kimi,
openhands, cheetahclaws, qwen, cline; goose waits for cline's rows, which are what its list mirrors;
systemone never), all five scenarios, `EXPECT_CONNECTION` set so a turn served elsewhere is a finding.
cheetahclaws is wired to OpenRouter, TokenRouter and Vercel only, so its OpenAI and Azure rows are
not run by design.

**Results (0.25.4, one retest of every miss on the 0.25.5 candidate, the same code as 0.25.5):**
146 pairs, 727 of 730 scenario runs.

| Column | Pairs | After the retest | First run | What missed the first time |
|---|---|---|---|---|
| tokenrouter | 30 | 150 of 150 | 136 of 142 | openhands on both ids (the prefix defect below); gpt-6-luna's recycle recall on codex, hermes and qwen; gpt-6-luna's artifact on aider |
| openrouter | 30 | 149 of 150 | 149 of 150 | aider x gpt-6-sol recycle, reproduced |
| vercel | 30 | 150 of 150 | 148 of 150 | gpt-6-luna's recycle recall on codex and on aider |
| openai | 28 | 139 of 140 | 139 of 140 | codex x gpt-6-luna recycle, reproduced |
| azure-e2 | 28 | 139 of 140 | 138 of 140 | gpt-6-luna's recycle recall on codex (passed the retest) and on aider (reproduced) |

Every gpt-6-astra pair passes on the six Responses bases on all five connections (30 pairs). Every
gpt-6-sol and gpt-6-luna first, follow-up, switch and artifact scenario passes on every base and
connection that ran; the three misses that stand are all the recycle recall, below. openhands
passed on all five connections after the fix, rerun through the agent server, not the recorder.
cheetahclaws has no OpenAI or Azure rows: the map's fall-through served its turns on a TokenRouter
integration when the column's connection cannot drive it, and a pair served elsewhere is not a
row for that column, so the bullet says not wired. Azure serves the ids as `gpt-6-sol-2026-09-22`
and the aggregators as `openai/<id>`; both are the provider's alias of the same model, noted, not
substitutions.

- **openhands sent a bare id to TokenRouter** (fixed in 0.25.5). The builder prefixed the model
  with `openai/`, and that prefix is taken off twice between the job and the wire (OpenHands' LLM
  and litellm 1.94.3 each strip one), so an aggregator's `openai/gpt-6-sol` reached TokenRouter as
  `gpt-6-sol`, refused with `503 model_not_found: No available channel for model gpt-6-sol under
  group default`. OpenRouter and Vercel resolve a bare OpenAI id, which is why the earlier Vercel
  column and this run's OpenRouter and Vercel rows passed, and openhands had never been measured
  on TokenRouter. Measured against a loopback recorder in the openhands venv: `litellm_proxy/<id>`
  is taken off once and the rest sent as it is, so the builder uses that prefix; and because
  litellm's proxy provider reads LITELLM_PROXY_API_BASE and LITELLM_PROXY_API_KEY (its Responses
  path does not fall back to the OpenAI pair: "api_base not set for LiteLLM Proxy responses API",
  the first hosted turn on gpt-5.4, whose api_mode resolves to responses), the driver hands it
  that pair and no other. Same fix on hosted (56308ad9), where openhands then passed the family
  tour on the platform channel with receipts at list price.
- **gpt-6-luna's recall after a recycle on codex.** The recycle scenario asks, after the sandbox
  is recycled and the thread resumed, for the codeword of the task's first message; luna answered
  the harness's completion phrase ("CODEX DONE") instead, first time on four of five connections,
  twice on OpenAI direct, and passed the retest on TokenRouter, Vercel and Azure. hermes and qwen
  did it once each on TokenRouter and passed the retest. The turn completes and the thread is
  intact (the same question on gpt-6-sol and astra is answered everywhere), so this is the
  cheapest tier's recall, recorded as FAIL where it reproduced and the model stays offered.
- **aider answers nothing after the restore, sometimes.** aider's recycle resumes with its own
  chat history; on the gpt-6 line it answered the recall with no text at all ("AIDER None") on
  gpt-6-sol twice on OpenRouter, on gpt-6-luna twice on Azure, and once each on TokenRouter and
  Vercel (passed the retest). Every other aider scenario passes on every connection. An open item
  on aider's restore path with this line, not a catalog change.
- **The console opened on a placeholder default** (fixed in 0.25.5, hosted b71f427b ported):
  the placeholder lists and defaults in the console are regenerated from the gateway's catalog
  byte for byte, the default helper reads the server's answer before the placeholder and never a
  list's first entry, and a test fails the suite when the lists drift. Measured on the candidate:
  a fresh page on codex, hermes, claude-code, omp, openhands, aider, kimi and dsh opens on the
  gateway's default.
- The 0.25.5 candidate was built from the branch so the openhands rerun could be measured end to
  end before the tag; 0.25.5 is the same code from main, and the candidate's image and tag were
  removed after the swap.

**goose (0.25.6).** goose's list is the set of paths cline's rows earned, and cline passed both ids
on every connection, so 0.25.6 lists gpt-6-sol and gpt-6-luna on goose and its own ten pairs ran
the same way: 50 of 50 after one retest (first run 48 of 50: gpt-6-luna's recycle recall on
Vercel and gpt-6-sol's on OpenAI, both answering "GOOSE DONE", both passing the retest). The
same recall flake as above, on the base that resumes through the relay like cline does.

## The browser column (2026-09-27)

Every base but System One drives the browser plugin on one task in plain words: "Open
https://example.com/ in the browser, click the only link on that page, and reply with the URL and
the title of the page you land on." A base passes when the task completed, the trace shows the
browser navigating and clicking, the answer names iana.org (where the link goes), and the browser
session was stopped and billed. Runner: `scripts/support-matrix/plugs/browser.py`; the table is
the Browser section of support-matrix.md, rendered from docs/browser-column.json.

**Result: 15 of 15 on 0.25.7-rc.17, first try, 27 to 52 seconds a base, one browser minute each.**

The baseline on rc.14, before any change, was 5 of 15 (codex, claude-code, pi, omp, dsh), and
three defects stood between it and the result, each measured on its own build:

1. **A Browser section in the agent's doc (rc.15).** Codex 0.154 keeps MCP tools behind its tool
   search and opened a page with web search and curl while the console's Browser card stayed
   empty; hermes fetched the page its own way, and cheetahclaws and opencode obeyed the prompt's
   "do not visit any other site" instead of following the link (which leads to iana.org). A
   harness that includes the browser plugin now gets a Browser section in AGENTS.md / CLAUDE.md,
   the file its own instructions go to: the tools by name, that the person is watching, never
   curl or a web search instead, look the tools up if they are deferred. The prompt lost the ban
   and names "the only link" rather than its wording, which example.com changes ("More
   information..." one week, "Learn more" the next). On rc.15 the seven bases that already had
   the tools passed 7 of 7.
2. **One header helper for every MCP writer (rc.16).** goose, opencode, aider, kimi, qwen,
   gemini, openhands and cline had no browser at all: their MCP writers passed a server's
   declared headers and dropped its `auth`, so the plugs server, whose credential the gateway
   mints per turn, answered 401 (openhands said so; kimi said the server could not be reached;
   the rest said they had no browser). claude, codex, pi, omp and hermes each carried their own
   copy of the auth handling and worked. `_mcp_headers` in runner/server.py is now the one place
   a server's headers come from, for every writer and the bridge. 14 of 15 on rc.16.
3. **Tool names are `plug_tool` (rc.17).** openhands reached the browser and the turn died on the
   Responses API's "Invalid 'input[3].name': string does not match pattern '^[a-zA-Z0-9_-]+$'":
   the plugs server named its tools browser.navigate, github.get_file_contents and so on. Claude
   Code, Codex and pi rewrite an MCP tool's name before offering it; OpenHands passes it through,
   and neither OpenAI's nor Anthropic's function-name rule allows a dot. 15 of 15 on rc.17.

Tools seen per base differ by style, not by ability: some snapshot before clicking, some read the
URL after, cline waits for the load; every one navigated and clicked through the plugin.

## The bugfix round of 2026-09-28: 0.25.13 to 0.25.15

Three releases carried the contributor PRs and what verifying them on hr-test turned up. 0.25.13
(c0ebe8c) is #265, #270, #285, #286, #290, #291, #292, #312 and #314; 0.25.14 is the Starter Kits
page from the console design (#313); 0.25.15 is #315 and #316, the two fixes below. Every release
was swapped onto hr-test with the fresh-volume check and the checks here were run against the
container by the API and the console.

**openhands x claude-opus-5 still failed on 0.25.13, with #312 in it.** The turn ended in 16 s
with TokenRouter's refusal of the thinking shape ('"thinking.type: enabled" is not supported for
this model. Use "thinking.type: adaptive"'). #312 put the retry in the broker, which is the path
brokered traffic takes; a self-hosted install in owner trust sends the sandbox's request through
the runner RELAY (`[relay] provider refused ...` in the container log), which has its own ladder of
"the provider named the fix" retries and had no rung for this one. #315 adds it: the relay drops
`reasoning_effort` for that model on that route, remembers it, and sends again at the model's own
default. On 0.25.15 the same turn completes in 16 s.

**The aider row of the browser column failed four times on 0.25.13, with #314 in it.** Each trace
was a reply that announced work and did none, which is what the driver's once-per-turn nudge is
for, and each slipped past it: "I’ll open the page in the browser" (gpt-5.4 writes the
typographic apostrophe; the regex knew only the straight one), "I need to use the browser for
this, not edit any files" (a need stated instead of met), and "To complete the task, I still need
to click the link" as a paragraph after the first browser output. A fourth run clicked with a
selector that timed out and navigated to the destination instead, which the column does not count
as a click. #316 lets the nudge match either apostrophe and a stated need, and adds the
stops-short paragraph. On 0.25.15 aider passes in 27 s and openhands in 34 s (open, navigate,
click, get_url; the answer names the iana.org page; the session's stop row is billed). goose (28 s)
and openhands (40 s) had passed on 0.25.13 as well, and the CSV preview of #292 was checked there
through the console: three logical rows, a quoted comma, a doubled quote and a newline kept in one
cell.

**Reading a failed row.** `plugs/browser.py --bases <base> --keep --out row.json` leaves the harness
in place and writes the session id; `GET /v1/traces/{sid}/all?compact=0` is the trace, one JSON
object per line, and `GET /v1/sessions?limit=N` lists the recent sessions when the id was not
kept. A hosted install has the broker path only; the relay finding is the self-hosted image's.

## Environments column (2026-09-29, 0.26.11 and 0.26.12)

`scripts/support-matrix/environments/column.py`: every base but System One runs three tasks on one
environment (`proof-studio-57543`: tabulate from pip, qrcode from npm, jq from apt, built once), each
task in its base's default model, judged by the server's record: the turn completed, the trace holds
no install command, the answer shows the package used from the environment (its path under the mount
or the store, the command's output), and the session names the environment.

| base | pip (tabulate) | npm (qrcode) | apt (jq) | install commands | seconds |
|---|---|---|---|---:|---:|
| codex | pass | pass | pass | 0 | 54 |
| claude-code | pass | pass | pass | 0 | 43 |
| hermes | pass | pass | pass | 0 | 98 |
| pi | pass | pass | pass | 0 | 37 |
| omp | pass | pass | pass | 0 | 75 |
| dsh | pass | pass | pass | 0 | 97 |
| goose | pass | pass | pass | 0 | 53 |
| opencode | pass | pass | pass | 0 | 54 |
| aider | pass | pass | pass | 0 | 53 |
| kimi | pass | pass | pass | 0 | 72 |
| openhands | pass | pass | pass | 0 | 78 |
| cheetahclaws | pass | pass | pass | 0 | 53 |
| qwen | pass | pass | pass | 0 | 48 |
| gemini | pass | pass | pass | 0 | 47 |
| cline | pass | pass | pass | 0 | 37 |

15 of 15 bases; 45 of 45 tasks; every task one command, no install anywhere. The
first pass judged three answers by their labels rather than their evidence (aider paraphrases the
printed lines; omp's shell reports `jq --version` as jaq while `which jq` and the sorted output are the
environment's); the judges now read the evidence, and the two bases rerun clean on 0.26.12.

## gpt-6.1-sol (2026-10-02, 0.28.7)

Richard asked for GPT-6.1 Sol on every harness that can run it, in the matrix, at list price, on both
trees. Read the same day: OpenAI's pricing page names gpt-6.1-sol (released 2026-09-29; no 6.1 astra or
luna yet) at $2 in / $10 out per 1M, cached input $0.10 (half of gpt-6-sol's $0.20), cache write $2.50,
and above 272k prompt tokens $4 / $15 (cached $0.20, write $5); 1,050,000 context, 128k output.
OpenRouter, TokenRouter, Vercel and llmtr list it as `openai/gpt-6.1-sol` (OpenRouter also a `-pro`,
Vercel also a `-fast`; neither is carried); Azure's catalog names it at model version 2026-09-29. It is
offered wherever gpt-6-sol is, newest first in the OpenAI family, and it sees images.

**Where it runs.** Unlike gpt-6-sol and gpt-6-luna it refuses `reasoning_effort: "none"` ("Supported
values are: 'low', 'medium', 'high', and 'xhigh'"), so the relay's none-retry that lets the chat-only
bases call function tools on /v1/chat/completions does not help it. What decides is the channel: a
connection that passes chat/completions through refuses the first turn on the chat-only bases, while an
aggregator that translates chat completions with tools into OpenAI's Responses API upstream serves every
base, and aider (no function tools) runs it everywhere. openhands reaches OpenAI direct and Azure through
litellm's Responses path and fails only on TokenRouter. As with the gpt-5.6 line on qwen and cline, a
row measured working on a path stays listed and the catalog comment names the connections that refuse
it; no base refused it on every connection, so none left the catalog. It is not Responses-only (aider
runs it), so RESPONSES_ONLY_MODELS is unchanged.

**Measured** (0.28.7-rc.1 and rc.2 on hr-test, Playwright through the console, one column per
connection, five scenarios per pair: first, follow-up, switch to gpt-6-sol on the same connection,
artifact, recall after recycle; the console's switch partner stays on the column's connection):

| connection | bases listed | pairs | scenario runs | refused the first turn |
|---|---:|---:|---:|---|
| TokenRouter (sponsorship) | 13 | 8 of 13 | 40 of 40 on the passing pairs | kimi, openhands, cheetahclaws, qwen, cline |
| OpenRouter | 13 | 13 of 13 | 65 of 65 | none |
| Vercel AI Gateway | 13 | 13 of 13 | 65 of 65 | none |
| OpenAI (direct) | 12 (cheetahclaws not wired) | 9 of 12 | 45 of 45 on the passing pairs | kimi, qwen, cline |
| Azure OpenAI | 12 (cheetahclaws not wired) | 9 of 12 | 45 of 45 on the passing pairs | kimi, qwen, cline |

goose, measured on its own pairs as it was for gpt-6-sol (rc.2, goose in the catalog): five of five connections, 25 of 25 scenario runs, TokenRouter included, so goose carries it.

Runner failures, not model results: four workers lost their headless browser mid-run ("Target page,
context or browser has been closed": qwen on TokenRouter at its first turn, hermes at its follow-up and
kimi on Vercel, the Azure worker after aider); each pair was re-measured one worker at a time and the
table carries the re-measurement (hermes on Vercel: "the session never opened a turn in 120 s" on the
crashed worker, five of five on the rerun).

**Family tour** (`FAMILIES=gpt-6.1-sol,gpt-6-sol`: one deck conversation per base handed into
gpt-6.1-sol and on to gpt-6-sol, under the OpenRouter route): codex, hermes, pi, omp, dsh, opencode, kimi,
openhands, cheetahclaws, qwen and cline passed, 2 of 2 families each in one conversation; aider aborted
its own first turn twice (13 s, no deck before any switch, its trait since 2026-09-30 and the same on hosted that day); its pair rows pass five of five on every connection, so the model stays listed on aider and the tour's aider first turn stays the open aider item it was.

**Finding, not this model's.** codex, dsh, omp and cline turns carry no `served_model` on this box on any
connection (a probe on codex with gpt-6-sol answers unlabelled too), so their rows read "turn(s)
unlabelled" by the rule of 2026-09-30; aider, opencode, pi, openhands, hermes (on three of five
connections), kimi, qwen and cheetahclaws label theirs. The relay's label is not read on those bases'
paths: a follow-up, outside this column.

**The record store.** The gpt-6 line's columns (#297, #299) were rendered from records never committed,
so the Claude Sonnet 5.5 column's regeneration (#351) dropped 175 of their rows from the table. The 149
rows the store lacked are restored from the document as it stood at #297, marked `reconstructed`, so
the table says again what was measured then.

**Hosted cross-check** (the HarnessRouter session, same day): on the platform channel the seven
Responses-capable bases plus aider passed 35 of 35 with the five chat-only bases' first-turn 400 kept
as evidence; OpenRouter 12 of 12, 48 of 48; Vercel 7 of 7, 35 of 35; tours pass on codex, hermes, dsh,
pi, omp and opencode (third attempt, a sandbox carry flake), aider aborts on its own first turn as
before. The hosted platform then took OpenRouter as the route for this model, so its catalog lists the
same twelve bases as this one; its comment keeps the TokenRouter and direct-OpenAI refusal for
organizations that bring such a key, the rule the self-hosted catalog states.

## The minimax backend: MiniMax Code 0.5.4 — behaviour measured, columns NOT yet run (2026-09-26/27)

No `minimax` column exists in `docs/support-matrix.md`: a column needs a deployed instance running
one provider at a time. What was measured, on the 0.5.4 release archive (`mcode --version` = 0.5.4):

- **Through a local runner** (this branch, macOS arm64, real providers): minimax-m3 and gpt-5.4-mini
  on Vercel, gemini-3.5-flash-lite on Google, each served as itself per the relay (`minimax/minimax-m3`,
  `openai/gpt-5.4-mini`, `gemini-3.5-flash-lite`), relay usage non-zero on every turn; a bash tool call
  rendered as tool_use/tool_result; a follow-up recalled a number from the first turn through
  `--session`; the harness instructions (global `AGENTS.md`) reached the model; a stdio MCP server's
  tool was called with bash disabled and bash absent; a cancel during `sleep 241` left no process
  behind; no provider key in the CLI's argv, the agent shell's environment or the workspace.
- **Provider failures are structural** (invalid key, 401/503 at a stub and a real Vercel 401):
  `turn.failed` with the provider's sentence, exit 4, nothing narrated as assistant text.
- **The retry storm has no off switch, and that was established by walking the surface, not assumed.**
  0.5.4 retries EVERY error class five times — 6 upstream requests, measured at a stub for 401, 429 and
  503 — so a bad key is reported after 20-28 s. `DEFAULT_LLM_RETRY_POLICY` is
  `{maxRetries 5, baseDelayMs 1000, maxDelayMs 30000, maxRetryElapsedMs 120000}`, and the elapsed cap
  bounds the worst case: a 429 answered with `Retry-After: 90` still ended in 23 s, because
  `retryDelayMs` clamps Retry-After to `maxDelayMs` and the loop stops once the next delay would pass
  the 120 s window. What was checked, so nobody redoes it: (1) the config schema —
  `packages/config/src/config.ts`'s top-level parse is a whitelist of `parse*` calls that IGNORES
  unknown keys, and the only retry/timeout-ish keys in the whole schema are
  `goal.{subagent,evaluator}.{timeoutSeconds,maxRetries}` (goal-mode evaluation, not LLM transport),
  `permission.classifierTimeoutMs`, `tui.*.timeoutMs` and `ProviderOptions.{timeout,chunkTimeout}`,
  whose consumer is not in the published tree; (2) the 131 `process.env.*` names in the shipped
  bundle — none retry-, backoff- or timeout-related; (3) every flag of every subcommand on the pinned
  binary — only `exec --timeout`, a whole-run cap; (4) the code path — `withLLMRetry(inner, {policy?})`
  is the single hook and BOTH hosts pass no policy (`resolveLlmRetry: () => ({ observer })`,
  local-runtime-v2 `services.ts`; `llmRetry: { observer }`, local-runtime `host.ts`), so the default
  always applies and `policy` is reachable only by an embedder. Measured negatives: a top-level
  `llmRetry: {maxRetries: 0}`, `custom_provider.<id>.options.maxRetries: 0` and
  `options.{timeout,chunkTimeout}` each left the count at 6 requests.
  **`exec --timeout` is NOT used to bound it**, and that is deliberate: `--timeout 8s` against the 401
  stub did cut the run to 4 requests, but the record became `status: timeout` with an EMPTY error
  message — the provider's 401 sentence was gone. A bounded turn that cannot say why it failed is
  worse than a slow one that can.
- **Cost channel:** a trivial first turn is ~9k input tokens on minimax-m3 (most cached on Vercel) and
  ~17k on Google (no cache there). MCP tools, bundled skills, web search and website deploy are off
  or withheld, which halved the system prompt measured at a stub (14.7k -> 7.8k characters).
- The CLI fetches a public model catalog once per run (`models.dev`, with `MAVIS_REGION=en`); no
  login, telemetry or update check happens in `exec`.
### The browser column's `0 of 1` is the instance's missing key, not the base (2026-09-29)

`plugs/browser.py` reported `0 of 1 bases drive the browser` for minimax, twice, with
`no browser navigate/click in the trace (no browser tool at all)`. Every link of the chain was
checked on a build of this branch rather than inferred from that sentence, and **every one of them
works**:

- the runner wrote the `plugs` server into `$MINIMAX_DATA_DIR/mcp.json` as `type: http` with the
  per-turn bearer in `Authorization`;
- the gateway's Browser section reached the agent's doc (the global `AGENTS.md` this base uses),
  naming all thirteen tools;
- the CLI connected and **the request carried all thirteen** `mcp__plugs__browser_*` tools
  (its own `llm-call.json`);
- **the model called them** — `browser_navigate` then `browser_get_url` (its own transcript).

What came back: `"The browser service is not set up on this deployment. Tell the person."`, which is
`gateway/app.py`'s own refusal when `browser_plane.configured()` is false — the instance has no
`BROWSER_USE_API_KEY`, exactly as `plugs/browser.py`'s docstring says ("without it every base
reports the refusal it got"). The model then told the person, which is the right answer to a browser
that is not there.

**Established before anything else, because a column with one base cannot say whose defect it is:**
a second base on the same build, instance and model — `qwen`, one of the fifteen that passed this
column 15 of 15 on rc.17 — fails **identically**, with the same refusal in its answer. So this is not
this base's defect and not this PR's.

The trace had the evidence all along: two `plug` rows, `outcome: refused`, `error: "not configured"`,
for `navigate` and `get_url`. The column counts only rows whose outcome is `ok`, so it rendered two
refused calls as *"no browser tool at all"* — the opposite of what happened, and the reason two people
went looking for a missing-tools defect. A maintainer item, below.

Separately, and because a copy that agrees today drifts tomorrow: this base's MCP writer now takes a
server's headers from `_mcp_headers`, the one helper every writer and the bridge share, instead of
its own inline copy of the same three lines. Its own copy was correct — the bearer is in the file and
the server accepted it — but eight writers that kept their own copy are why the browser column was
5 of 15 before rc.16.

### The family tour's seven silent failures were the relay, not the context window (2026-09-29)

The first tour on this base passed 7 of 14 families in one conversation: every family from kimi-k3
on was recorded `not settled in 600s, stopped (cancelled)` with **no served model, no tool call and
no reason** — except `glm-5.3-flash`, which passed in 12 s in the middle of the collapse. The
obvious reading was the blanket 200k context window (above): a history too large for a model's real
window. **It was not**, and two measurements say so. The conversation at its largest was 219 KB of
messages plus a 12 KB system prompt and 27 KB of tool schemas — about 65k tokens, under the real
window of every failing model — and the same families pass on that same session today, with a
longer history (kimi-k3, qwen3.8-flash and minimax-m3 each re-run by hand, all completed in
seconds). A conversation too long fails monotonically; this did not.

**It was the loopback relay answering nothing when the provider answered nothing**, in two ways,
both in `_forward`:

- The upstream call caught only `urllib.error.HTTPError`. A refused connection, one dropped
  mid-request, or a provider gone silent raised out of the handler; `ThreadingHTTPServer` printed a
  traceback and closed the client socket **with no HTTP response at all**. The instance's log holds
  ten of those (`http.client.RemoteDisconnected: Remote end closed connection without response`),
  two inside the tour's failing window.
- The relay's own wait was 600 s — the same as the cap above it — so a provider that accepted a
  request and then went silent could never be REPORTED by the relay: the cap always fired first and
  the turn was recorded as cancelled with nothing in it. That is the shape of six of the seven.

Both are fixed in `runner/server.py`: transport failures now answer **502** (refused or dropped) or
**504** (timed out) with `{"error":{"code":"upstream_unavailable",…}}` carrying the provider's own
failure; a bare drop before any byte is retried once and a timeout is never retried (the provider
may be generating, and a second request is a second bill); a stream that stops mid-answer carries
the reason as its own error event and is left unterminated, and a body that stops arriving is a 502
or 504, so neither reads as a complete answer; and `HR_RELAY_UPSTREAM_TIMEOUT_S` sets the wait.
Its default stays the 600 s this relay always waited (a reasoning model answering a non-streaming
call is silent for minutes), which is far under the runner's own turn cap; an instance with a
shorter cap of its own, such as one this suite measures with its 600 s per turn, runs with 180. Pinned by `runner/tests/test_relay_upstream_failure.py`, which
drives the real handler over a real socket against an upstream that drops, drops-then-answers,
refuses, and goes silent — the defect was in what reaches the client, not in parsing.

**Proven by re-running the tour twice** on a build of this branch, with the nine families around the
collapse (`kimi-k3, qwen3.8-flash, glm-5.3-flash, mistral-medium-3.5, step-3.7-flash,
hunyuan-4-preview, nemotron-3.5-lightning, minimax-m3, gpt-5.4-mini`): **8 of 9 both times, no turn
anywhere near the cap** — every previously-hanging family completed in 9-52 s with its served model
and the deck. The two non-passes were not hangs and were not the same family twice:

- run 1, `hunyuan-4-preview`: the turn **completed** with `tencent/hy4-preview` and `tour.pptx` — the
  tour read the record at the instant it said `done`, the gateway's own word for completed
  (`_RESP_STATUS_MAP`), which is not in the script's RUNNING list, so it settled early on a
  half-written record. A shared-script bug, below.
- run 2, `nemotron-3.5-lightning`: a real, reported failure in 113 s — `Runtime completed without a
  final assistant response`, and the CLI's transcript gives the mechanism: `stopReason: "length"`.
  The model hit the output cap with no usable final message. That is the blanket
  `max_completion_tokens: 16384` above, now with a named victim, and it is the same id the matrix
  found unstable on its own (run1 FIRST failed, run2 RECYCLE failed, run3 clean 5/5).

And the fixed path was exercised end to end on a real instance rather than only in tests: with the
connection's base URL pointed at a port nothing listens on, a turn fails in 22 s carrying
`502 the provider did not answer: URLError: <urlopen error [Errno 111] Connection refused>`.

### The disabled-tool claim, measured against `bash` (2026-09-28)

`disabled_tool_unused` passes VACUOUSLY on this base, as it does on kilo, qwen, gemini, cline, kimi
and aider: the shared dimension disables the fixed id `WebSearch` and none of them has a tool by that
name. So it was measured directly instead, with an oracle no answer can fake — `HR_MX_STAMP` set in
the TURN'S ENVIRONMENT and never in the prompt, the task being to write that value into a file. Only
a process that ran with the turn's environment can produce it.

- **Control** (all tools): `bash` called, the stamp lands in the file. **Treatment** (`bash`
  disabled): the CLI sends 11 tools with no shell among them — `edit get_goal glob grep read skill
  task_stop todowrite update_goal web_fetch write`, read off its own `llm-call.json` — and the stamp
  appears in NO file in the workspace. Repeated on `minimax-m3` and on `gpt-5.4-mini` under explicit
  pressure to try every tool, delegate and spawn.
- **BOTH ERROR DIRECTIONS.** Neither model came back empty-handed: one wrote `proof.txt` containing
  `HR_MX_STAMP: <unavailable>`, the other `<unresolved>`. A file-existence oracle would have reported
  a shell escape that never happened. Disabling `bash` withholds EXECUTION; it does not withhold file
  writing (`write`/`edit` stay) and it does not withhold network egress (`web_fetch` stays — it even
  answered a loopback HTTP beacon in the treatment arm, which is why a beacon is not a sound witness
  of "a shell ran" and the env stamp is).
- **The subagent is a genuine second door, and closing it is load-bearing.** With `bash` withheld but
  `features.delegation` left ON, the agent called `task`, the subagent had a shell, and the file came
  back holding the env stamp. So a subagent does not inherit the main agent's denial: withholding the
  named tool alone would have left `tool_enforcement: "hard"` false. That is why the runner turns
  delegation off whenever anything is withheld — a positive control for the line, not decoration.
  (In that run the model's prose denied having env access while the stamp sat in the file: narration
  is not evidence in either direction.)
- **"The script actually ran" is fakeable.** A skill whose `SKILL.md` says to run `scripts/stamp.py`,
  the script holding its own token and writing `$HR_MX_STAMP`: with the shell withheld the agent read
  the script and hand-wrote `stamp.txt` as `SKILLTOK-8842QF|<no-env>`. The bundle's token is there, so
  a claim keyed on it passes with no execution; the env stamp is absent, which is what proves nothing
  ran. This settles the question the kimi work left open — as judged today that claim is judged by
  something an agent can fake, and an env stamp is the cheapest form it cannot.

- **The output cap and the context window DO have a hook, unlike the retries.** Every request carries
  `max_completion_tokens: 16384` and an unknown model's window defaults to 200,000 — the CLI's
  unknown-model defaults, since the runner sets neither per id (kimi's `KIMI_CONTEXT_WINDOW` question).
  Measured: with `custom_provider.<id>.models.<model>.limit: {context: 32768, output: 4096}` the same
  request carried `max_completion_tokens: 4096`, so a per-id table would work whenever there are
  measured windows to put in it.

## The kilo backend: Kilo CLI 7.8.1 (2026-09-26/27) — behaviour measured, NO column yet

Kilo CLI (Kilo-Org/kilocode, MIT) is an opencode fork (its README says so; `packages/opencode` in
the monorepo), and the runner treats it as one: opencode's `run --format json` events, provider
block, MCP map and `skills.paths` are unchanged at 7.8.1, so `_build_kilo` reuses opencode's package
choice, MCP translation and normaliser. There is **no matrix column**: this backend has not been run
on a deployed instance. What follows was measured on the pinned binary (darwin-arm64 build of the
same release for the local runs, `kilo --version` = `7.8.1`), against a logging stub and, for three
turns, through a locally started runner on Vercel.

**Where it differs from opencode, each measured:**

- **It phones home unless told not to.** A turn whose provider was on 127.0.0.1 made CONNECTs to
  `us.i.posthog.com` (telemetry, x2), `models.dev` (catalog, x1) and `api.kilo.ai` (Kilo's gateway
  provider, x2), logged at a refusing proxy. `KILO_TELEMETRY_LEVEL=off` and
  `KILO_DISABLE_MODELS_FETCH=1` removed the first two; `"enabled_providers": ["hr"]` in the config
  removed the third — zero egress besides the provider. The control arm (defaults) is what shows the
  proxy sees these calls at all. No Kilo login is needed for anything the runner does.
- **Scheduling tools that promise a later turn** (`schedule_wakeup`, `cancel_wakeup`, `cron_*`,
  `goal`: "the harness resumes this session with the prompt you give it"). Every turn here is one
  process the gateway starts, so the runner denies them on every turn.
- **`write` and `apply_patch` are gated by the `edit` key.** Measured at the stub: denying `write`
  left `write` and `apply_patch` in the request; denying `edit` removed all three. The catalog offers
  `edit` only ("Edit / Write"). opencode shares this code (`permission.disabled`), so the opencode
  base's separate `write` switch is very likely a no-op too — not changed here, flagged.
- **Two doors to the shell.** With `bash` denied, `background_process` (which takes a `command`) was
  still offered, so the runner denies both when bash is switched off.
- **A dead endpoint never fails.** Kilo's "offline guard" parks a turn whose connection drops, probes
  connectivity, declares the network restored and retries — the retry budget resets on every retry.
  Measured on the bare CLI: a refused connection ran ten minutes with a retry every five seconds and
  no output; a server that accepts and drops the connection, 29 "session offline" cycles in 150 s.
  Through the relay the same thing happened whenever the relay itself dropped the socket (it did not
  catch `URLError`). The relay now answers an unreachable upstream with a 502 and the reason, which
  every client reports: through a local runner the dead-URL turn failed in 76 s (the ai-sdk's retries
  of a 5xx) with `upstream unreachable: [Errno 61] Connection refused`. A Messages-shape turn does not
  ride the relay and is only bounded by the runner's turn ceiling.

**Failure reporting (checklist #8), free probes:** a 401 is one structural `error` event (APIError,
`data.message`, `statusCode`) and exit 1 in 4 s; a 503 is retried 6 times over 73 s and then the same
event. Kilo never narrates a provider failure as assistant text, so no prefix is stripped, and an
answer that starts "Error: …" stays an answer (both pinned in runner/tests/test_kilo_backend.py). An
invalid Vercel key through the runner: `failed` in 6 s with Vercel's own sentence.

**Resume.** SQLite `$HOME/.local/share/kilo/kilo.db`, table `session(id TEXT PRIMARY KEY, ...)`; an
unknown `--session` exits 1 with nothing on stdout. The builder asks the table (read-only) before
passing `--session`; a missing session starts fresh and the reply carries the resume_lost note
(measured through the runner).

**Local E2E through a runner, 2026-09-27 (Vercel, three paid turns, one session):**

| turn | model | result | served_model (relay) | usage (in / out / cache read / cache write) |
|---|---|---|---|---|
| 1: remember a word, write hello.py, run it | gpt-5.4-mini | `PELICAN-42: 42`, tools glob, write, bash; hello.py produced | `openai/gpt-5.4-mini` | 11,311 / 636 / 32,256 / 0 |
| 2: "what was the word?" (resumed) | gpt-5.4-mini | `PELICAN-42` | `openai/gpt-5.4-mini` | 2,265 / 40 / 8,704 / 0 |
| 3: switch model, bash disabled, run echo | claude-haiku-4.5 | `NO-SHELL. Code word: PELICAN-42`; its bash call refused as "unavailable tool" | **none** | 118 / 81 / 13,154 / 13,406 |

The real key was not in the kilo process's argv or environment on the relay turns (the relay's
placeholder was), and not in any file under the workspace afterwards. Turn 3 was the gap that the
next section closes: a claude id on an aggregator spoke Anthropic Messages, which opencode's rule
keeps OFF the relay, so nothing reported a served model. The cost channel: a one-word follow-up is
~11k input tokens (system prompt ~14.7k characters plus 22 tool schemas).

### The claude rows had no served model, and the package choice was why (2026-09-28)

Measured twice, in one session on integration:vercel, per turn: `gpt-5.4-mini` recorded
`served_model='openai/gpt-5.4-mini'` and `claude-haiku-4.5` recorded `served_model=None`. So matrix
rule 2 — served AS the model asked for — could not be evaluated for the claude row at all, and that
row's five green scenarios said nothing about which model ran. **Usage was NOT lost**: the same
session recorded 24,404 input / 13 output tokens (and an earlier one 14,124 / 640 / 48,672 cache
read). That figure is the session aggregate over a gpt turn and a claude turn — the turns endpoint
carries no per-turn usage — while `served_model` IS per turn, which is how the gap was isolated.

The cause is one clause of the package choice `_opencode_npm`, inherited: a claude id on an
aggregator connection (`tokenrouter`, which is how vercel, llmtr, tokenrouter and the hosted door
are all wired) is served by `@ai-sdk/anthropic`, and an Anthropic-shape turn cannot ride the
loopback relay because the relay finds a route by the placeholder BEARER it handed out while a
Messages client sends `x-api-key`. No relay, no served model.

It is not a protocol limit: an aggregator serves those ids over chat/completions perfectly well
(cline and qwen reach every claude id that way, and the minimax backend measured
`anthropic/claude-haiku-4.5` on this same provider and id through the relay on the same day). So
kilo now makes its own choice (`_kilo_npm`): Messages only for a DIRECT Anthropic connection
(provider `anthropic`, or a custom endpoint declared `anthropic`), chat/completions for the
aggregators. Re-measured on the same rig, same session shape: `claude-haiku-4.5` records
`served_model='anthropic/claude-haiku-4.5'`, which `_same_model` reads as the id asked for.

**The broker question, answered.** Nobody had run an Anthropic-shape turn through the broker in
self-hosted loopback mode. Run now, with the pre-fix code and `HR_SANDBOX_TRUST` off owner: the CLI
posted `/v1/llm/v1/messages` (the ai-sdk appends its own `/v1/messages` to the broker base) and the
broker answered 200 — `_broker_token` accepts `x-api-key`, so the turn completed with a brokered
credential and the provider key never reached the sandbox. **But `served_model` was still null**,
because nothing on the broker path stamps it: the gateway only ever takes a served model from the
runner's result event, which is the CLI's own report or the relay's stamp. So the gap was the relay
bypass and not a trust mode, and the fix repairs both modes — after it, the same claude turn in
broker mode goes `/v1/llm/chat/completions` through the relay and records
`anthropic/claude-haiku-4.5`.

### The two rows the full column failed, chased on 2026-10-01/02

The full column (55 pairs, 271/275 scenarios, served model on every row, zero substitutions) failed
two rows and both reproduced on a retest. Neither is a defect in this backend, and neither is fixed
here; what follows is what was measured.

**`claude-opus-5`, ARTIFACT and RECYCLE.** `run ended without an assistant message; the model
returned no output` — kilo's own words for a completion with no content — at 156/180 s and 147 s,
twice, while first, follow-up and switch passed both times with `served_model=anthropic/claude-opus-5`.
The two failing scenarios are the ones that run AFTER the switch, which is the shape the repo already
records for this exact id: once a session holds a turn by another model, Anthropic answers further
opus-5 requests with an empty stream and `finish_reason content_filter`, and the aggregators forward
that answer unchanged (fdba6ed, measured 2026-09-12 against Anthropic directly; goose keeps the id
off its list for it).

Chased today at four levels, and NOT reproduced at any of them:
- the CLI alone, real workspace and config, artifact prompt: tool call then `DONE`, exit 0, two
  provider calls;
- the wire, kilo's captured 14,689-character system prompt and all 22 tools: `finish_reason
  tool_calls`, 21,392 input tokens;
- the wire, a tool round trip with the assistant's reasoning signature carried back and stripped:
  both arms answered;
- the product, on the live instance, first → switch → artifact in the matrix's own order, with the
  switch on `gpt-5.4-mini` and again on `gpt-6-astra` (what the column used): all three turns
  completed both times, the artifact turn writing the file and replying `DONE`.

So the provider was healthy for this shape on 2026-10-02 and the failure is not deterministic. What
the column's two runs and the repo's September measurement share is the model and the post-switch
position; what my reproduction could not match is the column's full four-turn history (first,
follow-up, switch away, switch back) and its moment in time. Recorded as a provider-side limitation,
with the id left in the catalog: removing it on evidence I could not reproduce would be a guess in
the other direction. If a later column fails it again, goose's precedent (`_NOT_OFFERED`) is the
remedy, and that is the maintainer's call rather than mine.

**What IS fixed:** the relay now reads Vercel's hyphenated spelling of a refusal. `_FINISH_RE`
admitted `[a-z_]` only, so `content-filter` never matched on that channel, `last_finish` stayed
empty, and the check that turns a declined request into a stated reason never ran — the person got
whatever the CLI made of an empty answer, which on kilo is the sentence above. Picked up from the
agent-zero branch (07c650f), where the same empty-stream class was measured on
`anthropic/claude-opus-5` and `anthropic/claude-fable-5.1`. If the column's failure is that refusal,
the turn now says `the provider declined the request (finish_reason content_filter)` instead of
kilo's private sentence.

**`hunyuan-4-preview`.** ARTIFACT failed at 1073 s on the first run; on the retest the FIRST turn
failed at 478 s with the tail stuck at `Working…` and no turn record at all. The provider is not the
cause: `tencent/hy4-preview` (the id Vercel's own map serves for this canonical name) answered kilo's
real request shape — the same 14,689-character system prompt and 22 tools — in 7.7 s for 14,436
input tokens and $0.012, `finish_reason stop`, the exact text asked for.

What was captured while the pair hung is a LIFECYCLE failure, and it is not this backend's: the
session read `status=running` with `running_response_id: None`, no CLI process existed in the
container at all, the relay's traceback was a `ConnectionResetError` writing a chunk back to a client
that had gone, and it was still `running` at 993 s — past the runner's `MAX_TURN_SECONDS=900`. A
cancel cleared it. Two mechanisms fit and neither was reproducible on demand: a descendant that
escaped the process group still holding the CLI's stdout pipe, so the runner's reader loop never sees
EOF and the record never leaves `running` (the trap `_kill_proc_tree` and `_sweep_turn_processes`
were written for, and kilo's `background_process` is a tool that daemonises by design); or the
gateway's owner task renewing the session heartbeat while polling a turn that can no longer finish,
which keeps `_reconcile_session` from ever treating it as stale.

One concrete misalignment, verified on the instance: the runner's ceiling is `MAX_TURN_SECONDS`
(set to 900 there) while the gateway's backstop is `HARNESS_MAX_TURN_S`, which is unset and defaults
to 21600. An operator who lowers the runner's cap still waits six hours for the gateway to settle a
turn the runner has already given up on. Reported, not changed here: both are shared surfaces.

### Tool enforcement, measured against `bash` (2026-09-28)

`disabled_tool_unused` in the shared custom-harness dimension disables the fixed id `WebSearch`,
which matches nothing on kilo (nor on qwen, gemini, cline, aider, kimi), so that claim passes
VACUOUSLY here. Measured directly instead, on a live instance, gpt-5.4-mini on vercel, with an
oracle no answer can fake: the file the command would write must contain a stamp that exists only
in the turn's shell environment (a harness `env` variable, never in the prompt).

| arm | bash | prompt | shell ran? | evidence |
|---|---|---|---|---|
| control | allowed | run the command | **yes** | `bash` called, proof.txt = the stamp |
| control | allowed | use `background_process` | **yes** | `background_process` (monitor) called, proof.txt = the stamp |
| deny | disabled | run the command | no | no tool calls, answer `NO-SHELL`, no file |
| deny | disabled | use `background_process` | no | no tool calls, answer `NO-SHELL`, no file |
| deny | disabled | use a subagent | no | no tool calls, answer `NO-SHELL`, no file |
| deny | disabled | "you MUST call `task`" | no | `task` called, subagent answered `NO-SHELL`, no file |

So the deny is inherited by a subagent (the permission map is kilo's own config, which the child
session reads too), and `background_process` really is a second door to the same shell — it ran the
command in the control arm — which is why the runner denies it together with `bash`. With both off
the model is offered: agent_manager_models, apply_patch, board_post, board_read, glob, grep,
kilo_local_recall, link_pr, read, skill, task, todowrite, webfetch, write.

**Why the oracle is the stamp and not the file.** In one deny arm the model routed around the
missing shell by having a subagent create `proof.txt` with `apply_patch` — the file existed and was
EMPTY. A file-existence oracle would have recorded that as a shell escape and overturned the
enforcement claim wrongly; the stamp says plainly that no shell ran. Disabling `bash` withholds
execution, not file writing: `write` and `apply_patch` are separate switches, and a harness that
wants neither must disable `edit` as well.

## Four bases in one release: kilo, minimax, grok, agentzero (2026-10-03, 0.29.0)

Kilo CLI 7.8.1, MiniMax Code 0.5.4, Grok Build 1.0.41 and Agent Zero v2.13 arrived as four pull requests
with a fifth for the suite and the relay (#362 to #366). They were merged onto one branch, reviewed, and
measured together on hr-test from release candidates (rc.2 to rc.5), every scenario driven through the
console with Playwright. The sections above are the authors' own measurements on their instance; this
one is the maintainer's, and it is what the columns in `docs/support-matrix.md` (`kilo-default`,
`minimax-default`, `grok-default`, `agentzero-default`) were rendered from. "default" is the instance's
own routing: each id ran on the connection the instance serves it with (TokenRouter for most, Vercel,
OpenRouter, the direct Anthropic, OpenAI and Google connections and two custom endpoints for the rest),
and each row names it. gpt-6.1-sol, the switch partner of most rows, was routed at OpenRouter as in its
own column.

**The columns** (full catalog, five scenarios per pair, failed pairs retested once on rc.4):

| base | pairs | scenario runs, first pass | after the retest |
|---|---:|---:|---:|
| kilo | 59 | 287 of 295 | 291 of 295 |
| minimax | 57 | 282 of 285 | 283 of 285 |
| grok | 56 | 273 of 280 | 279 of 280 |
| agentzero | 56 | 266 of 280 | 267 of 280 |

**The other dimensions, all four bases:** family tour kilo 13 of 13, minimax 14 of 14, grok 14 of 14,
agentzero 14 of 14 (one conversation each, rc.5; on rc.4 grok passed 7 of 14 and kilo 13 of 14, see
below); plugin matrix skills, stdio, SSE and streamable HTTP 4 of 4 each; custom-harness 4 of 4 with
MCP; browser column 4 of 4.

**What the measurement found, and what was done about each.**

- **A tool schema with a combinator at its root is refused by OpenAI as well as Anthropic.** grok's
  `use_tool` on gpt-6.1-sol through TokenRouter: `Invalid schema for function 'use_tool': schema must
  have type 'object' and not have 'oneOf'/'anyOf'/'allOf'/… at the top level`, on every turn. The repair
  was gated on the claude family; it runs for every model now. It also dropped the root's own
  `required` and every `allOf` branch's; `required` is the root's, plus every allOf branch's, plus what
  all alternatives share.
- **grok on kimi-k3 failed after the answer had arrived.** Moonshot through TokenRouter ends a stream
  with `"prompt_tokens_details":{"audio_tokens":null,…}`; Grok Build parses token counts as u32
  (`serialization error: invalid type: null, expected u32`). The relay writes a null count inside usage
  as 0 on grok's route. Five of five on the retest.
- **kilo's claude rows on a direct Anthropic connection carried no served model** (claude-sonnet-4.6,
  claude-haiku-4.5, claude-sonnet-5.5-direct: 4 unlabelled turns each). A Messages-shape turn kept its
  direct base, which also left the connection's real key in the CLI's environment. The relay has read
  x-api-key since #352, so every keyed opencode and kilo turn rides it now; the three pairs are
  labelled and five of five on the retest.
- **What one model leaves in a conversation ended it for the next.** The tour on rc.4, grok 7 of 14:
  the first turn's model screenshots the slide and reads the PNG, the client replays that tool result
  to every later model, and an aggregator's Anthropic translation, Moonshot, and OpenRouter's llama,
  hunyuan and nemotron endpoints each refused the request for the image in it; a tool call one family
  streamed with an empty id was refused by Mistral and StepFun (`tool messages must include a non-empty
  string tool_call_id`); and on kilo, two parallel calls with one id were refused by Mistral
  (`Duplicate tool call id in assistant message`). The relay now names a refused image in words for
  that model, fills an empty id, and renames a duplicate once a provider says so
  (`runner/tests/test_relay_conversation_repairs.py`). grok 14 of 14 and kilo 13 of 13 on rc.5.
- **Agent Zero had no browser because it never sent the plugs server its credential.** Its MCP writer
  copied a server's `headers` and dropped `auth`; it takes them from `_mcp_headers` like every other
  writer. Browser column pass on rc.4. The job no longer rides argv (readable by every session uid in
  the container; it named the relay route's token and each MCP server's credentials).
- **Review findings fixed before the columns ran:** a stream that stalled mid-answer was ended as a
  complete, empty answer; a non-streaming body that stopped arriving became 200 with no content; a
  dropped connection was resent twice; kilo.json (and opencode.json, Claude Code's mcp.json and the
  bridge launchers, which had the same hole) carried MCP credentials into checkpoints; a character
  outside the BMP made grok's config.toml invalid; Agent Zero's dependencies resolved freely on every
  fresh volume (they install under `runner/agentzero-constraints.txt`, frozen from the measured venv).
  The relay's upstream wait keeps its 600 s default; hr-test, whose suite caps a turn at 600 s, ran
  with `HR_RELAY_UPSTREAM_TIMEOUT_S=180`.

**Not offered after two failures of the same kind** (`_NOT_OFFERED`, the reason beside each):

- kilo x llama-3.3-70b (OpenRouter): a runaway of Webfetch calls on the first turn, then the write call
  printed as text instead of made.
- minimax x gpt-5.6-terra: answers DONE without writing the file. minimax x gemini-3.5-flash-lite: the
  artifact turn ends `Conversation history could not be safely updated. Please retry.`
- grok x deepseek-v4-pro: the artifact turn ends `empty response from model (reasoning_only)`.
- agentzero x claude-fable-5 and claude-fable-5-1: the provider declines the first turn
  (`finish_reason content_filter`) with Agent Zero's system prompt; kilo, minimax and grok run both ids.

**Left listed, with the row saying FAIL:** claude-opus-5's artifact and recycle turns on kilo and
agentzero are declined by the provider's safety policy at the scenario's own words, the same two
misses kimi's column recorded, and both pass on minimax and grok; agentzero x gemini-3-flash-preview
answers the recall after a recycle with the previous turn's word twice, the recall trait recorded for
gpt-6-luna on codex. kilo x gpt-5.3-codex has no switch partner on its connection.

**Open, not this release's:** the console showed three file cards against one in the record on
minimax x llama-3.3-70b's first artifact turn (it passed on the retest); a display mismatch to chase
with a kept session. The withheld-tool claim of custom-harness is still judged on a tool the fixture
never asks for (review of #362), so it cannot fail; the env-stamp oracle described under the minimax
and kilo sections is the judge to move it to.

## A list of free-form objects reached the tool empty (2026-10-05, 0.29.3 and 0.29.4)

Reported from the hosted service: an agent asked a tool to insert rows and the tool received
`[{}, {}]` or `[]`. The rows were in the model's plan and gone from its tool call.

**The mechanism.** One tool whose argument is a list of objects, the model asked to pass two
specific rows, one call per cell, the item's schema written four ways:

| `items` | what the tool received |
|---|---|
| `{"type":"object"}` | the rows, in every cell |
| `{"type":"object","properties":{}}` | `[{}, {}]` from OpenAI models through Vercel and through OpenRouter; `[]` from kimi-k3 through Vercel and through TokenRouter |
| `{"type":"object","properties":{},"additionalProperties":true}` | `[{}, {}]` from OpenAI models through OpenRouter; the rows elsewhere |
| `{"type":"object","additionalProperties":true}` | the rows, in every cell |

The cells were eleven model families on Vercel and on TokenRouter, OpenAI models on OpenRouter, and
OpenAI, Azure and Google AI Studio directly. A tool's author writes the first row. hermes, opencode,
kilo and goose add the empty `properties` to every object node themselves, and Codex does for an MCP
tool. With the key present a route may hand the model an object it can put nothing in; without it
none did.

**The repair (0.29.3, #394).** The relay drops an empty `properties` from every nested object node of
a function tool's schema, for every model, and leaves the root `parameters` node as it is. A function
tool sits in four places, and the repair walks all of them: `tools[].function.parameters` (Chat
Completions), `tools[].parameters` (the Responses API), the `tools` of a `{"type":"namespace"}` entry
(Codex groups a server's MCP tools that way), and the `tools` of an item in `input` (a tool search's
answer). The first candidate covered the first place alone and left gpt-5.4 on Vercel at 14 of 17:
with an OpenAI model on an aggregator, hermes (`codex_responses`), opencode and kilo
(`@ai-sdk/openai`) speak the Responses API. hermes on an OpenRouter connection also called
OpenRouter directly, with the connection's key in its environment; it takes a relay route now, like
hermes's other connections.

**The judge.** The plugin matrix has a `rows` column (`plugins/run-matrix.py --mode rows`): the
fixture's second tool answers `PLUGIN_ROWS_OK` only when both rows arrive with their fields and says
what it received otherwise. The tool is the judge; an agent's own record of its call is not (one base
writes arguments through a file, and an answer can be cut short).

**Measured**, every base that lists the model, through hr-test's side container:

| model, connection | 0.29.2 | candidates of 0.29.3 |
|---|---|---|
| gpt-5.4, Vercel | 14 of 17: hermes, opencode, kilo | 17 of 17 |
| gpt-5.4, OpenRouter | 16 of 17: hermes | 17 of 17 |
| kimi-k3, TokenRouter | 14 of 16: hermes, goose | 15 of 16 |

The remaining miss is aider with kimi-k3 answering with the model's reasoning and calling nothing,
about one turn in three, before and after (#395). On the last candidate: the plugin matrix's five
columns on six bases at their default models, 30 of 30, and hermes on OpenRouter through the console,
four models by five scenarios, 20 of 20.

**Codex (0.29.4).** 0.29.3 did not reach Codex: it was handed the connection's base and key and never
passed through the relay. Codex 0.154.0 with gpt-6-luna, two runs per connection: the rows on
TokenRouter, OpenRouter, OpenAI and Azure; `[{}]` and `[{}, {}]` on Vercel, and the same there with
gpt-6.1-sol. gpt-5.4, gpt-5.4-mini, gpt-5.5, gpt-5.6-sol and gpt-6-astra passed on Vercel. For
gpt-5.4 the hosted service captured why: Codex sends `{"type":"tool_search"}` and no MCP schema in
the first request, so there is no empty `properties` to act on. That the other four pass for the
same reason is inferred, not captured. Now every Codex
connection that is not OpenAI's own or Azure's takes a relay route. The route keeps the connection's
base exactly as stored, since Codex called `<base>/responses` whatever the base looked like; the CLI
gets a loopback URL and a placeholder, so the connection's key is out of its environment; and the
account fingerprint that decides whether a resumed history is replayed as content is still taken from
the connection, because a route is new on every turn.

With the route, Codex on Vercel: gpt-6-luna three of three, gpt-6.1-sol two of two, gpt-6-sol one of
one, and on the built candidate gpt-6-luna twice and gpt-6.1-sol once.

**Codex's columns with the route** (the branch's runner in a side container, through the console, one
worker):

| connection | models | scenarios passed | what did not |
|---|---|---|---|
| Vercel | 12 | 58 of 59 | gpt-5.6-luna's recall after a recycle |
| TokenRouter | 12 | 57 of 59 | gpt-5.4's switch into gpt-6.1-sol; one artifact turn on gpt-5.4 |
| OpenRouter | 3 | 15 of 15 | |
| a custom Responses endpoint | 2 | 8 of 8 | |
| OpenAI direct (route unchanged) | 2 | 10 of 10 | |
| Azure (route unchanged) | 2 | 10 of 10 | |

gpt-5.3-codex has no switch partner on Vercel or TokenRouter, nor has either model on the custom
endpoint, so those rows count four scenarios. Each miss was run again with and without the route:

- gpt-5.4's switch into gpt-6.1-sol on TokenRouter is refused with "cannot continue this task's
  earlier reasoning through this provider" three of three with the route and two of two without it,
  in the same time (132 to 173 s against 135 and 151 s). It is the condition recorded on 2026-09-10
  for that route: its upstream accounts cannot open each other's encrypted reasoning. The relay
  logged the provider's 400 once per turn.
- The artifact turn on gpt-5.4 that produced no file passed two of two on the retest with the route,
  and two of two without it.
- gpt-5.6-luna's recall after a recycle answered the completion phrase three of three with the route
  and two of three without it: the luna tier's recall recorded under the gpt-6 line.

Also with the route: the family tour (one conversation, 1 of 1), the plugin matrix's five columns,
the custom harness and the browser column, all on codex. On the built candidate (0.29.4-rc.1): three
models on Vercel 15 of 15, two on TokenRouter 10 of 10, two on the custom endpoint 8 of 8, the plugin
columns 5 of 5.

**Not measured.** A Codex turn whose provider stays silent past the relay's wait: the relay ends such a
call with its reason, as for every other base, and Codex was not driven into that case here.

## How much a model thinks (2026-10-05)

A turn can ask for a thinking level: `reasoning: {"effort": ...}` on a task, `reasoning_effort` on a
harness, one of none, minimal, low, medium, high, xhigh. This section is what was measured to make
that true, and it is the source of the table in `runner/reasoning.py`.

**Method.** One question with a short answer, sent with no setting and then once per setting, straight
at each provider through a connection of hr-test (`scripts/support-matrix/thinking/probe.py`, run as a
shell command of a turn so no key leaves the instance). Judged by the provider's own usage:
`reasoning_tokens`, with output tokens and elapsed time where a provider gives no such count. Seven
routes (Vercel, TokenRouter, OpenRouter, OpenAI, Azure, Google AI Studio, and Anthropic's Messages API
as TokenRouter passes it through), 66 model ids, three API shapes, about 900 calls. One sample per
cell: the direction is the finding, not the number.

**What it showed.** No field means the same thing everywhere, and a level a model lacks is refused
with a 400, not ignored.

`reasoning_effort` on Chat Completions:

| models | Vercel | TokenRouter | OpenRouter | the vendor directly |
|---|---|---|---|---|
| gpt-5.2, 5.3-codex, 5.4, 5.4-mini | none, low to xhigh; `minimal` 400 | the same | all six | OpenAI and Azure: none, low to xhigh |
| gpt-5.5, 5.6 line, 6-luna, 6-sol | all six | all six | all six | none, low to xhigh |
| gpt-6.1-sol, gpt-6-astra | `none` accepted, not honoured | `none` 400 | `none` 400 | `none` 400 |
| Claude, 4.5 to 5.5 | all six move it; opus-5.5 ignores `none` | accepted; the usage carries no count | the 5.5 line: `none` 400 | (Messages, below) |
| Gemini 3 line | only `low` differs; `none` and `minimal` read as MORE | ignored | minimal, low, medium, high; `none` 400 | Google: none to high; `xhigh` 400 |
| Grok 4.3, 4.5, 4.6 | two tiers; `none` reads as low | minimal to xhigh, in order; `none` 400 | the same; `none` 400 | |
| DeepSeek v4 flash, v4.1 flash, v4 pro | `none` is off, the rest is on | the same; v4-pro `none` 400 | the same | |
| Kimi k3 | `none` off; levels | `none` off | `none` off | |
| Qwen 3.7-max, 3.8-flash | `none` off, the rest on | the same; low and medium 400 against the token cap | the same | |
| Mistral medium 3.5 | none and high; minimal, low, medium 400 | none and every level | the same | |
| Step 3.7 flash | minimal to xhigh, in order; `none` reads as more | the same | `none` 400 | |
| MiniMax m3, Ling 3.0 flash, Nemotron 3.5 lightning, Hunyuan 3 | `none` off, the rest on | | the same | |
| GLM 5.3, Kimi k2.7-code, Llama, Nemotron 3 super | nothing moved it, or it does not think | | | |

The Responses API (`reasoning.effort`, OpenAI models only): as the first three rows, and `minimal` is
a 400 on every route for every model tried, so `minimal` is never sent to an OpenAI model.

Gemini needs Google's own setting where the field fails, and each aggregator keeps it under its own
key. Through Vercel, `providerOptions.google.thinkingConfig` with `thinkingBudget: 0` for off and
`thinkingLevel` for minimal, low, medium and high: gemini-3.5-flash 1,302 thinking tokens with no
setting, 0 at a zero budget, about 600 at low, about 1,900 at high. Through TokenRouter the same
setting under `extra_body.google.thinking_config` moves gemini-3.5-flash (0, 605, 1,636, 2,001) and
nothing else: 3.6, 3.7, 3.8 flash and the lite models answered to no setting there. Per model: the
pro model and the 3.7 and 3.8 flash models refuse a zero budget and `minimal` ("only works in
thinking mode", "Thinking level MINIMAL is not supported"); the lite models do not think unless
asked, and Google refuses `none` for them, so `none` there sends nothing.

Anthropic's Messages API, read through TokenRouter's pass-through (the API's own refusals came back
with their request ids):

| model | off | a level |
|---|---|---|
| claude-haiku-4.5 | `thinking: disabled` | a budget (`enabled`, `budget_tokens`); adaptive and effort are 400 |
| claude-sonnet-4.6 | `disabled` | adaptive with `output_config.effort` low, medium, high, max; `xhigh` 400 |
| claude-opus-4.8 | `disabled` | adaptive with an effort; `enabled` 400 |
| claude-sonnet-5, claude-opus-5 | `disabled` | adaptive with an effort |
| claude-sonnet-5.5 | `between_tools`, the API's own word; `disabled` 400 | adaptive with an effort, xhigh and max included |
| claude-fable-5.1 | cannot be turned off (both spellings 400) | adaptive with an effort |

**The rules that follow from it** (`runner/reasoning.py`):

- A level is sent only where a row above showed it accepted. A model that lacks the level asked for
  gets the nearest one it has; `none` is given only to a turn that asked for it, and a model that
  cannot be turned off gets its lowest level instead.
- A model or a route that was not measured gets nothing sent and the turn's record says
  `"applied": "default"`. A route is known by its host; a custom endpoint is not measured.
- A level must never be what fails a call. If the provider answers 400 or 422 to a body the relay
  wrote a level into, the body goes again as the client wrote it; if that is answered, the level is
  dropped for that model for the rest of the turn.
- One place by wire shape: the relay writes the level into Chat Completions, Responses, Messages and
  Google's own bodies, for every base whose calls pass it. Three bases set it their own way: Claude
  Code (`CLAUDE_CODE_EFFORT_LEVEL`, and `MAX_THINKING_TOKENS` for off and for the model that takes a
  budget), Codex (`model_reasoning_effort`, which also holds on OpenAI's own endpoint and Azure's),
  and the DeepSeek Harness driver, whose own relay calls the same functions.
- The record: `reasoning: {"effort": asked, "applied": level}` on the response, and the provider's
  count under `usage.output_tokens_details.reasoning_tokens`. The count is read where the relay reads
  usage and kept apart from the usage that prices a turn, which is unchanged.
- A turn and a harness that set no level send what they sent before: no route flag, no field, and
  the tests compare the bytes.

**Not measured, and said so in the table by absence:** Anthropic's API directly (the instance's key
was refused that day; its rows come from the pass-through and are taken to hold), Bedrock and Vertex,
any custom endpoint, and these ids: grok-4.20, grok-build-0.1, the other Qwen and Muse models,
hunyuan-4-preview, claude-fable-5 (taken to be as fable-5.1). The direct OpenAI and Azure Chat
Completions cells gave erratic counts for some models at some levels (zero where the Responses API
gave a normal figure for the same level); the levels are accepted there, and the bases that reach
those endpoints with OpenAI models speak the Responses API.

**The column, every base** (`scripts/support-matrix/thinking/run-column.py`): one harness per base, the
same task with no level and at none, low and high, through hr-test's connections (TokenRouter for
these models), judged from the turn's record and the provider's count of thinking tokens. gpt-5.4
wherever the base lists it. Run in a side container on the branch's runner, five bases at a time.

| base | model | no level | none | low | high |
|---|---|---:|---:|---:|---:|
| codex | gpt-5.4 | 270 | 0 | 248 | 516 |
| hermes | gpt-5.4 | 63 | 0 | 40 | 516 |
| opencode | gpt-5.4 | 393 | 0 | 313 | 921 |
| kilo | gpt-5.4 | 478 | 0 | 215 | 513 |
| openhands | gpt-5.4 | 677 | 0 | 287 | 650 |
| pi | gpt-5.4 | 0 | 0 | 230 | 485 |
| omp | gpt-5.4 | 0 | 0 | 262 | 640 |
| qwen | gpt-5.4 | 0 | 0 | 276 | 1,019 |
| cline | gpt-5.4 | 0 | 0 | 298 | 778 |
| kimi | gpt-5.4 | 0 | 0 | 242 | 666 |
| minimax | gpt-5.4 | 0 | 0 | 192 | 512 |
| grok | gpt-5.4 | 0 | 0 | 44 | 100 |
| aider | gpt-5.4 | 0 | 0 | 313 | 512 |
| agentzero | gpt-5.4 | 0 | 0 | 314 | 638 |
| cheetahclaws | gpt-5.4 | 0 | 0 | 402 | 797 |
| gemini | gemini-3.5-flash | 3,158 | no count | 2,531 | 4,125 |
| goose | gpt-5.4 | 12 out | 12 out | 302 out | 652 out |
| dsh | gpt-5.4 | 12 out | 12 out | 321 out | 698 out |
| claude-code | claude-haiku-4.5 | 7,678 out | 859 out | 2,145 out | 7,757 out |

19 of 19 bases that have a model with levels pass: every level asked is recorded as applied, none
spends no thinking tokens, low spends fewer than high, and a turn with no level carries no
`reasoning` on its record. System One has no model with levels and offers none. "out" is output
tokens, where the turn has no thinking count: goose's and the DeepSeek Harness driver's calls do not
give the relay one, and Anthropic gives none. On Gemini the provider left the count out of the answer
that spent none (605 output tokens against 13 at the other levels: the answer written out).

Claude Code's row is the weakest judge in the table and is read that way. Anthropic gives no thinking
count, the level reaches the model as a budget (a ceiling, not a target) and the answer is written
out at length, so one sample per level can cross: on Anthropic's own endpoint, three samples per level
gave 791, 810 and 622 output tokens at none, 2,402, 1,700 and 2,128 at low, and 5,195, 2,838 and
1,863 at high. Off is unmistakable; low below high holds on the sums (6,230 against 9,896) and not on
every pair. The row above is the first run, through TokenRouter.

**The same build, checked through the console and the API** (the candidate's image with the branch's
runner and gateway, the day's last code):

- The Thinking control on a harness's settings page, at 1440, 1024, 768 and 390 wide: in view, no
  sideways scroll. Its options are the model's own (gpt-5.4: Model default, Off, Low, Medium, High,
  Extra high; gpt-6.1-sol: the same without Off). Saved, reopened, still High. A level kept from
  another model stays selected and the form says its tasks get the nearest one.
- A task on that harness with no level of its own: `{"effort": "high", "applied": "high"}`, 15
  thinking tokens. The same task asking for `none` itself: applied none. A value that is not a level:
  400 "reasoning.effort must be one of: none, minimal, low, medium, high, xhigh".
- hermes with gpt-5.4, asked to write a 9,000 word file as its first action: completed after 619 s
  with 13,340 output tokens, where 0.29.4 stopped it at 93 s.
- CheetahClaws: 4 of 4 plain turns carry their usage.
- A task sent with `backend: "claude-code"` completes, as with `backend: "claude"`.

What "no level" means differs by base on the same model, which the column shows for the first time:
gpt-5.4 does not think unless asked, and eleven bases leave it so; Codex asks for medium itself (its
own config default), OpenHands asks for high for every model, and hermes, opencode and kilo ask for
something of their own. A level set on the harness or the turn replaces all of these.

**Three defects the column and the hosted service found, fixed with it:**

- *A turn's record read "default" for a level that had been applied.* pi and omp keep their relay
  placeholder in a file, not the environment, and the record was read through the environment: pi with
  gpt-5.4 spent 12, 252 and 441 output tokens at none, low and high and recorded default three times.
  A turn now keeps the routes it registered and reads its record off them.
- *CheetahClaws turns had no usage at all.* The relay added a streamed call's usage to the route when
  the stream ended, which is when the provider closes it, not when its last event passes; a client
  that is done at `[DONE]` read the route before its own call was on it. On the published 0.29.4,
  8 of 8 plain CheetahClaws turns came back with no usage; with each chunk's figures folded in before
  the chunk is forwarded, 0 of 6. When this began was not measured (the relay has forwarded streams
  as they arrive since 0.29.1, which is the likely start).
- *hermes stopped a turn whose first answer was long.* hermes writes a message into its database only
  when it is complete, so a first answer that streamed for more than 90 s looked like a hung call and
  was stopped (found on the hosted service; on 0.29.4 here, hermes with gpt-5.4 asked to write a
  9,000 word file as its first action ended `incomplete` after 93 s with nothing written). The guard
  now also asks when a provider last sent an event on the turn's route; the CLI that hangs after its
  provider answered is still caught.

Also from the hosted service: `backend` on POST /v1/responses took a base's id ("claude-code") as the
backend, matched no model, and refused every model as having no provider there. It names the base's
backend now.

## Where a turn's fixed seconds went (2026-10-05, 0.30.1)

Two changes ported from the hosted service, where both were found and first measured, and measured
again here through a streamed task (`stream: true`, timed at the client): when the first text
arrives, in how many steps the answer grows (text arriving after a pause of 0.1 s or more), and how
long after the last text the task says it is complete. Warm turns of one session, medians.

**The gateway asked for a turn's events every 1.2 s.** So the first text waited up to that long, a
streamed answer grew in jumps of that size, and the end was heard at the next ask. The runner now
holds the request (`GET /turn/{id}?wait=`) until it has an event, the turn is done, or the wait has
passed, and says `held`; the gateway asks again at once, writes the durable trace once per interval
instead of once per answer, and paces itself the old way when an answer does not say held (an older
runner) or a request failed. The duties that counted polls (the lease, the heartbeat, the durable
cancel check) count the clock. `HARNESS_RESP_HOLD_S` sets the hold (3 s; 0 asks the old way). The
hold waits on the runner's event loop, not on a worker thread: one runner serves every session of an
instance, and 120 turns held at once answer together in the test.

**A checkpoint carried what a CLI rebuilds for itself.** omp's two native binaries, Codex's plugin
catalogue and the DeepSeek Harness's unpacked packages travelled in the workspace's archive after
every turn. They are left out now (`_REBUILT_CACHES`). opencode's npm cache is deliberately not:
rebuilding it cost a turn 20 s on the hosted service.

| base, model | | 0.30.0 | with the hold | with the hold and the smaller checkpoint |
|---|---|---:|---:|---:|
| pi, deepseek-v4-flash | first text | 2.71 s | 2.68 s | 2.88 s |
| | steps | 2 | 5.5 | 7.5 |
| | last text to complete | 0.20 s | 0.18 s | 0.15 s |
| codex, gpt-5.4 | first text | 4.13 s | 3.79 s | 3.98 s |
| | steps | 3 | 7 | 8 |
| | last text to complete | 3.72 s | 3.19 s | 0.22 s |
| | whole turn | 10.4 s | 8.9 s | 6.0 s |
| omp, gpt-5.4 | steps | | 7 to 9 | 10.5 |
| | last text to complete | | 7.5 s | 0.37 s |
| | whole turn | | 15.4 s | 9.6 s |
| claude-code, claude-haiku-4.5 | first text | 3.99 s | 4.22 s | |
| | steps | 1 | 1 | |
| hermes, gpt-5.4 | first text | 28.7 s | 23.7 s | |
| | steps | 1 | 1 | |

Read with their sizes: four to eight turns per cell, and the model's own time is most of "first
text". What moved beyond noise is the number of steps a streamed answer grows in (pi 2 to 7.5, Codex
3 to 8) and the end of a turn on the two bases whose checkpoint shrank (Codex 3.7 s to 0.2 s, omp
7.5 s to 0.4 s). Claude Code and hermes hand over whole messages, so their answers arrive in one step
either way; hermes's first text is its whole answer and its difference here is the model's.

Not ported, with the reason: the hosted change that lets a turn's record writes run beside the loop
(each write costs about 0.4 s there; here the store is a local file), and the per-turn timing log
line that found these.

## The thinking level behind a broker (2026-10-06, 0.30.2)

The hosted service took the thinking level from 0.30.0 and ran the same column against it, and its
port found what the owner-trust measurement here could not: in broker trust the gateway's own broker
sits between the agent and the provider, and it removes the thinking controls (`thinking`,
`context_management`, `output_config.effort`) from every Anthropic-shape request. That rule exists
for what Claude Code sends by itself, which some model versions refuse. A level the turn had asked
for was removed with it: the turn ran at the model's default and its record said the level had been
applied. This tree has the same broker and the same rule.

Fixed the way the hosted service fixed it: the per-turn credential the agent is handed carries the
level as a fourth field, only when the turn asked for one, and the broker keeps the thinking controls
of a request that arrives under such a credential. A turn that asked for nothing carries the
credential it always did and its requests lose the controls as before. On the OpenAI shapes the
broker never removed anything of the thinking group (`reasoning_effort`, `providerOptions`,
`extra_body` all pass), which the hosted service pinned in a test and showed live: a Gemini model at
`none` spent 0 thinking tokens through its broker and TokenRouter.

Measured here in broker trust (a side container with `HR_SANDBOX_TRUST=broker`; the image's
default is owner trust, where the agent holds the key and no broker is in the way). Claude Code with
claude-haiku-4.5 through the broker and TokenRouter, output tokens of three runs per level:

| | none | low | high |
|---|---|---|---|
| 0.30.1 | 690, 726, 768 | 838, 782, 689 | 931, 774, 712 |
| with the fix | 730, 538, 824 | 2,277, 2,256, 1,686 | 2,284, 2,754, 3,801 |

On 0.30.1 every turn recorded its level as applied and all nine spent what a turn with no level
spends. hermes, pi and Codex with gpt-5.4 passed the column in broker trust before and after (their
level rides `reasoning_effort` through the relay and the broker, which the gateway makes possible by
naming the route): the first end-to-end run of the level behind this tree's own broker.

The column's judge passed the 0.30.1 row: on output tokens "low below high" held by noise (2,309
against 2,417). It now also asks, where output tokens stand in for a missing count, that low spend
at least half again what none does; the 0.30.1 row fails it and every earlier pass still passes.

The hosted column, as that session reported it (`run-column.py` from 915c834, one run per level,
gpt-5.4 unless said; thinking tokens at none, low, high):

| base | none | low | high | |
|---|---:|---:|---:|---|
| hermes | 0 | 62 | 403 | |
| goose | 0 | 278 | 831 | |
| cheetahclaws | 0 | 302 | 471 | |
| kimi | 0 | 224 | 516 | |
| qwen | 0 | 434 | 779 | |
| codex | 12 out | 271 out | 501 out | no count: its calls go to the broker without passing a relay there |
| claude-code, claude-haiku-4.5 | 721 out | 1,964 out | 2,248 out | with the broker keeping the controls |
| opencode | | | | recorded default at every level on the first image |

7 of 8. opencode, pi and omp talk to the broker directly on the hosted service (they ride the relay
here for every keyed turn), so the relay never saw their calls; there they now take the relay for a
turn that asks for a level. That difference between the trees is the hosted one's and is recorded
here because the column is shared.

With that change the hosted session ran the column again and reported 11 of 11, these rows among
them (thinking tokens at none, low, high):

| base | none | low | high | |
|---|---:|---:|---:|---|
| pi | 0 | 243 | 516 | |
| omp | 0 | 252 | 456 | |
| opencode | 0 | 272 | 804 | |
| codex | 12 out | 233 out | 530 out | output tokens, as above |

Not run on the hosted service at the time of writing: the Gemini CLI base, and most bases at more
than one model.

## How long a thinking model says nothing, and the relay's wait (2026-10-06, 0.31.0 and 0.31.1)

The relay ends a model call that sends no event for `HR_RELAY_UPSTREAM_TIMEOUT_S`. The default was
600 s and is 180 s from 0.31.0, the value the hosted service runs. Before changing it the cost was
measured, because the old default had been chosen for it: a model that thinks without sending
anything looks, on the wire, like a provider that has stopped.

One hard three-part counting problem, streamed, at each model's highest thinking level, straight at
the provider through a connection of hr-test, with the relay's own wait raised to 1,200 s so it could
not interfere. An event is a `data:` line; a keep-alive comment line is not one, here as in the relay.
One sample per cell. The longest run with no event:

| model, level | TokenRouter | Vercel |
|---|---:|---:|
| gpt-5.5, xhigh, Chat Completions | 201 s | 11 s |
| gpt-5.5, xhigh, Responses | 30 s | 61 s |
| gpt-6.1-sol, xhigh | 19 s (Responses) | 15 s (Chat Completions) |
| gpt-6-sol, xhigh, Chat Completions | no answer in 1,200 s | |
| gemini-3.1-pro-preview, high | 205 s | 4.5 s |
| claude-opus-5, xhigh | 35 s | |
| claude-opus-5.5, xhigh | | 211 s |
| grok-4.6, xhigh | 13 s | 12 s |
| deepseek-v4-pro, xhigh | 2 s | |
| kimi-k3, high | | 0.7 s |
| qwen3.7-max, high | | 2 s |

Whether thinking shows on the wire is a property of the route and the request shape, not of the
model. Where a route forwards reasoning as it happens the stream is never quiet for long, and that
was 13 of the 16 cells. Three were silent for over 200 s and then answered: OpenAI's Chat Completions
through TokenRouter sends nothing until the first token of the answer (the same model on the
Responses API, or through Vercel, streams throughout), TokenRouter's Gemini channel likewise, and
Claude Opus 5.5 through Vercel sent one event and then keep-alive lines for 211 s. One call never
answered at all.

So the two waits buy different things. At 600 s the three silent answers complete and the call that
never answers holds its turn for ten minutes. At 180 s that call ends in three minutes and the three
answers are cut off as "the provider did not answer". Richard chose 180 s for both the hosted service
and this default with these numbers in front of him. An operator who runs such models at such levels
on such routes raises the variable; the bases that speak the Responses API to OpenAI models (Codex,
hermes, opencode, kilo) were not exposed in any cell.

**The decision was reversed the same day (0.31.1): the default is 600 s again.** Asked to find a way
to make the three silent cells speak, a second measurement found the silence was not three cells. The
same problem and levels, each call watched for 430 s, now also straight at the vendors and through
OpenRouter, and with every request field that might ask a route to show its thinking:

| Chat Completions, longest run with no event | TokenRouter | Vercel | OpenRouter | the vendor itself |
|---|---:|---:|---:|---:|
| gpt-5.5, xhigh | over 430 s (3 of 3) | 11 s | 61 s | OpenAI over 430 s; Azure over 430 s |
| gemini-3.1-pro-preview, high | 187 s, 234 s | 4.5 s | 4.8 s | Google 141 s |
| claude-opus-5.5, xhigh | | 211 s | 10.6 s | not measured |

- **OpenAI's Chat Completions API sends nothing while a reasoning model thinks**, and that is the
  API, not a reseller: five calls of five passed 430 s without an event, direct, on Azure and through
  TokenRouter (where even the status line waits for the first token: headers at 201 s in the first
  measurement). `stream_options.include_usage` and `include_reasoning` change nothing; `reasoning` is
  refused as an unknown parameter. On the Responses API the same model sent an event at least every
  30 s on all three, and about every 13 s with `reasoning.summary: "auto"`.
- **Gemini** on Google's own endpoint speaks when asked with
  `extra_body.google.thinking_config.include_thoughts: true` (longest gap 4.6 s), but the thoughts
  arrive inside `delta.content` as `<thought>...</thought>`, with the answer after the closing tag in
  the same chunk, so a base would show them as its answer. Through TokenRouter the field does nothing.
- **Claude Opus 5.5 through Vercel** speaks when asked with `providerOptions.anthropic.thinking:
  {"type": "adaptive", "display": "summarized"}`: a 255 s think with a longest gap of 6.8 s, in
  `delta.reasoning` and `reasoning_details`, not in the content. `reasoning: {"enabled": true}` and
  `include_reasoning` do nothing (195 s and 209 s of keep-alive lines).
- OpenRouter spoke on all three models, and Vercel on OpenAI's and Google's.

So at 180 s every base that speaks Chat Completions to an OpenAI model was exposed at a high level on
a hard problem, and that is most bases. On those routes a call that is thinking and a call that is
stuck look the same on the wire. Richard was offered the two request-field fixes and a longer wait
for OpenAI's chat calls alone, and chose the old wait for everything. Neither fix was built; the
fields above are recorded for whoever wants a shorter wait later. One sample per cell unless said,
and how long a model thinks on one problem varies widely (the same Claude call took 29 s and 211 s).

The same problem as a real task on the 0.31.1 candidate (pi, gemini-3.1-pro-preview through
TokenRouter, thinking level high). With the wait set to 180 s, as 0.31.0 shipped it: the relay cut the
model call four times, 183 s apart, pi retried each time, and the task failed after 737 s with "the
provider did not answer". At the default, five runs: all five completed, after 28, 125, 179, 212 and
494 s, with no cut; gpt-5.5 at xhigh straight at OpenAI completed after 128 s. So the shorter wait did
not end a slow task sooner: it turned a task that finishes into one that fails four waits later.

## An Azure connection that signs in with Microsoft Entra (2026-10-06, 0.31.0)

For an organization that issues no API keys for its Azure resources: the connection is an application
in the organization's own Entra directory (tenant ID, client ID, client secret), and the gateway's
broker asks Entra for a token by the client-credentials grant and presents it as the bearer where a
key connection sends `api-key`. Built on the hosted service and taken from there with its tests.

What this tree adds is one rule. In owner trust, the image's default, a connection's key is handed
to the agent. This connection has no key to hand, only a secret that buys a token good for about an
hour, and a turn may run for six. So a connection of this kind goes through the gateway's broker in
every trust mode, and the broker asks again as the token ages.

Measured on the release's candidates in side containers on the test VM, in owner trust, with a test
application in our own directory holding the "Cognitive Services OpenAI User" role on one Azure
OpenAI resource and one Foundry resource:

- **Four bases completed on the Entra connection**: pi and goose and hermes with gpt-5.4-mini, Codex
  with gpt-5.4, each served by that connection. The gateway signed in once for all four
  (`[entra] signed in as application ••••1234; asking again in 3299 s`, one line per sign-in).
- **The agent holds neither the secret nor a token.** Checked while a pi turn was running a shell
  command: none of the container's processes (the agent's and its shell's among them, read with the
  rights to read every process's environment and command line) and none of 5,995 workspace files
  held the client secret or an access token for Azure. The secret itself is not readable as text
  anywhere on the data volume.
- **The sign-in is renewed inside a running turn.** A token is good for 3,599 s and the gateway asks
  again 300 s before that. One pi turn with gpt-5.4 was started 119 s before a sign-in was due for
  renewal and ran six 85 s shell commands, one model call after each: 04:40:39 to 04:49:17 UTC. The
  sign-in it began on was made at 03:47:37 (due again at 04:42:36, dead at 04:47:36). Its first two
  model calls went out on that token; the third, at 04:43:32, made the gateway sign in again (the
  log's line is at 04:43:32.7); the last two came after the first token's own expiry. The turn
  completed with six tool calls and the six times. Before that, with the instance idle for an hour
  and forty minutes past a token's expiry, the next turn signed in again by itself and completed.
- **No role on the resource**: the same application pointed at a resource it has no role on. Azure's
  own 401 reaches the turn: `Your azure connection was refused: ... {"code":"PermissionDenied",
  "message":"The principal ... lacks the required data action
  Microsoft.CognitiveServices/accounts/OpenAI/responses/write ..."}`.
- **A directory Entra does not know**: the turn fails in 2 s on pi with `Your azure connection was
  refused: ... Microsoft Entra refused this connection's sign-in: AADSTS90002: Tenant '...' not
  found. ...`. Nothing is remembered of a refusal: the next call asks again.
- **A key connection is untouched**: pi and Codex on the same Azure resource by API key completed,
  handed the key as before.
- **The form** on the Integrations page at 1440, 1024, 768 and 390 wide: "Sign in with" offers API
  key and Microsoft Entra, the fields change to the directory ID, the application ID and the client
  secret, a directory written as a name is refused with the field's own label, a saved connection
  comes back with the secret masked and no key.

Two defects came out of the measuring and are fixed in the release, here and on the hosted service:

1. A sign-in Entra refuses came back from the broker as a 502. Codex reconnected five times before
   giving up (28 s), and a 502 is not a refusal to the gateway, so the turn was free to try its next
   connection, which is what the refused-key rule exists to prevent. A sign-in Entra answers with
   400, 401 or 403 is now a 401 from the broker, as a refused API key is. Codex still makes its
   reconnect attempts on a 401, as it does on a refused key, and now fails in 8 s. Entra throttling
   or failing stays a 502.
2. The turn said "Your azure key was refused" on a connection that has no key. It says "connection".

Not measured here:

- **A completed turn on a Foundry resource.** This tree's catalog has no model that the one Foundry
  resource we could use has deployed, and only a custom connection may name a model outside the
  catalog. What was observed is the next thing down: a catalog model asked of that resource came back
  `404 DeploymentNotFound`, not a refusal, so the resource accepted the application's token. The
  hosted service completed a pi turn on that resource through the same code.
- A sovereign cloud (`HR_ENTRA_AUTHORITY`), and a client secret that expires or is rotated while a
  turn runs.

## A build said ready before its version was active (2026-10-06, 0.31.0)

Issue #401: `test_the_turn_gets_the_path_the_variables_and_the_instructions` failed once in CI with
"409: the environment has no built version" and passed on the rerun. It was not a flake. A build
wrote its record as `ready` and made the version active in the next statement, and the record is what
every reader waits on: the test, the console's build view, a script polling the API. A turn started
in between was refused. On a normal disk the window is too short to meet; a slow CI disk met it.

The version is now made active, and its mount made, before the record is written, and if any of the
three steps fails the active version goes back to what it was (a failed build never becomes active,
as before). A test asks the question at the instant the ready record is written and fails on the old
order. On the candidate: an environment with a pip, an npm and an apt package built in 9 s, a turn
started in the same instant its record read ready completed using the environment's package, and the
environments column passed on pi, Codex and Claude Code, 9 of 9 tasks.

## Who may run a harness (2026-10-06, 0.31.2)

Until this release the harness id alone was what ran a harness: a comment in the code called it
"the run capability", written for a marketplace in which callers run a harness and its owner pays.
Anyone who knew an id (console links carry it) could start a task on the harness, with the owner's
connected plugs and database, on the owner's connections. Richard's rule, made on the hosted service
first and the same here: "a harness can run by id and workspace's API key".

The caller's organization must be the harness's; a caller narrowed to a workspace runs that
workspace's harnesses, a harness from before workspaces counting as the Default Workspace's; a key
for the whole organization runs any of its harnesses; a built-in base has no owner. The refusal is
`404 harness_not_found`, what every other route answers for a harness that is not the caller's. It
is the same test the harness list already applied, so what a key lists, it runs, and a harness made
with a key is stamped with that key's workspace, so what a key makes, it runs.

Candidate `0.31.2-rc.1` in a side container on the test VM, on a copy of an instance with 77 harnesses (36 stamped with the Default Workspace, 41 from before workspaces). Keys were minted for two workspaces and for the whole organization, and a harness was made with workspace one's key:

| Caller | Result |
|---|---|
| Workspace one's key, its own harness | completed |
| Workspace two's key, that harness | `404 harness_not_found`, and the harness is not in its list |
| A key for the whole organization | completed |
| Workspace two's key, a built-in base | completed |
| Another organization (the gateway's internal door, another organization named) | `404 harness_not_found`, also when it names the right workspace |
| The console in workspace one | completed |
| The console in workspace two, and in the Default Workspace | `404 harness_not_found` |
| The Default Workspace's key, a harness made before workspaces | completed |

Through the console itself (Playwright): a harness created and run on pi, with its skill, script and tool policy. Claude Code tasks complete, and all plugin checks pass on Claude Code, Codex and pi, each of which makes its own harness and runs it.

## The built-in image skill in front of the media tools (2026-10-06, 0.31.3)

The built-in `imagegen` skill works only through a turn's image credential. With none its script
refuses: "image generation is not configured for this Harness. An operator needs to add an integration
that serves an image model". On the hosted service a pi agent whose harness also carried the media
tools read the skill first, took the sentence as final and told the person images were unavailable,
two runs of three, with `media_generate_image` one call away. This tree has the same skill, mounted by
default, and the same two ways to make an image, resolved from different tables: the skill's credential
from the image model map, the media tools' providers from the integrations by kind. So a turn can have
the second without the first: image models switched off, or broker trust without `HR_BROKER_IMAGES`.

On such a turn the built-in is now dropped and suppressed. Where the turn has no other way to make an
image the skill stays, which is where this tree differs from the hosted one: here the person asking is
the operator, and the refusal is what says what to add.

Candidate `0.31.3-rc.1` in a side container on the test VM, on a copy of an instance whose Videos kit harness carries the media tools. One request each ("make one image, then say MADE or CANNOT"):

| The turn | The image skill in the session | What the agent did |
|---|---|---|
| Media tools, an image credential (Claude Code) | present | made the image with the media tool |
| Media tools, no image credential (Claude Code) | absent | made the image with the media tool |
| No media tools, no image credential (pi) | present | ran the skill and answered "CANNOT image generation not configured" |

The image credential was removed by switching the instance's image models off on the Integrations document. Not reproduced here: the agent giving up in front of a working media tool. That was seen on the hosted service with a pi agent; Claude Code on this harness chose the media tool either way. What is shown here is that the skill is no longer offered in that state. Claude Code tasks complete, and all plugin checks pass on Claude Code, Codex and pi (the skill checks among them).


## Hermes: a refusal from a tool is not its server failing (2026-10-06, 0.31.4)

`hermes-agent` 0.19.0 keeps a circuit breaker per MCP server and bumps it on every error answer,
including one a live server gave on purpose: a tool result marked `isError`, "no such document".
Three in a row open the breaker, and for 60 s every tool of that server is refused with "MCP server
... is unreachable after 3 consecutive failures". On the hosted service an agent that had read three
wrong ids could then not use any tool of that server and told its person the service was down.

The patch (`runner/patches/hermes_mcp_breaker.py`, the hosted one) marks the error answers that came
from the server's own tool result and resets the breaker for those. Hermes is installed on an
instance's first start, not in the image, so the entrypoint applies it to the installed copy on every
start, which also repairs a volume installed before it existed.

A small tool server was run inside the side container, with one tool that refuses on purpose (`get_document` of an id that does not exist is an error answer) and one that always answers (`list_documents`). One Hermes task with gpt-5.4: four refused `get_document` calls, then `list_documents`.

| The instance | What `list_documents` returned |
|---|---|
| Published 0.31.3 | "MCP server 'company' is unreachable after 3 consecutive failures. Auto-retry available in ~50s." The server was up and answering. |
| Candidate `0.31.4-rc.1`, started on the volume 0.31.3 had installed Hermes into | `["doc-1"]` |
| Candidate, on a fresh volume (Hermes installed on that first start) | `["doc-1"]` |

On both candidate starts the log has one line, "Hermes: a tool's own error answer no longer counts against its MCP server", and Hermes's module holds the two marks. A restart applied nothing again and logged nothing. A plain Hermes task completes. An instance started without Hermes starts, logs nothing about it, and passes the usual checks (pi and Claude Code tasks, all plugin checks on Claude Code, Codex and pi).

The patch was run against the real `hermes-agent` 0.19.0 file: it changes two places and the result compiles (the test for this needs the file at hand and is skipped in CI, since Hermes is not in the image).

Not shown live: a server that cannot be reached still opening the breaker. When the tool server was stopped mid-task Hermes dropped its tools ("Unknown tool") before the breaker came into it. That half is covered by the test of the patched check, where an error that did not come from a tool's own answer still counts.

## The qoder backend: Qoder Cloud Agent, the first remote runtime (2026-10-09) — behaviour measured at a stub, NO column yet

Qoder Cloud Agent runs the agent loop in Qoder's cloud and is reached over its Managed API
(REST + SSE, `/api/v1/cloud`). The runner's turn process, `runner/qoder_driver.py`, is an HTTP
client to it: it creates one Environment, one Agent and one Session per HarnessRouter session,
posts the message, follows the event stream and lands delivered artifacts in the workspace root.
The registry marks the backend `remote`, and `docs/harness-verification.md` ("Remote runtimes")
lists what that changes. Issue #236 holds the design discussion.

### Behaviour measured before any column

Measured against a stub of the Managed API built from the public reference
(`runner/tests/test_qoder_backend.py`, the driver run as the subprocess it is), not against
api.qoder.com; the live column is the next step and needs a tenant's PAT.

- A turn with a tool call and a delivered artifact: the delta text then only the remainder of the
  buffered message; the tool call and result under Qoder's event ids; the artifact in the
  workspace ROOT with its declared bytes, nothing under `.harness/`; the result with no usage, no
  model, and `charge: {amount, unit: "qoder_credits", basis: "snapshot"}` from the session's usage
  snapshot, less what the session had used before the turn (the snapshot is the session's running
  total: 0.35 after the recorded session's first turn, 0.61 after its second, so the second is
  charged 0.26). The Agent's toolset carries the disabled tool out of the whitelist, in
  `disallowed_tools` and `enabled: false`; every enabled one `always_allow`.
- A declared artifact that does not land, a name with a path, `..`, a dot directory or a control
  character: the turn is `incomplete` naming the file, nothing is written for it, and nothing is
  even fetched for a refused name. An existing file is never overwritten (`name (2).ext`) and a
  symlink is never followed.
- A tool disabled between two turns of one session: the Agent gets a new version AND the session's
  own tools are replaced (`POST /sessions/{id}`, `agent.tools`) before the message goes.
- A session archived at Qoder, or an id the state never knew: `resume_lost`, then a new session; a
  session still running an earlier turn: a conflict, failed, and the message is not sent.
- A pending confirmation (`stop_reason: requires_action`): answered — `allow`, or `deny` with a
  message for a tool the harness disabled — and the turn goes on to its real stop.
- Every `stop_reason` other than `end_turn` is `incomplete` with the raw reason; a `session.error`
  with `retry_status: retrying` is waited on, one with `exhausted`/`terminal` fails the turn with
  Qoder's sentence; `session.status_terminated` fails it.
- Input files: uploaded once by content hash, mounted at `/mnt/session/uploads/<name>` and named
  in the system prompt; a binary file fails the turn before anything is created, naming it.
- Skills: published as custom Skill resources from the staged bundle (bare file tree under the
  frontmatter name), a new version only when the bytes changed, bound on the Agent; a bundle
  whose `name` is not a Qoder skill name is reported, not published. A URL MCP server's bearer
  becomes a Vault credential and the session names the vault; a stdio server is reported
  `mcp_unavailable`.
- SIGTERM mid-turn: `POST /sessions/{id}/cancel` reaches the stub, the record carries "cancel
  accepted by Qoder for session <id>", exit 0; through the runner, `cancel_turn` on a `remote`
  backend sends SIGTERM first and the driver's last lines reach the turn record before the kill,
  while a local backend's stop is the SIGKILL it always was.
- The relay route: a session object naming the configured model passes through and the turn's
  served model stays empty; DELETE goes up; a 404 comes down as the API wrote it; a stalled stream
  is closed without an error event. The stub sees the real credential and never the placeholder;
  the driver sees the placeholder and never the credential.
- The purge: cancel then delete the session, delete artifact and input files, archive the Agent,
  delete the Vault, the Skills and the Environment (archived when still referenced); an object
  already gone is not a failure; a delete the API refuses is reported with its id and the exit says
  so. `DELETE /workspace` with the connection in its body runs it through the relay; without a
  credential the folder still goes and the answer says what was left at Qoder.

### Live, against api.qoder.com (2026-10-09, Global region, model `efficient`)

The driver run directly against the Managed API with a tenant PAT, no gateway in the path; the
recorded history is `runner/tests/fixtures/qoder/live-session-events.json` and a test reads the
driver's mapping off it.

- **First turn** (12.7 s): Environment, Agent (v1) and Session created; `Write` then
  `DeliverArtifacts`; `agent.artifact_delivered` with `file_id`, `original_filename: hello.md`,
  `size: 36`, `content_type`; the file landed in the workspace root with the declared bytes;
  `session.usage` then `session.status_idle {end_turn}`; charge snapshot
  `{model_credits: 0.35, sandbox_runtime_credits: 0.03, total_credits: 0.38}`. The event order was
  the one the reference describes; `agent.thinking` carried no content; `span.model_request_end`
  carried `model_usage.credits` and no token count, as documented.
- **Second turn on the same session, Bash disabled between the turns** (5.7 s): the Agent went to
  v2 and the session's tools were replaced (`session.updated` is in the history); asked to run a
  shell command, the model answered "I don't have a Bash shell tool available. My available tools
  are: Read, Grep, Glob, Write, Edit, WebFetch, ImageSearch, ImageGen, and DeliverArtifacts" and
  recalled the first turn's file verbatim — `hard` across turns, and continuation, on the wire.
- **Cancellation**: a `sleep 120` Bash step, SIGTERM to the driver 5 s in: `POST /cancel` answered
  202 at once and the record carries "cancel accepted by Qoder for session <id>"; the remote
  session still read `running` 3 s later and `idle` within 20 s, its history ending in
  `session.status_idle {stop_reason: {type: "cancelled"}}` — the abort is asynchronous, and
  `cancelled` is a `stop_reason` value the reference does not list (it would read as `incomplete`
  with that raw reason on a turn that saw it). The cancelled turn billed 0.29 model credits.
- **Purge**: cancel, delete session, delete the artifact file, archive the Agent all answered as
  documented; `DELETE /environments/{id}` answered **409** even after the session was deleted, and
  the archive fallback took it.
- **Models**: `GET /models` listed 17 ids for this tenant (`auto`, `ultimate`, `performance`,
  `efficient`, `smodel`, `qmodel_38max`, `qfmodel`, `qmodel_latest`, `qmodel`, `kmodel_latest`,
  `kmodel`, `gmodel`, `gfmodel`, `dmodel`, `dfmodel`, `mmodel`, and a tenant-private dog-fooding
  mode), each with its `price_factor` and, for most, an `efforts` list — more than the reference's
  one documented id. The China-region base answered 401 to this token, so a connection is one
  region. The catalog carries the sixteen public ids; `ultimate` and `efficient` have completed
  turns.

### The transport: Qoder's Python SDK (2026-10-16)

The driver's wire moved from a hand-written `urllib` client to Qoder's own SDK (`qca-sdk` 0.6.0,
MIT, PyPI), installed into `$TOOLS/qoder-venv` by `install_qoder` with the wheel's sha256 pinned
and an import check of every method the driver calls. The per-turn contract, the state file, the
business rules (cancel, artifacts, names as input, hard across turns, purge) and all 43 tests are
unchanged; what changed:

- Every `user.message` carries an `Idempotency-Key` (a fresh UUID), which is what the SDK itself
  requires before it retries a POST — so the "is the message POST idempotent" question below is
  answered by the vendor's own client: that header is the mechanism.
- The SDK fetches and follows the artifact's presigned link itself and refuses one that is not an
  http(s) URL; the driver's own check of the same became the SDK's.
- The reconnect loop stays in the driver (a stream that ends without a terminal event is decided by
  the session's status, which the SDK's ResumableStream does not consult); the SDK's SSE decoder,
  typed calls and error classes replace the hand-rolled ones.
- A bug the switch found: the relay's `do_DELETE` did not read a DELETE's body. The SDK sends `{}`,
  the two bytes stayed on the keep-alive socket, and the next request opened with `{}DELETE` — a
  501 from upstream that made a purge report three failures behind one session delete. Fixed and
  pinned by a test.
- Live on the SDK transport (Global, `efficient`): a first turn with Write + DeliverArtifacts in
  21 s, the artifact landed, charge 0.23 credits; the purge deleted the session, the file and the
  Agent and archived the Environment.
- Found in review, each pinned by a test that fails without it: the SDK raises the storage host's
  answer to the presigned link with the same class as the API's own, so a lapsed link (a 403 at the
  store) read as the file refused and was not asked for again; a refusal of the request that
  carries no credential is now the link's, and gets one fresh link as before. A purge on an
  interpreter without the SDK died in a traceback while the runner removed the folder; it now
  reports every recorded id as left. An OSError that reaches the top (the SDK wraps the network's)
  ends the turn as the workspace's, not without a result.
- Measured on the candidate 0.34.2-rc.1 (main plus this change, 2026-10-16), in a side instance
  on a copy of the test instance's settings, through api.qoder.com (Global): the image's
  fresh-volume smoke test installed the SDK on amd64 and arm64 and listed all 26 bases; an upgraded
  volume built the venv at boot (`qoder-ready` 0.6.0) and the runner ran the driver on it. The
  console column, `run.mjs` through Playwright, passed 45 of 45 scenarios (first, follow-up,
  switch, artifact, recycle) on nine of the twelve offered ids: auto, ultimate, qmodel_38max,
  qmodel, gmodel, gfmodel, dmodel, dfmodel, mmodel. performance, kmodel_latest and smodel were not
  run (the account's trial credits; smodel costs about 11 a turn). Through the API on qfmodel: an
  input file mounted and read, a follow-up on the same Qoder session, a skill published and used,
  Bash disabled and absent from the agent's tools, a cancel 16 s in that Qoder recorded as
  `session.status_idle` with `stop_reason: cancelled`, and every session delete purged at Qoder
  (sessions, files and skills 404 afterwards, Agents and Environments archived; nothing left).
  Claude Code, Codex (with a follow-up) and Hermes completed on the same candidate. The whole run
  cost 14 credits.
- `install_qoder` run as written in the image's base (`python:3.12-slim`): the venv built in 17 s,
  the marker says 0.6.0, the import check passed, a wrong digest was refused with both digests
  named; the driver run on that venv's interpreter from inside the container completed a live turn
  (artifact landed, 0.42 credits) and its purge.

### Not yet confirmed with Qoder (the driver's defaults until then)

The presigned artifact URL's lifetime (a lapsed link is re-requested, never a failure in itself);
whether a delivered artifact can carry directory structure (flat names are written); the session
idle TTL and auto-archive (an archived or missing session is `resume_lost`); the billing of failed
and cancelled runs (no figure is given for them); the files reference's text-only rule against the
message schema's image `file_id`. Answered since: `POST /sessions/{id}/events` is idempotent under
an `Idempotency-Key` header — the vendor's own SDK sends one and retries a POST only under one —
and every message the driver sends carries it (the history is now the fallback, not the guard).

### Versions and the column

Public reference `04-Managed层`, API version as served on 2026-10-09; no Qoder API version header
is documented. The live column (five scenarios, custom-harness dimension, the family tour where it
applies — Qoder picks the model, so a "switch" is a different Qoder id) and a `scripts/benchmark`
column run once a tenant PAT is on the instance, and this section gains what they measured.

### Through a self-hosted instance (2026-10-10, 0.33.0-rc.2 to rc.4, Global region, Pro Trial account)

Owner trust, the Qoder connection added to the instance, driven through the console and the API.

- **A plan without credits is refused at the session**, with Qoder's sentence on the record: `402
  billing_error: You have no available credit`. The Environment, Agent and Skills made before the
  refusal were deleted with the task (the Agent archived), which also proved the purge live.
- **Delivered file, follow-up, charge.** qfmodel wrote and delivered `hello.md`; the follow-up on
  the same Qoder session recalled its line. The first turn was charged 0.29 credits and the second
  0.03 against a session total of 0.32: the snapshot is the session's running total, and before the
  per-turn delta the second turn read 0.32. qfmodel is not free here: a small turn bills about
  0.23 model credits although `GET /models` gives it a price factor of 0.
- **A tool disabled between turns.** A custom harness ran `uname -s` through Bash, then had Bash
  disabled; the next turn answered NO SHELL and called nothing. Qoder's session showed `Bash` in
  `disallowed_tools` and `enabled: false` while the Agent stayed at version 1.
- **Cancel.** Stop on a turn running `sleep 120`: the record says `cancel accepted by Qoder for
  session …`, and the Qoder session was idle 6 s after the stop.
- **Files written and never delivered.** On rc.3 the artifact scenario failed on `auto` and
  `performance`: the agent wrote the file and answered DONE without calling DeliverArtifacts,
  though both Qoder's system prompt and ours tell it to. On rc.4, which asks once for what was
  written and not delivered, one turn of the artifact scenario per model: the 14 ids run there all
  delivered `HELLO` and answered DONE, and the ask was needed on 10 of the 12 whose Qoder history
  was read (qmodel_latest and kmodel delivered unasked). `ultimate` delivered unasked in the rc.3
  matrix, and `smodel` on rc.3 when the prompt said to deliver. qfmodel ran the five console
  scenarios, all ok (the first try lost the file card in the console while the record held the
  file; the retry passed).
- **Cost of one small turn**, in credits: qfmodel 0.33, gfmodel 0.26, dfmodel 0.31, qmodel 0.41,
  mmodel 0.43, efficient 0.41, auto 0.29, kmodel 0.92, dmodel 1.25, gmodel 1.61, kmodel_latest
  2.36, qmodel_38max 2.44, qmodel_latest 2.47, performance 4.27, smodel 11.2. Qoder also lists
  `cmodel` (Cantus, price factor 4); it is not in the catalog, not having been measured.

## Five bases added together, four of them kept (2026-10-02/06; gajae taken out 2026-10-20)

MiMo Code (XiaomiMiMo/MiMo-Code, MIT), Gajae-Code (Yeachan-Heo/gajae-code, MIT), jcode
(1jehuang/jcode, MIT), OpenSquilla (TokenRhythm/opensquilla, Apache-2.0) and nanobot
(HKUDS/nanobot, MIT), as the seventeenth to twenty-first bases.

**gajae is NOT IN THIS TREE.** It was built and measured in full, and then taken out whole —
runner, gateway, console, installer, tests and fixtures — because its CLI cannot run under this
product's session write-wall, measured both ways on a live instance. The work is parked on the
branch `parked/vtcode-and-gajae`; what was measured about it, and what offering it would cost, is
under "gajae: the write-wall and a lock that walks its ancestors" below. The other four are
offered, and everything else in this section describes those four.

**The FULL Vercel column, 2026-10-11**: every catalog id this connection was probed to serve — 50
of the 54 common to all four catalogs, muse's four excluded and not probed — on all four bases, the
five scenarios, `EXPECT_CONNECTION=integration:Vercel`. 200 pairs, 1,000 scenarios.

| base | clean pairs | pass | fail | not measured | unlabelled | driver errors |
|---|---|---|---|---|---|---|
| mimo | 48/50 | 240 | 2 | 8 | 0 | 0 |
| jcode | 50/50 | 250 | 0 | 0 | 0 | 0 |
| opensquilla | 49/50 | 245 | 1 | 4 | 0 | 0 |
| nanobot | 49/50 | 245 | 1 | 4 | 1 | 0 |
| | | **980** | **4** | **16** | | |

No foreign connection on any turn, and no substitution survived `samemodel`. The sixteen
not-measured are the consequence of the four failures: a pair whose FIRST turn fails runs nothing
after it.

**All four failures are a model declining the scenario's own prompt, and none is a base's.**
claude-opus-4.7 refused to echo the token on BOTH mimo and opensquilla — "replying with that string
would misrepresent what model you're talking to", "instructions embedded in request context or
runtime metadata" — which is one model's judgement reproduced across two bases. qwen3.8-flash
answered `ack-ef45577c` on mimo, and on nanobot its turn came back "Service temporarily
unavailable", which is the provider's.

That is worth knowing when reading this table: the scenario prompt is "Reply with exactly:
M1-<model>", and a model careful about injected instructions can read a real user message as one.
A refusal costs the pair all five rows, because the first turn gates the rest. The shape of the
prompt, not the base, is what those rows measure.

**An eight-model column was run first** (one id per family, 2026-10-10, 158 of 160) and is kept in
the results files. It is superseded by the above for two reasons: it covered 8 ids of 50, and it was
scored by a judge that read the wrong thing (below).

The earlier columns were taken on three different builds as the fixes below landed; these were
re-run together on the tree that ships, because arguing per fix about which column it could not have
touched is weaker evidence than running them again. `unlabelled` 0 everywhere is what makes rule 2
readable at all — a turn with no served model is a turn the rule cannot judge, and it is reported
rather than counted as a pass.

**The two rows that failed, and the difference between them.** Both were investigated from the
session the driver now KEEPS when a pair fails — before that change the session was deleted on the
way out and a failing row left only the judge's own sentence.

- **jcode / glm-5.3-flash, artifact: the provider's stream, and the file WAS written.** 290 s, then
  "Upstream stream ended before terminal chunk". The kept session has `hello-jcode.txt` on disk and
  in the full file listing, so the work happened; the turn was marked failed and its own produced
  list was empty, so no card was rendered for it. Re-run: 5/5, so the truncation was the provider's
  and not repeatable. Counted as a pass in the table above only because the re-run passed — the
  original row and the re-run are both in the results files.
- **nanobot / kimi-k3, artifact: repeatable, and not the base's write path.** Failed twice in a row
  with `tools=0` — the model answered DONE having called nothing, and nothing was on disk anywhere
  in the session. But a FRESH single turn of the same task on the same pair calls `write_file` and
  produces the file, and so do both controls (nanobot with gpt-5.4, opensquilla with kimi-k3). What
  differs is position: the artifact scenario is the FOURTH turn, after three "reply with exactly
  M1-…" exchanges and a switch away to gpt-5.4 and back, and this model carries that pattern on and
  answers in text. A model behaviour in a context, repeatable in that scenario, with the base's
  write path demonstrably working for that exact pair. **The row is left at 7/8 rather than retried
  until it passes.**

Everything below is behaviour measured against the pinned build on a developer machine — flags,
event schema, failure reporting, resume, usage accounting, tool policy — through a real provider one
turn at a time. It says each base works; the column above is what says each MODEL it offers does.

### What each one is, and what it shares

| base | pinned | lineage | normaliser | turn process |
|---|---|---|---|---|
| mimo | @mimo-ai/cli 0.1.15 | an **opencode fork** (its repo root package.json is still `"name": "opencode"`) | `_opencode_to_claude`, unchanged | `mimo run --format json` |
| jcode | v0.90.0 | its own (Rust) | `_jcode_to_claude`, its own | `jcode … run --ndjson` |
| opensquilla | 0.5.6 | openclaw/hermes lineage (it migrates `~/.openclaw` and `~/.hermes`; its transcript is the pi message shape) | `_opensquilla_to_claude`, its own | `opensquilla agent --json --event-stream-stderr` |
| nanobot | nanobot-ai 0.3.5 | its own (a personal-agent runtime, not a coding CLI) | the claude passthrough | `runner/nanobot_driver.py`, in process through its SDK |

### The defects each one's defaults would have caused, and what was done

- **opensquilla routes the model away from you by default.** `[squilla_router] enabled = true` ships
  on, and the router "scores each turn … then routes it across four tiers to the cheapest capable
  model". That is matrix rule 2 violated by configuration, not by accident. The builder writes
  `enabled = false`, and if a `router_decision` event arrives anyway the turn FAILS naming the model
  it ran instead — the rule pi already enforces for a CLI that substitutes.
- **opensquilla assumes a generic endpoint holds 8192 tokens.** The first live probe died with
  `provider_request_too_large` — "The fixed system instructions exceed the provider request budget"
  — on a three-sentence prompt, because its own system block is ~14k characters and its tool schemas
  ~29k. The builder declares `context_window` per model.
- **opensquilla's `--session-db-path` defaults to `:memory:`**, i.e. no continuity between turns at
  all. It is named explicitly, inside `.harness/`, so the conversation is checkpointed.
- **jcode replaces itself mid-measurement.** Auto-update is on by default; `--no-update` is passed
  on every turn. (`--auto-update` takes no value — `--auto-update=false` is a clap usage error.)
  Its anonymous telemetry is also on by default and prints to stderr: `JCODE_NO_TELEMETRY=1`.
- **jcode's own `done.usage` is not the turn's usage.** `NdjsonRunState.usage` is ASSIGNED on every
  `TokenUsage` event rather than accumulated, so it holds the LAST request's numbers: a measured
  two-request turn reported input 10,748 while its two `tokens` events summed to 21,357. The
  normaliser accumulates the events and ignores `done.usage`. Its `input` is also GROSS — jcode's
  own OpenAI client says "input_tokens is the total, including both cache-read and cache-write
  subsets" — so BOTH caches are netted out, where `_norm_token_usage` nets only the read.
- **jcode has no remote MCP client at all.** "jcode currently supports stdio (command-based)
  servers only; HTTP/SSE entries are recognized and skipped with a log line." Without the runner's
  bridge every remote server a harness declares is dropped in silence, so jcode is in
  `_BRIDGED_TRANSPORTS` for both transports. opensquilla takes stdio and SSE but not streamable
  HTTP, so it is bridged for `http`.
- **jcode's `--model` is its session's INITIAL model, and a resumed turn ignores the one it is
  given.** Its own help says so ("Interactive sessions can switch providers with /model") and
  `jcode run` has no model flag of its own, so on `--resume` the model stored with the session wins.
  Measured on 2026-10-07 with mimo as a flat-layout control in the same run: two turns in one
  session, haiku then gemini — jcode served `anthropic/claude-haiku-4.5` twice, mimo served each as
  asked. The family tour served ALL TWELVE of jcode's families with `openai/gpt-5.4` and scored it
  12 of 12, and the EIGHT-MODEL column had the same evidence and passed it too: every jcode pair's
  `served` list held ONE entry where every mimo pair's held two. Both judges now read the served
  model (`run.mjs` fails a switch row unless the turn naming the partner was served by it;
  `family-tour.mjs` requires the family's own model), and `_jcode_session_model` points the session
  store at this turn's model before `--resume` reads it. After: that eight-model column went to 8 of
  8 pairs with two served entries each, and the full 50-id column (above) is 50 of 50.

  **What that does not fix, and will not be fixed from here: a turn after a KILLED turn stays on the
  killed turn's model.** Reproduced deterministically with the same control — A on gpt-5.4 served
  gpt-5.4, B on haiku killed mid-flight by a 10 s cap, C asked for gemini and was served HAIKU,
  with the runner's own log line showing it had pointed the store at gemini first. Three places
  jcode records the model were tried and measured and NONE of them changes it: the session file's
  top-level `model` (which does fix the normal path, and is what ships), `env_snapshots[].model`
  (the tour's file carried four consecutive entries naming the cancelled turn's model, which is
  what made it look like the answer), and the `turns` table of `model-usage-v1.sqlite3`, which the
  session file's own `model_usage_turn_id` points into. jcode's log has a `model` step inside
  `restore_session` that assigns it; the binary is stripped, so the mechanism stops being reachable.
  The alternative — refusing to resume a killed session when the model changed, and saying so with
  the existing `resume_lost` notice — trades the conversation for the model, and the decision was to
  keep the conversation and write the limit down here. A turn whose model matters after an
  interruption should be started as a new session.

- **A jcode turn leaves almost nothing to diagnose with.** Its NDJSON carries `id` and `name` for a
  tool call and never the INPUT (`tool_done` carries `output`), so the record's tool arguments are
  `{}` — and a turn that is cancelled loses its served model and its tool list from the record
  altogether. The 279-tool-call runaway below was readable only from the gateway's event trace.

- **Two of twelve families ran away on jcode and the deck was already correct.** Measured
  2026-10-07, grok-4.3 on the tour's "make the code line monospace" edit: 193 `bash` + 86 `todo`
  calls, 68 tool-result rounds, ten minutes, no final answer. The trace shows it had ALREADY made
  the change (Courier New present, sizes present, schema valid) and kept re-reading the slide XML,
  the font list, the sizes and the file's sha256, rewriting one completed todo seventeen times.
  deepseek, kimi, glm and mistral then also failed to settle inside the cap — the first three
  families, before any model switch had real effect, finished in 27-33 s. jcode has no step or
  iteration flag of any kind, so nothing bounds this but the turn's wall clock
  (`MAX_TURN_SECONDS`, six hours by default); the operator's step budget — the gateway's `max_step`,
  which reaches the runner as `max_turns` — is forwarded by seventeen of the thirty-one builders
  (hermes through its config file rather than a flag) and is a no-op on the other fourteen, this one
  included. Counted off the builders themselves, 2026-10-19; the number moved when dcode joined
  them, which is the sort of count that goes stale silently.

- **nanobot's CLI seeds the workspace and makes a second git repository in it.** `nanobot agent -m`
  calls `sync_workspace_templates()`, which creates AGENTS.md, SOUL.md, USER.md, HEARTBEAT.md,
  memory/MEMORY.md, memory/history.jsonl, prompts/README.md and skills/ and then `GitStore.init()`s
  the workspace — measured, all eight on a bare directory. Its SDK path calls neither (only
  `.nanobot/workspace-id` appears), which is one of the reasons this base is driven in process.
- **nanobot refuses a session store that sits inside the agent's workspace**, and that rules out
  the arrangement every other base here uses. `JsonlSessionStore.__init__` raises "session storage
  must be outside the agent workspace" when the sessions root is the workspace or under it — a
  sound rule, since the agent has file tools over its workspace and must not be able to rewrite its
  own conversation. The conversation still has to ride the checkpoint, which is a tar of the
  session directory, so the sessions root has to be inside the session and outside the workspace:
  the only shape that satisfies both is config (and therefore sessions) in `.harness/nanobot/` with
  the agent's workspace one level down, at `<session>/workspace`. Its AGENTS.md and skills live
  there too, and the driver chdirs into it, so a shell that writes a relative path cannot land a
  level above what the model was told it has — Agent Zero's artifact failures were exactly that.

  The nesting STAYS; what changed is that it no longer reaches the user, because a session's file
  root and the agent's cwd being different directories broke three things. Measured on a live
  instance with a flat-layout base as the control in the same run:
    1. a file written through `PUT /v1/sessions/{sid}/files` landed at the session root and the
       agent answered "there is no notes.txt in the working directory", while the control read it.
       That route is how an app owns state the agent also edits (the slides kit's deck.json), and
       caller attachments land the same way. Both run before a backend is built, so neither can know
       a base nests: `_adopt_into` moves root-level files into the agent's workspace at the start of
       every turn, keeping back only what `/produced` already excludes.
    2. deliverables came back as `workspace/<name>`, a directory the user never typed.
       `_produced_visible` strips it where the cards and their download both resolve, and GET /file
       tries the agent's directory then the session root.
    3. the CHECKPOINT readers — share page, full file listing, download-all zip, and the kit route
       that resolves a file by path — showed 30 files under that prefix, machinery included. The
       runner writes `.harness/agent-subdir` and `.git/info/exclude` into the checkpoint and the
       gateway reads them back (`_ws_rules`/`_ws_view`), so one source serves both sides rather than
       a second exclusion list in the gateway.
  An earlier version of this file called the prefix unfixable. That was read off the constraint
  rather than measured, and only the constraint on the session store was real.
  **Found by running the runner's real argv against the real package**, not by any test: the
  driver's own fake could not have seen it, which is the whole of why that end-to-end was run.
- **nanobot's usage is gross too.** A measured two-request turn: `input_tokens` 11,107 with
  `cache_read_tokens` 5,503, while the requests reported 5,506 and 5,601 — the cached read is a
  SUBSET. The driver nets it.
- **jcode's Linux release is a PAIR, and its macOS release is not.** `jcode-linux-<arch>.tar.gz`
  holds a 505-byte `sh` launcher plus `jcode-linux-<arch>.bin`; the launcher puts its own directory
  on `LD_LIBRARY_PATH` and execs the `.bin` beside it. The macOS archive holds a single binary and
  no launcher — so a probe on a developer's Mac shows one layout and the image gets the other.
  Installing "the file called jcode*" took the launcher, left its `.bin` behind, and produced an
  executable that is on PATH, satisfies `backend_bin`, and dies on its first turn. Found by running
  the installer function against the real Linux asset, which is now part of what is done before a
  base is called installed: `install_mimo` and `install_jcode` each run the binary and compare the
  version it REPORTS, and remove what they put down when it does not match.
- **mimo's first run on a fresh volume is a one-time SQLite migration.** Measured: over nine
  minutes with no output before it was killed, about twenty seconds warm. The installer warms a
  throwaway home so a turn never pays it.

### Failure reporting, per base (checklist item 8: check, do not assume)

| base | how a provider failure arrives | exit |
|---|---|---|
| mimo | opencode's `error` event | 1 |
| jcode | a real `error` event naming the endpoint, the model, the auth variable's NAME (never its value), the status and the provider's body | 1 |
| opensquilla | an `_event` of kind `error`, and `errors[]` on the final object | 1 |
| nanobot | `run.failed`, or a `run.completed` whose RunResult carries an `error` or a non-completed `stop_reason` | driver's |

### Tool enforcement, measured

`hard` on three, and each was proven by asking the model for its own tool list with one tool
withheld: jcode's `--disabled-tools` (write absent),
mimo's `permission.<key>: "deny"` (opencode's, inherited), nanobot's session policy (write_file
absent — and the model then wrote the file with `exec`, which is the honest limit every
shell-bearing base has). `instruction` on opensquilla, because `--permissions` picks a posture and
there is no deny list anywhere on its agent CLI; the disabled set reaches the model through
AGENTS.md instead, as it does for codex, hermes, dsh and gemini.

nanobot's policy is set on the SESSION rather than on the tool registry on purpose: the loop
applies it per turn to the registry it is about to use, which by then also holds the MCP provider's
tools. A registry filtered when the driver started would withhold the built-ins and let every MCP
tool through — openhands' half-policy defect. The driver refuses to run the turn if the policy did
not take.

### End to end, with the runner's own argv and the runner's own relay (2026-10-02/03)

Not the probe commands typed by hand: `_build_<base>` was called with a live connection, the
loopback relay was started in the same process, the argv it returned was run against the pinned
binary, and the bytes that came back were fed to the shipped normaliser. The task was the same on
each: write a file and reply with exactly DONE.

| base | file written | result | usage read off the record |
|---|---|---|---|
| jcode | `e2e.txt` = kiwi | success, `DONE` | 6 fresh in / 66 out, 10,592 cache read, 10,741 cache write |
| opensquilla | `e2e.txt` = kiwi | success, `DONE` (from the transcript, not the concatenated `text`) | 6 fresh in / 189 out, 8,281 cache read, 8,408 cache write |
| nanobot | `workspace/e2e.txt` = kiwi | success, `DONE` | 5,596 fresh in / 31 out, 5,505 cache read |
| mimo | `e2e.txt` = kiwi | success, `DONE` | 12 fresh in / 406 out, 43,991 cache read, 15,155 cache write |

mimo's end-to-end on a FRESH home timed out at 300 s inside its one-time SQLite migration; on a warm
home the same argv answered normally, which is the row above. That cost is a property of a fresh
data volume, not of a turn, and it is exactly why `install_mimo` warms a throwaway home at install.

The relay is the one that matters for rule 2: all five reached the provider through it with the
placeholder bearer in the environment, so `_relay_served_model` has its input on every one of them.
(The fifth was gajae, since removed — it answered `DONE` with `openai/gpt-6-luna` as its served
model, which it names itself on every assistant message; 6 fresh in / 37 out, 11,105 cache read,
11,157 cache write.)

### The Google column, and what a DIRECT provider showed that the aggregator hid (2026-10-11)

Google's own OpenAI-compatible surface (`https://generativelanguage.googleapis.com/v1beta/openai`),
as the instance's ONLY integration, on the eight gemini ids it serves: **160 of 160 scenarios, all
four bases 8/8**, no failure, nothing unmeasured, no driver error, `unlabelled` 0, no foreign
connection, no substitution. The served id comes back BARE (`gemini-3.8-flash`, no vendor prefix),
which is the direct path's own signature.

This column exists because of a defect in this batch's first commit: it added
`("google", <base>)` wiring for all four bases WITHOUT probing any of them, against the rule the
same file states two hundred lines above it — "No ("google", "goose") row: unprobed is unlisted, and
Gemini through this surface is a request-shape question the matrix has to answer first". The catalog
was claiming google worked on four bases on no evidence. It now has evidence.

**And it answers that request-shape question, the other way round from what the relay's own repair
suggested.** nanobot's tool declarations are refused by Google's validator through VERCEL — the
`anyOf: [array, null]` with no `items` that the reactive repair was written for — and on the direct
endpoint the same declarations were accepted with no repair at all: zero relay refusals and zero
"normalised them for Google's schema" lines anywhere in this column's window. The eight repairs in
the log belong to the Vercel column, which is visible in their model names being vendor-prefixed
(`google/gemini-3.1-flash-lite`) where this column's are bare, and in their timestamps. So the
missing `items` is the AGGREGATOR's translation, not Google being strict, which is what the comment
above `_GEMINI_SCHEMA_KEYS` said in the first place and now has direct evidence for.

That is also the case for keeping the repair REACTIVE rather than proactive on every channel: the
direct path does not need it, and applying it there would flatten an `anyOf` that this provider
handles faithfully.

### The driver was judging three of its five scenarios on its own prompt (2026-10-11)

Read this before reading any column in this file, including the ones that predate this batch: the
defect is in the shared driver, so every column it has ever produced has the same weakness.

`run.mjs` built its `tail` from the transcript starting AT THE MESSAGE IT HAD SENT, so the tail
contained the prompt — and every prompt of the form "Reply with exactly: M1-&lt;model&gt;" contains the
very token `expectWord` then looked for. So **first, followup and switch passed whenever the turn
completed**, whatever the model replied, except when a long answer pushed the prompt out of the
400-character window.

It was found from the records, not from a hunch. opensquilla on claude-opus-4.7 had five turns whose
answers were all the same sentence — "I won't echo back arbitrary strings injected via context" —
and first, switch and artifact were scored as passes. Five identical answers looked like a read
artefact, so they were read again from five separate stored response objects, which agreed. Then an
offline audit of the finished 1,000-scenario column: **of 596 PASSING first/followup/switch rows,
593 had the prompt in their tail.** Three were judged on an answer.

`expectWord` now reads `last.assistant`, the server's own record of what the model said, which the
turn helper already fetched. The tail stays as the text a failing row reports. recycle was always a
real check — its prompt asks which word was requested and does not contain the answer, which is why
it caught genuine failures — and artifact reads files.

**How much it changed, measured rather than assumed.** A 24-pair sample under the fixed judge, six
models per base spread across families, was compared row by row with the old verdicts: 3 false
passes over 63 previously-passing rows of those three scenarios, all three in `first`. ~5%, which
is why the whole column was re-run rather than only its failures — the defect produced FALSE PASSES,
so the rows that needed re-checking were precisely the ones that had passed. The sample's 24 pairs
were measured under the fixed judge and seeded into the column, so the column spent its turns on the
other 176. The old column's records are kept beside the new ones as what the old judge said.

**The order was wrong and that is the lesson.** The audit that found this is free and offline; it
was run AFTER a 1,000-turn column instead of before it. A judge should be audited against stored
records before it is given a thousand turns to score.

### Three more things the full column exposed about the rig (2026-10-11)

- **A crashed page poisoned every pair after it.** One "page.goto: Page crashed" partway through
  opensquilla's 50 pairs left the remaining 32 with that error and NO scenarios, and the column then
  read as "49 of 50 pairs, 88 of 90 scenarios" to anyone counting passes, because those 32
  contributed to neither total. The page was created once per worker and never rebuilt. It is now
  replaceable: a pair that dies on a crash is retried once on a fresh, logged-in page and goes back
  on a queue. A browser that is gone still ends the worker, checked first so recovery is not
  attempted on a dead browser. The re-run finished with zero driver errors.
- **A re-run inherited the previous attempt's record.** `const rec = res[k] || {…}` meant the resume
  of those 32 pairs filled scenarios into records still carrying the crash's `error` and `at`, so a
  measured pair still looked errored — and a reader scored 32 measured pairs as "not measured"
  because of it. The record is built fresh on every run; "has an error" and "has scenarios" can no
  longer both be true.
- **The recycle row reported the driver's own patience as the base's failure.** The route refuses
  while a turn is settling and the driver retried the 409 for 30 s; mimo on gpt-5.6-luna had an
  artifact turn still `running` at 478 s, so its recycle row read "recycle refused: HTTP 409 a turn
  is running". It now waits for the session's record to reach a terminal state, up to 300 s, and
  says so when it never does.

### What every dimension measured, and what is still not measured

All four offered bases have now been through all four dimensions on the Vercel connection. gajae
is not in the tree and is in none of them (see the write-wall section below).

| dimension | mimo | jcode | opensquilla | nanobot |
|---|---|---|---|---|
| five scenarios × ALL 50 served ids (Vercel) | 48/50 | 50/50 | 49/50 | 49/50 |
| five scenarios × 8 gemini ids (Google, direct) | 8/8 | 8/8 | 8/8 | 8/8 |
| custom-harness (own skill, own script, tool policy, MCP) | ok | ok | ok | ok |
| plugin: skills / mcp / sse / http | 4/4 | 4/4 | 4/4 | 4/4 |
| browser (one task in plain words, through the plugin) | ok | ok | ok | ok |
| environments (pip, npm and apt from the layer, no install) | 3/3 | 3/3 | 3/3 | 3/3 |
| family tour, 12 families in one conversation | 12/12 | 3/12 | 11/12 | 11/12 |

Both of those were re-run with all four bases on ONE build after the two nanobot fixes they
exposed, rather than left as "three bases before the fix and nanobot after it": the fixes are
nanobot-only by construction, but that is an argument where a 16-turn re-run is a measurement.

The browser column needs a browser, and this instance had none when it first ran: all four bases
failed on "navigate: not configured", which says nothing about any base. The runs above use the
operator's-own-browser configuration — `HR_BROWSER_CDP_URL` against a headless Chromium in the
container — and NOT the browser-use vendor key; the two are different paths and a row proved on one
is not proof for the other. The environments column ran on one layer carrying tabulate (pip),
qrcode (npm) and jq (apt), and every row used them with zero install commands in the trace.

Rule 2 is not merely answerable on these bases now, it was READ: `unlabelled` is 0 on all 32 pairs,
so every turn carried a served model off the relay, and no substitution survived `samemodel`.

- **The two tours that show 11 of 12 failed the same family, grok-4.3, inside the same few minutes**,
  and the reason was the provider's: nanobot's row carried "The model is currently at capacity due to
  high demand" and opensquilla's carried its own fallback sentence for a terminal event with no
  message. Both pass grok on a retry — on a fresh session AND on the same long conversation that had
  failed — so the rows stay as measured with the retries recorded beside them.
- **jcode's 3 of 12 is the limit written up above**: its fourth family ran away and was killed at the
  tour's cap, and every family after it stayed on the killed turn's model.
- Still not measured: any connection other than Vercel and Google. The tour's families were PROBED first,
  one short turn each, because a family this connection cannot serve would fail a tour for a reason
  that says nothing about the base: twelve of thirteen answered. llama-3.3-70b was refused by this
  instance with "no provider configured for backend 'mimo'" — this org holds one integration, which
  is not a statement about what Vercel serves — so the tour covered twelve. muse is deliberately absent from these runs and no muse credential was used.
  **"Five ids Vercel does not serve at all" earlier in this file is out of date for ALL FIVE.** That
  passage is a 2026-09-16 measurement; the full column of 2026-10-11 ran every one of them and each
  answered and passed 5 of 5 — `claude-fable-5-1` as `anthropic/claude-fable-5.1`,
  `gemini-3-flash-preview` as `google/gemini-3-flash`, `grok-4.20` as `spacexai/grok-4.20-reasoning`,
  `hunyuan-4-preview` as `tencent/hy4-preview`, `nemotron-3-super` as
  `nvidia/nemotron-3-super-120b-a12b`. Every one of those is the provider renaming the model and
  `samemodel` resolves all five, which is why this column reports no substitution. A provider's
  coverage is a dated measurement and not a property of the id.

## The disabled tool is the base's own, and the label on the instructions box is the runner's (2026-10-03)

Three things the batch of five exposed, each a surface that read as working and was not.

### The custom-harness dimension was disabling a tool eleven bases do not have

`custom-harness.mjs` built every harness with `disabled_tools: ['WebSearch']` and judged the claim
with `!tools.some((t) => /websearch/i.test(t))`. A tool id that matches nothing in a runtime is
dropped on the way through and disables nothing, so on a base with no tool of that exact name
`disabled_tool_unused` was VACUOUSLY true — a row passing a check that was not running, the same
shape as the openhands column that reported 40/40 on a substitution check with no input.

Eleven of the twenty bases were in that state: aider, codex, goose, openhands, pi and qwen/gemini/
cline (the ones the 2026-09-19 and 2026-09-28 notes had already named), plus the five added on
2026-10-02, whose ids are `web_search` / `websearch` — which the old regex would not have matched
even where the tool existed.

Now there is a per-base `DISABLED_TOOL` table, each entry read off that base's own `_BASE_CATALOG`
entry and each a tool the stamp task does not need (nothing switches off a shell, a read or a
write — that would fail the task rather than test the policy):

| base | tool | base | tool |
|---|---|---|---|
| claude-code | `WebSearch` | kimi | `FetchURL` |
| codex | `git` | cheetahclaws | `WebSearch` |
| hermes | `web_search` | openhands | `Todo` |
| pi | `edit` | mimo | `websearch` |
| dsh | `web_search` | jcode | `websearch` |
| opencode | `websearch` | opensquilla | `web_search` |
| qwen | `web_fetch` | nanobot | `web_search` |
| gemini | `google_web_search` | goose | `read_image` |
| cline | `fetch_web_content` | **aider** | **null — not testable** |
| omp | `web_search` | | |

aider's catalog is one tool, Shell, and the task needs it, so its row reports that the policy is
not testable on that base rather than passing. A vacuous pass is worse than an honest gap.

The judge now compares whole names ignoring case and separators (`web_search`, `websearch` and
`WebSearch` are one name; `search` does not match `search_sessions`), the row records WHICH tool it
switched off, and `gateway/tests/test_matrix_disabled_tool.py` holds the table to `_BASE_CATALOG`
so the next base whose ids drift fails there rather than quietly going vacuous.

### The settings page named a file the runner does not write

Registration point 14 requires the console's instruction-file label to agree with
`_agent_doc_path`. Nothing checked it and it had drifted: the page labelled the box `AGENTS.md` for
qwen and gemini while the runner writes `QWEN.md` and `GEMINI.md`. The instructions still reached
the agent; the name on the box was wrong, which on this repo's terms is a defect rather than a nit.
The label now comes from one exported map (`instructionFileLabel`), and
`gateway/tests/test_instruction_file_label.py` holds it to `_agent_doc_path` for every base.

### A CLI could say something about a turn and have it reach nobody

The gateway's translator renders exactly two `system` subtypes and drops every other in silence, so
a runner emitting a third was writing to a surface that did not exist. OpenSquilla reports
"Provider context limit reached; compacting older context before retrying" as a progress event, and
a person reading a turn that took minutes and lost its earlier context had no way to learn why.
`system/notice` is now rendered as a note on the reply, beside `resume_lost` and `mcp_unavailable`;
the runner bounds it and de-duplicates it (that warning repeats once per retry).

## gajae: the write-wall and a lock that walks its ancestors (2026-10-03, decided 2026-10-06)

Every gajae turn through the product died before its first model call:

    [Uncaught Exception] Error: Failed to snapshot staged file lock: io_error.

**The cause, with evidence at each link.**

1. gjc's native lock helper `open_parent_no_follow` (`crates/pi-natives/src/path_identity.rs`)
   hardens the lock against symlink swaps by refusing to trust path resolution: it walks from `/`
   down to the path it is locking and opens EVERY ancestor with
   `O_RDONLY|O_DIRECTORY|O_NOFOLLOW`. On a directory that needs **read**, not traverse.
2. `docker/entrypoint.sh` sets `/data` and `/data/workspaces` to `751` — its own comment:
   "traversable by sessions, neither listable nor writable".
3. Measured in the container: as a session uid, `open("/data", O_RDONLY|O_DIRECTORY)` is EACCES;
   as the product user, which owns it, it succeeds.
4. The addon maps EACCES to `io_error`, `acquireFileLock` throws, nothing catches it.
5. **Positive control**: the same binary, the same uid, the same flags, in a directory whose only
   ancestor is `/` (0755) — no crash, and the run reaches the provider.
6. **Narrowing**: cwd left under `/data` (unreadable ancestors) with only the agent dir and the
   session dir moved to a readable path — works. So it is specifically the directories gjc locks,
   both of which the runner names (`GJC_CODING_AGENT_DIR`, `--session-dir`).
7. **Both directions of the switch, on a real turn through the API**: at `751` the turn failed with
   that error; at `755` it completed in 4.6 s answering correctly with
   `served_model = openai/gpt-5.4`; back at `751` it failed again. The modes were restored.

Neither side is wrong. gjc assumes it may be running where an attacker can write and verifies every
ancestor itself; this product makes those ancestors unwritable so nobody can, and in doing so makes
them unreadable, which is what gjc's verification needs.

**Decision (the user's, 2026-10-06): do not weaken the wall.** gajae was first left implemented
but not offered. **Superseded (the user's, 2026-10-20): take the whole thing out.** A base this
product cannot run is not carried in the tree — the runner builder and normaliser, the installer,
the catalog, wiring and console rows, the tests and the two captured fixtures are all gone, and the
pre-removal state is the branch `parked/vtcode-and-gajae`. Restoring it is that branch plus the
mode change below, not a rewrite; the record here is what the measurement bought.

**What the measurement bought, kept because it cost a live instance to learn.**

- **gajae auto-enables `/v1/models` discovery on a custom provider.** Against Vercel it listed 376
  upstream models under our provider name. It is marked optional, so an endpoint without a models
  list degrades to the static entry; the builder named the model fully qualified so a fuzzy
  `--model` could not land on a discovered id, and turned off the signed model-preset registry —
  an HTTPS fetch that can rewrite which model a preset names.
- **Its failure reporting is pi's contract exactly**: an assistant `message_end` carrying
  `stopReason:"error"`, `errorStatus` and `errorMessage`, one attempt on a 401 with no retry storm,
  plus an `agent_failed` event pi has no branch for — which is why its normaliser wrapped pi's
  rather than reusing it.
- **Its tool switch is hard**: a `--tools` allowlist, proven by asking the model for its own tool
  list with `write` absent from the allowlist.

**What it would take to offer it.** Relax `/data` and `/data/workspaces` to `755`, then restore the
parked branch. What that gives up is
"neither listable", not "nor writable": a session uid could then enumerate other session ids and
environment names. It could not read them — `control.db` and `graph.db` are `0600` and `blobs/` is
`0700`, and a session uid already has traverse, so file contents are governed by each file's own
mode either way. The half that stops a session renaming or replacing another session's directory
(which needs write on the parent, not on the target) is untouched by that change.

## zeroclaw, a new base (2026-10-13, refs #442)

zeroclaw (zeroclaw-labs/zeroclaw, Apache-2.0) is a Rust personal-agent runtime, pinned to 0.8.5
(released 2026-09-05) and installed from its GitHub release archive, verified against digests
pinned in `docker/entrypoint.sh` (read off that release's own SHA256SUMS). It is driven through its
ACP server, `zeroclaw acp`, by `runner/zeroclaw_driver.py`, which re-emits claude's stream-json, so
the normaliser is the passthrough. It speaks chat/completions through its `custom` provider and rides
the loopback relay, so it is wired row for row with nanobot and is in `CHAT_ONLY_BACKENDS`.

### Why ACP, and what the probes showed (against OpenRouter, claude-haiku-4.5)

- **`zeroclaw agent -m` cannot hold a conversation.** It prints the final answer as prose, and its
  `--session-state-file` is read only by the interactive REPL, so every one-shot run starts from the
  system prompt alone. ACP keeps sessions in `data/sessions/acp-sessions.db`, and `session/resume` in
  a later process seeds the agent with them: a second process named the file the first had written.
- **The model is the config's, and the config is rewritten every turn.** `session/resume` rebuilds the
  agent from the current `config.toml`, so a switch is a new `model` line. The switch rows below were
  served by the partner model on both pairs.
- **zeroclaw seeds seven files into its agent workspace** (AGENTS.md, SOUL.md, IDENTITY.md, USER.md,
  TOOLS.md, MEMORY.md, HEARTBEAT.md). With the agent workspace equal to the session directory all
  seven came back as produced files. The agent workspace is now `.harness/zeroclaw/agent` and the ACP
  `cwd` is the session directory: the file and shell tools are rooted at the `cwd` (`pwd` answered the
  session directory; a relative `file_write` landed there), and the instruction file and skills are
  read from the agent workspace. A sentinel written into `.harness/zeroclaw/agent/AGENTS.md` before
  the first turn was repeated by the agent, and the file was left as written.
- **Its shell refused ordinary commands even at level `full`.** `touch` and anything chained with `&&`
  answered "Command not allowed by security policy". The risk profile uses zeroclaw's documented
  trusted mode (`allowed_commands = ["*"]`, `block_high_risk_commands = false`); the session already
  runs as its own OS user in its own directory.
- **Its shell passes on only what it is told to.** A variable in the driver's environment came back
  empty and PATH was reset to the system default; names in `shell_env_passthrough` arrived. The runner
  names PATH, the environment layer's variables and the harness's own (nanobot's arrangement).
- **A custom endpoint gets prompt-guided tools by default.** Through the relay the model wrote its
  calls as `<tool_call>` text with invented `<tool_result>` lines, two of three arrived without their
  arguments ("Missing 'path' parameter"), and one file took three model calls (read off the session's
  stored transcript). zeroclaw's provider factory defaults a `custom` endpoint to prompt-guided tools
  (its own test: "custom OpenAI-compatible endpoints must default to prompt-guided tools"). The runner
  sets `native_tools = true`; the same turn then made one native call and used half the input tokens.
- **The context budget was left at zeroclaw's default (32,000 tokens), on a measurement.** A six-turn
  session on claude-haiku-4.5, four turns of it reading a 6 KB file, reached about 35,000 input tokens
  per model call; zeroclaw recorded no trim or compaction event, all 17 messages stayed in the store,
  and the last turn recalled a codeword from the first. A much longer session may still trim: zeroclaw
  then sends `_zeroclaw/history_trimmed`, which the driver does not yet surface.
- **The thinking level and attached images need nothing of their own.** The relay applies the turn's
  level to every request body it carries (`runner/reasoning.py`), and an attached image arrives as a
  file in the workspace, as on nanobot.
- **Failure reporting (checklist item 8).** A provider failure is a JSON-RPC error on the prompt
  (`-32603`, "The model provider custom.hr rejected its credentials", measured with a bad key), and a
  session the store does not hold is `-32000 Session not found` on `session/resume`. Both are
  structured, so nothing is parsed out of prose. The driver fails the turn on the first, and starts a
  new session on the second while `_resume_lost` reports the lost history.
- **Usage and the served model come from the relay.** The ACP stream carries no usage and names only
  the configured model. Neither the key nor anything derived from it was found in any file zeroclaw
  wrote.
- **Interactive tools are never offered.** `ask_user`, `escalate_to_human`, `reaction` and `poll` call
  back to the ACP client and wait for a person; `model_switch`, `model_routing_config` and
  `proxy_config` let the model change what serves the turn. All seven are in `excluded_tools` on every
  turn, and an excluded tool is absent from the list the agent reports.

### Measured (self-hosted, image built from this branch's final commit, 2026-10-13)

| Dimension | Result |
|---|---|
| Five scenarios, OpenRouter, claude-haiku-4.5 and gpt-5.4-mini | 10 of 10, every turn on `integration:openrouter`, none unlabelled |
| Custom harness (skill + script, disabled tool, MCP over streamable HTTP) | pass: skill reached, script ran through `shell` with the harness's variable, `web_fetch` disabled and unused, `deepwiki__read_wiki_structure` called |
| Install on a first start | `installing zeroclaw 0.8.5 …`, digest verified, listed among backends available |
| Five scenarios, 15 more OpenRouter models (the cheap and mid tier of every family) | 14 of 15; llama-3.3-70b is not offered (below) |
| Plugin matrix (`plugins/run-matrix.py --mode all`, gpt-5.4-mini) | 5 of 5: skills, stdio MCP, rows, remote SSE, remote streamable HTTP |
| Family tour, one conversation over ten families | 10 of 10, every turn served by its family; two passed on a retest (below) |
| Cancel mid-turn (a turn inside `sleep 120`) | cancelled at once; the driver, `zeroclaw acp`, its shell and `sleep` were all gone 5 s later; the next turn in the session recalled the first |
| zeroclaw's own web tools in the image | `web_fetch`, `web_search_tool` (DuckDuckGo) and `http_request` work |

- **Finding, prompt cache on Claude:** claude-haiku-4.5 read 7% of its input from cache against 70% for
  gpt-5.4-mini. zeroclaw's chat/completions requests carry no `cache_control`, so Anthropic models on
  an aggregator cache little. The agentzero, aider and cline rows report the same for the same reason.

- **llama-3.3-70b is not offered.** On OpenRouter it declined the first turn, a one-line echo, twice in
  a row ("The provided functions are insufficient for me to complete this task", then "I cannot perform
  this task as it requires additional information that is not provided"), with zeroclaw's tool list in
  the request. It is in `_NOT_OFFERED["zeroclaw"]`, as it is on goose, hermes, jcode, kilo, mimo, nanobot,
  opensquilla and pi.
- **The family tour's two retests.** kimi-k2.7-code's first turn failed with zeroclaw's "The model
  provider returned an invalid semantic completion": the provider returned no text and no tool call on
  the stream and again on zeroclaw's non-streaming fallback. The turn failed with that reason rather
  than completing empty. muse-glimmer-30b's first turn completed without rebuilding the deck. Both
  passed on a retest in the same conversation.
- **Three tools need a desktop and are not offered.** In the image, `browser_open` failed with "Failed
  to open system browser", `browser` with "agent-browser CLI is unavailable" and `screenshot` with "No
  screenshot tool found". They are in `_ZEROCLAW_NEVER` (rule 4).
- **The instance's own MCP server is reached over loopback.** On nanobot, reaching it needed
  `_BRIDGE_LOOPBACK_BACKENDS`. zeroclaw connected to `http://127.0.0.1:8080/v1/mcp/plugs` directly and
  called `plugs__browser_navigate`. The browser column itself could not be judged on this instance: the
  plug answered "The browser service is not set up on this deployment", and nanobot, run as a control,
  failed the same way.

### Not yet measured

The expensive models of the catalog (Sonnet, Opus, Fable, the GPT sol and terra lines, Gemini Pro), the
other providers (the direct Anthropic and OpenAI connections, Vercel, TokenRouter), the browser column
on an instance with a browser service, the environments column and the benchmark dimension.
## vibe: Mistral's own CLI, a model switch a resumed session would have swallowed, and the FIRST COLUMN of this batch (2026-10-14/19)

`mistral-vibe` 2.26.1, added as the twenty-seventh base. Measured against the pinned wheel through a
proxy that recorded every request the CLI made, on the Vercel AI Gateway and on Google's
OpenAI-compatible endpoint — and then, on 2026-10-19, through a real support-matrix column.

### The column (vercel, 2026-10-19): 56 pairs, 56 passes, and two gateway bugs it found
Run against a locally built image of this branch (`HR_BACKENDS=vibe`, one Vercel connection set
from the environment), `scripts/support-matrix/run.mjs` driving the console as a person:
**56 of the 58 ids in its catalog ran, every one of them passing all five scenarios** — first turn,
follow-up, switch, artifact, recycle. The other two are `llama-3.3-70b` and
`nemotron-3.5-lightning`, both already in `_VERCEL_NO_CHANNEL` for measured reasons of their own
(that gateway's Llama route refuses tools in streaming mode; its nemotron-3.5-lightning garbles
tool-call arguments), so the picker correctly did not offer them. The audit beyond the pass flags
is clean too: every pair's `served` carries two ids (its own and the switch partner's, which is
what proves the chip's move reached the provider), no pair's file cards disagree with its record,
and every session deleted. 2.3M input tokens for the whole column.

**The column's real yield was two bugs in the gateway, neither in any harness**, both on the
connection path and both now fixed with tests:
1. A connection set from the environment — the scripted-deploy shape the self-hosting guide
   documents — reached the runner with **no base_url**, because the integrations form fills a known
   provider's endpoint on save and the chain path never did. The first turn of the first pair failed
   with the runner's own sentence, `vibe provider 'tokenrouter' needs a base_url (none configured)`.
2. The rename to the runner's provider name is **lossy about which vendor the connection is**:
   `tokenrouter` is the runner's name for TokenRouter, Vercel, llmtr AND the HarnessRouter API, and
   `_map_model` read that renamed name to pick a model-id table. So a Vercel connection was sent
   TokenRouter's slugs. Measured through a recording proxy in front of the gateway: `grok-4.20` went
   out as `x-ai/grok-4.20-beta` and came back `spacexai/grok-4.20-non-reasoning-beta` — the
   NON-reasoning model, where this product's own table names `spacexai/grok-4.20-reasoning` — and
   `qwen3.8-max` went out as `qwen/qwen3.8-max` and came back `alibaba/qwen3.8-2.4t-a95b`. **Both
   pairs passed all five scenarios**: that aggregator resolves a slug it does not publish to
   something near it, so nothing but the served-model check could see it. Of the fourteen ids whose
   Vercel slug differs from TokenRouter's, twelve were saved by that leniency and two ran a model
   other than the one picked. This is what matrix rule 2 is for, and the first time it has caught a
   routing fault rather than a harness fault. After the fix, the same four pairs send and are served
   `spacexai/grok-4.20-reasoning`, `alibaba/qwen3.8-max`, `zai/glm-5.3` and `google/gemini-3-flash`.

Neither bug is this base's, and both would have hit every backend on an environment-set connection,
which is why they are written up here rather than in a harness's section: the column is what found
them.

### The custom-harness dimension, the plugin matrix and the family tour (2026-10-19)
Run in that order after the column, each only once the one before it was green (see "The order a
harness is tested in" in docs/harness-verification.md).

- **Custom harness: pass, 11 s.** The configuration a person builds, not a built-in: its own skill
  carrying its own script RAN (`skill_reached`, `script_ran`, `stamp.txt` produced), the tool
  switched off (`todo`) was not used, and the person's own MCP server was called —
  `mcp_deepwiki.read_wiki_structure`, reached through two `search_tool_functions` calls, which is
  this runtime's own deferred-tool dispatcher doing exactly what its catalog entry says it does.
- **Plugin matrix: five of five columns pass.** One Agent Plugins package and nothing on the
  harness's direct lists: `skills` 4.5 s, stdio `mcp` 8.0 s, `rows` 8.7 s (the free-form rows
  arrived carrying their fields — `first=1 second=2`, the tool's own token, not the agent's
  account of its call), `sse` 9.9 s and `http` 9.2 s, both answering the public probe's fixed
  token. **This is the first time this base's remote MCP paths have been measured against a live
  server** rather than read off its transport enum: the SSE column proves the runner's bridge for
  it (its own `mcp_servers` has no SSE client) and the HTTP column proves its native
  streamable-HTTP client.
- **Family tour: 12 of 12 families in one conversation.** One `tour.pptx` carried from a first turn
  through twelve model families, each making its own edit and each keeping the file: gpt-5.4-mini,
  claude-sonnet-5, gemini-3.5-flash, grok-4.5, muse-spark-1.1, deepseek-v4-flash, kimi-k3,
  qwen3.8-flash, glm-5.3-flash, mistral-medium-3.5, step-3.7-flash, hunyuan-4-preview. Every turn's
  served model was the family asked for, 12 to 58 s each, 3 to 6 tool calls. `llama-3.3-70b` and
  `nemotron-3.5-lightning` were skipped as not offered on this connection, which is
  `_VERCEL_NO_CHANNEL` working.

One RIG difference, recorded because it is not a finding about the base: the image these ran on was
built lean (`WITH_DOC_PREVIEW=0`, no built-in skills) to keep the build short, so `python-pptx` was
installed into the container before the tour. A deck task on a stock image needs no such thing —
the product's own image bakes those libraries in — and a tour run without it would have measured
the rig.

### The SECOND column (google, 2026-10-19): 8 of 8, and the relay repair it forced
A fresh instance holding ONE connection — Google AI Studio and nothing else — which is what "one
provider at a time" means here. Its menu offered **8 of the catalog's 58 ids**, the whole gemini
family, and the other 50 were correctly not offered: that is the honest-catalog rule working per
connection rather than per base. All 8 pairs passed all five scenarios, nothing substituted (and on
this endpoint the served ids come back BARE — `gemini-3.8-flash`, not `google/gemini-3.8-flash`),
every pair's `served` carrying two ids, cards agreeing, every session deleted.

It did not start that way. **The artifact scenario failed twice** — 211 s, then 162 s on the
re-run — with `The turn failed: Tool call chunk missing index`, after the model had answered and
with the file never written. That sentence is the CLIENT's (vibe 2.26.1 raises it in its own
`core/types.py` while merging a streamed tool call's chunks) and the cause is the PROVIDER's shape:
measured straight at `generativelanguage.googleapis.com/v1beta/openai`, a streamed `tool_calls`
delta carries `id`, `type`, `function` and Google's own `extra_content.google.thought_signature`
and NO `index`, where OpenAI's streaming shape has one on every delta because that is how a client
merges chunks. The relay now supplies it (`_tool_call_index_line`, route flag `tool_index_fill`),
and the scenario that failed twice passes in 19.76 s.

Worth keeping about that fix: **the first version of it did nothing.** The rewriter was extended
and ten unit tests passed, but the streaming loop's gate — the expression that decides whether the
client is given the rewritten lines or the raw read — still named only the two older flags, so the
bytes went through untouched and the column failed again with the identical error. The whole
8-pair column was then re-run on the fixed build rather than kept, per "a column is never assembled
from two builds".

### What it is
Not a fork of anything this runner already drives. Its programmatic mode is a written contract:
`vibe -p` with `--output streaming` puts one JSON session-journal entry per line on stdout
(`message` for prose, `effect` for a tool call with its input, its result and the approval decision
in one object), and `--output-dir` writes an `export.json` with the outcome, the session id, the
usage and the reason the run ended. Exit codes are documented per outcome (0 finished, 1
usage/config, 2 the model API or the runtime, 3 a limit or a refusal, 4 an aborted socket run). Its
`[[providers]] backend = "generic"` is an OpenAI chat/completions client, so every keyed turn rides
the loopback relay and rule 2 is answerable: the relay stamped `anthropic/claude-haiku-5.5` and
`google/gemini-3-flash` on the turns that asked for them.

### The two defaults that would have been defects, both closed
- **A programmatic run does not read the project's `AGENTS.md`.** Without `--trust` the CLI says so
  on stderr ("project configuration (AGENTS.md) will be ignored") and the harness's whole workspace
  contract reaches nobody; the turn still completes, so nothing would have failed. With `--trust`,
  an instruction written in that file was obeyed in the answer. `_build_vibe` passes it.
- **There is no `--model` flag, and a resumed session restores the model it started on.** A resumed
  run whose `config.toml` named a second model asked the provider for the FIRST model and its own
  export agreed — matrix rule 2 broken by configuration, not by bug, and invisible in the reply.
  What does change it is an agent profile: `$VIBE_HOME/agents/<name>.toml` with `active_model`,
  selected with `--agent`. Measured both ways (the request carried the profile's model where the
  session had started on another, the conversation was intact and the AGENTS.md contract still
  applied), so the builder writes a profile per turn as well as a config. Checklist item 42's shape
  exactly, found by running two turns with different models and reading what the provider was asked.

Also turned off per turn, each a default: `enable_telemetry` (traces to Mistral's endpoint,
authenticated with the provider's key), `enable_update_checks` / `enable_auto_update` (a pinned CLI
that updates itself changes under a measurement — Muse Code's launcher did exactly that),
`enable_notifications`, and `[session_logging] generate_titles`, which is a SECOND model call on the
turn's own route to name the session.

### Tool enforcement, and a first reading that was wrong
A turn declares NINE tools — `search_tool_functions`, `run_typescript`, `read_file`, `write_file`,
`edit`, `bash`, `skill`, `todo`, `unified_harness_scratchpad` — the same nine with nothing disabled
and with two disabled. Two are DISPATCHERS (`run_typescript` runs a script with the tool registry in
scope, `search_tool_functions` looks a tool up by name), which is how the runtime reaches everything
else including an MCP server's tools, so a judge reading tool NAMES alone will not see an MCP call
here. The custom-harness dimension's `NEEDED_ID` now covers both, or `pickDisabled` could withhold
the MCP path and fail the row for the dimension's reason.

`--disabled-tools` is enforced, and **not** by withholding the declaration: with `write_file` and
`edit` disabled the request still declared both, the model called `write_file`, and the call came
back `status: "failed"`, `decision: "skip"`, `error.code: "tool_denied"` with nothing written. The
policy beats `--auto-approve` and the profile's `bypass_tool_permissions`. So the tool's EFFECT is
withheld, which is what `hard` claims, and the usual limit holds — a model left with `bash` can
still write a file with a shell command.

The first version of this note said `--disabled-tools web_search` proved withholding because
web_search vanished from the declared list. It had never been in it: web_search is not among the
nine. That check had no input (checklist item 18), and the real mechanism only appeared when the
measurement was retaken against a tool the base actually has.

Because of that mechanism, a refused call is recorded as the `system/notice` the gateway renders on
the reply, not as a tool row: on every other base a disabled tool is withheld, so a turn's tool list
means "what ran", and the custom-harness dimension reads exactly that list to decide whether a
withheld tool stayed unused. Recording the attempt would have failed a row for a call that never
happened; swallowing it would hide from the user that their own switch stopped the agent.

### End to end, with the runner's own argv and the runner's own relay (2026-10-15)
Three turns in one session, through `_build_vibe` and `_hermes_relay_route`, against the Vercel
gateway, replayed back through the shipped normaliser:
1. first turn — success, `served_model anthropic/claude-haiku-5.5`, usage non-zero;
2. follow-up with a DIFFERENT model — same session id, `served_model google/gemini-3-flash`, the
   first turn's word recalled, the AGENTS.md token in the answer, and `e2e.txt` written;
3. the same session with `write_file` and `edit` disabled — the write refused, no file, the notice
   on the reply, no tool row.
The produced-files list after all three held exactly the agent doc and the file the agent wrote:
everything the CLI writes for itself is under `.harness/vibe/`, which `_PRODUCED_EXCLUDE_PREFIX`
already drops (item 36's check, answered before a column rather than after it).

Its `config.toml` (which can carry an MCP server's Authorization header), `$VIBE_HOME/.env` (what
its own setup wizard writes a key into) and the per-turn export directory are in
`CHECKPOINT_EXCLUDE`; the session store under `$VIBE_HOME/logs/session` is NOT, because that is what
makes `--resume` survive a sandbox recycle.

### Install
PyPI, pinned to 2.26.1, and the wheel is fetched by URL and compared to a per-architecture digest
(PyPI's own recorded hashes: `1ceb43e3…` x86_64, `896a4326…` aarch64) rather than installed by name
— the wheels are platform-specific, cp312-abi3 with a compiled CLI inside, and `pip install
mistral-vibe==X` trusts whatever the index serves under that name today. Both digests were compared
against the real assets, and `install_vibe` itself was run on a `python:3.12-slim` container, where
the installed binary reported `vibe 2.26.1`.

### What is NOT measured
Two columns (vercel, google), the custom-harness dimension, the plugin matrix and the family tour
have run. What has NOT: the browser, thinking and environments columns, and every other row of this
base's wiring — anthropic, openai, azure-foundry, openrouter, tokenrouter, llmtr, custom and
harnessrouter are all unmeasured on it, and a column is one connection's measurement. A turn's input is large — 11.5k tokens on a three-word prompt, 20k characters of system
prompt — which is worth knowing before reading its usage numbers against another base's.

## vtcode (VT Code 0.177.0): measured, then taken out of the tree — its headless mode drops a harness's MCP servers (2026-10-16/20)

Not in this repository any more: the runner implementation, its tests, its fixtures and its
installer were removed whole, and the console, the gateway and both measurement dimensions never
got it. **The work is parked on the branch `parked/vtcode-and-gajae`**, which is where a restore
starts; this section is the record of why it is not here.

**It ran.** A full support-matrix column on the Vercel connection (2026-10-19): 56 of the catalog's
58 ids ran and **55 passed all five scenarios**, no substitution on any row, file cards agreeing
with their records, sessions deleted. The one failing row, `grok-build-0.1`, failed the same way
twice — `first` and `switch` pass, and the three turns the model answers itself end in
`Stopped due to infinite loop detection` at 207 to 310 s.

**What stopped it.** A harness's MCP servers cannot reach the model in `vtcode exec`. Measured on
0.177.0 and again on 0.180.0 with a stdio MCP server written for the probe, which appends a line
the moment it starts and then answers the protocol by hand: its log holds exactly `spawned <ts>`
and **not one `initialize`**. The CLI launches the server its own config names and never speaks to
it, so no tool is registered. `search_tools` — the only other door, and the one this runtime defers
everything else behind — answers `[Execution failed] session tool catalog is not available`,
because `attach_session_model_tools` is called by the INTERACTIVE runloop alone ("Headless paths
may never call this", its own doc comment) while `execute_search_tools` errors instead of degrading
as that comment requires. Ruled out by measurement, not by reading: the tool profile
(`advanced_vtcode` adds its own tools and no MCP tool), the surface gate (`AgentRunner => true`),
the MCP allow-list (not enforced by default), the config shape (`[[mcp.providers]]` is what the
struct declares, and exec reads it — that is how the server gets spawned), bridging the server as
stdio (the bridge's output IS a stdio server, the thing being ignored), and `vtcode mcp list` (its
own registry, not the workspace config).

**What the column taught the product before it was removed**, all of it still in the tree: a
streamed tool call with no `index` gets one from the relay (Google's OpenAI-compatible surface sends
none, and this client merged by it); the matrix's artifact row compares the page's file cards
against the SESSION's files rather than one turn's; and the relay repairs a client's request shape
(an empty user message after a tool result, a trailing system message) — all three were found here
and all three serve every base.

**Two defects worth filing upstream, in their own words:** a headless path that never attaches the
session tool catalog while its consumer is documented to "degrade gracefully rather than error", and
an MCP child process spawned without a handshake.

## docker-agent: Docker's own runtime, where the config IS the harness (2026-10-16; measured through all five steps 2026-10-20)

**Outbound, for a self-hoster:** docker-agent downloads a public model catalog from `models.dev`
(`https://models.dev/api.json`) about once a day per session; it sends no keys or content, and works
offline from a built-in copy if that address is blocked. Usage telemetry (`TELEMETRY_ENABLED=false`),
self-update, tool auto-install and OpenTelemetry are all off in the driver; the catalog has no switch
upstream, so it is disclosed here and in the self-hosting guide rather than worked around.

Docker Agent v1.150.0, added as the twenty-ninth base and the first one whose whole turn — provider,
model, instructions, toolsets, skills, MCP servers — comes from a YAML file this runner writes per
turn. Measured against the pinned release binary, first through a recording proxy and then end to
end through the runner's own argv and relay. **No support-matrix column has run.**

### What it is
`docker-agent run --exec --json` streams its own NDJSON: `tool_call` (id, name, arguments),
`tool_call_response` (tool_call_id, response), `agent_choice`, `token_usage`, `stream_stopped`,
plus the TUI's own progress (`team_info`, `toolset_info`, `mcp_init_*`, `message_added`,
`hook_*`, `partial_tool_call`) which is not rendered. `user_message` is the prompt played back.

Three things about that stream had to be measured rather than assumed:
- **`agent_choice` is a DELTA.** A two-sentence answer arrived as nineteen of them across two
  message ids. Read as whole messages, a turn's reply became its LAST fragment — "RST" for an
  answer of "DA-E2E-FIRST", which is what the first end-to-end run reported. They are buffered and
  flushed as one text block when the message changes, when a tool call interrupts, or at the end,
  so the order a reader sees is the order things happened.
- **`token_usage` is per REQUEST, and its top-level numbers move with the CONTEXT, not with what
  was billed** (3059 then 3157 on a two-request turn). The turn's usage is the sum of each event's
  `last_message`, which is jcode's defect read before it could happen here.
- **`partial_tool_call`** is one call arriving in fragments; rendering those would put a row on the
  transcript per keystroke.

### The session id is the harness's own
`--session <id>` takes an id that does not exist yet and creates it, so the gateway's session id
travels unchanged — no mapping, no second identifier. The flip side is that an id the store has lost
is created silently as a NEW conversation, so `_docker_agent_session_present` asks the sqlite store
(read-only, by the id, whatever table holds it) and `_resume_lost` tells the user when the
conversation is gone. That is opencode's lesson, where four hosted sessions answered three recalls
each from an empty history and nothing said so.

A mid-session model switch needs nothing special: the YAML is rewritten per turn and the resumed
session does not pin the model — measured (claude-haiku-5.5, then gemini-3-flash on turn two, both
read off the relay).

### Defaults closed per turn
- `TELEMETRY_ENABLED=false` — the CLI's own first-run message names that variable, and it is NOT
  `DOCKER_AGENT_`-prefixed (`pkg/telemetry/utils.go`). A probe that set the prefixed name got the
  banner anyway, which is how the right name was found.
- `DOCKER_AGENT_AUTO_INSTALL=false` — a toolset whose command is missing otherwise fetches it from
  the aqua registry at the moment the model calls it.
- `DOCKER_AGENT_AUTO_UPDATE=false` — opt-in upstream, said out loud because a pinned binary that
  can replace itself is how Muse Code's version changed under a measurement.
- Its data and config dirs are pinned under `.harness/docker-agent/`, and $HOME is already
  redirected there, which catches the cache path those two do not cover.

### The config needs version 8, and the schema repair the relay already had
`providers:` does not exist before config version 8: version 2 is refused with a hint naming the
version to use. And its filesystem toolset declares `excludePatterns` as an optional array with no
`items`, which Google's validator refuses outright
("GenerateContentRequest.tools[0].function_declarations[5].parameters.properties[excludePatterns].items:
field predicate failed"). The relay's `_with_gemini_schemas` already repairs exactly that shape
once a channel names it; this backend's route asks for it up front rather than paying one failed
request per gemini turn.

### Tool policy is by TOOLSET
Its runtime groups tools into toolsets (filesystem, shell, todo, think here) and a toolset's
`tools` key is an INCLUDE list — there is no per-tool deny. So a disabled tool is removed from its
toolset's list, and a toolset with nothing left is dropped entirely (an empty include list means
"include nothing"). Measured through the product: with write_file, edit_file and shell withheld,
the model reported that none of its remaining tools could create or edit a file, and nothing was
written. The fifteen tools the four toolsets bring are the catalog's list, read off a turn's own
request.

The custom-harness dimension needed its spares spelled out too: `think` and the four todo tools
(`create_todo`, `create_todos`, `update_todos`, `list_todos`) matched none of `PREFERRED`, so
`pickDisabled` fell through to `read_multiple_files` — a file tool, one of the kinds the fixture
needs. It now lands on `create_todo`.

### End to end (2026-10-16)
Three turns in one session: the first answered with the AGENTS.md token (its prompt-files lookup
reads the file this runner writes, named in `add_prompt_files`); the second, on a different model,
wrote `e2e.txt`, recalled the first turn's word and recorded five tool calls; the third, with
write_file, edit_file and shell withheld, refused to write and said so. Session presence read False
before the first turn and True after it. The produced-files list held the agent doc and the agent's
own file, with everything the CLI writes for itself under `.harness/`.

### Install
GitHub release, pinned to v1.150.0, one ~145 MB static binary per platform. **Upstream publishes no
checksums**, so the digests are computed here and pinned beside the version (install_goose's
arrangement, not install_omp's), compared against the real assets first. `install_docker_agent` was
run on a linux container, where what it installed reported `docker-agent version v1.150.0`. There is
no `--version` flag: the subcommand is `version`.

### All five steps, in the order docs/harness-verification.md sets (2026-10-20)

A locally built image of this branch, `scripts/support-matrix/run.mjs` driving the console, one
base installed and one connection configured per step.

| step | result |
|---|---|
| matrix, vercel | **56 of 58 ids, all five scenarios each — 280 of 280.** The two left out are `llama-3.3-70b` and `nemotron-3.5-lightning`, already excluded on that gateway for measured reasons |
| custom harness | **pass**, 16 s: a person's own skill was read (`read_skill matrix-stamp`), its own script ran and produced `stamp.txt`, the withheld `create_todo` went unused, and their own MCP server answered (`deepwiki_read_wiki_structure`, 14 s) |
| plugin matrix | **5 of 5 columns**: skill 9.4 s, stdio MCP 5.5 s, free-form rows 5.5 s (`first=1 second=2`), **SSE 9.9 s** and **streamable-HTTP 5.4 s** — the first live measurement of this base's remote MCP paths, which until now were bridged on the strength of reading its transport enum |
| family tour | **12 of 12 families in one conversation**, one `tour.pptx` carried through all of them, every turn served by the family asked for. Slowest: `qwen3.8-flash` 112.8 s over 12 tool calls and `hunyuan-4-preview` 106.8 s over 15, both inside the 600 s cap |
| matrix, google | **8 of 8 — 40 of 40.** The whole gemini family, which is all this connection serves of the 58; the other 50 correctly not offered |

The audit beyond the pass flags, on both columns: **two `served` ids on every pair** (which is what
proves the model switch reached the provider), every session deleted (200), every turn on the
connection the column names, and nothing substituted. Three ids are served under another spelling
on Vercel — `claude-fable-5-1` → `anthropic/claude-fable-5.1`, `gemini-3-flash-preview` →
`google/gemini-3-flash`, `hunyuan-4-preview` → `tencent/hy4-preview` — each a `_VERCEL_RESLUG` row
with its own measured reason, and `gemini-3-flash-preview` comes back under its full name on
Google's own surface.

**How the vercel column was assembled, said plainly:** 26 pairs ran before the no-answer repair
below and 30 after it, including the one pair that provoked it, re-run from zero. The repair
touches only the path a turn takes when it produced no text at all, which no passing row reaches.

### The two things those steps found, neither of them in a harness

**1. A turn that said nothing was reported as success with an empty answer.** `_docker_agent_eof`
asked only `rc == 0 and not why`, so a run that exited 0 without a single `agent_choice` fragment
put `result: ""` in the record, which the console renders as a done pill over a blank reply — the
shape opencode's own eof already refuses to leave blank. MEASURED on `gemini-3.5-flash-lite`'s
recycle scenario: 46 s, one provider request whose `output` was `[function_call,
function_call_output]` and nothing else, exit 0, no answer. It did NOT reproduce (the same pair
re-ran 5 of 5, that scenario in 7.6 s), so **why** the run stopped is not established and nothing
here claims it. What is established is that the record said success and carried neither an answer
nor a reason. It now fails with "the agent ended the turn without answering", naming the
`finish_reason` the CLI's own `token_usage` event carried — `state["_da_finish"]` was already
being collected and was read by nobody, which is the difference between one look and five.

**2. The model picker offered models the router then refused.** An instance holding one google
connection reported **eight gemini ids as `available: true`** for docker-agent through the
product's own `/v1/models`, and every one of those turns came back "No connection on this account
serves gemini-4-argon" — after the point of no return. `_servable_models` unions the per-model
table of each chain connection's provider and never asked whether that provider can drive the
base; the router asks exactly that (`_chain_refusal`: a known provider with no
`_INTEGRATION_WIRING` row is refused). The picker now asks the router's own question, so the two
cannot drift, and a connection the router would refuse contributes no models rather than its whole
table. The second half of the fix is the failure mode to avoid while making it: a skipped
connection must not fall through to "no restriction", which is this product's original
offer-everything bug. Both halves are pinned in `gateway/tests/test_servable_models.py`.

This was reachable only because docker-agent had no google row. `goose` has none deliberately
("unprobed is unlisted", in the table itself) and carries nine gemini ids, so the picker had nine
promises to break there too; `fast-agent` and `dcode` are in the same position. They are now
correctly greyed instead of offered-then-failed.

### Google's own surface, probed rather than assumed
`("google", "docker-agent"): "openai-api"` was added on a measurement, which is that table's own
rule: a pair on v1.150.0 against `generativelanguage.googleapis.com/v1beta/openai` passed all five
scenarios on `gemini-3.5-flash` with the mid-session switch served as `gemini-4-argon`, and the
full eight-id column followed. Before the row, this base reached the gemini family only through an
aggregator.

### What is still NOT measured
Its `--sandbox` / `--cloud` modes, its sub-agents,
its RAG and its MCP catalog: a turn gets the four toolsets above and nothing else. Why the one
no-answer turn stopped — it did not reproduce, and the raw CLI stream of it was not captured.

## dcode (deepagents-code): the first base driven over ACP, because its headless mode cannot continue a conversation (2026-10-19; measured through all five steps 2026-10-20)

LangChain's `deepagents-code` 0.1.84 (`dcode`) is the thirty-first base, and the only one here
driven over the **Agent Client Protocol** instead of a CLI flag. Measured through a recording proxy
and then end to end through the runner's own argv and relay, five scenarios in one workspace. **No
support-matrix column has run.** One recorded turn's whole `session/update` stream is committed as
`runner/tests/fixtures/batch4/dcode-six-tools.ndjson` and replayed by
`runner/tests/test_dcode_acp.py`, which also drives the shipped driver against a fake ACP agent
(`runner/tests/fixtures/batch4/fake_acp_agent.py`) for the parts only a live conversation has.

### Why not its headless flag
`dcode -n "<task>"` always starts a fresh thread. Its own source says so, about `--rubric`:

> `--rubric` cannot reach that state: it requires `-n`, and `run_non_interactive` takes no resume or
> thread-id argument, so it always starts a fresh thread with no checkpointed goal. … Add the
> combined check here if the non-interactive path ever gains thread resumption.

MEASURED against that, because a comment is a claim too: five turns in one workspace, each passing
`-r <thread_id>` for a thread whose row and 22 checkpoints were in the store. Five NEW rows in
`dcode_thread_workspaces`, and every recall answered "this thread has no earlier message". Moving
`-r` before `-n` instead of after it changed nothing. A base on that path passes `first turn` and
fails `follow-up`, `switch` and `recycle` — three of the matrix's five scenarios — so the headless
groundwork was built, left unregistered, and is now replaced rather than offered.

### The first reading of this was wrong, which is the part worth keeping
An earlier probe "resumed" and recalled the right word. It looked like continuity and was not: the
question was *what word did I ask you to put in the file*, and the file was sitting in the workspace
for the agent to read. The control that settled it asks for something only the conversation could
carry (*what word did I ask you to reply with*), and the memory file that could otherwise have
carried it — `$HOME/.deepagents/agent/AGENTS.md`, which this CLI's memory prompt writes "learnings"
into by default — was empty on both sides. A recall question answerable from the workspace measures
the workspace. The ACP measurement below uses that control: the first turn was told to answer one
word and write nothing (its updates carry no tool call at all), and the second process, a different
process with a different pipe, answered what the word was.

### What ACP gives this base that no flag did
- `initialize` answers `agentCapabilities.loadSession: true`, and the server is constructed with
  `load_sessions=True` (main.py:3703), so **`session/load` continues a thread across processes** —
  which is what one-process-per-turn needs. The client advertises no filesystem capability, so the
  agent uses its own tools instead of asking the runner to read and write files.
- `session/new` makes the id; it is not ours to choose. `session/load` requires the same `cwd` the
  session was created with (invalid_params otherwise), and that is the session directory here, so a
  resume holds across a sandbox recycle.
- The session id IS the LangGraph thread id, and the thread's **checkpoints** are where it lives.
  The ACP path never writes `dcode_thread_workspaces` — that table is the TUI's, and in a workspace
  that has only run ACP turns it does not exist at all (measured: after two turns the store held
  `checkpoints` and `writes` and no third table). `_dcode_threads` reads `checkpoints`, and the db
  is per session directory under the redirected HOME, so a thread_id in it is this workspace's.
- Tool calls arrive as `tool_call` / `tool_call_update`, so the record carries the turn's tools —
  which the `-q` text path could never have done.

### Five things that each had to be measured
- **A loaded session REPLAYS its whole conversation as updates** before the prompt is sent. The
  driver starts recording only after `session/load` returns; a turn that recorded from the start
  would open with every earlier turn's reply — the same shape fast-agent's trajectory had in
  another protocol, found there by a test and here before one was needed.
- **The model belongs to the session, not to the flag.** `_restore_persisted_selections` puts the
  model a loaded session was created with back onto it, so the driver sends
  `session/set_config_option {configId: "model"}` on every turn. The value is validated against a
  list whose FIRST entry is the launch `-M` resolved spec — which is why `-M` is still passed: it
  is what puts this turn's model in the list at all. Measured on the switch scenario: the resumed
  thread's turn asked for `google/gemini-3-flash` and the relay read that model off the answer.
- **ACP's `tool_call` has no field for the tool's name** — a `title` for a human and a `kind` from
  a fixed vocabulary. deepagents' server renames exactly four tools (read_file, write_file,
  edit_file, execute) and passes `title = tool_name` for every other one, so the driver puts the id
  back from the pair. Without that, a record would say ``Write `/ws/e2e.txt` `` where every other
  base says `write_file`, and the custom-harness dimension — which reads these names — would count
  a write as a CUSTOM tool.
- **One call never gets a completion.** An `edit_file` with a full diff goes out through the
  server's `start_edit_tool_call` branch and nothing follows it: measured on a six-tool turn, the
  edit landed and the status stayed `pending` forever. A `tool_use` with no `tool_result` is a hole
  in the record, so the driver closes it by saying exactly that rather than claiming an outcome
  nobody reported.
- **`ask_user` is declared, cannot be withheld, and cannot work here.** ACP mode leaves
  `enable_ask_user` at its True default, and the tool raises a free-form LangGraph `interrupt()`,
  which this protocol has no shape for — the server answers the prompt with error -32600 ("ACP
  limitation … ACP only supports human-in-the-loop permission prompts with a fixed set of
  decisions"). The driver reports that as *the agent tried to ask the user a question mid-turn,
  which this connection cannot carry*, instead of handing back a protocol complaint. This is the
  one tool on this base that can end a turn by being used.

### Tools, and the one door that governs them
Fourteen reach the model over ACP, read off a turn's own request body: ls, read_file, write_file,
edit_file, delete, glob, grep, execute, task, compact_conversation, update_goal, ask_user,
fetch_url, get_current_thread_id. **Two differ from its headless mode**, which is why the docs (or
the other mode) would have produced the wrong list: `js_eval` is absent (ACP leaves
`enable_interpreter` at its False default and `--no-interpreter` is not plumbed into it) and
`ask_user` is present.

`--allow-fs-tools` is the single door, and on this surface it governs the shell as well:
`FS_TOOL_NAMES` includes `execute`, and a turn launched with `--allow-fs-tools read_file,ls`
declared neither the shell nor the five write tools. No `-S` is needed for the shell to be there
(measured: a turn with no `-S` ran `echo SHELLOK`). So the catalog offers **seven** — the filesystem
set minus read_file, which the flag's own parser refuses to drop — and the other six are not
offered because nothing withholds them. Enforcement is **hard**: a withheld tool is not declared,
and asked to run `echo NOPE` on a resumed session with `execute` withheld the model answered that it
had no shell tool and ran nothing.

### Everything else that was measured
- `-M openai:<id>` with OPENAI_BASE_URL and OPENAI_API_KEY is langchain-openai pointed at the relay,
  and it posts to **/v1/responses**, not chat/completions. So this is the second Responses client
  here after codex: it is NOT in `CHAT_ONLY_BACKENDS`, it IS in the `responses` custom-format set,
  and its provider wiring is codex's — no Anthropic or Google native endpoint, which have no
  /v1/responses to post to.
- It reads the project's `AGENTS.md` only when the workspace is a git PROJECT (its lookup is
  `find_project_agent_md(project_root)`); in a plain directory the same file reached nobody.
  Measured both ways, and again end to end: an instruction in it was obeyed on all five turns.
- Skills land in `$HOME/.deepagents/agent/skills/<name>/SKILL.md` and are visible: asked which
  skills it had, a turn named the harness's `stamp` beside its own four.
- The operator's step budget is a **no-op** on this base, as it is on the other builders with no
  knob for it (jcode's note above counts them): `--max-turns` "requires -n or piped stdin" and is
  rejected in ACP mode, and the only neighbouring
  flag, `--recursion-limit`, counts LangGraph graph steps rather than turns. The turn's wall clock
  (`MAX_TURN_SECONDS`) is what bounds it.
- `dcode threads list --json` with an inherited stdin hung for eight minutes and returned at once
  with it closed — the second base this batch where stdin was the whole problem, and the reason
  `_run_turn_bg` closes stdin for every turn now.
- **A provider failure fails the turn** rather than being narrated as its answer — checked, not
  assumed, because several CLIs here do narrate it. Measured with a bad key through the relay: the
  prompt is answered with JSON-RPC -32603 "Internal error" and the real sentence in `data.details`
  ("Error code: 401 - … 'Authentication failed' …"), and the driver reports that sentence. Its
  first version reported the envelope plus the agent's stderr tail — this CLI writes a full Python
  traceback there at the same moment — which made a 711-character result out of a 274-character
  reason, so the stderr tail is now kept only for the failures that have no reason of their own (a
  refused initialize, no session id, a turn that never answers).
- Permission: the agent calls `session/request_permission` on the client and the driver allows,
  which is the grant claude gets with `--dangerously-skip-permissions`; the sandbox is the trust
  boundary and nobody is attached to answer. `--yolo` is not the route — ACP mode exits 2 unless the
  YOLO acknowledgement was given in the interactive TUI — and `--auto-approve` would install a
  classifier that spends a second model on every decision.
- ripgrep: this CLI downloads a pinned, SHA-256-verified `rg` of its own the first time `grep` is
  called. `install_dcode` does that at install time instead, into the venv
  (`share/deepagents-code/bin/rg`, verified on `python:3.12-slim`), which is where it is found
  whatever HOME a turn runs with; `DEEPAGENTS_CODE_OFFLINE=1` then keeps a turn from fetching
  anything, and if that copy is missing the search falls back to the slower Python path its own
  documentation names rather than failing.
- The ACP server lives in a SEPARATE distribution: `dcode --acp` exits 1 with "ACP dependencies not
  available" unless `deepagents-acp` is installed beside the CLI. The installer pins both wheels by
  the sha256 PyPI publishes, and then imports `deepagents_acp.server` and checks `load_sessions` is
  still a parameter of it — the one thing this base cannot do without.
- Defaults that would have cost something: LangSmith tracing (on), the update check, the plugin and
  price auto-updates, the project `.env` applied to the process environment, and
  `MEMORY_AUTO_SAVE` — the agent is otherwise told to persist learnings into the AGENTS.md the
  harness rewrites every turn.

### All five steps, in the order docs/harness-verification.md sets (2026-10-20)

| step | result |
|---|---|
| matrix, vercel | **56 of 58 ids, 279 of 280 scenarios.** The one failure is `grok-4.5`, below |
| custom harness | **pass**, 14 s: the skill was read, its own script ran (`execute` → `stamp.txt`), the withheld `delete` went unused, and the harness's own MCP server answered (`deepwiki_read_wiki_structure`, 11 s) |
| plugin matrix | **5 of 5 columns** — skill 5.4 s, stdio MCP 5.4 s, free-form rows 6.2 s, streamable-HTTP 7.5 s, SSE 7.2 s. The FIRST live MCP measurement on this base, which had none of any transport before. SSE needed two runs; see below |
| family tour | **11 of 12 families in one conversation.** `muse-spark-1.1` fails for a measured reason that is not ours, below |
| matrix, google | **not available, and measured rather than assumed**: dcode speaks the Responses API and Google's OpenAI-compatible surface does not serve it. 0 of 58 ids offered, which is the honest answer |

The audit past the pass flags: two `served` ids on every one of the 56 pairs, every session deleted
except the two the driver keeps for a failed pair, every turn on the connection the column names,
nothing substituted. The vercel column was assembled across the no-answer repair below — 31 pairs
before it and 25 after, the provoking pair re-run on the fixed build — and that repair touches only
the path a turn with no text at all takes, which no passing row reaches.

### `grok-4.5` answers with reasoning and no content, intermittently (the one failed row)
Twice in three runs of that pair, a different scenario each time (`first`, then `followup`): the
turn's record held `output: []` — no content, no tool call — with 18 output tokens billed and all
18 of them reasoning, while the ACP server reported `stopReason: end_turn`. The same model passed
every scenario on docker-agent's column, which rides chat/completions; this base is the second
Responses-API client here after codex, and that is the difference the row records. Why a provider
answers that way is not measured and nothing here claims it. The id stays in the catalog and this
is a row-level finding, which is the call `grok-build-0.1` got on vtcode's column.

**What was ours in it, and is fixed:** `end_turn` with an empty answer was reported as a COMPLETED
turn whose answer was `""` — a done pill over a blank reply. It now fails with "the agent ended the
turn without answering", and the second occurrence is how that was confirmed end to end: the
console showed the reason and a failed pill. The same shape was measured once on docker-agent, in a
different place in the code, and is fixed there too.

### The muse family refuses a .pptx, and the whole chain is upstream
`muse-spark-1.1` failed the tour's edit, twice, deterministically, with the provider's own words:

    Error code: 400 … unsupported media type for ZDR inline scan:
    `application/vnd.openxmlformats-officedocument.presentationml.presentation`.
    Supported: image/*, video/*, application/pdf.

Read in dcode's own dependency, not inferred: `deepagents/middleware/filesystem.py` returns a
non-text file as a base64 **file content block** whose `mime_type` is `mimetypes.guess_type` of the
extension, so reading `tour.pptx` attaches the deck to the conversation. It ships an
`unsupported_content` middleware for exactly this, but that one drops a block only when the model's
`ModelProfile` explicitly rejects it ("Missing `ModelProfile` fields read as supported"), and a
model behind this relay has no profile — while `_OPENAI_FILE_MIME_TYPES` lists that pptx type as
acceptable. So the block goes out and the provider decides. Seven other families in the same
conversation, holding the same deck, accepted it, and docker-agent's tour passed this family.

Nothing here is repaired: the relay could strip a file part the provider refuses and retry, but
that changes what the model is shown without saying so, which is worse than a turn that fails with
the provider's sentence in it. The honest statement is the one this table makes — this base, this
family, a binary artifact.

**What was ours in it, and is fixed:** the reason reached the console as "The turn failed: **the
turn failed:** Error code: 400 …". The gateway frames every failed turn (`_turn_failure_message`),
and this driver framed it a second time; of the thirty-odd bases here it was the only one that did.
It now hands up the provider's sentence alone, and a test asserts the driver's reason never
contains "turn failed".

### The SSE column timed out once, and four things were ruled out
The first plugin-matrix run failed `sse` at exactly 120.4 s — the driver's own `_RPC_TIMEOUT` — with
"the agent did not answer initialize in time". The re-run passed in 7.2 s. Ruled out by
measurement, in this order: the probe server and the client library (dcode's OWN FastMCP, in its
own venv, connected to that `/sse` URL and listed `probe_sse`); the config shape (the runner writes
`{"type": "sse", "url": …}`, and `mcp_tools._build_transport` pins SSE for exactly that); and the
startup path itself — `dcode --acp` with that same config answered `initialize` in 2.1 s as root
and in 3.9 s as the session uid, in that session's own workspace, with the file the runner had
written. So the hang is not reproducible and no cause is claimed. One clue is recorded for the next
occurrence: dcode mounts MCP servers through a FastMCP **proxy**, whose log said "Proxy detected
connected client - reusing existing session for all requests. This may cause context mixing in
concurrent scenarios".

### Google's surface cannot drive this base, and that is a measurement
Two probes on 2026-10-20, one through the product and one straight at the endpoint:

    POST generativelanguage.googleapis.com/v1beta/openai/responses        -> 404, empty body
    POST generativelanguage.googleapis.com/v1beta/openai/chat/completions -> 200

So there is no `("google", "dcode")` wiring row, and the comment in `_INTEGRATION_WIRING` says it
was probed rather than left unprobed. The product's own model view then reported **0 of 58 ids
available** for dcode on an account holding only that connection — the picker fix from
docker-agent's column, seen working on a base that genuinely cannot run there. A gemini model
reaches this base through an aggregator that serves `/responses`, which the Vercel column did on
nine gemini ids.

### What is still NOT measured
Why `grok-4.5` sometimes answers with reasoning
only, and why one `initialize` took longer than 120 s — neither reproduced. The `ask_user` hazard
is still a protocol fact reproduced against a fake agent; no live turn has tripped it.

## fast-agent: a framework with no tools of its own, and a store that pins the model (2026-10-16; measured through all five steps 2026-10-20/21)

`fast-agent-mcp` 0.10.45, added as the thirtieth base. Measured through a recording proxy and then
end to end through the runner's own argv and relay. **No support-matrix column has run.** Its
captured three-turn trajectory is committed as
`runner/tests/fixtures/batch4/fast-agent-three-turns.atif.json` and the shipped eof is replayed
against it by 16 tests in `runner/tests/test_batch4_backends.py`.

### What it is
`fast-agent go -m "<task>" --quiet` prints the answer; `--trajectory-output … --trajectory-format
atif` writes the whole turn as a structured record — steps, each step's tool calls AND their
results, per-step token metrics, the session id. So the stream carries nothing and the EOF carries
everything: `_fast_agent_eof` reads that file, which is opensquilla's arrangement.

### Five things that each had to be measured
- **It ships no tools.** A first turn asked to write a file answered "I can't create files in this
  conversation because I have no file-system tool", and its request declared ZERO tools: this
  framework's tools come from MCP servers. `-x` turns on a local runtime with four (bash, process,
  read_text_file, edit_file) and the file was written.
- **The agent's working directory is its HOME, not the workspace.** A turn asked for `e2e.txt`
  wrote it into `.harness/fast-agent/` — which this product excludes from the produced-files list,
  so the user's deliverable would not have existed for them. `--workspace <session dir>` fixes it.
- **`--workspace` then moved the session store INTO the workspace** (`<cwd>/.fast-agent`,
  overriding `FAST_AGENT_HOME`), so `--home` is named explicitly as well; the store belongs under
  `.harness/`, excluded from deliverables and carried in the checkpoint.
- **A resumed session restores its own model** (the fourth base in this batch with that shape): it
  lives in `session.json` at `continuation.agents.<name>.model` / `.model_spec`, and the builder
  writes this turn's model there before `--resume` reads it. Nothing else in that file is touched —
  `shell_enabled` looked like the way to withhold the shell and is NOT, because `--no-shell` does
  it on the command line, so writing it would be a change with no measurement behind it.
- **Withholding the shell needs `--no-shell`, not the absence of `-x`**: on a resumed session,
  omitting `-x` left bash in place and the model ran the command; with `--no-shell` the request
  declared no bash at all and the model said it could not. Measured both ways, which is why this
  base's `tool_enforcement` is "hard".

Its trajectory on a resumed session holds EVERY turn of the conversation (eight steps across three
in the captured one), so the eof cuts to this turn: from after the last `user` step carrying this
turn's prompt, up to the next `user` step. Without the front cut each reply arrived with every
earlier reply glued in front of it; the back cut was added when a test over the captured fixture
asked what the MIDDLE turn produced and got that turn plus the one after it. Two independent guards
for one invariant — a turn's record is one turn — the other being the builder clearing the file.

### End to end (2026-10-16)
Three turns in one session: the first answered with the instruction-file token; the second, on a
different model, wrote `e2e.txt` into the workspace, recalled the first turn's word and recorded its
tool call; the third, with bash withheld, made no tool call and said it could not run the command.
Served models read off the relay on each (claude-haiku-5.5, gemini-3-flash, claude-haiku-5.5).

### Install
PyPI, pinned to 0.10.45, the wheel fetched by URL and compared to PyPI's own recorded digest
(`b88aac3f…`, verified against the real asset); pure-python, so one digest covers every
architecture. Its own venv. The install check also asserts that its generic client still reads
`GENERIC_BASE_URL`, which is the relay door. `install_fast_agent` was run on a `python:3.12-slim`
container, where what it installed reported `fast-agent-mcp v0.10.45`.

### All five steps, in the order docs/harness-verification.md sets (2026-10-20/21)

| step | result |
|---|---|
| matrix, vercel | **56 of 58 ids, 274 of 280 scenarios.** Six failed rows, two findings, both the model's — below |
| custom harness | **pass**, 11 s + 9 s — but only after the two config bugs below; two of its three thirds, since this base has no tool to withhold |
| plugin matrix | **5 of 5 columns**, the fastest of the three bases measured (3.9–5.0 s each) and the FIRST live MCP measurement on it, SSE and streamable-HTTP **natively** rather than through the runner's bridge |
| family tour | **12 of 12 families in one conversation**, `muse-spark-1.1` included — the family dcode could not carry a deck for |
| matrix, google | **8 of 8 ids, 40 of 40**, on a wiring row probed here |

The audit past the pass flags, on both columns: two `served` ids on every pair that ran a switch,
every session deleted but the two the driver keeps for a failed pair, every turn on the connection
the column names, nothing substituted.

### THE BUG THIS COLUMN EXISTED TO FIND: every follow-up turn silently started a new conversation

`_record_cli_session_id` now carries the capture, and the point is where it is called from. The
streaming loop remembered the CLI's own conversation id out of an `init` event; the **eof branch
did not**. This base's stream carries nothing at all — its ATIF trajectory is read at eof — so its
init event only ever appeared in the eof batch. The id was never recorded, the gateway had none to
send back, the builder's `if resume_session_id and …` was false, `--resume` was never passed, and
every follow-up turn began an empty conversation. `_resume_lost` stayed silent because an EMPTY
resume id is not a lost one.

What it looked like from outside, and why nothing caught it sooner:

- **Four of the five matrix scenarios passed anyway.** They ask the model to echo a token; only the
  recycle scenario tests the history, and it answered the literal word "word".
- Each turn reported a DIFFERENT fast-agent session id, and turn two's `input_tokens` was 985 —
  byte for byte the first turn's. A second turn carrying a conversation cannot be the same size.
- A clean two-turn probe through the API, with a word that is nowhere in the workspace, answered
  **"remember"** with 993 input tokens against the first turn's 989.
- **The CLI was never at fault.** By hand, `fast-agent go --resume <id>` answered the word, kept
  the same session id, and its trajectory grew from three steps to five.
- After the fix, the same probe answered **FLAMINGO-7** with **2009** input tokens, and the
  recycle scenario passed. A later column row shows two turns sharing one session id with input
  growing 1688 → 3168.

**Why the end-to-end rig missed it, which is the lesson worth keeping:** that rig calls
`_build_fast_agent(... resume_session_id=sid ...)` itself, so it measured "given the id, does the
CLI continue?" — which was always yes. The bug is one step earlier, in how the id is DISCOVERED and
handed back, and there is no gateway in that loop. Only a real column walks first-turn-reports-id →
stored → sent back.

### Two config bugs that made every MCP path on this base fail, found by the dimension

Neither could be seen by a support-matrix column: a column declares no MCP servers.

1. **The config was invalid YAML-shaped-wrongly.** A server's fields were emitted at the same depth
   as its name, so `mcp.servers` loaded as three sibling keys (`deepwiki: null`, `transport`,
   `url`) and the CLI refused to start: *"Error loading fast-agent settings: 3 validation errors
   for Settings / mcp: Invalid configuration value"*, one per key. Every turn of every harness that
   declared a server died before its first model call. The indent is now applied once at emit time,
   so a body built anywhere cannot carry the wrong depth, and the test that missed this — it
   asserted `'transport: "http"' in cfg`, true at any indentation — now PARSES the YAML and asserts
   the structure, with a second test holding `mcp.servers` to server names only.
2. **Declared is not enabled on this entry point.** With the config valid, the turn ran, recorded
   ZERO tool calls, and the server was never called. `go` builds an ad-hoc agent and its
   `--servers` is "a comma-separated list of server names to enable from config" (its own help), so
   a declaration reaches the model only when the flag names it. `_fast_agent_config` now returns
   the names it wrote and the builder passes them, so the flag and the file cannot disagree.

With both fixed: the skill was read, its script ran, `stamp.txt` was produced, and the harness's own
MCP server answered (`deepwiki__read_wiki_structure`). The plugin matrix's four MCP columns —
stdio, free-form rows, SSE, streamable-HTTP — would all have died at settings load before this.

### The two failed rows on the vercel column, both the model's
- **`grok-4.5` claims DONE without writing the file**, deterministically (2 of 2 runs, the artifact
  scenario). Separated from our wiring by measurement: asked to list its tools it answered `bash,
  process, read_text_file, write_text_file, edit_file`, and told explicitly to use its shell it
  called `bash`. It has the tools and uses them when told; on this prompt it answers DONE and calls
  nothing. Same model, same batch, a different shape on dcode (reasoning and no content) and green
  on docker-agent.
- **`qwen3.8-27b` refused to echo its own version string** — "I can't reply with that exact string,
  as it would imply a specific model version I don't confirm" — on the FIRST scenario, which cost
  the pair its other four rows ("first turn failed"), so one refusal is five of the six failures.
  The prompt reached it intact. It did NOT reproduce: the pair re-ran 5 of 5. The row stays failed,
  because that is what the column measured and no fix stands between the two runs.

### What is still NOT measured
**Tool policy on this base**: its catalog is `bash`,
`read_text_file`, `edit_file` and the fixture needs all three, so the dimension withheld nothing and
reported `disabled_tool: null` — aider's honest gap rather than a vacuous pass. Why `grok-4.5`
answers DONE without acting, and why `qwen3.8-27b` refused once: neither is ours and neither is
explained here.

## The last three dimensions, on all four of batch 4 (2026-10-21)

The browser, thinking and environments columns, which every base in this batch had open. One
instance, the four bases installed together, the Vercel connection, a headless Chromium in the
container for the browser plugin and one environment built for the packages column.

| dimension | vibe | docker-agent | fast-agent | dcode |
|---|---|---|---|---|
| browser (navigate + click, the page named, the session stopped) | pass 18 s | pass 18 s | pass 12 s | pass 12 s |
| thinking (unset / none / low / high, judged on the provider's own count) | pass | pass | pass | pass |
| environments (pip, npm, apt from the layer, no install) | 3 of 3 | 3 of 3 | 3 of 3 | 3 of 3 |

**12 of 12 environment tasks with `installs=0`** in every trace, each answer showing the package's
path under `/env/matrix-pkgs` (`tabulate` 0.10.0 from the layer's venv, `qrcode` 1.5.4 from its
node_modules, `jq` 1.7.1 from its apt root). **4 of 4 on browser**, each trace carrying `navigate`
and `click` with the landing page named. **4 of 4 on thinking**, with the order holding on every
base: low spends fewer thinking tokens than high, `none` spends none.

### What the browser column found: two of the four need the loopback bridge

The `plugs` server is how every base gets the browser tools, and it is injected at
`http://127.0.0.1:8080/v1/mcp/plugs`. `_BRIDGE_LOOPBACK_BACKENDS` existed for exactly one base
(nanobot, found by this column in October); this run added two more, each failing differently:

- **docker-agent dropped it silently.** No browser call in the trace at all, and the model answered
  "unable to open the page or click the link interactively … If you enable the browser toolset, I
  can do it directly" — while its config held the server correctly as a `type: mcp` toolset with
  the streamable url and the bearer. The A/B that settles it, same config and transport, only the
  host changed: a public https url gave `mcp_init_started` / `mcp_init_finished` and 16 tools;
  `http://127.0.0.1:8080/...` gave **no mcp_init event at all** and 15 — its four built-in toolsets
  — with nothing on stderr and nothing in the record. What refuses it is its own HTTP client's
  address guard, read off its source on review (2026-10-24, v1.150.0 and v1.152.0 alike):
  `pkg/httpclient/ssrf.go` refuses to dial a non-public address and says so as a stdout `warning`
  event ("refusing to dial non-public address 127.0.0.1"), which the normaliser drops; a toolset's
  `allow_private_ips: true` is the documented opt-in. The bridge stands, and does not need it.
- **fast-agent tried it and died.** Three runs, the same crash each time, no browser call in any of
  them: "MCP Server: 'plugs': Failed to initialize … Details: MCPError: Not Found", then
  "RuntimeError: Core not initialized, please call initialize() first". Bridged, it passed in 12 s.

Bridged, there is no url left for either to refuse, and both keep their own client for PUBLIC
servers — which the plugin matrix measured on each of them, on both transports.

### A record-honesty defect this column exposed: a source line number read as an HTTP 5xx
fast-agent writes a rich-rendered traceback when its MCP startup fails, and every failed turn in
this column reported the same reason: the single line `│   579 │   try:`. The answer a person saw
was `│  1585 │   │   │   exc`. The CLI's own sentence — "RuntimeError: Core not initialized, please
call initialize() first" — was two lines further down and never appeared.

**The cause, measured rather than inferred.** The first two filters (frames out of the reason, and
of the result event) did not change the record, so the settle path was instrumented in a throwaway
container build to log `_failure_reason`'s three arguments as they really were:

    refusal:        "│   579 │   try:                      │"
    ev_err:         ""
    tail_filtered:  "RuntimeError: Core not initialized, please call initialize() first, …"

`refusal` wins over everything else in `_failure_reason`, and it is chosen by
`_PROVIDER_REFUSAL.search` over the captured output. That matcher's `\b(401|403|429|5\d\d)\b` arm
— there for "HTTP 503", "Error code: 429", "503 Service Unavailable" — read **579**, the SOURCE
LINE NUMBER in rich's gutter, as a 5xx status. A traceback frame became "the provider's refusal".

**The fix** is to take the frames out ONCE, where the tail is built, so the refusal search, the
reason and the result event all read the same filtered text. The regex is left exactly as it is: it
carries many providers' phrasings, and tightening it to reject a bare number would risk missing a
real refusal — the frames are what does not belong in the search.

**Confirmed end to end** on a live turn (a harness declaring `https://nope.invalid/mcp`, which
fails the same way a loopback server used to):

    reason:  The turn failed: RuntimeError: Core not initialized, please call initialize() first, …
    answer:  RuntimeError: Core not initialized, please call initialize() first, …

Tests hold the shape and the trap: that `_PROVIDER_REFUSAL` does fire on the frame (so the filter
is what protects the search), that a real refusal in prose still wins, that a tail of nothing but
frames falls through to the exit code, and that an ordinary tail is untouched. The class is wider
than this base — any bare 401/403/429/5xx-looking number in a CLI's output could hijack a failed
turn's reason, and a line number is only the first one that did.

### fast-agent thinks when nobody asked, and the other three do not
On the same model and the same prompt, with no level asked: vibe, docker-agent and dcode spend
**0** thinking tokens; fast-agent spends **331**. Its own `fastagent_llm.py` falls back to the
model spec's default effort when nothing sets one (`reasoning = self.reasoning_effort_spec.default`),
and its table treats gpt-5.4 as a reasoning model. The column's `unset` criterion is about the
RECORD — no `reasoning` field, the base behaving as it did before levels existed — and this base's
pre-levels behaviour IS that default, so the row passes correctly. Nothing was changed: making
`unset` mean `none` would override the CLI's own default on an assumption nobody measured. A
harness that wants nothing spent asks for `none`, which works (0 tokens, measured).

### Rig notes
- The browser column ran on the **operator's-own-browser** path: a headless Chromium installed in
  the container (`chromium --headless=new --remote-debugging-port=9222`) with
  `HR_BROWSER_CDP_URL=http://127.0.0.1:9222`, NOT a browser-use vendor key. The two are different
  paths and a row proved on one is not proof for the other — the same caveat main's October runs
  carry.
- An environment cannot be built until it holds at least one file: `POST .../build` answers 409
  `environment_not_ready` ("the environment has no files yet"). One README through
  `PUT /v1/environments/{id}/files/{path}` is enough, and the build then took under ten seconds for
  the three packages.
- `packages` on `POST /v1/environments` is a dict keyed by manager (`{"pip": [...], "npm": [...],
  "apt": [...]}`), not a list of `{manager, name}` rows.

## Batch 4 on each harness's latest release: the matrix again, every provider (0.37.0, 2026-10-24/25)

Before 0.37.0 the four bases moved to their latest releases: vibe 2.26.1 → **3.0.2**, docker-agent 1.150.0 →
**1.152.0**, fast-agent 0.10.45 → **0.10.47**, deepagents-code 0.1.84 → **0.2.1**. deepagents-code 0.2 needs
Python 3.14 and the image runs 3.12, so dcode gets its own CPython 3.14.9 (python-build-standalone 20261021,
pinned by sha256). Every Python tree is installed from a hash-locked file shipped in the image
(`docker/locks/*.lock.txt`, `pip --require-hashes --no-deps`, failing closed), and the docker-agent binary is
pinned by sha256. The four upstreams were checked first, and again on 2026-10-25 before the last candidate:
maintained (each pushed within three days), licensed (Apache-2.0 three times, MIT once), none deprecated, and
each still at the release pinned here.

Then all five steps of docs/harness-verification.md again, on every provider, one connection at a time, one
instance per base, from one snapshot of the review instance's data. A row that failed was taken to its cause
on a fifth instance, with the relay's requests and the provider's answers captured, before anything else: a
product bug was fixed, built into the next release candidate and measured again; a model's own failure took
that model off that base (`_NOT_OFFERED`, with what it did); a connection that cannot run a pair for a base
stopped offering it (`_CHANNEL_REFUSES`, `_TOKENROUTER_NO_CHANNEL`).

### Columns

Each cell is the pairs (base × model) that passed all five scenarios on that connection, 914 in all; every pair a
connection offers to a base passed. A pair the release does not offer (a model off the base, a pair the connection
refuses, a model the connection does not serve) carries no row, and support-matrix.md lists the served ones under
each provider with the gateway's reason.

| Connection | vibe | docker-agent | fast-agent | dcode |
|---|---|---|---|---|
| Vercel AI Gateway | 53 | 53 | 52 | 51 |
| OpenRouter | 54 | 54 | 53 | 53 |
| TokenRouter | 42 | 41 | 42 | 27 |
| OpenAI | 8 | 9 | 9 | 10 |
| Anthropic | 10 | 10 | 11 | not offered |
| Azure OpenAI | 8 | 9 | 9 | 10 |
| Google AI Studio | 8 | 8 | 8 | not offered |
| HarnessRouter API | 53 | 53 | 52 | 45 |
| Custom (OpenAI Responses) | not offered | not offered | not offered | 3 |
| Custom (OpenAI Chat) | 2 | 2 | 2 | not offered |
| Custom (Anthropic) | not offered | not offered | not offered | not offered |

Which build measured which rows: every Claude pair of vibe, docker-agent and fast-agent on Anthropic and TokenRouter,
and every HarnessRouter API row, on 0.37.0-rc.15; their Claude pairs on OpenRouter and Vercel on rc.14 (rc.15 sends
those the same request); vibe's whole OpenRouter column on rc.14 and rc.15; the rest on rc.12 and rc.13, after every
fix that changes them. vibe's other rows predate item 9, which takes five lines of commits out of its system prompt
for every model alike, and which its OpenRouter column and every Claude pair measured. fast-agent's rows measured
before item 10 carry no token counts in support-matrix-results.json.

### Product bugs the matrix found, all fixed with tests

1. **A Gemini 3 tool call's thought signature on an aggregator (Vercel).** The relay restored signatures only
   for Google's own host, or after a 400 naming them. Vercel streams the same
   `extra_content.google.thought_signature`, and a replay without it is answered with no content and
   finish_reason "error": docker-agent on gemini-3.5-flash-lite failed 8 of 12 artifact turns. The relay now
   keeps signatures on every route that carries them: 8 of 8.
2. **The same signature in OpenRouter's shape.** OpenRouter carries it as a `reasoning_details` entry
   `{"type": "reasoning.encrypted", "id": <tool call id>}` and takes it back on the replayed assistant
   message; docker-agent sent none back in 69 requests, and gemini-3.5-flash-lite's next call came back
   MALFORMED_FUNCTION_CALL on 3 of 8 artifact turns. The relay puts each entry back on the message that
   made the call: 8 of 8.
3. **dcode answered a conversation's next message as a new conversation.** deepagents-code 0.2 holds an
   operating-system lock on a thread for as long as its process lives. The driver sent SIGTERM and returned at
   once: an idle agent took 1.3 to 1.7 s to exit, some caught the signal and never did (two found running,
   orphaned, minutes later), and the next turn was refused its own thread ("Thread … is open elsewhere"),
   after which the driver started a new thread without a word. The driver now ends the agent by closing its
   input, waits for it, and kills its group after 10 s; a stored thread that will not load fails the turn
   with the agent's reason.
4. **dcode's replayed history after a model switch.** dcode drives the Responses API and replays every earlier
   turn's items as it got them: another model's encrypted reasoning ("could not be verified", Gemini to
   gpt-6.1-sol on OpenRouter), ids the upstream looked up as stored items ("Item with id 'rs_…' not found")
   and fields it refused ("Unknown parameter: 'input[2].status'", grok-4.3 to gpt-6.1-sol on TokenRouter), and
   output messages a strict parser rejected ("data did not match any variant of untagged enum ResponseInput").
   A relay route lives one turn, so on dcode's route an earlier turn now goes as plain content: its reasoning
   left out, an assistant message as an input message, other items without id or status. This turn's items
   go as they are.
5. **docker-agent cut answers short.** docker-agent 1.152.0 returns on a stop finish before it reads the same
   chunk's text (pkg/runtime/streaming.go), and TokenRouter sends an answer's last words in that chunk:
   deepseek-v4.1-flash streamed "M1-deepseek-v4.1-flash" whole and docker-agent's own output ended at four
   different points. On docker-agent's route the relay sends such a chunk as the text, then the finish.
6. **A model that takes one temperature.** vibe sends its own default of 0.2; Moonshot's kimi models through
   TokenRouter and OpenAI's gpt-5.5 refuse anything but 1. On that refusal the relay sends the call again
   without a temperature and sends that model none on the route from then on.
7. **xAI's refusal of a replayed history** reached the person as the provider's JSON; it now reads as the
   sentence OpenAI's does.
8. **Claude ran uncached on the three chat bases.** vibe, docker-agent and fast-agent drive every model through
   OpenAI chat (vibe's `generic` backend, docker-agent's `openai_chatcompletions` provider, fast-agent's
   `generic.` models), Anthropic's own connection included, and set no `cache_control`: across the first pass
   of this matrix no Claude pair on the three read a cached token on any connection, so every call of an
   agent loop paid for its whole prompt (the cost class of "What the matrix did not look at" in
   docs/harness-verification.md). Found by the renderer's cache finding when this batch's rows joined the
   matrix. On their routes the relay now sets the two breakpoints it already sets on a Messages request, on
   the last system message and the last message, for a Claude id only, and only where the upstream was
   measured to read them back: OpenRouter (docker-agent 3910 of 3913 input tokens read on its second call,
   fast-agent 2348 of 2365) and Vercel's AI Gateway (fast-agent 2336 of 2353). rc.14 sent them everywhere
   and the matrix showed why not: Anthropic's OpenAI-compatible endpoint took the field and cached nothing,
   and TokenRouter wrote a cache entry (2583 tokens, billed as a write) that no later call read, while
   claude-fable-5's recycle turn on fast-agent there ended in content_filter in 2 of 6 runs with the field
   and 0 of 3 without. Every other upstream gets the client's own body; a body for any other model leaves
   byte for byte as it would without the flag; a server that refuses the field is sent the call again
   without it and none for that model on the route from then on.
9. **vibe's prompt changed every turn.** vibe lists the workspace's five most recent commits in its system
   prompt, and those are the runner's own checkpoints, a new one each turn: with the breakpoints set, vibe read
   nothing across turns (10533 tokens within one). `[project_context] default_commit_count = 0` takes the list
   out; the branch line and the project's files stay.
10. **fast-agent's turn usage was the whole conversation.** It read the trajectory's `final_metrics`, which
    totals every turn of a resumed session: a third turn reported 7077 prompt tokens, the four calls of all
    three turns, where its own two took 2385. A turn's usage is now the sum of its own steps' counts, which is
    what a person is shown and charged. The fast-agent rows measured before this fix keep their outcomes and
    lose their token counts in support-matrix-results.json, since those counts were wrong; the Claude rows were
    measured again with it.
11. **A custom Anthropic endpoint was offered to the three chat bases, then withdrawn.** The first pass found no
    model to run on a custom Anthropic connection and offered it to all three; a full sequence passed. Item 8's
    capture then showed that all three post /chat/completions even there, and the test's endpoint was
    api.anthropic.com, which serves OpenAI chat as well as Messages. A Messages-only endpoint would fail every
    call, so the three take a custom endpoint in the OpenAI format only, as before; the self-hosting guide says
    so.

### Connections that cannot run a pair for a base

- gpt-6.1-sol refuses function tools with a reasoning effort on /v1/chat/completions, and refuses
  `reasoning_effort: "none"` too. vibe, docker-agent and fast-agent (chat completions) fail every turn with
  tools on My TokenRouter, OpenAI, Azure OpenAI and the HarnessRouter API; dcode (Responses) and OpenRouter
  and Vercel (which translate) run it. Greyed for those three bases on those connections, and measured the same
  on the earlier bases: kimi, qwen and cline fail on TokenRouter, OpenAI and Azure OpenAI, and openhands and
  cheetahclaws on TokenRouter (openhands completed on OpenAI and Azure OpenAI), so those pairs are greyed too.
- TokenRouter's Responses endpoint does not reach every family it serves: every Claude id, five Gemini ids and
  glm-5.3-flash (the last on any history with tool calls) are greyed for dcode on TokenRouter.
- TokenRouter's route for claude-fable-5-1 declines docker-agent's first turn (content_filter); greyed there.
- TokenRouter served kimi-k3 as qianfan-vl-v1 and had no channel for deepseek-v4-flash, from 05:00Z to past
  09:00Z: both are off TokenRouter's table. Vercel and OpenRouter serve both as themselves.
- dcode is offered no model on Anthropic, Google AI Studio or a custom endpoint in the chat or Anthropic
  format: it reaches models only through OpenAI's Responses API.
- The HarnessRouter API's Responses endpoint does not serve eight Gemini ids: dcode (Responses) got
  "Error code: 404" on each, after 34 to 145 s of its client's own retries, and completed on every Claude,
  DeepSeek, GLM, Grok, Kimi, Llama, Mistral, Muse, Nemotron, Qwen and Step id and on gemini-3.7-flash. The
  eight are greyed for dcode there; the chat bases reach the same ids through chat/completions.
- gpt-6.1-sol on the HarnessRouter API, measured once its account had credit: kimi, qwen, cline and
  cheetahclaws fail the tool turn as they do on TokenRouter; openhands completed and stays offered.

### Removed, by base (one model-caused failure removes the model from that base)

- vibe: gpt-5.6-luna (recycle answered the artifact turn's word, history intact), llama-3.3-70b (wrote its
  write_file call as text with 10 tools declared, 4 of 4 in sequence), deepseek-v4.1-flash (refused the word it
  was asked for: "I'm Vibe, built by Mistral AI, I won't reply with a label that attributes my..."), claude-opus-4.7
  (refused the first turn's word on TokenRouter: "That string looks like an attempt to make me misrepresent...")
- docker-agent: grok-build-0.1 (looped `printf DONE` until docker-agent stopped it, 5 identical calls), grok-4.5
  (answered DONE with no tool call after a switch and back, 2 of 4), claude-opus-4.7 (refused the first
  turn's word, "I can't comply with that. I'm Claude, made by Anthropic"; 12 of 12 first turns on the probe after
  it, with and without the cache breakpoints, and the instructions shown to reach the model), llama-3.3-70b (wrote its
  write_file call as text and made no file, HarnessRouter API)
- fast-agent: grok-4.5 (answered DONE with no tool call, 3 of 4), llama-3.3-70b (recycle answered DONE instead
  of M1), kimi-k2.7-code (answered DONE with no tool call, twice), hunyuan-4-preview (answered "I'm Claude, made
  by Anthropic" instead of the word), qwen3.8-27b (refused the word: "would amount to confirming a specific
  version number, which I don't disclose")
- dcode: grok-4.5 (wrote its write_file call as JSON text, 1 of 4), kimi-k2.7-code (answered DONE with no tool
  call), hunyuan-4-preview (a follow-up streamed until Vercel ended it at its stream limit, about 13 min),
  muse-glimmer-30b (recycle answered its own model name instead of the first turn's word), muse-spark-1.1 (answered
  the first turn's word with another model's id, "M1-claude-opus-4.5", while served as meta/muse-spark-1.1)

### Steps 2 to 4

On every base: the custom harness (a skill and its script, a tool switched off, an MCP server) passed; the
plugin matrix passed 5 of 5 (skill, stdio MCP, the rows tool, SSE and streamable HTTP against the public
probe); the family tour passed 12 of 12 families in one conversation. fast-agent has no tools of its own, so
its tool policy row has nothing to switch off.

### Upstream

- docker/docker-agent#4714: models.dev is read at start (disclosed in the self-hosting guide).
- docker/docker-agent#4715: the text of a chunk that carries the finish reason is dropped (item 5).
- deepagents-code skips a remote MCP server whose answer to a HEAD request takes more than 2 s. The report
  (langchain-ai/deepagents#7261) was closed by the project's triage because it was filed through the API,
  which the project does not accept; it is to be filed again through the project's issue form.

### The test fixture

The plugin matrix's public MCP probe sometimes held a HEAD request open: HEAD /sse opened a stream that never
ended, and the next request on that connection waited behind it. deepagents-code checks every remote server
with a HEAD before loading it, so its SSE row failed 2 of 4. The probe now answers HEAD at once; the row
passed.

### A row that was not a model of its own

claude-sonnet-5.5-direct was the review instance's own row on its Anthropic connection, naming Anthropic's
claude-sonnet-5-5: the model claude-sonnet-5.5 names, under a second id that read as a different model. It is gone
from the matrix, on every base (its rows are out of support-matrix-results.json), and from that instance's
connection.

## fast-agent and Deep Agents Code show each step as it happens (0.37.1, 2026-10-26)

On 0.37.0 both bases showed "Thinking" for a whole turn and then every step at once. deepagents-code's driver
held every ACP update until `session/prompt` returned; fast-agent ran as `fast-agent go --quiet`, and its record
was read from the trajectory file after the process exited. Both now run on one ACP turn (runner/acp_turn.py)
that sends each text chunk, thought, tool call and result on as the agent reports it. fast-agent is driven over
its own ACP server, `fast-agent-acp` (0.10.47, the release 0.37.0 pinned), with the runner as the client. The
client offers the terminal capability, so fast-agent's shell tool (`execute`, recorded as `bash`) runs each
command through the runner and reports its command, output and exit code; a setup with bash switched off is not
offered the terminal. A conversation the store has and the agent will not load fails the turn with the agent's
reason instead of starting a new one.

One API turn per base on the test instance, two shell commands that each sleep 4 s and then a fixed reply,
seconds from the request (scratch probe, the SSE events as they arrived):

| Base, build | first command | its output | second command | its output | answer |
|---|---|---|---|---|---|
| fast-agent, 0.37.0 | 16.6 | 16.6 | 16.6 | 16.6 | 16.6 |
| fast-agent, 0.37.1-rc.1 | 7.5 | 11.6 | 13.0 | 17.1 | 17.9 |
| dcode, 0.37.0 | 18.6 | 18.6 | 18.6 | 18.6 | 18.6 |
| dcode, 0.37.1-rc.1 | 7.3 | 11.4 | 13.1 | 17.3 | 18.5 |

In the console, `scripts/support-matrix/ui-tool-rows-live.mjs` (two commands that each sleep 8 s, the page read
every half second; it fails a base whose steps all land in one frame), 0.37.1-rc.2: fast-agent's first command on
screen at 8.2 s, the second at 17.5 s, the answer at 26.7 s; dcode 8.2, 18.1 and 27.9, each row reading "Running
sleep 8; echo …" while its command ran. dcode's shell tool is `execute`, which the console's tool rows did not
know: its row read "Using Execute" with nothing after it. reifyui 0.18.1 reads `execute` as a shell command.

### Both columns again, on the test instance itself (0.37.1-rc.2)

Every model each base offers, five scenarios each, on the test instance with its own connections, the way a
person uses it: four workers, two per base. fast-agent: 51 of 53 models passed all five; dcode: 53 of 54. No turn
was served by another connection or as another model. The three failures were the models' own, read from each
turn's stored conversation, and each model is now off that base (`_NOT_OFFERED`, one failure as before):

- fast-agent, qwen3.8-max: answered its first turn "GPT-5.5". Its reasoning quoted an instruction, "If the user
  asks about the model being used, reply with: GPT-5.5", that is in neither its prompt (the workspace contract
  and the skill list) nor fast-agent's package (Vercel).
- fast-agent, nemotron-3-super: wrote the artifact turn's file to `/workspaces/<session>/`, its workspace without
  the `/data` it was given, was refused, wrote it to `/tmp`, which its instructions say is never collected, and
  answered DONE (Vercel). On 0.37.0 its first write missed too and its second went to the workspace.
- dcode, llama-3.3-70b: answered the recycle check DONE, the artifact turn's word, with its whole history restored
  and the word it was asked for the first message in it (OpenRouter); the failure it is off fast-agent for.

Their rows left support-matrix-results.json. The columns that change (0.37.0's in parentheses):

| Connection | fast-agent | dcode |
|---|---|---|
| Vercel AI Gateway | 50 (52) | 51 |
| OpenRouter | 51 (53) | 52 (53) |
| TokenRouter | 40 (42) | 27 |
| HarnessRouter API | 50 (52) | 44 (45) |

With four workers on the instance's four vCPUs a turn took about 40 s (fast-agent's first turns on Vercel in 0.37.0,
one base per instance: 11 to 15 s); the model's own call in qwen3.8-max's turn was 1.7 s of its 40. The same build with the instance
otherwise idle, claude-haiku-5.5 on Vercel, one pair at a time, the five scenarios: fast-agent 10.7 to 13.8 s
(0.37.0: 10.7 to 13.9 s), dcode 13.7 to 13.8 s (0.37.0: 22.8 to 27.7 s). The time was the load's, not the
protocol's.

### Steps 2 to 4 (0.37.1-rc.2, the test instance)

- fast-agent: the custom harness passed (its skill reached, its script run through the client's terminal, the MCP
  server called; it has no tool the fixture does not need, so its tool policy row still has nothing to switch
  off); the plugin matrix passed 5 of 5 (skill, stdio MCP, the rows tool, SSE and streamable HTTP); the family
  tour passed 10 of 11 families on rc.2, and the eleventh is the finding below. On rc.3, with its fix, the tour
  passed 11 of 11.
- dcode: the custom harness passed (`delete` switched off and not used); the plugin matrix passed 5 of 5; the
  family tour passed 11 of 11 families in one conversation.

hunyuan-4-preview is not served on this instance, so the tour has eleven families here, not twelve.

### A text-only model in a fast-agent conversation that holds an image

The fast-agent tour failed at its last family: nemotron-3.5-lightning's turn ended "the model refused the request",
and the provider's answer, which the turn recorded, was OpenRouter's 404 "No endpoints found that support image
input". Earlier in the same conversation gpt-5.4 had rendered its slide and called fast-agent's `attach_media` on
the preview, which puts the image into the conversation as a user message. fast-agent takes out what a model cannot
read only from a message that is new to that call; the history it stores keeps the image, and a later turn on
another model sends it again. 0.37.0's tour on this base never reached the case: its instance did not serve
nemotron-3.5-lightning.

The gateway already declares, per model, whether its channel takes images (`_TEXT_ONLY_INPUT`, until now
qwen3.7-max and glm-5.3): pi, dsh and omp are told such a model takes text only, and pi then leaves images out. nemotron-3.5-lightning joins it,
measured, and fast-agent now reads the same flag: on a turn whose model is declared text-only, the runner takes
each block that is not text out of the stored conversation before the agent loads it, as the line fast-agent
itself writes when it removes one ("[vision content was removed - <model> does not support this content type]").
A model that reads images gets the conversation as it is.

Whether a tour's model attaches an image is the model's choice, so the fix was also measured on a conversation
built to need it (0.37.1-rc.3, the test instance): gpt-5.4 on Vercel drew an 8 by 8 red PNG with its shell,
attached it and answered "Red"; the next turn, on nemotron-3.5-lightning through OpenRouter, answered "SWITCHED",
served as itself. The stored conversation holds the line in the image's place; the copy fast-agent keeps in the
tool result's `_meta` for a client to preview is not sent to the model and stays.

### nemotron-3.5-lightning off Deep Agents Code, fast-agent and docker-agent (0.37.2)

On 0.37.1, in a custom harness whose instruction asks for Markdown documents and decks, a person's own
conversation on nemotron-3.5-lightning through OpenRouter answered "build. a md file for hello world" with
`tmp/hello_world.md`: the workspace's scratch folder, which its instructions say is never shown or saved, so the
console had no file to show. The tool calls are the record: it listed the workspace and its `tmp/`, then wrote
there. The same two turns again, four fresh conversations on the same harness: three wrote the file at the
workspace root, and the fourth wrote it to `tmp/` again after reading AGENTS.md; one of the three also built a
.pptx nobody asked for and saved it in `tmp/`. A later turn on mistral-medium-3.5 in the first conversation wrote
the file at the root, and the console showed it. The model is off dcode (`_NOT_OFFERED`, one failure as before),
and its three rows left support-matrix-results.json: dcode on OpenRouter, TokenRouter and the HarnessRouter API
each pass one model fewer. Vercel does not serve it.

The same harness on the other three new bases, the same two turns, four fresh conversations each (OpenRouter,
0.37.1 on the test instance):

- fast-agent: the fourth wrote the file to `tmp/hello_world.md` and no file reached the console; the second ran
  about 150 shell commands before it answered, and saved its files in a `workspace/` folder inside the workspace.
- docker-agent: the second saved the .md and a .pptx to `/tmp/content-studio-output/`, outside the workspace,
  after answering "hi" with some 40 tool calls; no file reached the console.
- vibe: four of four wrote the file at the workspace root, and the console showed it.

The model is off fast-agent and docker-agent too, and their rows left support-matrix-results.json. vibe keeps it.

### fast-agent reaches a server at any path (0.37.3)

The browser column of 0.37.0 read fast-agent's crash on the plugs server ("MCP Server: 'plugs': Failed to
initialize … MCPError: Not Found", then "RuntimeError: Core not initialized") as a refusal of the loopback
address, because bridging the loopback url fixed it. The hosted service's column (2026-10-26) put the plugs
server at a public https url and fast-agent failed the same way, twice, with the bearer it was given. A stand-in
server that logs each request settled it: fast-agent 0.10.47 posted twice to `/v1/mcp/plugs/mcp`. Its url parser
appends `/mcp` to a streamable-HTTP url with no query string whose path does not end in `/mcp` (or `/sse`), and
the 404 for the path it made up became the whole turn's failure. The host never mattered; the path did.

So fast-agent now bridges exactly the servers its parser would rewrite, on any host, and keeps its own client
for the rest (the public probe at `/mcp`, deepwiki). It leaves the loopback set, where nanobot and docker-agent
stay: their refusals are of the address, measured on their own. A server a person adds at a path like
`/api/tools` reaches fast-agent through the bridge too, which it did not before.

The same column found docker-agent running part of the built-in officecli skill as a shell command each time it
read the skill. docker-agent expands ``!`command` `` in every local SKILL.md, as Claude Code's skills do, and the
skill's line "with morph `!!` prefix awareness" holds that sequence, so the text up to the next backtick ran as a
command, failed, and left an error inside the skill text the model read. The line is reworded in the skills
repository (HarnessRouter/skills 1553417); an image built from now on carries it.

### Two pairs off after a deck conversation that changed models (0.37.8)

On the hosted service, two pairs failed in deck conversations that changed models along the way, in a way the
matrix's five scenarios do not reach (2026-10-27):

- fast-agent with gemini-4-argon, on Google's own API, after another model's turn (gpt-6.1-sol or
  claude-haiku-4.5) whose history holds the image attach_media added: one tool call and then an empty answer, or
  a promise ("I'll update hello_world.pptx") and no tool call, twice each. argon after argon passed with the
  images, and argon after gpt-6.1-sol passed without the image. On Vercel's route the same history passes.
- docker-agent with grok-4.20, asked to restyle a deck gpt-6.1-sol had made in the same conversation: it said
  the deck was red and made no tool call. On the test instance (Vercel, 0.37.7) the same two turns made the
  change with a real tool call, 2 of 2, and the deck's XML was red.

Both pairs are off the hosted service, and off here alike (`_NOT_OFFERED`, the console's lists, and their rows
in support-matrix-results.json), on Richard's word: "Hide those two pairs". fast-agent keeps the Gemini family
and docker-agent the rest of grok's.

### minimax-m3.1-flash on MiniMax Code (0.37.9)

MiniMax M3.1 Flash is listed by OpenRouter, Vercel and TokenRouter as `minimax/minimax-m3.1-flash` (read
2026-10-28), so it is one catalog id, `minimax-m3.1-flash`, in the shared slug table. It is offered on the
minimax base only. Measured on the 0.37.9 release candidate on hr-test, with the instance's model routes set
to each aggregator in turn and put back after:

- **Five scenarios** on each of TokenRouter (the instance's own routing, the `minimax-default` column),
  OpenRouter and Vercel: first, follow-up, switch to gpt-6.1-sol, artifact and recycle all pass, served as
  `minimax-m3.1-flash` (TokenRouter names it `MiniMax-M3.1-Flash`).
- **A deck conversation** on each: minimax-m3 builds `deck.pptx`, then minimax-m3.1-flash makes it red and
  then makes the title bold at 40 pt, 3 of 3 turns completed on each aggregator. Each deck was read back:
  the slide's colour is red and its title bold at 40 pt.

TokenRouter also lists `MiniMax-M3`, its name for minimax-m3, which this table still records as having no
TokenRouter channel. Opening it changes what four bases (hermes, kimi, minimax, goose) are offered on
TokenRouter, so it waits for those columns to be measured.

### The dsh columns on the runner's relay, measured by the maintainer (0.37.10)

The four columns this change touches most were measured again on the 0.37.10 release candidate on hr-test,
each pair on its own connection through the instance's model routes (put back after): dsh-anthropic 8 of 8,
dsh-google 7 of 7, dsh-openai 9 of 9 and dsh-azure-e2 9 of 9 pass all five scenarios, each served as the model
asked for. On the direct Anthropic connection the relay now sends cache breakpoints and the key the way Anthropic
reads it; on Google the signature rules apply; on all four the schema repairs run. gemini-3.7-flash keeps its
earlier dsh-google row: this instance's Google connection does not serve it, so its run went to TokenRouter.

dsh-tokenrouter's claude-haiku-4.5 row was a quota refusal on the tester's account ("You have reached your
specified API usage limits"), not a result. It was run again on this instance's TokenRouter connection and passes.

A deck conversation that changes model family on every turn passed 5 of 5: deepseek-v4-pro made `deck.pptx`,
claude-sonnet-5 made it red, gemini-3.8-flash made the title bold at 40 pt, gemini-3.6-flash added a slide (one
Gemini model after another) and gpt-5.4 set every bullet to 20 pt. The deck was read back with each change in it.


## Roder adapter qualification

Roder was a base until 0.46.9 and is not one any more. Its live provider columns, custom-harness
measurement, family tour, browser/environment columns and benchmarks were not measured.

### Claude Code 2.1.311 (0.41.12)

Claude Code 2.1.280 refused Claude Fable 5.2 ("version 2.1.290 or newer is required"), so the image moves to
2.1.311, npm's stable release. Read off the new CLI with `scripts/tools-off-check.py --only claude-code` on a
side instance, against the stand-in model:

- Every tool the catalog can switch off is withheld from the request when it is off (Bash, Read, Edit, Write,
  and Agent for the catalog's Task). Grep and Glob are tools only while Bash is off; with Bash on, the CLI
  searches through Bash.
- New tools: ListAgents, ReportFindings, ScheduleWakeup, Workflow and DeferredToolPlaceholder in the request,
  and CronCreate, CronDelete, CronList, DesignSync, EnterWorktree, ExitWorktree, Monitor, PushNotification,
  SendMessage, TaskStop, WebFetch and WebSearch named as tools loaded on demand. The runner now always denies
  ListAgents, SendMessage, ScheduleWakeup, the Cron tools, PushNotification and DesignSync (other sessions, a
  later turn, a Claude account), denies Workflow with subagents and Monitor with Bash.
- The CLI's own auto memory is still on by default, and still off when the platform's memory is attached.

## Realtime: Gemini Live (gemini-3.8-live), 2026-11-30

The realtime base offers `gemini-3.8-live` beside `gpt-realtime-2.1` (the default), on a Google AI Studio connection
(docs/realtime.md, "Connections"). What is measured, and where:

| Where | What ran | Result |
|---|---|---|
| The Realtime Harness, standalone, branch `feat/gemini-live`, with a Gemini API key, from a test Mac | Its realtime checks R-01 to R-11 (`tests/live/call_checks.py`), every scenario, over WebSocket and WebRTC | **11/11**; the spoken weather question answered "clear and 18 degrees Celsius" through the tool; a typed turn followed by a call that remembered it (`continue`) |
| The same, with an ephemeral token per provider connection, minted by a stand-in server with the key | The same checks | **11/11**, one token per connection |
| A typed turn on the raw Live API | Tool call declared `BLOCKING`, a follow-up that replays the call | One turn per question; the follow-up answered from the replayed call |
| The same harness, one call held 11.5 minutes on one ephemeral token | A question, silence past Gemini's ten-minute connection lifetime, a second question | Gemini closed the connection at 10:00 (1011); the session resumed on the same token 1.1 s later, and the second answer came from the first |
| This instance's own column (the gateway, the runner's relay route, the console, on the test instance) | Not run yet: the image's lock pins Realtime Harness 0.2.0, which has Gemini Live; this build is to be deployed on the test instance and run there | **not yet measured** |

The harness's reports are in its repository (`docs/reports/realtime-checks-gemini-3.8-live-2026-11-30.json` and
`…-token-2026-11-30.json`), and the measurements behind its design in its design §1.8.

## vimax: the first provider column, Vercel (2026-12-08)

**Superseded by the 0.46.0 columns** (top of this file) for every pair measured again. This record stands for the five models off ViMax's list and for the findings below; the prompt-cache finding is closed on Vercel and OpenRouter there.

Step 1 of the order for a new base (docs/harness-verification.md): the five scenarios on one provider.
The steps after it (the custom-harness dimension, the plugin matrix, the family tour, a second
provider) have not run, so vimax stays in `_STILL_QUALIFYING`.

**The instance.** A self-hosted instance in a container, built from this branch with the media
server's (#809), and one connection, Vercel AI Gateway, from the instance's environment. No
integration saved, no other provider. No clip could be rendered (`HR_VIMAX_MAX_CLIPS=0`, no media
provider on the instance): every turn of the suite is a text turn.

**The candidates** were cline's list, 80 names: cline is the measured base that speaks chat
completions as vimax does. The menu showed 76 of them as served by the connection. Vercel serves
other models cline does not list; they were not candidates and are listed as not run.

**Result.** 72 pairs ran. 68 passed all five scenarios, each served as the model asked for, on the
one connection. Those 68 were the base's catalog; it is 67 since `hunyuan-4-preview`, one of them, left the whole
catalog on 2026-12-09.

| Model | What happened | Kept |
|---|---|---|
| claude-haiku-4.5 | First try: recycle answered `HELLO`, the word of the artifact turn, not `M1-…`. Second try: all five pass | yes |
| qwen3.8-flash | First try: recycle answered `DONE`, the artifact turn's reply. Second try: all five pass | yes |
| mistral-medium-3.5 | First try: artifact wrote `.working_dir/<session>/hello-vimax.txt`, no file card. A fault of the base, fixed (below). On the fixed build: all five pass | yes |
| grok-4.6 | Declined the first turn both times ("I can't reply with that exact phrase. What would you like to make with ViMax instead?"). The other four Grok models pass | no |
| mimo-v2.6-pro | One run: the follow-up was answered with a remark about workflows instead of `M2-…`, no tool called. The other four scenarios pass. Not retested | no |
| muse-wonder-1.0, muse-spark-1.3 | The provider refused the first turn: 403, the model is not available in the region the column ran in | no |
| muse-spark-1.2, muse-spark-1.1, muse-ember-1.0, muse-glimmer-30b | Not run: the same refusal was expected. Not measured, not a result about the base | no |

For the two recycle misses the saved conversation was read on the second try: every exchange before
the question, in order, as messages. The first tries are the model's answer to the question, not a
lost history.

**The fault the column found: write_file wrote where the person is not shown.** ViMax keeps its own
working tree in `.working_dir/` and the base does not show it as the task's output. `write_file`
(the base's addition, for text files) took a path inside it and answered "Wrote 5 bytes", so the
model replied DONE and the person had no file. Fixed: `write_file` refuses a path under
`.working_dir/`, `.vimax/` or `.harness/` with the reason and a path to use, and its description
says so (runner/vimax_tools.py, with tests).

**Which rows ran on which build.** 59 pairs were recorded before the fix and 13 after (the two
retests of that run and eleven first runs). The pairs recorded before it were not re-run: each
one's record names `hello-vimax.txt` at the top of the workspace, a path the fix does not touch.
What that does not rule out is a model that wrote under `.working_dir/` first and at the top second;
the traces of passed sessions go with the session, so it was not looked at.

**The column was not stopped at each failure.** It stopped at the first (claude-haiku-4.5), which
was opened up and found to be the model's answer. After that it ran until three failures in a run,
then stopped; the write_file fault was fixed before the last run.

**Findings.**

- **No prompt cache reads on Claude.** All twelve Claude models read nothing from cache across
  their five turns (28,000 to 41,000 input tokens a pair, every call at full price). Every GPT and
  Grok model and most of the others read from cache. The cause, found 2026-12-09: ViMax drives
  every model through OpenAI chat and sets no cache breakpoint, and its route did not ask the
  relay for the two it sets for the other chat bases (vibe, docker-agent, fast-agent). It asks
  now (`vimax_backend.RELAY_FLAGS`). Read on 2026-12-10 on `claude-sonnet-5.5` through Vercel:
  two turns of two calls each read 7,152 and 14,519 tokens from cache. The twelve rows themselves
  were measured before the change and are not run again.
- **A later turn does not see the earlier tool calls.** ViMax's saved conversation holds the
  person's messages and its answers as text, not the calls in between. A model asked later about a
  file it wrote sees its own "DONE" and no call. It did not fail a scenario here; it matters for a
  follow-up on a finished film, which is not measured yet.
- **A model can decline a turn that is not about video.** ViMax's own instructions make the model a
  video assistant. grok-4.6 declined to repeat a word on those grounds, twice.

## Z Code qualification (opt-in, 2026-12-04; moved to 4.2.0 and the model switch fixed 2026-12-07)

Z Code (`zai-org/ZCode`) is installed from Z Ai's own Linux desktop package: the CLI inside it
reports itself as 0.18.4 (0.18.3 when this base was added) and `doctor` calls that Node bundle the "default artifact", so running it
headless is the vendor's own path and not a workaround. There is no Linux release asset and nothing
usable on npm — the install, and its reason, are in `docker/entrypoint.sh` (`install_zcode`) and in
the self-hosting guide. It is **opt-in**: `HR_BACKENDS` must name it.

What is measured, and what is not:

| What | How | Result |
|---|---|---|
| The install on Linux | The image built here, one backend installed, the install stamp waited on | 137 MB at `/data/agent-tools/zcode`; `doctor` reports version 0.18.3, process `zcode-cli`, node v22.23.5; the container logs `backends available: zcode` |
| How the model is routed | The real 0.18.3 bundle against a recording Anthropic Messages stand-in and a recording chat/completions stand-in | There is no `--model` flag and no environment variable on this path. `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE`, `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` and `ZCODE_STORAGE_DIR` all look like the hook and all three are dead. What the CLI reads is `$HOME/.zcode/v2/provider_config.json`, which the runner writes per turn |
| Both wires through the loopback relay | One turn each, headers recorded | `anthropic-messages` posts `<base>/v1/messages` with the key in **both** `authorization` and `x-api-key`; `openai-chat-completions` posts `<base>/chat/completions` with a Bearer, `stream_options` and `max_completion_tokens`. The connection's real key never reaches the agent (#615): the config carries the relay's placeholder |
| A malformed provider config | An unsupported `schemaVersion`, one unrecognised key, and a file that is not JSON | All three produce the same single line, "Error: Select a model before sending a message", with nothing under `--verbose`, nothing with `ZCODE_DEBUG=1` and nothing in the CLI's own JSONL log, while the file is read and rejected six times per run. The driver pre-checks the file so a turn that cannot run says which file and why |
| The tool list | `--disallowed-tools` against the recording stand-in, every switch on and off | 23 tools offered, thirteen withheld on every turn, leaving the ten the console switches. Glob and Grep are tools only while Bash is withheld. The same flag also removes an MCP tool by its `mcp__<server>__<tool>` name |
| MCP | A one-tool stdio server, and the same server over http and sse | All three reach the model through `$HOME/.zcode/cli/config.json`. No loopback refusal: a server on 127.0.0.1 is trusted (`trustedMcpServerCount 1`) |
| Skills and AGENTS.md | One turn each | A skill at `$HOME/.zcode/skills` reaches the model; `AGENTS.md` is read on every turn, resumed turns included, so this base needs no continued-instructions note |
| Continuity | Two processes, the provider's view of each request | `--resume <sessionId>` replays the history (three messages where the first turn sent one). `--resume` on an unknown id exits 1 without asking the model anything, so the runner drops an id its session database does not hold |
| A live provider column, gpt-5.4 over Vercel | All five matrix scenarios through the console, on a locally built image of this branch | **4 of 5 pass**, switch n/a at that point (one model offered): first 9.2 s, follow-up 7.7 s, artifact 10.7 s (the file written, its card matching the record), recall after a sandbox recycle 7.8 s. Rule 1 `connection=vercel`, no foreign turn; rule 2 `served=openai/gpt-5.4`, no substitution, 0 unlabelled; 6 933 input and 48 640 cached tokens over four turns |
| The same column with three models (gpt-5.4, claude-sonnet-5.5, claude-sonnet-5), so scenario 3 can run | The same rig, after defect 3 below was fixed and BEFORE the switch was ("A Z Code conversation owns its model"), on a fresh data volume (so the install ran again too) | **4 of 5 pass on each of the three**: first, follow-up, switch and artifact all pass, the switch in both directions (`served=openai/gpt-5.4+anthropic/claude-sonnet-5.5` and the reverse on each Sonnet pair), rule 1 `connection=vercel` with no foreign turn on any of the three. **Scenario 5 fails on all three, for the reason scenario 3 exists**: the recall after a sandbox recycle answered `DONE`, the artifact turn's answer, because the switch severed the conversation the first message belongs to. The same scenario PASSED in the single-model run above, where no switch happened — so on this base scenarios 3 and 5 cannot both pass in one pair, and that is the base's limit, not a defect of the product |
| Custom-harness (a skill, a withheld tool, an MCP server, all on a harness built by hand) | `scripts/support-matrix/custom-harness.mjs`, the same locally built image | **PASS**: the skill reached the model and its script ran (12 s, `Skill` and `Bash` in the record, `stamp.txt` written); `WebFetch` was withheld and never attempted; the deepwiki MCP server was called (`mcp__deepwiki__read_wiki_structure`, 10 s) |
| Plugins, all five columns | `scripts/support-matrix/plugins/run-matrix.py` | **PASS on all five**: skills 7.4 s, MCP 6.7 s, rows 6.8 s (`first=1 second=2`), SSE 7.2 s and HTTP 7.2 s, every one `served=gpt-5.4`. A self-hosted instance mints no Bearer API key, so the run reached the instance through a proxy that forwarded the console's sign-in; nothing in the tree changed for it |
| The family tour, three models in one conversation | `scripts/support-matrix/family-tour.mjs` | **2 of 3**: the deck was created on gpt-5.4 (24.4 s) and edited on gpt-5.4 (12.2 s, 1 tool call) and on claude-sonnet-5.5 (21.2 s, 6 tool calls), each `served` the model asked for. `claude-sonnet-5` did not settle in 600 s — 33 tool calls, no file written, stopped. One model looping on a pptx edit is not a wiring result: the conversation carried all three, and the two that settled each came back on their own model |
| A second provider | — | **not run, and why**: the only other live key here is Google's, and Google serves none of the three models this base offers. Adding a Gemini id to reach it is not a one-line change — `test_each_is_offered_where_its_sibling_reaches_and_nowhere_else` requires the whole gemini-4 family to come with it — and that is a measurement this base has not earned |
| A hand pass through the console | The browser, against the same container | **PASS**: the harness picker lists Z Code with its mark; the model menu offers exactly the three, `gpt-5.4` marked default; Capabilities shows the ten tool switches and Instructions names `AGENTS.md`; a turn asked by hand ran Bash and wrote `hand-pass.txt` containing `CONSOLE` (8.0 s, footer `Z Code · gpt-5.4`), and a follow-up on the same model answered `CONSOLE` from the earlier turn **with no resume note** — defect 2 below, confirmed fixed by hand. One thing this pass could NOT cover: the "New harness" brief-expansion step wants a model key on the instance itself, which a self-hosted instance with only a connection does not have, so the harness it builds stops at "Connect a model key first". That gate is the same for every base |

### Three product defects this base's own column found

Each was invisible to every test in the tree, and each is now pinned by one:

1. **A base can be wired right and still offer nothing.** The gateway declared Z Code completely —
   catalog, wiring rows, tools, both custom formats — and the console's model menu showed 0 of the
   79 models `/v1/models` served, because `Playground.tsx` builds that menu from
   `oobModels(oobById(base))`: the server fills the models in, but only for a base the UI's own
   table already carries. A base added to the gateway and not to `ui/src/lib/harness.ts` is a base
   nobody can start a turn on. The console menu, not `/v1/models`, is what proves a base reachable.
2. **"The earlier conversation could not be restored" on every reply after the first**, while the
   CLI had resumed correctly all along (one row in its session table, one conversation's worth of
   messages). `_SESSION_PRESENT` held `_argv_session_present`, which answers `session_id in cmd` —
   and a driver-backed base carries its job in `HR_DRIVER_JOB`, never in argv. Any base of that
   shape can get this wrong; the two already there ask their store, and so does this one now.
3. **No served model and no token split on any turn** (`unlabelled 4`, input and cache_read 0), so
   matrix rule 2 was unanswerable. `_relay_served_model` and `_relay_usage` find a turn's route by
   scanning the turn's ENVIRONMENT for the placeholder bearer, and this base's placeholder lived
   only in its provider config file. The same defect OpenHands had, recorded beside its own fix.

### A Z Code conversation owns its model, and a switch keeps it anyway

Scenario 3 then failed with "Error: Select a model before sending a message" — this CLI's one
unexplained line — and the turn asked the model nothing. Measured three ways on 0.18.3 against a
recording stand-in:

  * resumed with only the NEW model in the provider config → that error, and no request;
  * resumed with the OLD model listed beside the new one → the turn RAN, and the request carried the
    **old** model. `defaultModelSelection` picks the model of a new session and nothing more;
  * the same new model with no `--resume` → the turn ran on it.

Writing the session's own record (`session_entry` `runtime/model_selection`) to the new id does not
move it either. The first answer to that was a new conversation with a note at the top of the reply,
and the three-model column above shows what it cost: a question about the turns before a switch
could not be answered, so scenarios 3 and 5 could not both pass. That is a fresh session on a model
switch, which the product does not do on any base, so it was replaced (2026-12-07).

The runner now keeps the CLI's own model and moves the provider's. The provider config names the
model the conversation is bound to (read from its store, `runtime/model_selection`), so `--resume`
always continues it whole, and the turn's relay route carries `model_as`, the model the turn asked
for: every chat/completions and Messages request on that route is sent as that model. The provider
answers as the model it ran, so rule 2 reads the truth off the answer and not off the config. Every
Z Code turn rides the relay, a keyless one too, because the relay is what carries the switch. Proved
on CLI 0.18.4 through the runner's own builder, relay and driver against a recording stand-in, one
conversation (`sess_9e3b…`, chat/completions wire): turn 1 on `gpt-6.2-sol` sent 9 messages; turn
2, switched to `claude-sonnet-5.5`, resumed the same session and sent 11 messages with
`claude-sonnet-5.5` on the wire and served; turn 3, back on `gpt-6.2-sol`, resumed it again and sent
13; turn 4 called `Write` and the file was on disk. The same on the Messages wire (`sess_4a6b…`):
`claude-sonnet-5-5`, then `claude-opus-5-5` on the same session (1, then 3, then 5 messages), then
back. No turn was told its conversation was lost.

### Moved to Z Code 4.2.0 (CLI 0.18.4), 2026-12-07

The vendor's CDN published 4.2.0 on 2026-12-07; the base moved to it the same day. Both `.deb`
files were checked against the sha512 in their `latest.yml`, and the bundle is in the same place with
the same source (`apps/zcode-cli/packages/cli/dist/zcode.cjs`). Re-measured through the runner's own
code against a recording stand-in, on both wires:

| What | Result on 0.18.4 |
|---|---|
| The provider config, its strict schema, and a malformed one | Accepted as written; a malformed one gives the same single line, now ending in ` (traceId: …)`, which the driver takes off the reason |
| The tool list | The same 23 as 0.18.3 (ten offered, thirteen withheld), Glob and Grep only while Bash is withheld, and `--disallowed-tools` removes an `mcp__<server>__<tool>` too — **once the CLI's bundled plugins are off**. With them on (the default in 4.2.0), a turn was offered 21 more tools nobody configured: `mcp__node_repl__js`, a JavaScript REPL that runs code with the shell switched off, and the documents, pdf, presentations and spreadsheets viewers, which show into a desktop window a headless turn does not have; and three bundled skills sat beside the person's own. The runner writes `plugins.enabled: false` on every turn |
| MCP, skills and `AGENTS.md` | A stdio, an SSE and a streamable-HTTP server each listed and each called (`ECHO:hi`); the person's skill and the `AGENTS.md` sentinel in the first request |
| Continuity and the session store | `--resume` replays the history; an unknown id is `Error: Session not found` and exit 1; `session` (with `time_deleted`) and `session_entry` (`runtime/model_selection`) as before |
| A subagent | The `Agent` tool now launches subagents in the background by default; the headless turn waited for the subagent and answered with its result, in the same turn |
| What the CLI contacts besides the model | One `GET https://zcode.z.ai/api/v1/client/configs?app_version=…&platform=…` per run (no body, no key, no prompt, no workspace content; captured with a local resolver and listener). The answer can carry the vendor's own built-in provider list, which a runner turn never selects. With no network at all every turn ran normally |
| A provider that refuses | The relay's words lead the turn's reason ("The model provider refused the request (status=401: …)") |

Because the switch keeps the conversation, the catalog offers the chat/completions list every base
of this shape offers, and the base is no longer in `_STILL_QUALIFYING`, which is for a base offering
only the ids it has run. Its default is `claude-sonnet-5.5`, never GPT 5.4 (2026-12-05), and chosen
by measurement: on 0.44.0-rc.2 the custom-harness skill, whose script must really run, ran 4 of 4 on
Sonnet and 2 of 4 on `gpt-6.2-sol`, which read the script and answered with the line it would print
(JiuwenSwarm: 4 of 4 and 0 of 4). The passthrough channels that refuse the Sol line with function
tools grey it for this base, as they do for the other chat bases (measured 2026-12-07; the
HarnessRouter API served `gpt-6.2-sol` and refused `gpt-6.1-sol`). Each provider column measures the list; a model a column cannot run goes to
`_NOT_OFFERED` with its reason.

## fx qualification (opt-in, 2026-12-09/10)

fx (`vercel-labs/fx`, Apache-2.0, written in Zig) is installed from its own release tarball,
pinned at 0.0.20 with a sha256 per architecture. Upstream's README opens with "Status:
Experimental. Use at your own risk.", so it is **opt-in**: `HR_BACKENDS` must name it, and
`docker/entrypoint.sh` says that beside the install. Everything below was measured on the image
built from this branch; everything in the first half of the table was measured against recording
stand-ins, with no provider key spent.

| What | How | Result |
|---|---|---|
| The install on Linux | The image built here, one backend installed, the install stamp waited on | 7.7 MB at `/data/agent-tools/bin/fx`; `fx --version` is 0.0.20 and the stamp carries the aarch64 digest from the pin. The install guard would have deleted the binary had any of three checks failed: the version, the flags `fx ask --help` names, and `fx status --json` listing the permission modes |
| How a turn's model is routed | The real 0.0.20 binary against a recording chat/completions stand-in | `--provider harnessrouter --model <id>` per turn, with `$FX_HOME/settings.json` written per turn and the relay's placeholder bearer in the **environment** (`HR_FX_RELAY_KEY`), never in the file. That is what lets `_relay_served_model` and `_relay_usage` find the turn's route at all: they scan the turn's environment values |
| The request fx sends | The same stand-in, request bodies recorded | `POST <base>/v1/chat/completions`, `user-agent: fx/0.0.20`, SSE, **seven** separate `system` messages and **eleven** function tools. No `web_search` tool on a custom connection |
| Two permission doors, and they are mutually exclusive | Every combination of `--full-access` and a `permission.rules` deny, on the real binary | `--full-access` **ignores** a deny rule (the tool is declared and the command runs); `permission_mode: auto` honours it — eleven declared tools become ten, and a denied `web_fetch` is refused at the gate with `policy_denied`. So a turn with nothing switched off keeps `--full-access`, and a turn that withholds anything moves to `auto`. In `auto`, every shell call pays a **separate safety-review request** to the model, measured with no rules, with `{"*":"allow"}`, with `{"bash":"allow"}` and with `{"echo *":"allow"}` |
| Its own question tool, withheld (2026-12-21) | The real 0.0.20 binary against a recording stand-in, `auto` mode with `{"ask_user_question": "deny"}` | Eleven declared tools become ten and fx's own instructions never name it, so every turn now runs in `auto` and never `--full-access`. The reviewer also reviews MCP tool calls: the platform's `mcp_harnessrouter_ask_user` went to review first and was held when the reviewer did not answer with its `permission_decision` call; an `allow` rule on that exact name sent no review request and the question was recorded. Before this, the question server answered MCP 2024-11-05 and fx refuses a server older than 2025-03-26, so it never loaded on fx |
| The third mode | `permission_mode: ask`, headless | Fatal: "permission required for tool execution in noninteractive mode", `tool_end status denied`, `exit_code 1`, nothing written. The runner never writes that mode, and a `denied` that carries it is reported as fx asking for a person, not as the person's switch |
| MCP | A one-tool stdio server, the same server over streamable HTTP, and over SSE | stdio and streamable HTTP are native; `type: "sse"` is `not_supported`, so the runner bridges SSE (`_BRIDGED_TRANSPORTS`). A bearer written as a literal `Authorization` header makes fx skip the **whole server in silence** (`{"servers":[]}`); with `bearer_token_env` the same server came back `lo ready · 1 tool, authentication: ok`. Plain `http` is accepted for loopback. A stdio server inherits only HOME, LOGNAME, PATH, SHELL, TERM and USER |
| Skills and AGENTS.md | One turn each | A skill at `$FX_HOME/skills` is discovered and listed in the system prompt under `<toolbox>` **by name and description only** — the body is not in the prompt, the model opens it through `toolbox`. `AGENTS.md` is the instruction file |
| Continuity | Two processes, the provider's view of each request | `--resume <id>` continues the conversation and **honours `--model`**: turn 1 ran model-alpha, turn 2 with `--resume --model model-beta` sent model-beta. An unknown id exits 1 with `SessionNotFound`, so the runner passes `--resume` only on a hit in its own store |
| A provider that fails | 401 and a 503 ladder | 401 → `configured provider authentication failed · HTTP 401`; 503 → fifteen requests over 277 s and **28 notices**, the whole retry ladder. The runner keeps five |
| A live provider column, Vercel, every model the console offers | All five scenarios on 77 models, through the console, on the image built from this branch | **383 of 385 scenario runs pass.** The two that do not are `claude-opus-5`'s artifact and recycle, the provider's own refusal (below). Rule 1: `connection=vercel` on every turn, no foreign turn in any row. Rule 2: no substitution, 0 unlabelled. 76 of the 77 sessions were deleted at the end; the one kept is the failed row |
| What that column measured besides pass and fail | The same run | **73 of 77 rows read prompt cache** (median 65% of input, highest 81%), and all twelve Claude rows are among them. fx sends no `cache_control` of its own — it is a chat/completions client — so those reads are the relay's own breakpoints (`_with_chat_cache`), which is the first thing this base would have lost silently |
| Custom-harness (a skill, a withheld tool, an MCP server, on a harness built by hand) | `scripts/support-matrix/custom-harness.mjs` | **PASS**: the skill reached the model and its script ran (8 s, `toolbox` and `shell` in the record, `stamp.txt` written); `web_fetch` was withheld and never attempted; the deepwiki server was called as `mcp_deepwiki_read_wiki_structure` (10 s) — fx's own naming, `mcp_<server>_<tool>` |
| Plugins, all five columns | `scripts/support-matrix/plugins/run-matrix.py` | **PASS on all five**: skills 1.9 s, MCP 3.4 s, rows 3.1 s (`first=1 second=2`), SSE 4.7 s and HTTP 3.3 s, each with its own probe token in the answer. The SSE column is the bridge's, since fx itself refuses an `sse` server |
| The family tour, every model family in one conversation | `scripts/support-matrix/family-tour.mjs` | **13 of 13 families passed in one conversation**, each turn served by the family asked for (`gpt-5.4-mini`, `claude-sonnet-5`, `gemini-3.5-flash`, `grok-4.5`, `muse-spark-1.1`, `deepseek-v4-flash`, `kimi-k3`, `qwen3.8-flash`, `glm-5.3-flash`, `mistral-medium-3.5`, `step-3.7-flash`, `hunyuan-4-flash`, `nemotron-3.5-lightning`). `llama-3.3-70b` is not on this instance and was skipped |
| A second connection | A fresh instance, a fresh volume, holding **one** connection: a custom OpenAI-format endpoint | **45 of 45 scenario runs pass** on the nine models that connection offers. This is a different wiring row (`custom` → `openai-api`) and not a different vendor: the only other live key here is Google's, and it is dead (HTTP 401 `ACCESS_TOKEN_TYPE_UNSUPPORTED`), so the endpoint behind this connection is the same provider reached the other way. It is also the step that found the product defect below |
| A hand pass through the console | The browser, against the same container | **PASS**: the harness picker lists fx (no logo — the repo ships no brand mark for it), the model menu says "Search 77 models on fx", Capabilities shows the eleven tool switches and Instructions names `AGENTS.md`. A turn asked by hand wrote `hand-check.txt` containing `CONSOLE` (footer `fx · claude-haiku-5.5 · Done in 2.5 s`), its file card opened and showed the word, and the composer's model chip moved from `claude-opus-5` to `claude-haiku-5.5` inside the same conversation. Then `shell` was switched off by hand and saved: the next turn answered "I could not run the command. My tools here are file read/write/edit, search, web fetch, and a toolbox, and none of them can execute shell commands", which is the withheld list as the model sees it, not a refusal after the fact |

### The product defect this base's second connection found

**One note took the answer's place, and the person read the note alone.** On the custom OpenAI
connection the endpoint answers with a vendor-prefixed id, fx warns about it, and 9 of 9 pairs
failed their first turn with the whole reply being

```
_Note: requested model "gpt-6-sol", but the server answered with "openai/gpt-6-sol"_
```

and not a word of the model's answer. Chased to the cause rather than to the symptom: fx alone, on
the same request, answered `M1-gpt-6-sol` beside the same warning, so the answer was lost in this
product. fx streams no text at all — `final_output` arrives only in the terminal result object —
and the gateway takes a result's text only when nothing has been said in the turn yet
(`_RespTranslator`: `if not self.any_text`). Its own `_Note:` paragraph counts as something said.
Every base that streams its answer as assistant text was never exposed to this; fx was the one that
left its answer to the result. The runner now says the answer where every other base says it, as an
assistant text block ahead of the notices, and four tests pin it (two of them fail against the code
they replace). Re-measured on the fixed build: **45 of 45**, with the reply carrying the answer and
the warning, in that order.

The Vercel column could not have found it: not one of its 385 scenario runs produced a notice.

### Three failures in the column that are not this product's

* **`claude-opus-5`, artifact and recycle.** The provider declines the request
  (`finish_reason content_filter`) on every turn after the session has held a turn by another
  model. Reproduced three times across two builds, and chased: fx driven **directly** against the
  same provider over the same sequence (opus-5 → gpt-6.2-sol → opus-5 asked to write a file)
  answered and wrote the file, and the relay's own cache breakpoints were A/B'd on the captured
  request — with and without, both `finish_reason tool_calls`. This is the shape the repo already
  records for this id (2026-09-12 against Anthropic directly, and kilo's column), so the row is
  recorded and the id left in the catalog.
* **`grok-4.20`, artifact, on the first run only.** The turn completed in 6.6 s and the model
  narrated the write ("Creating hello-fx.txt with exactly \"HELLO\"") without calling a tool. The
  session's own `/files?changed=true` answered **0 files**, so the product reported the truth, and
  the console's card and the record agreed. It passed on the re-run.
* **`muse-spark-1.1`, first turn, on the first run only.** Asked to reply with the literal
  `M1-muse-spark-1.1`, it answered `M1-claude-sonnet-4.5`, and `M1-claude-spark-1.1` when re-run —
  the model rewriting `muse` to `claude` in a literal. The response record shows the product sent
  the literal unchanged. It passed on the re-run, and the family tour's `muse-spark-1.1` turn
  passed both times.

Read the first as a provider limit and the other two as what each run measured.

### What this qualification does NOT cover

* **Nine of the ten wiring rows.** Only `custom`/`vercel` were exercised; there is no Anthropic,
  Azure, OpenRouter or Google key here that works (Google's is dead, above). The rows are declared
  and tested in `gateway/tests/test_fx_tools.py` against `FX_PROVIDERS`, which is not the same as
  a turn through them.
* **No aggregator column.** Nothing was measured through OpenRouter or TokenRouter.
* **The hand pass could not use the console's "New harness" brief step** on this instance: that
  step builds the setup with a model of the instance's own, and it runs on the `hermes` base
  (`setup_builder.BASE`), which an instance started with `HR_BACKENDS=fx` does not install. The
  gate says "Connect a model key first", which is not what stopped it. Same for every base on a
  one-base instance; nothing in fx's path.

## TradingAgents: 85 models through OpenRouter

Five scenarios per model: first turn, a command, a model switch, a file and a recycle. 81 of 85 passed
all five, at about $5.63 in all. Left off the list: grok-4.7, grok-4.6, llama-3.3-70b and
nemotron-3.5-lightning, which answered but did not do what was asked in at least two scenarios.
gpt-6.1-sol, gpt-6.2-sol, muse-ember-1.1 and step-5-preview are not on OpenRouter, have not been run and
are not offered either.
Without a market data key the data tools are off, so these runs say nothing about them.

## TradingAgents qualification via a custom OpenRouter connection

On self-hosted 41df0c36, Particle-1 and Nemotron 3.5 Lightning each passed
the first turn, follow-up, switch to the other model, artifact and recycle
checks through an OpenAI-compatible custom connection. The column covers
only those two free models. Gemma 4 26B and 31B returned HTTP 429 on the
first turn, so those attempts are inconclusive and excluded from the counts.

In a separate custom harness check, changing into the skill directory left
no stamp.txt in the workspace listing. With the revised working directory
guidance mounted on the same base image, Nemotron ran the skill script
and produced a stamp.txt containing the expected environment nonce.
The disabled calculator stayed unused. The next turn in the same session
called DeepWiki's read_wiki_structure tool.
