# Durable pulses

`scripts/pulse_runner.py` runs the executable-links operation one bounded pulse at a time. Its store is `runtime/pulse.sqlite`. Each job keeps the original program, the verified Vault version, its state and cursor, and the event currently in progress.

State, the next instruction, the result, and the event receipt commit together. After a restart, the worker finds queued and active events in the store. A paused event keeps its input until it finishes or waits for a new event. A job whose rule version differs from the current Vault waits for its saved version.

The version covers the compiled operations, vocabulary, scalar pool, and assets named in `identity.vault`. Include other input data directly in the saved program or event so it is available after a restart.

## Queue and resume

Run from the vault folder. Use a new store path for each demonstration so the background worker leaves the example to the foreground process.

```powershell
py -3 -B scripts/pulse_runner.py --store runtime/demo.sqlite submit counting pulse-example.vault --event-id count-1
py -3 -B scripts/pulse_runner.py --store runtime/demo.sqlite run --pace --interval 2
# Interrupt the worker after two pulses, then run the next commands.
py -3 -B scripts/pulse_runner.py --store runtime/demo.sqlite run
py -3 -B scripts/pulse_runner.py --store runtime/demo.sqlite status counting
```

The example advances at most two steps per pulse and reaches `x = 11`. The third command resumes whatever the second command left committed. Use `--store` before the subcommand to select a different pulse store.

## Deliver an event

`submit --defer` registers a program that waits for its first event. Deliver a typed message with `message JOB TEXT --id EVENT_ID` or a data file with `enqueue JOB EVENT_FILE`. Event files include an `id`, a `kind` of `task`, `message`, or `system`, and the program's input fields.

An event ID is unique within its job. Repeating that ID with matching content returns the existing receipt. An ID paired with changed content is rejected. A fresh ID represents a fresh event.

## Windows startup

The `RawVaultPulse` scheduled task starts the background worker at the configured user's Windows sign-in. It reads startup and wake records from the Windows System log. The first capture receives the newest matching record. Later captures use a saved record number, which commits in the same transaction as the events it admits to the queue. The worker can detect when the log resets its record numbering.

The task uses the vault's `runtime/pulse.log`. Check its scheduled status with `schtasks /Query /TN RawVaultPulse` and its queued work with `py -3 -B scripts/pulse_runner.py status`.
