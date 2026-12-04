# Raw Vault

`identity.vault` declares what the Vault reads and computes to identify itself. It measures its own files, runs the declared arithmetic, and returns a content fingerprint and measured facts. The fingerprint covers both payload files, the rule files, the operation catalog, and the identity declarations.

The [reasoning links](Reasoning.md) connect statements by rhetoric, logical operations, and argument roles. The [common-sense rules](<Common Sense.md>) apply everyday expectations to observations in a data file. The [compiled operations](Operations.md) cover the 80 language, reasoning, execution, save-state, and experiment entries.

Run from the vault folder with Python 3.12 or newer.

```powershell
py -3 -B scripts/vault_identity.py
py -3 -B scripts/vault_identity.py --scalar 0
py -3 -B scripts/vocabulary_links.py links '[[hello]]'
py -3 -B scripts/response_links.py respond '[[hello]]'
```

The [pulse runner](Pulse.md) queues events and resumes bounded work from a saved continuation.

## Offline conversation system

Start an interactive, deterministic conversation from the repository root:

```powershell
py -3 -B scripts/conversation_cli.py
```

It uses only the Python standard library and local files. It does not call a language model, network service, or API. Its editable grammar, glossary, reflection rules, and conversation lenses are in `conversation.vault`; parsing reuses Raw Vault's declared speech-act operator, and arithmetic reuses its exact safe expression parser. Try “What is evidence?”, “Calculate 19 * 23,” or “Let's talk about trust.” After choosing a topic, “Tell me more” advances through evidence, assumptions, trade-offs, implications, values, and next steps. These are prompts for user-supplied facts, not claims that the system has researched the topic.

The SQLite journal and explicitly requested notes live at `local/conversation.sqlite3` (ignored by Git). Natural-language memory actions include “what do you remember about …” and “forget …”; convenience commands are available with `/help`. `/clear` removes turns but keeps notes. `/forget all` removes all notes. A saved note can define a small formula, for example “remember that a score is urgency times 3 plus age”; then “calculate score with urgency 4 and age 2” evaluates it exactly. Formulas are ordinary user-authored notes, not learned rules, and ambiguous operand values are rejected. Input is limited to 8,192 characters per turn and saved notes to 4,096 characters. The local database is not encrypted—protect the computer and back up the file if needed.

This is a runnable symbolic conversation system, not a disguised generative model. It can replay the most recent 40 turns to retain a topic, step through declared dialogue lenses, recall saved notes and earlier statements with provenance labels, answer its declared definitions, calculate, and ask focused follow-ups. Its understanding and replies are limited to authored patterns, stored knowledge, and explicit rules; it cannot generate broad fluent answers, browse, or verify outside claims. Lexical note matching finds related text, not entailment. Extend `conversation.vault` to add vocabulary and behavior, then add tests.

Run the full test suite with:

```powershell
py -3 -B -m unittest discover -s scripts -p 'test_*.py'
```

Run the frozen efficiency benchmark with:

```powershell
py -3 -B scripts/benchmark_cli.py --iterations 500 --warmups 20
```

It checks correctness before timing rule inference, conversation-state replay, and condition evaluation against fixed expected outcomes and conventional Python references. See [the benchmark method and limits](benchmarks/README.md); the measured JSON and Markdown report are written to `benchmarks/results/`. Energy and dollar-cost values are reported only when the host exposes the necessary telemetry.

## Evidence-based binding prototype

`scripts/native_conversation.py` demonstrates a narrow binding test over compiled operation 36 (`unresolved-facts`). It is separate from the interactive companion. It requires the real `raw/language.sqlite` Git LFS asset; if that asset is only a pointer, fetch the repository's Git LFS data first.

```powershell
py -3 -B scripts/native_conversation.py
```

## Raw data

`raw/values.bin` stores the pooled scalar values with their exact binary bits or decimal spelling. Its 36-byte header uses little-endian `<8sQQQI` and holds a format tag, three record counts, and the fixed byte width of each decimal literal. The sections then store binary32 words, unsigned 16-bit integers, and null-padded ASCII decimal literals. Each section is sorted to give a deterministic address order and retains duplicates.

`raw/language.sqlite` holds the addressable vocabulary, phrase links, and continuations. The `data_records` table holds literal keys as JSON arrays and the associated raw values. The `decimal` encoding uses null-separated ASCII literals. The `float32-le` encoding stores four little-endian bytes per value. Other encodings retain keyed text rows, observed pairs, and pixel bytes. An occurrence count preserves repeated identical rows.
