# Understanding core implementation contract

Python 3.10+; no sockets, camera calls, model calls or robot calls in this part.
All returned dictionaries are internal application data, not a new team protocol.

## parser.py (delegated implementation)

`parse_utterance(text: str) -> dict` returns:

```python
{
  "raw_text": text,  # unchanged
  "kind": "task",  # task | cancel | clarify | ignore
  "changes": [
    {"operation": "set_quantity", "quantity": 1,
     "reference": {"kind": "item", "item_id": "water", "raw_text": "水"}}
  ],
  "reason": "",  # explanation or clarification text
}
```

Reuse `zhike.language.parser.UtteranceParser`, `ItemCatalog`, `chinese_number` where appropriate, via an explicit configuration catalog; keep existing language files unchanged. Catalog supports legacy water/paper/souvenir plus coke (可口可乐/可乐), sprite (雪碧), fanta (芬达); don't infer brand from color. May add `catalog.json` here. Common prefixes such as 拿/拿取/给我拿/帮我拿/请 may be normalized for the old parser, but raw_text remains original.

Reference kinds: item | pointing | rank; do not resolve pointing/rank to an item. Preserve all changes and quantities; multi-reference ambiguity is handled by agent.py. Existing operations set_quantity/add_quantity/remove_item are preserved. Skills other than deliver, explicit destinations, colors, unsupported actions, fuzzy quantities must clarify rather than disappear. Cancellation/stop must not accidentally become an item task. No network/model inference.

Explicit item task example: 拿一瓶水. Visual task: 我要这个 / 这个来两瓶. Quantity changes: 不要两瓶水，改成一瓶水. Unknown/unsupported: 开门/把水放到窗台上/那个红色的/一百瓶水. Zero, negative or >20 quantity should clarify. Existing parser confirmation is not execution authorization.

Expose `item_info(item_id) -> dict` with item_id/display_name/english_name. `find_item_id(name: str) -> str | None` maps only catalog names/IDs, used for ml's target_name. Neither function guesses unknown brands.

Implement parser tests in `tests/visual_language_agent/test_parser.py`, runnable through unittest discovery. Don't edit agent.py or transport code.

## agent.py (lead integration)

`UnderstandingAgent(clock=None, vision_timeout_s=10)` uses transitions.Machine with auto_transitions=False. `start_turn(text, *, session_id, turn_id, order_version=0, frame=None, vision=None)` returns a snapshot; explicit tasks never query vision. Visual tasks wait for an externally supplied ml observation; no image recapture.

`provide_vision(observation)` must match request_id/session_id/turn_id/order_version/frame_id/image_sha256. A bound frame includes frame_id/image_sha256/camera_id/width/height; observation is the adapter result from the exact same image. `cancel()`, `tick()`, `snapshot()` expose bounded lifecycle. A new turn supersedes the old; stale results never affect it.

Frame identity is verified against supplied bytes/path when available; otherwise returned provenance explicitly says metadata-only, not content-verified. The agent does not claim time synchronization or real image processing. Timeout uses monotonic clock injected for deterministic tests.

Output: state, request_id, context IDs, route (language_only|visual), raw_text, parsed changes, tasks (semantic proposals), prompt preview, clarification/error, frame identity, trace. No execution authority, motion, automatic user confirmation or real PhysBrain success.
