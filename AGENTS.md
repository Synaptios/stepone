# Agent instructions

Implement each requested behavior through one authoritative path. Add a fallback, substitution, or degraded mode only when the user requests it or an existing product requirement defines its behavior.

When required input is missing or cannot be interpreted, surface the failure where it occurs. Preserve the original input and leave the turn uncommitted so the player can retry it. Never replace a player action with “continue,” silently drop a clause, or invent state to keep generation running. An explicit player choice to wait or continue is a valid action.

Account for each declared action in game resolution. Apply character visibility when deciding what each participant can perceive or learn. A private action may change the world even when no NPC witnesses it.

Fix the path that lost the information. Regression tests must check what reaches the consumer and what state is committed. For a private action, verify its effect for the player and its visibility to each relevant NPC. A successful HTTP response or nonempty narration alone does not establish correctness.
