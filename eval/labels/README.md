# Hand labels (M4)

Committed before any model was run on them (DECISIONS D23, D24).

- `m4_retrieval_gold.json`: for each fixture 2/3 claim, an anchor string that the correct opinion passage contains (recall@k, D23).
- `m4_nli_pairs.jsonl`: 36 claim–passage pairs labelled `entailment` / `neutral` / `contradiction` (D24).
  - 18 from fixtures 2–3, 14 from clean LePhantomCite aux_train cites whose opinions were cached in M3 (top BM25 passage), and 4 hand-written negations of real passages (`constructed: true`).
  - `partial: true` marks a clean pair where the passage supports only part of the claim. It is labelled `neutral`: a model should not pass it.
  - Two neutral pairs are retrieval misses (the passage is unrelated), kept on purpose: the NLI stage sees those too.
  - Passages are opinion text (public); claims are brief text from fixtures and a public dataset.
