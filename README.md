# Step One

A local, turn-based RPG with a character creator and a story view. Choose a setting in **Worlds**. DC Universe is the first playable world. Choose **Quickstart** to start with a ready-made character or **Create a character** to make your own in seven steps. Select the cards for your race, class, faction, starting location, and alignment. **Show more** opens the full description for any choice. The completed **Plot Essentials** card appears in the story sidebar.

Each world has its own character and adventure in the current browser tab. Reloading reopens the current view and restores your place in the story or unfinished character creator. In the **Worlds** menu, choose **Resume story** to return to a saved adventure or **New story** to start over with the current character.

Every narrator request ends with the verbatim `master_prompt`, `world_prompt`, and `prose_layer`, in that order. The shared file `worlds/master_prompt.yaml` contains `master_prompt` and `prose_layer`. The selected world provides `world_prompt`. Plot Essentials and the current player action go before those layers.

Hindsight chooses which optional context reaches the narrator. It receives the current player action, the full actions and replies from the ten most recent completed turns, and saved scene summaries covering earlier turns. Long inputs are sent in smaller Recall requests so the search includes the whole text. Step One combines the rankings returned by Hindsight. It searches world lore and the adventure’s recent turns, earlier summaries, and NPC thoughts.

World lore is indexed at startup. The adventure index updates during play and on resume. A saved five-turn summary becomes eligible as soon as its first turn leaves the ten-turn window. Restart the server after editing the world YAML files.

Keep a world card’s section and YAML key stable when editing it. Hindsight can then update that card in place. Recall uses the current catalog revision and, for a school-scoped adventure, the selected school and shared lore. Each adventure has a separate bank. Indexed turns identify the player and narrator and retain the original wording. Turn numbers establish story chronology across edits and retries.

In the story sidebar, **Narration** lets you choose a target reply length and a **Hindsight context** budget from **4,000 to 32,000 tokens**, with **10,000** as the default. The **Narration cost tier** sets Jev Router’s preference for story replies. The **NPC cost tier** sets it independently for character discovery and private thoughts. Each offers Default, Low, Medium, and High. Narration settings, thought length, scene summary length, and sidebar visibility are saved in your browser and shared across its Step One tabs. The budget limits the estimated tokens that recalled turns, world lore, NPC thoughts, and scene memories add to each narrator request. Plot Essentials, the current action, and the prompt layers are included separately. World indexing and memory generation use their own inputs.

**View Context** shows the exact system sections and selected exchanges sent to OpenRouter for the last successful reply. It includes the Hindsight budget, the estimated recalled and total input, the provider’s token counts, and the recall outcome. When Recall finds no eligible matches, the narrator receives only the required input. If a lookup fails, the game keeps your draft so you can retry. The snapshot survives reloads in the same tab and clears when you start a new story.

Open **Call usage** in **View Context** to see tokens, reported cost in USD, and latency for each model call and turn. Step One writes the records to `.usage/turns.jsonl`. Hindsight recall and background indexing also record duration, outcome, and document counts. **Recorded usage** shows estimated Replit and AWS compute and cost per 1,000 narrated turns from the last 30 days. These estimates are separate from provider charges and missing-cost indicators.

In the story, **Take a turn** and **Retry** open a composer beneath the story controls. Submit an action to advance the story or submit optional feedback to regenerate the latest reply. The pencil edits the reply in place. **Continue** sends “Continue” as your action, and **Erase** undoes the latest action and reply together.

