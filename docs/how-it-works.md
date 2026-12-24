# How it works

```
agent  <-- stdio -->  toolnorm wrap  <-- stdio -->  the real MCP server
                           |
                     toolnorm.db (statistics)
```

`toolnorm wrap` starts the real server and copies every message between it and the agent, byte for byte. It reads the replies to `tools/call`. A reply that looks normal is passed on unchanged. A reply that looks unusual gets one more text block at the end, with the warning. If ToolNorm itself fails, the original reply goes through and a line is written to stderr.

## 1. Describe the result

[`observe.py`](../src/toolnorm/observe.py) turns a result into a small description: its kind (object, list, text, empty, HTML, cut-off JSON), the path of every field, and for each field its types, whether it is blank, its numbers and its length. For example, `{"items": [{"price": 3}]}` has the fields `items`, `items[]` and `items[].price`.

- Objects whose keys are identifiers (`{"9690244451": {...}}`) are treated as a list of records, so ids do not become field names.
- Text made of `label: value` lines, and Python literals such as `[{'id': 1}]`, are read as fields too.
- A result that openly says it is an error is not judged and not learned. Agents already react to those.

## 2. Ask one question about it

[`rules.py`](../src/toolnorm/rules.py) turns the description into yes/no events, such as "the field `price` is missing". For each event that happened, it looks up how often it has happened in this tool's earlier results, and warns if

- it has **never** happened, and there are at least N results to compare with, or
- it has happened in **less than 1 in 100** results.

| Event | N | A lasting change becomes normal |
|---|---:|---|
| Error field in a success, cut-off JSON, HTML page | 0 | no |
| The same request returned over twice as much before (seen twice or more) | 0 | no |
| Field missing, new type, new kind of result | 10 | yes |
| Unchanged answer from a tool whose answers change | 10 | no |
| Empty result, same answer as a different request | 15 | no |
| Field null or blank | 15 | yes |
| Number zero or negative for the first time | 20 | yes |
| Number more than 10 times outside the range so far, far fewer items, far shorter text, text that stops mid-sentence | 30 | yes |

`--sensitivity high` halves N and `low` doubles it.

## 3. Learn from it

- **A result with a warning teaches only that the event happened.** Its values are not added to the picture of what is normal.
- **An unbroken run counts once.** If a tool is down for 40 calls, that is one episode and not 40 pieces of evidence that being down is normal. Each of the 40 gets the warning.
- **Real changes are accepted.** If a tool changes its format for good, the warnings stop after 50 results in a row. This does not apply to empty, broken or repeated results. For those, use `toolnorm accept TOOL`.

## What is stored

One SQLite file, by default `~/.local/share/toolnorm/toolnorm.db` (`--db` or `TOOLNORM_DB` changes it). It holds, for each tool: the number of results, field names, types, minimum and maximum of numbers and lengths, event counts, and recent warnings. Requests and results are kept only as keyed hashes, to recognise repeats. Smallest and largest values do appear in warnings and in `toolnorm show`, so treat the file as you would treat a log.

Several servers and agents can use the same file at once.

## Is the warning safe to show to a model?

A tool could try to use its field names to pass instructions through the warning. So field names are cut to 60 characters and everything except letters, digits and a few signs is replaced. No text values from a result are ever quoted. ToolNorm does not protect against prompt injection inside the result itself.

## Structured results

MCP results can carry `structuredContent` beside the text. At least four clients in [this survey](https://olaservo-sandyland.static.hf.space/mcp/structured-content/client-survey.html) then show the model only the structured part, and an extra text block would be lost. So a flagged result is sent as text only, with the structured data added as JSON text if it was not there already. Output schemas are left out of the tool list, because a client that knows one may reject a result without structured data. Results without a warning keep their structured part. `--keep-structured` turns all of this off.
