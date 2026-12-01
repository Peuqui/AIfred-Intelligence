# Multi-Agent System & Discussion Modes

> **Deutsche Version:** [multi-agent.md](../../de/architecture/multi-agent.md)

How AIfred's agents work together: the built-in and custom agents, the six
discussion modes, how each agent sees the conversation, and which prompt files
drive which step.

For delegating self-contained tasks to a fresh model run, see the
[Sub-Agents plugin](../guides/plugins/subagent.md) and its
[architecture notes](subagent-plugin.md).

---

## Agents

| Agent | Role |
|---|---|
| 🎩 **AIfred** | Main agent — butler & scholar, answers questions (British butler style) |
| 🏛️ **Sokrates** | Critic — questions and challenges with the Socratic method |
| 👑 **Salomo** | Judge — weighs arguments, synthesises, delivers the verdict |
| 📷 **Vision** | Image analyst — OCR and visual Q&A; system agent without a persona, its prompts are the files under `prompts/<lang>/vision/` (those of the camera images belong to the Vigilantia plugin, `prompts/<lang>/camera/` in its folder) |
| 🔥 **Pater Tuck**, 🤖 **Codine**, 🔴 **HAL 9000**, 🕎 **Rabbi Shmuel** | Custom agents shipped as examples in `data/agents.json` (Codine: code + sandbox work) |
| ➕ **Your own** | Created in the Agent Editor — name, emoji, role, bilingual prompts, own memory |

All agents — built-in or custom — are first-class: each has its own row in the
`agent_tuning` map (model, sampling, thinking, reasoning effort, context size,
TTS voice). A new agent automatically gets its settings row, sampling row and
context column in the UI; no code changes, no hardcoded agent lists.

**Customising:**
- All prompts are plain text files in `prompts/de/` and `prompts/en/`
- Agent definitions live in `data/agents.json` (prompt paths, toggles, roles)
- No built-in default agents: nothing creates an `agents.json`. The service starts only when it loads and holds AIfred (`BASE_AGENT`) and the system agents Vision and Calibration with the right roles (AIfred `agent`, the other two `system`) (`agent_config.check_required_agents`); if anything is missing the start aborts with a message naming the file and the missing agents
- **Agent Editor** (settings modal): create, edit, delete agents; DE/EN prompt editing; emoji picker; tool pills with tier badges (T0–T4)
- **Memory Browser**: inspect and clean up each agent's ChromaDB memory
- Personality can be switched off per agent — identity stays, speaking style goes
- Agents answer in the user's language (German prompts for German, English prompts for every other language)

---

## Prompt layers

`agent_system_prompt()` in `aifred/lib/prompt_loader.py` is the one builder of
every system prompt (direct path, channels, debate seats, symposion, sub-agent);
`_merge_prompt_layers()` assembles it from up to twelve layers, in this order:

| # | Layer | When |
|---|---|---|
| 0 | User prefix (`shared/user_prefix`) | when the answer goes to the user and a name is set (once, at the top) |
| 1 | Identity — who the agent is | always (not for a sub-agent without a persona) |
| 2 | Reasoning — how to think | if reasoning is on for the agent |
| 3 | Multi-agent roles — who the others are | multi-agent modes only (with seats) |
| 4 | Situation — what the agent does here | always |
| 5 | Output format | when the answer goes to the user |
| 6 | Formatting rules | when the answer goes to the user and the delivery channel shows Markdown (not FreeEcho.2, Telegram) |
| 7 | Security boundary | only for a message that is not the owner's (strangers, a webhook's payload) |
| 8 | Memory instructions | when agent memory is active (not in incognito) and the call has `store_memory` |
| 9 | Personality — how to speak | if personality is on (not for a sub-agent without a persona) |
| 10 | Tool instructions (+ announcing tool calls) | for the tools the call really has (near the end so tool use is prioritised); announcing only when answering the user |
| 11 | Disciplines — date grounding, quote/currency discipline, appointments, … and asking back | always, very last; asking back only when answering the user |

The situation (layer 4) is the only layer that depends on the path:
`shared/conversation_roles` (direct path and channels), the seat's task
(`debate/*`), `shared/symposion`, `shared/task_run_frame` or a channel's own
situation (`BaseChannel.situation()`; AI-Connect answers another assistant, not
the user). The output language lives only in `shared/output_language` and is
put into the last user message together with the personality reminder at
every seat (reminder in front, output language behind).

The current date and time are part of every prompt, so temporal questions work.

---

## Discussion modes

