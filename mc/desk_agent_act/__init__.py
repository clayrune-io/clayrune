"""What the Desk agent may do to a post by itself, one module per action.

`registry.py` lists the actions, `guard.py` decides when any of them may run,
`journal.py` is the record each leaves, `runner.py` applies a turn's list. An
action calls the same `desk_pieces` / `desk_piece_duplicate` /
`desk_suggestion_pieces` functions the Desk's own routes call, with the agent-level
flags written out; there is no action that approves, submits for review, publishes,
starts a campaign, turns autopilot on, spends, or touches an account or a key."""
