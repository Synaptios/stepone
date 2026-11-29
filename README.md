# Step One

A local, turn-based RPG with a character creator and a story view. Choose a setting in **Worlds**. DC Universe is the first playable world. Choose **Quickstart** to start with a ready-made character or **Create a character** to make your own in seven steps. Select the cards for your race, class, faction, starting location, and alignment. **Show more** opens the full description for any choice. The completed **Plot Essentials** card appears in the story sidebar.

Each world has its own character and adventure in the current browser tab. Reloading reopens the current view and restores your place in the story or unfinished character creator. In the **Worlds** menu, choose **Resume story** to return to a saved adventure or **New story** to start over with the current character.

Every narrator request ends with three verbatim prompt layers in this order: `master_prompt`, `world_prompt`, and `prose_layer`. The shared file `worlds/master_prompt.yaml` contains `master_prompt` and `prose_layer`. The selected world provides `world_prompt`. For each speaking character or shared exchange, Step One uses the visible or audible parts of the current action, field-appropriate Plot Essentials, and scoped lore and memories. Hindsight ranks eligible world facts, observations, and current thoughts for their owner. Step One checks them against the active adventure before packing the prompt. Restart the server after editing the world YAML files.

In the story sidebar, **Narration** lets you choose a target reply length and a **Hindsight context** budget from **4,000 to 32,000 tokens**, with **10,000** as the default. Narration settings, thought length, scene summary length, and sidebar visibility are saved in your browser and shared across its Step One tabs. The budget applies to retrieved context per writing call. Indexing and memory generation use their own inputs.

**View Context** shows the exact ordered messages sent to OpenRouter for each writing call in the last completed reply. It includes the Hindsight budget, token estimates, provider token counts, and recall outcomes. The narrator receives optional context only from Hindsight Recall. During an outage or initial indexing, the required prompt and any available Recall results carry the turn. The snapshot survives reloads in the same tab and clears when you start a new story.

Open **Call usage** in **View Context** to see tokens, reported cost in USD, and latency for each model call and turn. Step One writes the records to `.usage/turns.jsonl`. Hindsight recall and background indexing also record duration, outcome, and document counts. **Recorded usage** shows estimated Replit and AWS compute and cost per 1,000 narrated turns from the last 30 days. These estimates are separate from provider charges and missing-cost indicators.

In the story, **Take a turn** and **Retry** open a composer beneath the story controls. Submit an action to advance the story or use short style feedback such as “Make it shorter” to regenerate the latest reply. The pencil edits the reply in place. **Continue** sends “Continue” as your action, and **Erase** undoes the latest action and reply together.

Inner Self captures what each character directly experienced or learned during a completed turn. It uses the existing discovery call and batches access and presence checks. When discovery is incomplete, explicit spoken lines can still be checked and saved. Older saves retain their inspection data and rebuild observations a few turns at a time as you resume or play. Scene memories still summarize blocks of five completed turns.

**Inner Self** in the story sidebar shows the private thoughts accumulated by NPCs in the current adventure. Open a character to read or copy their YAML. After narration, [Jev 1.14](https://openrouter.ai/typesafe/jev-1.14) checks which characters participated. The configured chat model updates those characters’ thoughts for following turns. These additional OpenRouter requests use the current API key and can add time to a turn. The narrator’s reply is preserved if the memory update fails.

**Scene Memories** shows summaries after turns 5, 10, 15, and so on. Each summary uses only the five player actions and narrator replies in that block. The summary records meaningful events, choices, discoveries, and unresolved threads. Resuming the adventure or completing another turn can recover a missing block automatically. Its model calls appear as **Scene memory** in **Call usage**. [Jev Router](https://openrouter.ai/typesafe/jev-router)

NPC thoughts and scene summaries are stored in one local YAML file per adventure in the git-ignored `.inner_self/` folder. Retry and editing update memories for the revised scene, including its summary if it ends a five-turn block. Erase restores the preceding turn’s memories. The memory pipeline adapts [LewdLeah’s Inner Self](https://github.com/LewdLeah/Inner-Self).

## Add a world

Use `worlds/dc_world/` as the template for a new setting folder. The folder name is the world ID. In its `master_prompt.yaml`, add a `world` mapping with `name` and `description` alongside `world_prompt`. Give the setting its own characters, factions, races, classes and alignments, items, and locations in the corresponding YAML files. Restart Step One to load the new setting into **Worlds**.

## Run locally

With [uv](https://docs.astral.sh/uv/getting-started/installation/) and Docker installed, run:

```shell
docker compose -f compose.hindsight.yaml up -d
uv run server.py
```

Open [Step One](http://127.0.0.1:3000). uv sets up the Python environment. The local Hindsight service uses one vCPU, a 4 GiB limit, local embeddings, retrieval-only chunk mode, and a persistent development database.

The server reads the key from the git-ignored `.credentials` file. You can also set `OPENROUTER_API_KEY` in your environment. The browser receives the assistant’s reply and keeps the transcript in session storage.

The default is [TypeSafe’s Jev Router](https://openrouter.ai/typesafe/jev-router). OpenRouter charges the rate of the model Jev selects. Set `OPENROUTER_MODEL` before starting the server to use a specific narrator. Step One assembles the prompt locally and disables OpenRouter’s context compression.

### Hindsight on another host

Set `HINDSIGHT_API_URL` to the private Hindsight API endpoint and set `HINDSIGHT_API_KEY` if the endpoint requires bearer authentication. `HINDSIGHT_NAMESPACE` defaults to `stepone`. Use a different namespace for independent deployments sharing an endpoint. Use the retrieval-only settings in the Compose file and configure a durable PostgreSQL database with `pgvector` for a cloud deployment. Replit and Fargate can both use this external service configuration. [Hindsight deployment guide](https://hindsight.vectorize.io/developer/installation)

The hosting estimate assumes a dedicated **Replit Reserved VM at $35/month** or **AWS Fargate Linux/x86 in US East at $42.53 per 730 hours**, each at one vCPU and 4 GB. To include your own monthly database, storage, and transfer estimates, set `HINDSIGHT_REPLIT_DATABASE_USD_MONTH`, `HINDSIGHT_REPLIT_STORAGE_USD_MONTH`, and `HINDSIGHT_REPLIT_TRANSFER_USD_MONTH`, or use `AWS` in place of `REPLIT` for the corresponding AWS estimates. Keep the application’s local YAML and usage log on durable storage if you also move Step One’s backend. [Replit pricing](https://docs.replit.com/billing/deployment-pricing) · [AWS Fargate pricing](https://aws.amazon.com/fargate/pricing/)
