# P4: stopped, LLM quota during model selection

Status: open. `gemini-3.8-flash` completed 3 of 10 dev incidents, then hit its free tier limit of 20 requests per day (HTTP 429 after 6 attempts). The spec says to stop when quota blocks the eval, so no model is selected, the test set is not run, and `p4-done` is not tagged.

Two ways to continue:

1. Wait for the daily reset and run `make eval-dev` again. It needs 7 more answers. 3.8-flash often returned HTTP 503, and each retry may count against the 20.
2. Select from the two models that completed the dev set. `gemini-3.5-flash-lite` ranks first (9/10 top-1, 9/10 valid citations).

Details: `docs/notes/p4.md`.
