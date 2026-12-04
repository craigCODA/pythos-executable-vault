"""Replay the six archived answers using the three original bounded questions."""
import json
from itertools import permutations
from pathlib import Path
import unittest


GRAPHS = json.loads(Path(__file__).with_name("pilot-graphs.json").read_text(encoding="utf-8"))


def answer_from_graph(graph):
    types = dict(node.split() for node in graph["nodes"])
    edges = {tuple(row.split()) for row in graph["edges"]}
    facts = {tuple(row.split()) for row in graph["facts"]}
    if "message" in types.values():
        recipient, = (node for node in types if types[node] == "person")
        times = {value for message, key, value in facts
                 if key == "message_time" and types[message] == "message"
                 and (message, "addressed_to", recipient) in edges
                 and (message, "status", "delivered") in facts}
        return next(iter(times)) if len(times) == 1 else "unknown"
    if "revision" in types.values():
        current, = (new for new, edge, old in edges if edge == "succeeds")
        supported = any(edge == "inspects" and revision == current
                        and (inspection, "result", "pass") in facts
                        for inspection, edge, revision in edges)
        return "supported" if supported else "unknown"
    checks = [node for node in types if types[node] == "check"]
    origins = [node for node in types if types[node] == "origin"]
    for assignment in permutations(origins, len(checks)):
        if all((check, "eligible", origin) in edges for check, origin in zip(checks, assignment)):
            return "yes"
    return "no"


class GraphReplay(unittest.TestCase):
    def test_recovered_graphs_reproduce_agent_answers(self):
        self.assertEqual([g["id"] for g in GRAPHS], ["I1", "I2", "R1", "R2", "O1", "O2"])
        for graph in GRAPHS:
            with self.subTest(case=graph["id"]):
                self.assertEqual(answer_from_graph(graph), graph["answer"])


if __name__ == "__main__":
    unittest.main()
