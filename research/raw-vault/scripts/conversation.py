"""Deterministic Conversation domain built on Raw Vault's declared rule operators."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import re
import unicodedata
from typing import Any, Iterable, Sequence

from arithmetic import EquationError, compile_value
from commonsense import match_premises
from vault_execution import number
from vault_language import speech_act


STOPWORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "do", "does", "for", "from",
    "i", "in", "is", "it", "me", "my", "of", "on", "please", "that", "the", "this",
    "to", "what", "you", "your", "remember", "tell", "did", "have", "know", "can",
    "who", "which", "when", "where", "how", "why", "should", "would", "could", "will",
    "we", "our", "us", "was", "were", "been", "with", "by", "if", "or", "its", "their",
    "they", "them", "there", "here", "than", "then", "also", "just", "note", "notes",
    "has", "am", "so", "but", "not",
}

# Words that open a reply the engine later recognises as its own previous move.
PREFIX_TOPIC = "Let's take up"
PREFIX_OPINION = "I don't have private beliefs about"
PREFIX_NEEDS_DESCRIPTION = "I don't have a grounded definition of"
PREFIX_NEEDS_FACTS = "I recognize this as a question, but don't have enough grounded information to answer it"
PREFIX_NEEDS_CONTEXT = "I don't have enough context to establish"
_VIEW_LABEL_RE = re.compile(r"(.+?) view on ")

NEGATIVE_FEELINGS = {"sad", "upset", "afraid", "scared", "angry", "lonely", "anxious", "stressed",
                     "hurt", "grieving", "worried", "overwhelmed", "frustrated", "exhausted",
                     "tired", "depressed", "nervous", "annoyed", "discouraged", "burned", "burnt"}
POSITIVE_FEELINGS = {"happy", "excited", "relieved", "proud", "hopeful", "grateful"}
STUCK_FEELINGS = {"stuck", "confused", "lost", "unsure", "torn", "conflicted", "blocked"}

NUMBER_OPERATORS = (
    (" divided by ", " / "), (" multiplied by ", " * "), (" times ", " * "),
    (" plus ", " + "), (" minus ", " - "), (" over ", " / "), (" to the power of ", " ** "),
)
STATEMENT_ROUTES = {"statement", "profile_statement", "emotion"}
READ_ONLY_ROUTES = {
    "definition", "question", "why", "why_bare", "calculation", "calculation_words", "opinion",
    "identity", "capabilities", "joke", "memory_recall", "memory_recall_all", "history_recall",
    "recap", "self_checkin", "context_recall", "communicated_time",
}
NUMERIC_EXPRESSION = re.compile(r"[0-9 .()+*/^-]+")


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _raw_words(text: str) -> list[str]:
    return re.findall(r"[\w'-]+", _normalize(text).casefold())


def _undouble(word: str) -> str:
    if len(word) > 2 and word[-1] == word[-2] and word[-1] not in "lsz":
        return word[:-1]
    return word


def stem(word: str) -> str:
    """Light, deterministic suffix stripping so ranks, ranked and ranking meet."""
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith("sses"):
        word = word[:-2]
    elif len(word) > 5 and word.endswith("ing"):
        word = _undouble(word[:-3])
    elif len(word) > 4 and word.endswith("ed"):
        word = _undouble(word[:-2])
    elif len(word) > 4 and word.endswith(("ches", "shes", "xes", "zes")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    return word


@dataclass(frozen=True)
class Turn:
    role: str
    content: str


@dataclass(frozen=True)
class Memory:
    id: int
    content: str
    created_at: str
    basis: str = "user_requested"


@dataclass(frozen=True)
class Reply:
    text: str
    memory_to_save: str | None = None
    memory_ids_to_forget: tuple[int, ...] = ()
    forget_all: bool = False
    after_save: str = ""


@dataclass
class _State:
    """Conversation state derived by replaying history; nothing extra is stored."""
    topic: str | None = None
    topics: list[str] = field(default_factory=list)
    statements: list[str] = field(default_factory=list)       # user statements since the topic began
    all_statements: list[str] = field(default_factory=list)   # every user statement in history
    lenses_used: list[str] = field(default_factory=list)
    last_move: str | None = None
    last_assistant: str = ""
    last_user: str | None = None
    jokes_told: int = 0


def tokens(text: str) -> set[str]:
    words = {token for token in _raw_words(text) if len(token) > 1}
    return {stem(word) for word in words - STOPWORDS}


def _clean(text: str) -> str:
    return text.strip().strip(" \t\r\n.,!?;:")


def _q(text: str) -> str:
    return f"“{_clean(text)}”"


def _short(text: str, limit: int = 110) -> str:
    text = " ".join(_clean(text).split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def select_memories(memories: Iterable[Memory], query: str, limit: int = 8) -> list[Memory]:
    """Rank explicit notes by lexical overlap; use recent notes to fill remaining context."""
    rows = list(memories)
    query_tokens = tokens(query)
    ranked = []
    for position, memory in enumerate(rows):
        memory_tokens = tokens(memory.content)
        overlap = len(query_tokens & memory_tokens)
        score = overlap / max(1, len(query_tokens | memory_tokens))
        ranked.append((score, position, memory))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected = [memory for score, _, memory in ranked if score > 0][:limit]
    selected_ids = {memory.id for memory in selected}
    if len(selected) < limit:
        selected.extend(memory for memory in reversed(rows) if memory.id not in selected_ids)
        selected = selected[:limit]
    return selected


def _expand_powers(expression: str) -> str:
    """Rewrite small whole-number powers as repeated multiplication for the exact parser."""
    pattern = re.compile(r"([A-Za-z_][A-Za-z_0-9]*|\d+(?:\.\d+)?|\([^()]*\))\s*(?:\*\*|\^)\s*(\d+)")
    word_pattern = re.compile(r"(\d+(?:\.\d+)?|\([^()]*\))\s+(squared|cubed)\b")

    def expand(base: str, count: int) -> str:
        if count > 32:
            raise ValueError("power exceeds the exact-arithmetic bound")
        return "(" + "*".join([base] * count) + ")" if count else "(1)"

    for _ in range(8):
        replaced = pattern.sub(lambda m: expand(m.group(1), int(m.group(2))), expression)
        replaced = word_pattern.sub(lambda m: expand(m.group(1), 2 if m.group(2) == "squared" else 3), replaced)
        if len(replaced) > 512:
            raise ValueError("power expansion exceeds the exact-arithmetic bound")
        if replaced == expression:
            break
        expression = replaced
    return expression


def _friendly_error(error: Exception) -> str:
    if "ivision by zero" in str(error):
        return "Division by zero is undefined, so there is no result."
    if "power exceeds" in str(error) or "power expansion exceeds" in str(error):
        return "That power exceeds my bounded exact-arithmetic procedure. I expand only whole-number powers up to 32."
    return ("I couldn't read that as arithmetic. I handle numbers, + - * / and parentheses, "
            "whole-number powers such as 2 ** 10 or 3 ^ 2, and exact fractions.")


@dataclass(frozen=True)
class _Formula:
    memory: Memory
    name: str
    expression: str
    variables: dict[str, str]  # identifier -> phrase as written


def _parse_formula(memory: Memory) -> _Formula | None:
    """Read a note such as 'a pallet score is urgency times 3 plus age in days'."""
    if len(memory.content) > 1024:
        return None
    match = re.fullmatch(r"(?:an? |the )?(?P<name>[a-z][a-z0-9 '_-]*?)\s+(?:is|equals|=)\s+(?P<body>.+)",
                         _clean(memory.content).casefold())
    if not match:
        return None
    body = f" {match['body']} "
    for word, symbol in NUMBER_OPERATORS:
        body = body.replace(word, symbol)
    if len(body) > 512 or len(re.findall(r"[+*/-]", body)) > 20:
        return None
    if not re.search(r"[+*/]|\s-\s", body):
        return None
    try:
        body = f" {_expand_powers(body.strip())} "
    except ValueError:
        return None
    pieces = [piece.strip() for piece in re.split(r"(\s+-\s+|[()+*/])", body) if piece.strip()]
    variables: dict[str, str] = {}
    expression = []
    for piece in pieces:
        if piece in "()+*/-" and len(piece) == 1 or piece == "**":
            expression.append(piece)
        elif re.fullmatch(r"\d+(?:\.\d+)?", piece):
            expression.append(piece)
        elif re.fullmatch(r"[a-z][a-z0-9' _]*", piece) and len(piece.split()) <= 4:
            identifier = re.sub(r"\W+", "_", piece).strip("_")
            variables[identifier] = piece
            expression.append(identifier)
        else:
            return None
    if not variables:
        return None
    return _Formula(memory, match["name"].strip(), " ".join(expression), variables)


class PickupContext:
    """Ground the speaker, addressee and pickup in a supplied snapshot."""

    def __init__(self, snapshot):
        if not isinstance(snapshot, dict):
            raise ValueError("The pickup context must be an object.")
        self.bindings = {}
        for role in ("pickup", "speaker", "recipient"):
            value = snapshot.get(role)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"The pickup context needs a {role} identity.")
            self.bindings["$" + role] = value
        self.facts = defaultdict(list)
        arities = {"scheduled_time": 2, "message_time": 5, "delivery_receipt": 3}
        observations = snapshot.get("observed")
        if not isinstance(observations, list):
            raise ValueError("The pickup context needs a list of observations.")
        for fact in observations:
            if (not isinstance(fact, list) or not fact
                    or not all(isinstance(v, str) and v.strip() for v in fact)
                    or arities.get(fact[0]) != len(fact) - 1):
                raise ValueError(f"Invalid pickup observation: {fact!r}")
            self.facts[fact[0]].append(fact)

    def times(self, premises):
        matches = match_premises(premises, self.facts, self.bindings, [])
        return sorted({bindings["$time"] for bindings, _ in matches})


class ConversationEngine:
    """Interpret and answer through declared patterns and bounded, explicit procedures."""

    def __init__(self, definition: dict[str, Any], *, pickup_context: PickupContext | None = None):
        if definition.get("format") != "raw-vault-conversation/1":
            raise ValueError("Unsupported conversation definition format.")
        self.definition = definition
        self.pickup_context = pickup_context
        self.patterns = definition["patterns"]
        self._compile_patterns()
        self.knowledge = {self._key(key): value for key, value in definition.get("knowledge", {}).items()}
        self.knowledge_stems = {}
        for key, value in definition.get("knowledge", {}).items():
            stem_key = self._stem_key(key)
            if stem_key in self.knowledge_stems:
                raise ValueError(f"Glossary keys collide after stemming: {key!r}.")
            self.knowledge_stems[stem_key] = value
        self.faq = {self._key(key): value for key, value in definition.get("faq", {}).items()}
        self.templates = definition.get("templates", {})
        self.lenses = definition.get("lenses", {})
        self.lens_order = [name for name in definition.get("lens_order", list(self.lenses)) if name in self.lenses]
        self.reflections = definition.get("reflections", [])
        self.reflection_default = definition.get("reflection_default", [
            "I hear you. What part of that would you like to explore?"])
        self._lens_words = {word: name for name, spec in self.lenses.items() for word in spec.get("words", [])}
        self._lens_labels = {spec["label"].casefold(): name for name, spec in self.lenses.items()}

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _key(value: str) -> str:
        value = _normalize(value).casefold().strip()
        return re.sub(r"[\s?.!,;:]+$", "", value)

    @staticmethod
    def _stem_key(value: str) -> tuple[str, ...]:
        words = [word for word in _raw_words(value) if word not in {"a", "an", "the"}]
        return tuple(stem(word) for word in words)

    def _compile_patterns(self) -> None:
        compiled = []
        for item in self.patterns:
            if not isinstance(item, dict) or not item.get("route") or not item.get("pattern"):
                raise ValueError("Each conversation pattern needs a route and a regular expression.")
            compiled.append((item, re.compile(item["pattern"], re.I)))
        self._compiled_patterns = tuple(compiled)
        self._pattern_signature = tuple((item["route"], item["pattern"]) for item in self.patterns)

    def _current_pattern_signature(self) -> tuple:
        return tuple(
            (item.get("route"), item.get("pattern")) if isinstance(item, dict) else item
            for item in self.patterns
        )

    def interpret(self, text: str) -> tuple[str | None, str]:
        """Use Raw Vault's speech-act rule operator against the local grammar."""
        normalized = " ".join(_normalize(text).strip().split())
        if not normalized:
            return None, ""
        if self._current_pattern_signature() != self._pattern_signature:
            self._compile_patterns()
        parsed = speech_act(
            {"utterance": normalized},
            {"patterns": self.patterns, "compiled_patterns": self._compiled_patterns},
            None,
        )
        return parsed["act"], parsed["subject"] or ""

    def _lens_for(self, subject: str) -> str | None:
        words = [word for word in _raw_words(subject) if word not in {"the", "a", "an"}]
        phrase = " ".join(words)
        phrase = phrase.replace("trade offs", "trade-offs").replace("trade off", "trade-off")
        return self._lens_words.get(phrase)

    def _state(self, history: Sequence[Turn]) -> _State:
        state = _State()
        jokes = set(self.templates.get("jokes", []))
        topic_index = -1
        for index, turn in enumerate(history):
            if turn.role == "user":
                route, subject = self.interpret(turn.content)
                state.last_user = turn.content
                clean = _clean(subject)
                if route in ("topic", "opinion") and clean:
                    if route == "topic" and self._lens_for(clean) and state.topic:
                        continue
                    if route == "opinion" and self._is_vague(clean):
                        continue
                    state.topic = clean
                    state.topics.append(clean)
                    state.statements = []
                    state.lenses_used = []
                    topic_index = index
                elif route in STATEMENT_ROUTES:
                    state.statements.append(turn.content)
                    state.all_statements.append(turn.content)
            else:
                label = _VIEW_LABEL_RE.match(turn.content)
                if label and label.group(1).casefold() in self._lens_labels and topic_index >= 0:
                    state.lenses_used.append(self._lens_labels[label.group(1).casefold()])
                if turn.content in jokes:
                    state.jokes_told += 1
                state.last_assistant = turn.content
        state.statements = state.statements[-6:]
        state.all_statements = state.all_statements[-80:]
        state.last_move = self._classify_move(state.last_assistant, jokes)
        return state

    def _classify_move(self, text: str, jokes: set[str]) -> str | None:
        if not text:
            return None
        if text in jokes:
            return "joke"
        if text.startswith(PREFIX_TOPIC):
            return "topic_prompt"
        if text.startswith(PREFIX_OPINION):
            return "lens_prompt"
        if text.startswith(PREFIX_NEEDS_DESCRIPTION):
            return "needs_description"
        if text.startswith((PREFIX_NEEDS_FACTS, PREFIX_NEEDS_CONTEXT)):
            return "needs_facts"
        match = re.match(r"(.+?) view on ", text)
        if match and match.group(1).casefold() in self._lens_labels:
            return "lens_reply"
        return None

    @staticmethod
    def _is_vague(subject: str) -> bool:
        return subject.casefold() in {"this idea", "that idea", "this", "that", "it", "this one", "that one"}

    # ------------------------------------------------------------ memory search
    @staticmethod
    def _memory_matches(memories: Sequence[Memory], subject: str) -> list[Memory]:
        """Best-scoring notes only; used where acting on a loose match would be risky."""
        scored = ConversationEngine._rank_notes(memories, tokens(subject))
        if not scored:
            return []
        best = scored[0][0]
        return [item for score, item in scored if score == best]

    @staticmethod
    def _rank_notes(memories: Sequence[Memory], query_tokens: set[str]) -> list[tuple[float, Memory]]:
        scored = []
        for item in memories:
            note_tokens = tokens(item.content)
            overlap = len(query_tokens & note_tokens)
            if overlap:
                scored.append((overlap / max(1, len(query_tokens | note_tokens)), item))
        scored.sort(key=lambda pair: (pair[0], pair[1].id), reverse=True)
        return scored

    @staticmethod
    def _grounded(items: Sequence[tuple[Any, str]], query_tokens: set[str]) -> list[tuple[Any, str]]:
        """Items whose text covers enough of the question to count as an answer, best first."""
        if not query_tokens:
            return []
        found = []
        for key, content in items:
            overlap = len(query_tokens & tokens(content))
            coverage = overlap / len(query_tokens)
            if (overlap >= 2 and coverage >= 0.5) or (len(query_tokens) == 1 and overlap == 1):
                found.append((coverage, overlap, key, content))
        found.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return [(key, content) for _, _, key, content in found]

    @staticmethod
    def _note_lines(notes: Iterable[Memory]) -> str:
        return "\n".join(f"[{item.id}] {item.content}" for item in notes)

    def _knowledge_hint(self, query_tokens: set[str]) -> str:
        for key_stems, fact in self.knowledge_stems.items():
            if len(key_stems) == 1 and key_stems[0] in query_tokens:
                return f" For reference, my local definition of {key_stems[0]}: {fact}"
        return ""

    # ----------------------------------------------------------------- formulas
    def _formula_reply(self, text: str, memories: Sequence[Memory]) -> Reply | None:
        formulas = [formula for formula in (_parse_formula(item) for item in memories) if formula]
        if not formulas:
            return None
        question = _normalize(text).casefold()
        question_tokens = tokens(text)
        for formula in formulas:
            if not (question_tokens & tokens(formula.name)):
                continue
            values: dict[str, str] = {}
            missing = []
            assigned_spans: dict[tuple[int, int], str] = {}
            for identifier, phrase in formula.variables.items():
                words = [word for word in phrase.split() if word not in {"in", "of", "the", "a", "an", "per"}]
                found: dict[tuple[int, int], str] = {}
                for word in words:
                    for match in re.finditer(rf"\b{re.escape(word)}\b\s*(?:of|is|=|at|was|:)?\s*(-?\d+(?:\.\d+)?)", question):
                        found[match.span(1)] = match.group(1)
                unique_values = set(found.values())
                if len(unique_values) > 1:
                    return Reply(f"Your note [{formula.memory.id}] defines {formula.name}, but I found conflicting values for {phrase}. Restate one value for that variable.")
                if not found:
                    missing.append(phrase)
                else:
                    span, value = next(iter(found.items()))
                    if span in assigned_spans and assigned_spans[span] != identifier:
                        return Reply(f"I can't tell which value belongs to {phrase}; one number appears to match more than one formula variable. Restate the values with clearer labels.")
                    assigned_spans[span] = identifier
                    values[identifier] = value
            if missing:
                return Reply(f"Your note [{formula.memory.id}] defines {formula.name} as “{_clean(formula.memory.content)}”. "
                             f"I need values for: {', '.join(missing)}. Give them like “{missing[0]} 5”.")
            try:
                rule = compile_value(_expand_powers(formula.expression))
                from fractions import Fraction
                result = number(rule.evaluate({name: Fraction(values[name]) for name in rule.inputs}))
            except (EquationError, ZeroDivisionError, ValueError, KeyError) as error:
                return Reply(_friendly_error(error))
            bound = ", ".join(f"{formula.variables[name]} = {value}" for name, value in values.items())
            return Reply(f"Using your note [{formula.memory.id}] (“{_clean(formula.memory.content)}”): "
                         f"with {bound}, {formula.name} = {result}.")
        return None

    def _arithmetic(self, subject: str) -> Reply | None:
        """Evaluate a purely numeric expression, spelled with symbols or words."""
        if len(subject) > 256:
            return Reply("That expression is too long for my bounded exact-arithmetic procedure.")
        expression = f" {_clean(subject)} "
        for word, symbol in NUMBER_OPERATORS:
            expression = expression.replace(word, symbol)
        try:
            expression = _expand_powers(expression.strip())
        except ValueError as error:
            return Reply(_friendly_error(error))
        if not NUMERIC_EXPRESSION.fullmatch(expression) or not re.search(r"\d", expression):
            return None
        if len(expression) > 256:
            return Reply("That expression is too long for my bounded exact-arithmetic procedure.")
        try:
            rule = compile_value(expression)
            if rule.inputs:
                return Reply("I can calculate numeric expressions only; this one contains variables: " + ", ".join(rule.inputs))
            result = number(rule.evaluate({}))
        except (EquationError, ZeroDivisionError, ValueError) as error:
            return Reply(_friendly_error(error))
        return Reply(f"{_clean(subject)} = {result}")

    # ------------------------------------------------------------ context search
    def _personal_fact(self, subject: str, memories: Sequence[Memory], state: _State) -> Reply | None:
        match = re.fullmatch(r"(?:my|me|i)\s+(?P<what>.+)", _clean(subject).casefold())
        if not match:
            return None
        what = re.escape(match["what"].strip())
        pattern = re.compile(rf"\bmy\s+{what}\s+(?:is|are|was)\s+(?P<value>.+)", re.I)
        for note in reversed(memories):
            found = pattern.search(note.content)
            if found:
                return Reply(f"Your {match['what']} is {_clean(found['value'])}. That comes from your saved note [{note.id}], "
                             "so it is user-stated, not verified.")
        for statement in reversed(state.all_statements):
            found = pattern.search(statement)
            if found:
                return Reply(f"Your {match['what']} is {_clean(found['value'])}, going by what you said earlier in this "
                             f"conversation ({_q(statement)}). I haven't saved it; say ‘remember that {_clean(statement)}’ if you want me to.")
        return None

    def _defining(self, subject: str, memories: Sequence[Memory], state: _State) -> Reply | None:
        wanted = tokens(subject)
        if not wanted:
            return None
        pattern = re.compile(r"(?:an? |the )?(?P<name>.+?)\s+(?:is|are|means|refers to)\s+(?P<body>.+)", re.I)
        for note in reversed(memories):
            found = pattern.fullmatch(_clean(note.content))
            if found and wanted <= tokens(found["name"]):
                return Reply(f"From your note [{note.id}]: {_clean(note.content)}. That is your own wording, "
                             "not an independent definition.")
        for statement in reversed(state.all_statements):
            found = pattern.fullmatch(_clean(statement))
            if found and wanted <= tokens(found["name"]):
                return Reply(f"Earlier in this conversation you said: {_q(statement)}. That is your own description, "
                             f"and I haven't saved it. Say ‘remember that {_clean(statement)}’ to keep it.")
        return None

    def _grounded_answer(self, subject: str, memories: Sequence[Memory], state: _State) -> Reply | None:
        query = tokens(subject)
        notes = self._grounded([(item, item.content) for item in memories], query)
        if notes:
            shown = [item for item, _ in notes][:3]
            return Reply("These saved notes share terms with your question; that match alone does not prove they answer it. "
                         "They are user-provided, not independently verified:\n" + self._note_lines(shown))
        said = self._grounded([(text, text) for text in state.all_statements], query)
        if said:
            lines = "\n".join(f"- {_q(text)}" for text, _ in said[:3])
            return Reply("These earlier statements share terms with your question; that match alone does not prove they answer it "
                         "(not saved, not verified):\n" + lines)
        return None

    def _nearest_notes(self, subject: str, memories: Sequence[Memory], limit: int = 2) -> str:
        ranked = self._rank_notes(memories, tokens(subject))[:limit]
        if not ranked:
            return ""
        return "\nThe closest notes you've saved:\n" + self._note_lines(item for _, item in ranked)

    # ------------------------------------------------------------- dialogue moves
    def _next_lens(self, state: _State) -> str | None:
        for name in self.lens_order:
            if name not in state.lenses_used:
                return name
        return None

    def _lens_reply(self, name: str, topic: str, state: _State) -> Reply:
        spec = self.lenses[name]
        said = ""
        if state.statements:
            said = "So far you've said: " + "; ".join(_short(item, 90) for item in state.statements[-3:]) + ". "
        return Reply(f"{spec['label']} view on {topic}. {said}{spec['body']}")

    def _lens_menu(self) -> str:
        labels = [self.lenses[name]["label"].casefold() for name in self.lens_order]
        if not labels:
            return "evidence, assumptions, trade-offs, implications, values, or next steps"
        return ", ".join(labels[:-1]) + f", or {labels[-1]}" if len(labels) > 1 else labels[0]

    def _reflect(self, text: str, state: _State) -> Reply:
        words = set(_raw_words(text))
        lowered = _normalize(text).casefold()
        replies = None
        for entry in self.reflections:
            if (words & set(entry.get("cues", ()))
                    or any(phrase in lowered for phrase in entry.get("phrases", ()))
                    or (entry.get("digit") and re.search(r"\d", text))):
                replies = entry["replies"]
                break
        index = len(state.statements)
        replies = replies or self.reflection_default
        body = replies[index % len(replies)].replace("{menu}", self._lens_menu())
        if state.topic and replies is self.reflection_default:
            body = body.replace("{topic}", state.topic)
        else:
            body = body.replace("{topic}", "this")
        if index % 3 == 2:
            body += " If any of this is worth keeping, say ‘remember that …’."
        return Reply(body)

    def _history_recall(self, subject: str, state: _State, memories: Sequence[Memory]) -> Reply:
        query = tokens(subject)
        hits = []
        for statement in state.all_statements:
            if query & tokens(statement):
                hits.append(statement)
        parts = []
        if hits:
            parts.append("Earlier user statements matching these terms (unsaved, user-provided, not independently verified):\n"
                         + "\n".join(f"- {_q(item)}" for item in hits[-3:]))
        notes = self._rank_notes(memories, query)[:2]
        if notes:
            parts.append("Saved notes with overlapping terms (user-provided, not independently verified):\n"
                         + self._note_lines(item for _, item in notes))
        if not parts:
            return Reply(f"I can't find anything you said about {_clean(subject)} in this conversation or in your saved notes.")
        return Reply("\n".join(parts))

    def _recap(self, state: _State, memories: Sequence[Memory]) -> Reply:
        parts = []
        if state.topics:
            unique = list(dict.fromkeys(state.topics))
            parts.append("Topics so far: " + "; ".join(unique) + ".")
        if state.statements or state.all_statements:
            recent = state.all_statements[-4:]
            parts.append("What you've told me lately: " + "; ".join(_short(item, 80) for item in recent) + ".")
        if memories:
            parts.append(f"You have {len(memories)} saved note{'s' if len(memories) != 1 else ''}:\n" + self._note_lines(memories))
        if not parts:
            return Reply("We haven't covered anything yet. What would you like to begin with?")
        return Reply(" ".join(parts[:2]) + ("\n" + parts[2] if len(parts) > 2 else ""))

    def _joke(self, count: int) -> Reply:
        jokes = self.templates.get("jokes", ["I only know the jokes explicitly stored in my local definitions."])
        return Reply(jokes[count % len(jokes)])

    # ------------------------------------------------------------------- respond
    def respond(self, text: str, history: Sequence[Turn], memories: Sequence[Memory]) -> Reply:
        if not isinstance(text, str) or len(text) > 8192:
            return Reply("That message is too long for my bounded local conversation rules (8,192 characters maximum).")
        route, subject = self.interpret(text)
        if route is None:
            return Reply("I didn't catch that. Would you rephrase it as a question, a topic to discuss, or a note to remember?")
        state = self._state(history)
        if route == "statement":
            sentences = re.split(r"(?<=[.!?])\s+", text.strip())
            if len(sentences) > 1:
                replies = []
                for sentence in sentences:
                    sentence_route, sentence_subject = self.interpret(sentence)
                    if sentence_route in READ_ONLY_ROUTES:
                        replies.append(self._dispatch(sentence_route, sentence_subject, sentence, state, history, memories).text)
                    elif sentence_route in STATEMENT_ROUTES:
                        state.last_user = sentence
                        state.statements.append(sentence)
                        state.all_statements.append(sentence)
                    elif sentence_route == "topic" and _clean(sentence_subject):
                        state.topic = _clean(sentence_subject)
                        state.topics.append(state.topic)
                        state.statements = []
                        state.lenses_used = []
                if replies:
                    return Reply("\n\n".join(replies))
        return self._dispatch(route, subject, text, state, history, memories)

    def _dispatch(self, route: str, subject: str, text: str, state: _State,
                  history: Sequence[Turn], memories: Sequence[Memory]) -> Reply:
        clean_subject = _clean(subject)
        casual = _normalize(text).casefold()

        if route == "communicated_time":
            if self.pickup_context is None:
                return Reply("Unknown. Which pickup, sender, and recipient are we asking about?")
            times = self.pickup_context.times(self.definition["communicated_time_premises"])
            if not times:
                return Reply("Unknown. I have no matching delivery receipt for a message giving a pickup time.")
            if len(times) == 1:
                return Reply(f"The delivered message gives {times[0]}.")
            return Reply("Delivered messages give multiple pickup times: " + ", ".join(times) + ".")

        if route == "greeting":
            if state.topic:
                return Reply(f"Hello again. We were on {state.topic}. Pick that up, or start something new?")
            options = self.templates.get("greeting", ["Hello. What would you like to think through?"])
            return Reply(options[len(history) % len(options)])
        if route == "identity":
            return Reply("I'm Raw Vault: an offline, rule-driven conversation system. I use declared language patterns, explicit memory, evidence rules, and safe arithmetic. There is no language model behind my replies; I will tell you when a question exceeds what I can establish.")
        if route == "self_checkin":
            return Reply("I don't have feelings or a private inner life. I'm ready to focus on what matters to you, though. What's on your mind?")
        if route == "capabilities":
            return Reply("I can hold a topic and work it through lenses (evidence, assumptions, trade-offs, implications, values, next steps), keep and retrieve notes you ask me to save, answer from them and from a small local glossary, and calculate exactly, including formulas you save as notes. I cannot browse, independently verify outside claims, or improvise fluent answers beyond my rules. What would you like to try?")
        if route == "profile_statement":
            greeting = ""
            name = re.fullmatch(r"my name is\s+(.+)", clean_subject, re.I)
            if name:
                greeting = f"Nice to meet you, {_clean(name.group(1))}. "
            return Reply(f"{greeting}I hear you saying: {_q(clean_subject)}. I won't turn it into a saved note unless you ask me to remember it.")

        if route == "memory_save":
            if not clean_subject:
                return Reply("What exact note would you like me to remember?")
            if len(clean_subject) > 4096:
                return Reply("I can save notes up to 4,096 characters. Please shorten this note before asking me to remember it.")
            normalized = " ".join(tokens(clean_subject) and sorted(tokens(clean_subject)))
            for item in memories:
                if " ".join(sorted(tokens(item.content))) == normalized and normalized:
                    return Reply(f"I already have that as note [{item.id}]: {item.content}")
            formula = _parse_formula(Memory(0, clean_subject, ""))
            hint = " I can use it as a formula: give me values and ask me to calculate it." if formula else ""
            return Reply(f"I will save this as a user-provided note: {_q(clean_subject)}.",
                         memory_to_save=clean_subject, after_save=hint)
        if route == "memory_recall_all":
            if not memories:
                return Reply("I have no persistent notes yet. You can say, ‘remember that …’ when you want me to save one.")
            return Reply("These are the notes you asked me to keep; they are not independently verified:\n" + self._note_lines(memories))
        if route == "memory_recall":
            query = tokens(clean_subject)
            ranked = self._rank_notes(memories, query)[:5] if query else [(1, item) for item in memories]
            if ranked:
                return Reply("I have these matching user-provided notes (not independent verification):\n"
                             + self._note_lines(item for _, item in ranked))
            personal = self._personal_fact(clean_subject, memories, state)
            if personal:
                return personal
            said = [item for item in state.all_statements if query & tokens(item)]
            if said:
                return Reply(f"I don't have a saved note that matches {_q(clean_subject)}, but earlier in this conversation "
                             f"you said: {_q(said[-1])}. I haven't saved it; say ‘remember that {_clean(said[-1])}’ to keep it.")
            return Reply(f"I don't have a saved note that matches {_q(clean_subject)}.")
        if route == "memory_forget_all":
            return Reply("I will delete all saved notes.", forget_all=True)
        if route == "memory_forget":
            by_id = re.fullmatch(r"(?:the )?(?:note|memory|number|#)?\s*\[?#?(\d+)\]?", clean_subject.casefold())
            if by_id:
                item = next((entry for entry in memories if entry.id == int(by_id.group(1))), None)
                if not item:
                    return Reply(f"I have no saved note [{by_id.group(1)}]. Nothing was deleted.")
                return Reply(f"Deleted saved note [{item.id}]: {item.content}", memory_ids_to_forget=(item.id,))
            matches = self._memory_matches(memories, clean_subject)
            if not matches:
                return Reply(f"I couldn't find a saved note matching {_q(clean_subject)}. Nothing was deleted.")
            if len(matches) > 1:
                return Reply("Several notes match. Name one more specifically (or say forget note and its number); no notes were deleted.\n"
                             + self._note_lines(matches))
            item = matches[0]
            return Reply(f"Deleted saved note [{item.id}]: {item.content}", memory_ids_to_forget=(item.id,))

        if route == "calculation":
            arithmetic = self._arithmetic(clean_subject)
            return arithmetic or Reply(_friendly_error(ValueError("unreadable")))
        if route == "calculation_words":
            arithmetic = self._arithmetic(clean_subject)
            if arithmetic:
                return arithmetic
            formula = self._formula_reply(clean_subject, memories)
            if formula:
                return formula
            return Reply(f"I can't turn {_q(clean_subject)} into a calculation. I can do exact arithmetic, or evaluate a formula you've "
                         "saved as a note, such as ‘remember that a score is urgency times 3 plus age’, once you give me the values.")

        if route == "joke":
            return self._joke(state.jokes_told)
        if route == "again":
            if state.last_move == "joke":
                return self._joke(state.jokes_told)
            if state.topic:
                return self._dispatch("continue", "", text, state, history, memories)
            return Reply("Another what? Tell me what you'd like more of, or name a topic with ‘let's talk about …’.")
        if route == "thanks":
            if re.search(r"\b(?:that covers it|that's all|that is all|for now|all set|done)\b", casual):
                return Reply("You're welcome. Your notes stay saved locally; pick this up whenever you like.")
            options = self.templates.get("thanks", ["You're welcome. What would you like to do next?"])
            return Reply(options[len(history) % len(options)])
        if route == "farewell":
            options = self.templates.get("farewell", ["Goodbye. Your conversation is saved locally."])
            return Reply(options[0])

        if route == "recap":
            return self._recap(state, memories)
        if route == "history_recall":
            return self._history_recall(clean_subject, state, memories)
        if route == "context_recall":
            previous = state.last_user
            return Reply(f"Your previous message was: {_q(previous)}." if previous else "There is no earlier user message in this conversation.")

        if route == "emotion":
            words = tokens(clean_subject)
            lowered = {word for word in _raw_words(clean_subject)}
            feels = casual.startswith(("i feel", "i am feeling", "i'm feeling"))
            if lowered & NEGATIVE_FEELINGS:
                return Reply("I'm sorry you're dealing with that. I won't assume what caused it. Would it help to talk through what happened, or would you rather look at a practical next step?")
            if lowered & POSITIVE_FEELINGS:
                return Reply("That sounds like a meaningful moment. What part of it feels most important to you?")
            if lowered & STUCK_FEELINGS:
                where = f" on {state.topic}" if state.topic else ""
                return Reply(f"Being stuck{where} usually means one piece is missing: information, a rule for choosing, or a decision someone has to make. Which of those is closest?")
            if feels:
                return Reply("I hear that you're describing how you feel. What is bringing that up for you?")
            return self._statement(text, state, memories)

        if route == "opinion":
            if self._is_vague(clean_subject):
                last = state.statements[-1] if state.statements else None
                if last:
                    return Reply(f"Which idea do you mean? If it's {_q(last)}, say so and I'll lay it out with you.")
                return Reply("Which idea do you mean? Describe it and I can help assess it.")
            related = self._nearest_notes(clean_subject, memories, 2)
            return Reply(f"{PREFIX_OPINION} {clean_subject}. I can help assess it by laying out evidence, likely effects, trade-offs, and values. Which of those would be most useful?{related}")
        if route == "topic":
            lens = self._lens_for(clean_subject)
            if lens and state.topic:
                return self._lens_reply(lens, state.topic, state)
            extras = []
            if state.topic and not (tokens(state.topic) & tokens(clean_subject)):
                extras.append(f"(leaving {state.topic} for now)")
            hint = self._knowledge_hint(tokens(clean_subject))
            if hint:
                extras.append(hint.strip())
            related = self._rank_notes(memories, tokens(clean_subject))[:2]
            if related:
                extras.append("Notes you've saved that touch on it:\n" + self._note_lines(item for _, item in related) + "\n")
            middle = (" " + " ".join(extras)) if extras else ""
            sep = "" if middle.endswith("\n") else " "
            return Reply(f"{PREFIX_TOPIC} {clean_subject}.{middle}{sep}What is the question or tension at the center of it for you?")
        if route == "lens":
            lens = self._lens_for(clean_subject)
            if not lens:
                return self._statement(text, state, memories)
            if not state.topic:
                return self._dispatch("definition", clean_subject, text, state, history, memories)
            return self._lens_reply(lens, state.topic, state)
        if route == "continue":
            subject_text = state.topic or (_short(state.statements[-1]) if state.statements else None)
            if not subject_text and state.last_user:
                subject_text = _short(state.last_user)
            if not subject_text:
                return Reply("There's no earlier topic to continue yet. What would you like to begin with?")
            lens = self._next_lens(state)
            if lens:
                return self._lens_reply(lens, subject_text if state.topic else _q(subject_text), state)
            return Reply(f"We've been through every lens on {subject_text}. Want a recap, a new topic, or to save anything as a note?")

        if route in ("why", "why_bare"):
            if route == "why_bare":
                last = state.statements[-1] if state.statements else state.last_user
                if not last:
                    return Reply("Why what? Tell me what you'd like explained.")
                clean_subject = _clean(last)
            query = tokens(clean_subject)
            notes = [item for _, item in self._rank_notes(memories, query)[:3] if len(query & tokens(item.content)) >= 2]
            said = [item for item in state.all_statements if len(query & tokens(item)) >= 2][-2:]
            if notes or said:
                parts = ["Here is what you've told me that bears on it:"]
                if notes:
                    parts.append(self._note_lines(notes))
                parts += [f"- {_q(item)} (said earlier, not saved)" for item in said]
                parts.append("Those state the situation or the rule, but I can't derive a verified reason from them. If you know the reason, tell me and say ‘remember that …’ so it's on file.")
                return Reply("\n".join(parts))
            hint = self._knowledge_hint(query)
            return Reply(f"{PREFIX_NEEDS_CONTEXT} why {clean_subject}. If you share what happened and what evidence you have, I can help compare possible explanations without treating a guess as fact.{hint}")

        if route == "definition":
            keyed = self._key(clean_subject)
            keyed = re.sub(r"^(?:a|an|the)\s+", "", keyed)
            fact = self.knowledge.get(keyed) or self.knowledge_stems.get(self._stem_key(clean_subject))
            if fact:
                return Reply(f"According to my local definition of {clean_subject}: {fact}")
            personal = self._personal_fact(clean_subject, memories, state)
            if personal:
                return personal
            formula = self._formula_reply(clean_subject, memories)
            if formula:
                return formula
            defined = self._defining(clean_subject, memories, state)
            if defined:
                return defined
            return Reply(f"{PREFIX_NEEDS_DESCRIPTION} {_q(clean_subject)} in my local knowledge. If you give me a description or source, I can help organize and reason about it.{self._nearest_notes(clean_subject, memories)}")
        if route == "question":
            faq = self.faq.get(self._key(clean_subject))
            if faq:
                return Reply(faq)
            formula = self._formula_reply(clean_subject, memories)
            if formula:
                return formula
            personal = self._personal_fact(clean_subject.split(" ", 2)[-1] if clean_subject.casefold().startswith(("what's my", "what is my")) else "", memories, state)
            if personal:
                return personal
            grounded = self._grounded_answer(clean_subject, memories, state)
            if grounded:
                return grounded
            lowered = clean_subject.casefold()
            if lowered.startswith(("should ", "would ", "could ")):
                return Reply(f"{PREFIX_NEEDS_FACTS}: {_q(clean_subject)}. Whether you should depends on your criteria. What would make the answer yes, and what would make it no?{self._knowledge_hint(tokens(clean_subject))}")
            return Reply(f"{PREFIX_NEEDS_FACTS}: {_q(clean_subject)}. What facts or constraints should I use?{self._knowledge_hint(tokens(clean_subject))}{self._nearest_notes(clean_subject, memories)}")
        if route == "statement":
            return self._statement(text, state, memories)
        return Reply("I can't resolve that using my current conversation rules. Please rephrase it or tell me what information I should use.")

    def _statement(self, text: str, state: _State, memories: Sequence[Memory]) -> Reply:
        statement = text.strip()
        if state.last_move == "needs_description":
            term = re.search(r"definition of “([^”]+)”", state.last_assistant)
            if term:
                return Reply(f"Thanks. I'll treat that as your description of {_q(term.group(1))} for this conversation. "
                             f"Say ‘remember that {_clean(statement)}’ and I'll keep it as a note I can use when you ask me to define it.")
        if state.last_move == "needs_facts":
            return Reply(f"Thanks. That's your account, so it's user-stated, not verified. Does it answer what you were asking? "
                         f"If so, say ‘remember that {_clean(statement)}’ and I can answer from it next time.")
        return self._reflect(statement, state)