| Mode | Flow | Who decides? |
|---|---|---|
| **Standard** | One agent answers (selected via the agent pills) | — |
| **Critical Review** | AIfred → Sokrates (critique + pro/contra) → stop | You |
| **Recensio** (code review) | Auctor → censor reads and tests the changed files → per round the auctor's correctura and a new review, up to N rounds | Censor (`[LGTM]`) |
| **Auto-Consensus** | AIfred → Sokrates → Salomo, up to N rounds | Salomo (votes) |
| **Tribunal** | AIfred ↔ Sokrates for N rounds → Salomo | Salomo (verdict) |
| **Symposion** | 2+ freely chosen agents discuss for N rounds, reflection layer from round 2 | Nobody — multiple perspectives |

Rounds: 1–10 (default 3), set in the settings panel. The 💡 icon opens a modal
with an overview of all modes.

### Auto-Consensus

```
┌─────────────┐     ┌──────────────────┐     ┌────────────────────┐
│   User      │────▶│   🎩 AIfred      │────▶│   🏛️ Sokrates       │
│   query     │     │   + [LGTM/WEITER]│     │   + [LGTM/WEITER]  │
└─────────────┘     └──────────────────┘     └─────────┬──────────┘
                                                       │
                              ┌────────────────────────┘
                              ▼
                    ┌─────────────────────┐
                    │   👑 Salomo         │
                    │   + [LGTM/WEITER]   │
                    └──────────┬──────────┘
                               │
               ┌───────────────┴───────────────┐
               ▼                               ▼
     ┌────────────────┐              ┌─────────────────┐
     │ Majority / all │              │ Not enough votes│
     │ = consensus    │              │ = next round    │
     └────────────────┘              └─────────────────┘
```

Consensus type (settings): **majority** (more than half vote `[LGTM]`) or
**unanimous** (all). In round 1 only critic and judge vote: the author's first answer
was never asked to vote; from its first refinement on it votes too. With two votes, a
majority needs both.

### Recensio (code review)

The auctor (author) answers, then the censor (reviewer, the critic's seat) checks the work: it gets the list
of files the auctor created, changed or deleted in the documents during this turn, reads them, tests them in
the sandbox and reports every finding with its place and proof, without a maximum and without a version of its
own. On `[WEITER]` a round follows: the auctor fixes the findings in the files (correctura) and the censor
checks again. `[LGTM]` ends the loop, otherwise it ends after N rounds with the last review; the first review,
of the answer, belongs to no round.

The censor changes nothing: of its agent's tools it keeps only those for reading and testing
(those that carry `checks_work`, `ToolKit.for_checking`; a plugin sets it on its tools, since Paket 6a instead of a list
of names in the core), and only their instructions are in its prompt. Its review task takes
the place of its agent's everyday task there, `shared/multi_agent_roles_review` describes the roles instead of
the dialectic; identity and personality stay.

Which files an agent changed, its toolkit knows: every writing tool call is bracketed by a look at the
documents folder before and after it (`lib/document_changes.py`, `ToolKit.changed_documents`). So what
`execute_code_write` writes through code counts too.

### Tribunal

```
┌─────────────┐     ┌─────────────────────────────────────┐
│   User      │────▶│   🎩 AIfred ↔ 🏛️ Sokrates           │
│   query     │     │   debate for N rounds               │
└─────────────┘     └──────────────────┬──────────────────┘
                                       │
                                       ▼
                    ┌─────────────────────────────────────┐
                    │   👑 Salomo — final verdict         │
                    │   weighs both sides, decides        │
                    └─────────────────────────────────────┘
```

### Symposion reflection

From round 2 on, each participant is additionally asked: *which aspects of the
original question are still unanswered, which perspective has been overlooked,
which assumption has gone unchallenged?* This adds depth without forcing
confrontation — agents address gaps instead of restating their view. It comes
as a question after the history (`prompts/{de,en}/shared/symposion_reflection.txt`),
not a replacement of the symposion's rules (`shared/symposion.txt`, the situation
in the system prompt).

### Prompt files per step