**Inner Self** in the story sidebar shows the private thoughts accumulated by NPCs in the current adventure. Open a character to read or copy their YAML. After narration, [Jev 1.14](https://openrouter.ai/typesafe/jev-1.14) checks which characters participated. The configured chat model updates those characters’ thoughts for following turns. These additional OpenRouter requests use the current API key and can add time to a turn. The narrator’s reply is preserved if the memory update fails.

**Scene Memories** shows summaries after turns 5, 10, 15, and so on. Each summary goes through [Jev Router](https://openrouter.ai/typesafe/jev-router) using only the five player actions and narrator replies in that block. The summary records meaningful events, choices, discoveries, and unresolved threads. If a block is still missing after a failed attempt, a later turn can recover it automatically. Its model calls appear as **Scene memory** in **Call usage**.

NPC thoughts and scene summaries are stored in one local YAML file per adventure in the git-ignored `.inner_self/` folder. Retry and editing update memories for the revised scene, including its summary if it ends a five-turn block. Erase restores the preceding turn’s memories. The memory pipeline adapts [LewdLeah’s Inner Self](https://github.com/LewdLeah/Inner-Self).

## Add a world

Create `worlds/<world_id>/master_prompt.yaml` with a `world` mapping containing `name` and `description`, and a top-level `world_prompt`. Set `world.creator` to `catalog` (the default) or `school`. Both use the shared turn, Hindsight, and memory pipelines.

Place lore in any other `.yaml` or `.yml` file directly in the world folder. Each file maps sections to named cards. A card's section and key identify it across edits. Catalog worlds need selectable entries in `races_and_peoples`, `classes`, `factions_and_groups`, `locations`, and `alignments`. Use `world.quickstart` to specify a character name and preferred option IDs. School worlds define their own `schools` cards and set `school_id` on school-specific lore. Cards without a school are shared within that world.

An optional `world.image` can name a raster image inside the world folder. Set `world.default: true` on at most one world to make it first. Omit `legacy_unscoped_storage` when adding a world: that flag identifies the sole owner of saves created before the app supported multiple worlds. Restart Step One to discover the folder and index its lore.

## Run locally

With [uv](https://docs.astral.sh/uv/getting-started/installation/) and Docker installed, run:

```shell
docker compose -f compose.hindsight.yaml up -d
uv run server.py
```

Open [Step One](http://127.0.0.1:3000). uv sets up the Python environment. The local Hindsight service uses one vCPU, a 4 GiB limit, local embeddings, retrieval-only chunk mode, and a persistent development database.

Gameplay Recall combines semantic and keyword search. Hindsight fuses their rankings directly. The Compose settings skip date analysis, graph traversal, and a second reranking pass for this chunk-only store. [Hindsight recall pipeline stages](https://hindsight.vectorize.io/developer/configuration#recall-pipeline-stages)

To inspect any world's Hindsight activity, request `/v1/default/banks/<bank_id>/llm-requests/stats?period=1d` on the game Hindsight service. The default world bank ID is `stepone-world-<world_id>`. Use the adventure’s bank ID for private retrieval activity. Set `call_type=embedding` or `call_type=llm` to count those operations separately. The response reports its retention window (`retention_days`, one day by default). For Jev’s charges, use **View Context → Call usage**. [Hindsight request statistics](https://docs.hindsight.vectorize.io/api-reference/llm-request-stats/)

The server reads the key from the git-ignored `.credentials` file. You can also set `OPENROUTER_API_KEY` in your environment. The browser receives the assistant’s reply and keeps the transcript in session storage.

The default is [TypeSafe’s Jev Router](https://openrouter.ai/typesafe/jev-router). OpenRouter charges the rate of the model Jev selects. Set `OPENROUTER_MODEL` before starting the server to use a specific narrator. Step One assembles the prompt locally and disables OpenRouter’s context compression.

### Hindsight on another host

Set `HINDSIGHT_API_URL` to the private Hindsight API endpoint and set `HINDSIGHT_API_KEY` if the endpoint requires bearer authentication. `HINDSIGHT_NAMESPACE` defaults to `stepone`. Use a different namespace for independent deployments sharing an endpoint. Use the retrieval-only settings in the Compose file and configure a durable PostgreSQL database with `pgvector` for a cloud deployment. Replit and Fargate can both use this external service configuration. [Hindsight deployment guide](https://hindsight.vectorize.io/developer/installation)

The hosting estimate assumes a dedicated **Replit Reserved VM at $35/month** or **AWS Fargate Linux/x86 in US East at $42.53 per 730 hours**, each at one vCPU and 4 GB. To include your own monthly database, storage, and transfer estimates, set `HINDSIGHT_REPLIT_DATABASE_USD_MONTH`, `HINDSIGHT_REPLIT_STORAGE_USD_MONTH`, and `HINDSIGHT_REPLIT_TRANSFER_USD_MONTH`, or use `AWS` in place of `REPLIT` for the corresponding AWS estimates. Keep the application’s local YAML and usage log on durable storage if you also move Step One’s backend. [Replit pricing](https://docs.replit.com/billing/deployment-pricing) · [AWS Fargate pricing](https://aws.amazon.com/fargate/pricing/)
