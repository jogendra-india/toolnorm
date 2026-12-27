# ToolNorm

**Warns an AI agent when a tool result does not look normal for that tool.**

An agent notices when a tool returns an error. It often does not notice when the tool says "OK" and returns an empty list, half a reply, yesterday's answer or a price in cents instead of dollars. It builds on the bad result and gives you a confident wrong answer.

ToolNorm sits between the agent and its tools. It learns what each tool normally returns, and when a result looks wrong it adds a short warning that the agent can read. The agent can then retry, check another way, or say that it is not sure.

![toolnorm demo: a tool breaks in five ways while still reporting success, and ToolNorm warns each time](docs/demo.gif)

- **Nothing to configure.** No schemas, rules or thresholds to write. It learns from the traffic.
- **Works with any [MCP](https://modelcontextprotocol.io) server**, in any language, by putting `toolnorm wrap --` in front of its command. There is a Python API too.
- **Few false alarms.** 0.2% of good results were flagged in the [measurements](#does-it-work) below.
- **Small and private.** No dependencies, no service, no model calls. It stores statistics and field names on your computer, never the arguments or results themselves.

## Quick start

You need Python 3.10 or newer. The commands use [uv](https://docs.astral.sh/uv/); `pipx` works the same way.

See the demo without installing anything:

```bash
uvx --from git+https://github.com/jogendra-india/toolnorm toolnorm demo
```

Install it:

```bash
uv tool install git+https://github.com/jogendra-india/toolnorm
```

Then put `toolnorm wrap --` in front of the command of a server you already use. In a JSON config (Claude Desktop, Cursor and many others):

```diff
 {
   "mcpServers": {
     "files": {
-      "command": "npx",
-      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/notes"]
+      "command": "toolnorm",
+      "args": ["wrap", "--", "npx", "-y", "@modelcontextprotocol/server-filesystem", "/home/me/notes"]
     }
   }
 }
```

In Claude Code:

```bash
claude mcp add files -- toolnorm wrap -- npx -y @modelcontextprotocol/server-filesystem ~/notes
```

For a remote server, wrap a bridge: `toolnorm wrap --name NAME -- npx -y mcp-remote https://example.com/mcp`.

Use your agent as before. Most checks start after 10 to 30 results from a tool; replies that are cut off, or that contain an error inside a "success", are flagged from the first call. To see what it has learned:

```bash
toolnorm status           # tools, calls, warnings
toolnorm show TOOL        # what is normal for one tool
toolnorm history          # recent warnings
toolnorm report           # all of it as one HTML page
toolnorm accept TOOL      # these warnings are fine, stop giving them
```

### In Python

```python
from toolnorm import ToolNorm

guard = ToolNorm()

result = search_orders(day="2026-03-01")
verdict = guard.check("search_orders", {"day": "2026-03-01"}, result)
if not verdict.ok:
    print(verdict.warning)  # append this to what the model sees
```

`@guard.guard` wraps a function so that it returns `(result, warning)`.

## What it notices

| The result... | Example |
|---|---|
| is empty, and this tool never is | `{"orders": []}` |
| stops in the middle | `{"orders": [{"id": 1}, {"id"` |
| hides an error in a "success", or is an HTML page | `{"error": "timeout", "data": null}` |
| has lost a field, or the field is null, blank or another type | `price` is gone, or is `"N/A"` |
| has a number far outside its past range, or zero for the first time | 8827 where 10 to 88 is normal |
| has far fewer items than ever before | 3 rows where 40 is the least so far |
| equals the answer to a *different* request | a stuck cache |
| has lost half of what the *same* request returned before | 12 hits, now 2 |
| has not changed, though this tool's answer always does | a frozen feed |

Behind all of these is one question: **how often has this happened in this tool's earlier results?** ToolNorm warns if the answer is "never", once there are enough results to say so, or "less than 1 time in 100". So a search that often finds nothing is never flagged for being empty, and an optional field goes quiet by itself. The details are in [docs/how-it-works.md](docs/how-it-works.md).

## Does it work?

I replayed recorded tool results in their original order, starting with an empty memory each time. I counted every warning on an undamaged result as false. Along the way I damaged copies of the real results in 14 ways and counted how many were caught.

The numbers below come from data that I did not look at while tuning:

- **Airline support:** 3,732 results from 13 tools, called by GPT-4o and Claude 3.5 Sonnet in the published [tau-bench](https://github.com/sierra-research/tau-bench) runs.
- **MCP servers:** 2,470 results from 23 tools of five real servers (files, git, SQLite, memory, time). The requests came from a script.

The last two columns are simpler alternatives on both sets together: fixed rules (empty, broken, HTML, error field), and a schema taken from each tool's first 10 results.

| Damage | ToolNorm, airline | ToolNorm, MCP | Fixed rules | Schema |
|---|---:|---:|---:|---:|
| empty result | 85.8% | 78.7% | 100.0% | 80.2% |
| error page (HTML) | 100.0% | 100.0% | 100.0% | 93.7% |
| error inside a success | 100.0% | 100.0% | 100.0% | 93.7% |
| cut off mid-way | 99.6% | 78.6% | 78.2% | 84.4% |
| lists emptied | 92.9% | 68.7% | 13.7% | 89.5% |
| most items missing | 89.3% | 52.5% | 0.0% | 13.2% |
| answer to another request | 83.0% | 38.4% | 0.0% | 0.5% |
| field lost | 90.3% | 60.7% | 1.5% | 70.1% |
| field set to null | 90.4% | 82.0% | 15.7% | 75.3% |
| number became text | 94.1% | 85.0% | 0.0% | 74.6% |
| number became 0 | 83.4% | 68.0% | 0.0% | 0.0% |
| number 100x off | 52.9% | 54.0% | 0.0% | 0.0% |
| small error (10-30%) | 0.0% | 0.0% | 0.0% | 0.0% |
| value from another record | 0.2% | 14.0% | 0.0% | 0.4% |
| **False warnings on good results** | 0.2% | 0.1% | 5.8% | 0.9% |

How to read this:

- It catches most broken shapes, and unlike a schema it also catches repeated answers, zeros and results that shrink.
- MCP servers score lower because many of them return free text, where a missing half is hard to see, and because some of their tools are often empty for good reasons.
- **It cannot see a wrong value that looks normal.** The two rows near the bottom are there to show that.
- These rates include each tool's first results, when little is known. With 30 or more earlier results they are higher: see [bench/README.md](bench/README.md).
- A check takes under 1 ms at the median, and about 40 ms for a 1.5 MB result.

What I have **not** measured: whether the warnings make an agent answer better. That needs many runs with live models. Published work points that way. [One study](https://arxiv.org/abs/2610.10062) found that agents treated a failure as a problem in 91.3% of trials when the tool returned an explicit error, but only in 58.8% when it returned a plausible wrong value. [Another](https://arxiv.org/abs/2611.28341) found that a monitor that tells the agent what to verify cut confident made-up answers from 17.3% to 10.8% of runs. ToolNorm's warnings are a different monitor, so its effect may differ.

You can repeat everything with the scripts in [bench/](bench/README.md).

## Limits

- It learns from whatever it sees. If a tool was broken from the start, broken is normal.
- A warning is a hint, not proof. Some will be wrong, for example the first time a search truly finds nothing. The agent still gets the full result.
- After something unusual has happened once, the same thing stays quiet until it is again rarer than 1 in 100 results.
- Images and audio are not checked. Neither are results that already say they are errors.
- Some clients show the model only the structured part of a result, which would hide the warning. So `wrap` does not announce output schemas, and sends a *flagged* result as text only. If a program of yours needs the structured part, use `--keep-structured`.
- The first version, 0.1. Tested on Linux with Python 3.10 to 3.14, and on macOS and Windows with Python 3.13.

## How it compares

| Project | What it does | Difference |
|---|---|---|
| [resultseal](https://github.com/sx4im/resultseal) | Checks results against contracts that you write | ToolNorm needs no contracts, but cannot enforce an exact rule |
| [mcp-response-guard](https://github.com/Kakacat-dot/mcp-response-guard) | Validates replies against the declared schema or a recorded first reply | ToolNorm learns from all replies, and looks at values, sizes and repeats |
| [SilentGuard](https://github.com/Sajib-006/silentguard) | Research code: proves some count and list answers wrong and withholds them; learned checks only warn | ToolNorm is a drop-in proxy for any tool, and only ever warns |
| [FailureMode](https://github.com/im-trustworthy/failure-mode) | Checks a whole agent run after it ends and tells you | ToolNorm tells the agent, during the run |
| [mcp-insight](https://github.com/omkar9301/Mcp-insight) | Dashboards and alerts for people who operate servers | ToolNorm is for the agent, with no service to run |

If you know exactly what a valid result looks like, write that rule down and use a validator. ToolNorm is for the many tools where nobody has.

## Contributing

Bug reports are welcome, and a false warning is a bug: `toolnorm history` shows the text to include. To work on the code:

```bash
git clone https://github.com/jogendra-india/toolnorm && cd toolnorm
uv sync
uv run pytest
uv run ruff check .
```

## License

[MIT](LICENSE)