| Mode / step | Agent | Prompt |
|---|---|---|
| Standard, direct addressing, channel | answering agent | `shared/conversation_roles` (an agent's own files are only `identity`, `personality`, `reminder`, `memory_context`) |
| Critical Review, Auto-Consensus — critique | critic | `debate/critic` (+ `critic_first`/`critic_later`, vote `critic_voting` only in Auto-Consensus) |
| Recensio — review | censor (critic's seat) | `debate/review` (+ `review_first`/`review_later`) |
| Recensio — correctura | auctor | `debate/review_fix` |
| Auto-Consensus — refinement | author | `debate/refinement` |
| Auto-Consensus — synthesis | judge | `debate/mediator` (+ `mediator_first`/`mediator_later`) |
| Tribunal — attack | critic | `debate/tribunal` (+ `tribunal_first`/`tribunal_later`) |
| Tribunal — defense | author | `debate/defense` |
| Tribunal — verdict | judge | `debate/judge` |
| Symposion | every participant | `shared/symposion` (+ `shared/symposion_reflection` from round 2) |

What a seat's task says about its round, the code picks (`debate_seats.round_rules`: the `_first` block for
the first round, the `_later` block for every further one), so the model never weighs "IF round = 1" itself.
Each mode has its own file for the seats' roles (`turn_debate._MODE_ROLES`): `shared/multi_agent_roles` (auto-consensus, tribunal), `shared/multi_agent_roles_critique` (critical review: two roles, no judge), `shared/multi_agent_roles_review` (recensio).
Critics are told to raise at most one or two points per round (not the recensio: it reports everything it
can prove).

---

## How each agent sees the conversation

Multi-agent messages are stored once in `llm_history` with speaker labels. When
an agent is called, the history is projected from **its** perspective: its own
messages become `assistant`, everybody else's become `user` with a label. This
keeps agents from mistaking another agent's words for their own.

```
┌─────────────────────────────────────────┐
│          llm_history (stored)           │
│  [AIFRED]: "Answer 1"                   │
│  [SOKRATES]: "Critique"                 │
│  [AIFRED]: "Answer 2"                   │
└─────────────────────────────────────────┘
                    │
    ┌───────────────┼───────────────┐
    ▼               ▼               ▼
┌─────────┐   ┌──────────┐   ┌─────────┐
│ AIfred  │   │ Sokrates │   │ Salomo  │
├─────────┤   ├──────────┤   ├─────────┤
│assistant│   │  user    │   │  user   │
│"Answ 1" │   │[AIFRED]: │   │[AIFRED]:│
│  user   │   │assistant │   │  user   │
│[SOKR].. │   │"Critique"│   │[SOKR].. │
│assistant│   │  user    │   │  user   │
│"Answ 2" │   │[AIFRED]: │   │[AIFRED]:│
└─────────┘   └──────────┘   └─────────┘

One source, one view per speaker.
Own messages = assistant (no label), others = user (with label).
```

---

## Addressing agents

- By name, anywhere in the sentence: *"Sokrates, what do you think about …?"*,
  *"Great explanation. Sokrates."* — the addressed agent answers directly.
- Custom agents by ID or display name (detected by the intent detection).
- STT variants are recognised ("Alfred", "Eifred", "AI Fred").
- Works from every channel: browser, FreeEcho.2, Telegram, Discord, e-mail.
- **Active agent pills** pick who answers in Standard mode; a persistent switch
  ("I want to keep talking to Pater Tuck") is recognised in speech too.

### Mode switches by voice or text

The intent detection runs before every message and also recognises mode and
research switches in any language — *"Start tribunal and discuss climate
change"*, *"Schalt auf Tiefrecherche"*, *"Nur Sokrates soll antworten"*. It
returns the new settings plus an `IS_PURE_COMMAND` flag; the message itself is
never rewritten. A pure command is confirmed; a command combined with a
question applies the switch and answers the question in the new mode.

---

## Display

Every message is shown on its own with the agent's emoji; multi-agent steps
carry a label `[<mode>: <step> R<round>]` (built in `_chat_mixin.py`):

| Example | Meaning |
|---|---|
| 🎩 AIfred | Standard answer or directly addressed agent (no label) |
| 🏛️ Sokrates [Critical Review] | Critique in Critical Review |
| 🔴 HAL 9000 [Recensio] | Review of the answer |
| 🤖 Codine [Recensio: Correctura R1] | Fix, round 1 |
| 🔴 HAL 9000 [Recensio R1] | Re-check, round 1 |
| 🎩 AIfred [Auto-Consensus: Refinement R2] | Refinement, round 2 |
| 👑 Salomo [Auto-Consensus: Synthesis R2] | Synthesis, round 2 |
| 🏛️ Sokrates [Tribunal R1] | Tribunal exchange, round 1 |
| 👑 Salomo [Tribunal: Verdict R3] | Final verdict |
| 📊 Summary #1 (5 messages) | Collapsible history-compression summary |

`<think>` blocks of all agents appear as collapsibles with model name and
inference time.

---

## Temperature and sampling

- Every agent answers with its own temperature from the sampling table; there
  is no automatic temperature (since 2026-11-07).
- Top-K, Top-P, Min-P and repeat penalty come from the model's llama-swap YAML
  entry and are reset to it when the backend starts or the model changes;
  temperature survives a restart. The ↺ button resets everything to the YAML
  defaults.

Sokrates, Salomo and every other agent can run on a different model than AIfred.
