# Executable Vault research

Can a local Vault use the evidence behind a conversation to answer a new question after its teaching model disconnects? This branch preserves the PythOS and Raw Vault histories, the proposed behaviors, and one executable example. The experiment runs in the host-side Raw Vault Python runtime. Native execution through PythCore and spatial or GPU acceleration remain open research questions.

## Try the pickup case

From the repository root, start the offline Raw Vault conversation with the draft snapshot.

~~~text
python -B research/raw-vault/scripts/conversation_cli.py --context research/executable-vault/examples/pickup-draft.json
~~~

Ask **“What time did we tell them?”** The pickup is scheduled for 4:30. The message says 4:15. The Vault reports that the communicated time is unknown. Enter `/quit` and repeat with the second snapshot.

~~~text
python -B research/raw-vault/scripts/conversation_cli.py --context research/executable-vault/examples/pickup-delivered.json
~~~

One observation changes. A delivery receipt identifies that exact message revision and recipient. The answer becomes **4:15**. The same question with the wrong recipient or a receipt for an older revision stays unresolved. When evidence supports two distinct times, the Vault reports both.

The snapshot supplies the pickup, speaker, recipient, and observed records. The conversation grammar recognizes the bounded question and the existing Raw Vault premise matcher joins the observations using the rule in [conversation.vault](../raw-vault/conversation.vault). Message times are the times stated in the message body. Receipts are supplied observations. Acquiring receipts, independently authenticating them, and inferring who “we” and “them” refer to from unrestricted conversation are future experiments.

## Research material

| Material | Standing |
| --- | --- |
| [Behavior survey](behavior-survey.json) | 720 proposed behaviors in 90 families and 18 areas. |
| [Teaching pairs](teaching-pairs.json) | 25 agent-reviewed candidate principles and 50 labeled examples. Each record preserves the two situations and their intended outcomes. |
| [Original pilot graphs](pilot-graphs.json) and [replay](test_pilot_graphs.py) | Six graph submissions from the lighter-model pilot. The replay derives answers to the delivery, revision, and evidence-source assignment questions from the submitted nodes, edges, and facts. |
| [Raw Vault](<../raw-vault/Start Here.md>) | Operations, rules, local data, optimized conversation, benchmarks, and the pulse runner. |
| [Evidence ledger](evidence.md) | Source revisions, verification results, and the scope of the first experiment. |

## Replay

Use Python 3.12 for the recorded test configuration. Run these commands from the repository root. The full operation check reads the hydrated Git LFS data in the Raw Vault subtree.

~~~text
python -B -m unittest discover -s research/raw-vault/scripts
python -B research/raw-vault/scripts/vault_operations.py check
python -B research/executable-vault/test_pilot_graphs.py -v
~~~
