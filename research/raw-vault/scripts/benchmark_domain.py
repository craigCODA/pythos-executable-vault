"""Pure benchmark workloads and conventional Python reference baselines.

The baselines intentionally specialize the frozen workload semantics. They are
not an attempt to replace the general Raw Vault rule or language runtimes.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any, Sequence

from commonsense import evaluate_situation
from conversation import ConversationEngine, STATEMENT_ROUTES, Turn, _State, _VIEW_LABEL_RE, _clean
from vault_execution import holds


def _tuple(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_tuple(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_tuple(item) for item in value)
    return value


def _list(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_list(item) for item in value]
    return value


def _opposite(fact: tuple) -> tuple:
    return fact[1] if fact and fact[0] == "logic:not" else ("logic:not", fact)


def _ordered_facts(facts: Sequence[tuple]) -> list[list]:
    return sorted((_list(fact) for fact in facts), key=lambda fact: repr(fact))


def raw_rule_result(rules: dict, scenario: dict) -> dict:
    result = evaluate_situation(rules, scenario)
    return {
        "status": result["status"],
        "expected_facts": _ordered_facts([_tuple(step["fact"]) for step in result["expected"]]),
    }


def python_rule_result(scenario: dict) -> dict:
    """Forward-chain the frozen 11-rule catalog using direct Python predicates."""
    observed = {_tuple(fact) for fact in scenario["observed"]}
    known = {fact for fact in observed if _opposite(fact) not in observed}
    expected: set[tuple] = set()

    def rows(source: set[tuple], predicate: str) -> list[tuple]:
        return [fact[1:] for fact in source if fact and fact[0] == predicate]

    while True:
        pending: set[tuple] = set()

        def emit(fact: tuple, *blockers: tuple) -> None:
            if fact in known or fact in pending:
                return
            if _opposite(fact) in observed or any(blocker in observed for blocker in blockers):
                return
            pending.add(fact)

        for (place,) in rows(known, "raining_at"):
            for surface, located_place in rows(known, "located_at"):
                if located_place == place and (surface,) in rows(known, "outdoor_surface"):
                    emit(("wet", surface), ("covered", surface))

        for (surface,) in rows(known, "wet"):
            if (surface,) in rows(known, "walking_surface"):
                emit(("slippery", surface), ("gritted", surface), ("slip_resistant", surface))

        for object_, container in rows(known, "inside"):
            for located_container, place in rows(known, "located_at"):
                if located_container == container:
                    emit(("located_at", object_, place), ("removed", object_, container))

        for person, object_ in rows(known, "holding"):
            for located_person, place in rows(known, "located_at"):
                if located_person == person:
                    emit(("located_at", object_, place), ("put_down", person, object_))

        for (object_,) in rows(known, "dropped"):
            if (object_,) in rows(known, "under_gravity"):
                emit(("falls", object_), ("supported", object_))

        for (device,) in rows(known, "unplugged"):
            if (device,) in rows(known, "uses_mains_power"):
                emit(("powered_off", device), ("backup_power", device))

        for (light,) in rows(known, "switched_on"):
            if ((light,) in rows(known, "working_light")
                    and (light,) in rows(known, "power_available")):
                for located_light, room in rows(known, "located_at"):
                    if located_light == light:
                        emit(("lit", room), ("powered_off", light), ("blocked_light", light))

        for person, item, owner in rows(known, "borrowed"):
            emit(("expected_return", person, item, owner),
                 ("gifted", owner, person, item), ("waived_return", owner, item))

        for person, place in rows(known, "trying_to_reach"):
            for route, route_place in rows(known, "route_to"):
                if route_place == place and (route,) in rows(known, "closed"):
                    emit(("needs_alternative_route", person, place),
                         ("can_use_closed_route", person, route))

        for contents, container in rows(known, "pouring"):
            for amount_contents, amount, unit in rows(known, "amount"):
                if amount_contents != contents:
                    continue
                for capacity_container, capacity, capacity_unit in rows(known, "remaining_capacity"):
                    if capacity_container != container or capacity_unit != unit:
                        continue
                    if Fraction(str(amount)) > Fraction(str(capacity)):
                        emit(("overflows", container), ("draining", container), ("expanding", container))

        for label, object_ in rows(known, "defined_as"):
            emit(("refers_to", label, object_))

        if not pending:
            break
        known.update(pending)
        expected.update(pending)

    goal = _tuple(scenario["c"])
    contrary = _opposite(goal)
    if goal in observed and contrary in observed:
        status = "conflict"
    elif goal in observed:
        status = "observed"
    elif contrary in observed:
        status = "contradicted"
    elif goal in expected:
        status = "expected"
    else:
        status = "unknown"
    return {"status": status, "expected_facts": _ordered_facts(expected)}


def raw_rule_workload(rules: dict, scenarios: Sequence[dict]) -> list[dict]:
    return [raw_rule_result(rules, scenario) for scenario in scenarios]


def python_rule_workload(scenarios: Sequence[dict]) -> list[dict]:
    return [python_rule_result(scenario) for scenario in scenarios]


def raw_condition_workload(condition: dict, cases: Sequence[dict]) -> tuple[bool, ...]:
    return tuple(holds(condition, case["scope"]) for case in cases)


def python_condition_workload(cases: Sequence[dict]) -> tuple[bool, ...]:
    """Compiled direct predicate for the same frozen nested-condition cases."""
    results = []
    for case in cases:
        scope = case["scope"]
        state = scope.get("state", {})
        event = scope.get("event", {})
        if not all(key in state for key in ("enabled", "mode", "load", "limit")):
            results.append(False)
            continue
        try:
            result = (
                state["enabled"] == True
                and state["mode"] in ("safe", "review")
                and event.get("stop") != True
                and Fraction(str(state["load"])) <= Fraction(str(state["limit"]))
            )
        except (ValueError, ZeroDivisionError):
            result = False
        results.append(result)
    return tuple(results)


def _state_signature(state: _State) -> tuple:
    return (
        state.topic,
        tuple(state.topics),
        tuple(state.statements),
        tuple(state.all_statements),
        tuple(state.lenses_used),
        state.last_move,
        state.last_assistant,
        state.last_user,
        state.jokes_told,
    )


def raw_replay_workload(engine: ConversationEngine, prompts: Sequence[str]) -> tuple[tuple[str, ...], tuple]:
    history: list[Turn] = []
    replies = []
    for text in prompts:
        reply = engine.respond(text, history, [])
        replies.append(reply.text)
        history.extend((Turn("user", text), Turn("assistant", reply.text)))
    return tuple(replies), _state_signature(engine._state(history))


def _apply_incremental(engine: ConversationEngine, state: _State, turn: Turn,
                       seen_topic: bool, jokes: set[str]) -> bool:
    if turn.role == "user":
        route, subject = engine.interpret(turn.content)
        state.last_user = turn.content
        clean = _clean(subject)
        if route in ("topic", "opinion") and clean:
            if route == "topic" and engine._lens_for(clean) and state.topic:
                return seen_topic
            if route == "opinion" and engine._is_vague(clean):
                return seen_topic
            state.topic = clean
            state.topics.append(clean)
            state.statements = []
            state.lenses_used = []
            seen_topic = True
        elif route in STATEMENT_ROUTES:
            state.statements.append(turn.content)
            state.all_statements.append(turn.content)
    else:
        label = _VIEW_LABEL_RE.match(turn.content)
        if label and label.group(1).casefold() in engine._lens_labels and seen_topic:
            state.lenses_used.append(engine._lens_labels[label.group(1).casefold()])
        if turn.content in jokes:
            state.jokes_told += 1
        state.last_assistant = turn.content
        state.last_move = engine._classify_move(turn.content, jokes)
    state.statements = state.statements[-6:]
    state.all_statements = state.all_statements[-80:]
    return seen_topic


def incremental_conversation_workload(engine: ConversationEngine,
                                      prompts: Sequence[str]) -> tuple[tuple[str, ...], tuple]:
    """Conventional in-memory update-on-write state cache, with the same parser/dispatcher."""
    state = _State()
    history: list[Turn] = []
    replies = []
    jokes = set(engine.templates.get("jokes", []))
    seen_topic = False
    for text in prompts:
        route, subject = engine.interpret(text)
        if route is None:
            answer = "I didn't catch that. Would you rephrase it as a question, a topic to discuss, or a note to remember?"
        else:
            answer = engine._dispatch(route, subject, text, state, history, []).text
        replies.append(answer)
        user_turn = Turn("user", text)
        assistant_turn = Turn("assistant", answer)
        seen_topic = _apply_incremental(engine, state, user_turn, seen_topic, jokes)
        history.append(user_turn)
        seen_topic = _apply_incremental(engine, state, assistant_turn, seen_topic, jokes)
        history.append(assistant_turn)
    return tuple(replies), _state_signature(state)
