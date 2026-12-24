# Measurements

## Method

**False warnings.** Recorded results are replayed in their original order, undamaged, starting with an empty database. Every warning counts as wrong.

**Detection.** At a random quarter of the points in the same replay, each of the 14 faults in [`faults.py`](faults.py) is applied to a copy of the real result. The damaged copy is judged and not learned. So a fault is judged with the history the tool had at that moment, which is little or nothing at the start.

**Tuning and testing were kept apart.** Thresholds were chosen on tau-bench *retail* and on a recording made with the `click` repository. The numbers in the main README come from tau-bench *airline* and a recording made with the `requests` repository, which were run after the thresholds were fixed. After that run I changed the recorder, not ToolNorm, to include results with more than one text block, and recorded both repositories again.

## Results by amount of history (test data)

| Earlier results of the tool | 0-9 | 10-29 | 30-99 | 100+ |
|---|---:|---:|---:|---:|
| empty result | 10.2% | 67.8% | 89.7% | 94.3% |
| error page (HTML) | 100.0% | 100.0% | 100.0% | 100.0% |
| error inside a success | 100.0% | 100.0% | 100.0% | 100.0% |
| cut off mid-way | 83.7% | 89.4% | 89.9% | 92.6% |
| lists emptied | 9.3% | 63.4% | 94.7% | 100.0% |
| most items missing | 6.5% | 82.2% | 80.8% | 88.3% |
| answer to another request | 0.0% | 32.5% | 65.0% | 81.1% |
| field lost | 6.8% | 84.9% | 88.6% | 86.0% |
| field set to null | 0.0% | 58.2% | 98.4% | 99.8% |
| number became text | 0.0% | 85.2% | 97.2% | 99.8% |
| number became 0 | 0.0% | 35.2% | 89.2% | 92.9% |
| number 100x off | 0.0% | 0.0% | 66.0% | 61.1% |
| small error (10-30%) | 0.0% | 0.0% | 0.0% | 0.0% |
| value from another record | 0.0% | 6.5% | 10.8% | 0.0% |
| **False warnings** | 0.0% | 0.5% | 0.3% | 0.0% |

## What to keep in mind

- The faults are injected. They follow published descriptions of how tools fail, but real failures may look different.
- tau-bench repeats the same tasks several times over a clean database, so its traffic is more regular than real life. The requests to the MCP servers come from a script, not from a model.
- The replay cannot show what happens after a warning, and no model was run. Nothing here says how much an agent's answers improve.
- An "optional field" in the data is a real miss: if a field is often absent, its loss is not flagged.
- Undamaged results may contain real problems. They are counted as good, so a correct warning about one would count as false.

## Run it yourself

```bash
git clone https://github.com/sierra-research/tau-bench /tmp/tau-bench
git -C /tmp/tau-bench checkout 59a200c6d575d595120f1cb70fea53cef0632f6b
uv run python bench/run.py --tau /tmp/tau-bench --why              # about 2 minutes

git clone --depth 500 https://github.com/psf/requests /tmp/requests
uv run python bench/collect_mcp.py --repo /tmp/requests --out /tmp/requests.jsonl   # needs npx and uvx
uv run python bench/run.py --calls /tmp/requests.jsonl --why
```

The recordings used `click` at `656c391b` and `requests` at `76dfda3d`. A new recording will differ a little, because repositories and clocks move on. [`results.json`](results.json) holds the counts behind the tables; `python bench/table.py` prints the one in the main README.
