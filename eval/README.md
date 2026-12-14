# eval/ — LePhantomCite benchmark harness

- `run_benchmark.py`: resumable runner (M5).
- `report.py`: builds tables in `reports/` (M5). README results come only from `reports/`.
- `data/`: gitignored. Download the dataset here (see DECISIONS D3 for the license and steps).

## Getting the data

Dataset: <https://huggingface.co/datasets/ai-law-society-lab/Legal_Phantom_Citation> (license: CC BY 4.0).

```
uv run --project backend --with huggingface_hub hf download \
  ai-law-society-lab/Legal_Phantom_Citation --repo-type dataset --local-dir eval/data/lephantomcite
```

Do not commit anything under `data/`.
