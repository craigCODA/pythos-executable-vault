# Research evidence · December 4, 2026

## Source baseline

| Source | How it entered the research branch |
| --- | --- |
| PythOS main, `070694e203a490f5dea0bef941c38227fd4da401` | First parent of the research import. Contains the existing [native Kai proof](../../docs/decisions/0120-kai-vault-boot-root.md). |
| Raw Vault main, `535c5708d99e338137b77537280a7060ad55433a` | Second parent of `0f71398`. That merge places its exact tree under `research/raw-vault`. |
| Optimized ZIP, SHA-256 `8b4db3fed47ca0cdc44c7f91824c87f9dbed232729a477bde7455d6dc286ba75` | `73d0e65` imports 19 additional files and three changed files. Its benchmark reports record earlier measurements. |
| Local Raw Vault pulse work | `ae06ebf` captures the five modified and seven untracked source, test, example, and documentation files. Both sets of ignore rules and both guides' additions were reconciled. |
| Teaching session | The survey and paired situations preserve the reviewed wording in the parent thread. The six pilot graphs preserve the agent's original JSON values. The independent local replay checker was written for this branch. |

The clone holds its own Git LFS objects. The working files matched these original pointers using SHA-256.

| Asset | Bytes | SHA-256 |
| --- | ---: | --- |
| `raw/language.sqlite` | 746512384 | `08906a1e82cb2dd63f8606d85efcf2d1b2070ac196a07057e71ebbf488fba620` |
| `raw/values.bin` | 621306590 | `35bc607f8e9d1ccf733c496adf28cb599203e80b66cb3b0fb658f1b660824856` |

## Local verification

- Replayed all 126 cases across 80 operations against the hydrated language database.
- All 68 Raw Vault unit tests passed on Windows with Python 3.12.14. The imported 64-test baseline initially reported one Windows cleanup error in the older-memory migration test. Explicitly closing its fixture connection resolved the error.
- Four new tests exercise the conversation CLI and actual declared rule. Before the change, all four failed because the CLI lacked the evidence-context input. After the change, they cover a draft, a matching receipt, the wrong revision or recipient, unrelated pickups or senders, and conflicting delivered values.
- Replayed the [draft](examples/pickup-draft.json) and [delivery](examples/pickup-delivered.json) through the CLI with the same saved journal and question. The answer changed from unknown to 4:15. The schedule stayed at 4:30.
- Replayed all six original pilot graphs against their recorded labels. This is a small fixed set. Generalization over the other survey families still needs held-out evaluation.

The first stopping point is a host-side evidence-binding proof. Native PythOS admission, QEMU execution of this new rule, physical hardware behavior, and comparative performance remain unmeasured for this branch.

## GitHub publication

The private [research repository](https://github.com/craigCODA/pythos-executable-vault) received the [tested source commit](https://github.com/craigCODA/pythos-executable-vault/commit/e27e17556996b41dd0f38a0aa79aab46cbb3bf89) on its default branch, `research/executable-vault`. GitHub accepted both LFS objects listed above. A second check against their exact object IDs completed successfully with no additional data transfer.
