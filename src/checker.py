import json
import sys
from collections import deque

EXIT_OK = 0
EXIT_FILE = 1
EXIT_JSON = 2
EXIT_SCHEMA = 3
EXIT_MODEL = 4
EXIT_PROPERTY = 5
EXIT_GUARD = 6
EXIT_USAGE = 7

PREFIX_FOR_CODE = {
    EXIT_FILE: "FILE_ERROR",
    EXIT_JSON: "JSON_ERROR",
    EXIT_SCHEMA: "SCHEMA_ERROR",
    EXIT_MODEL: "MODEL_ERROR",
    EXIT_PROPERTY: "PROPERTY_ERROR",
    EXIT_GUARD: "GUARD_ERROR",
    EXIT_USAGE: "USAGE_ERROR",
}

PARSE_SYNTAX = "SYNTAX ERROR"
PARSE_SCHEMA = "SCHEMA ERROR"
PARSE_SEMANTIC = "SEMANTIC ERROR"

PARSE_PREFIX_FOR_CODE = {
    EXIT_FILE: PARSE_SYNTAX,
    EXIT_JSON: PARSE_SYNTAX,
    EXIT_SCHEMA: PARSE_SCHEMA,
    EXIT_MODEL: PARSE_SEMANTIC,
}

_mode = "check"

MODEL_TOP_KEYS = {"atomic_propositions", "initial_states", "states"}
MODEL_STATE_KEYS = {"labels", "transitions"}
PROPERTY_TOP_KEYS = {"states", "initial_states", "accepting_states", "transitions"}
PROPERTY_TRANSITION_KEYS = {"from", "to", "guard"}

ARROW = " → "

USAGE = ("usage: ./my_checker --parse <model.json> | "
         "./my_checker --check <model.json> <property.json>")


def fail(code, message, parse_prefix=None):
    if _mode == "parse" and code in PARSE_PREFIX_FOR_CODE:
        prefix = parse_prefix or PARSE_PREFIX_FOR_CODE[code]
    else:
        prefix = PREFIX_FOR_CODE[code]
    print(f"[{prefix}]: {message}", file=sys.stderr)
    sys.exit(code)


def parse_args(argv):
    args = argv[1:]
    if not args:
        fail(EXIT_USAGE, f"No arguments given. {USAGE}")
    mode = args[0]
    if mode == "--parse":
        if len(args) != 2:
            fail(EXIT_USAGE, f"--parse expects exactly 1 file argument, got {len(args) - 1}. {USAGE}")
        return ("parse", args[1])
    if mode == "--check":
        if len(args) != 3:
            fail(EXIT_USAGE, f"--check expects exactly 2 file arguments, got {len(args) - 1}. {USAGE}")
        return ("check", args[1], args[2])
    fail(EXIT_USAGE, f"Unknown option '{mode}'. {USAGE}")


def load_json(path):
    duplicates = []

    def remember_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                duplicates.append(key)
            obj[key] = value
        return obj

    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        fail(EXIT_FILE, f"Cannot open file '{path}': {e.strerror or e}")
    except UnicodeDecodeError as e:
        fail(EXIT_JSON, f"File '{path}' is not valid UTF-8 text: {e.reason}")

    try:
        data = json.loads(text, object_pairs_hook=remember_duplicates)
    except json.JSONDecodeError as e:
        fail(EXIT_JSON, f"Invalid JSON in '{path}' at line {e.lineno}, column {e.colno}: {e.msg}")
    except RecursionError:
        fail(EXIT_JSON, f"JSON in '{path}' is nested too deeply.")

    if duplicates:
        fail(EXIT_SCHEMA, f"Duplicate key '{duplicates[0]}' in '{path}'.",
             parse_prefix=PARSE_SEMANTIC)
    return data


def type_name(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return type(value).__name__


def check_object(value, where):
    if not isinstance(value, dict):
        fail(EXIT_SCHEMA, f"{where} must be an object, got {type_name(value)}")


def check_keys(obj, expected, where):
    keys = set(obj.keys())
    missing = expected - keys
    extra = keys - expected
    if missing:
        fail(EXIT_SCHEMA, f"{where} is missing required key(s): {', '.join(sorted(missing))}")
    if extra:
        fail(EXIT_SCHEMA, f"{where} contains unexpected key(s): {', '.join(sorted(extra))}")


def check_string(value, where):
    if not isinstance(value, str):
        fail(EXIT_SCHEMA, f"{where} must be a string, got {type_name(value)}")


def check_string_list(value, where):
    if not isinstance(value, list):
        fail(EXIT_SCHEMA, f"{where} must be an array, got {type_name(value)}")
    for i, item in enumerate(value):
        check_string(item, f"{where}[{i}]")


def find_duplicate(items):
    seen = set()
    for item in items:
        if item in seen:
            return item
        seen.add(item)
    return None


class Node:
    def __init__(self, state_id, labels):
        self.id = state_id
        self.labels = frozenset(labels)
        self.successors = []


class KripkeGraph:
    def __init__(self):
        self.nodes = {}
        self.initial = []
        self.atomic_propositions = frozenset()

    def transition_count(self):
        return sum(len(node.successors) for node in self.nodes.values())


def validate_model_schema(data):
    check_object(data, "Model top-level value")
    check_keys(data, MODEL_TOP_KEYS, "Model top-level object")
    check_string_list(data["atomic_propositions"], "'atomic_propositions'")
    check_string_list(data["initial_states"], "'initial_states'")
    check_object(data["states"], "'states'")
    for state_id, state in data["states"].items():
        where = f"State '{state_id}'"
        check_object(state, where)
        check_keys(state, MODEL_STATE_KEYS, where)
        check_string_list(state["labels"], f"{where} 'labels'")
        check_string_list(state["transitions"], f"{where} 'transitions'")


def validate_model_semantics(data):
    states = data["states"]
    props = data["atomic_propositions"]
    initial = data["initial_states"]

    if not states:
        fail(EXIT_MODEL, "Model declares no states ('states' is empty).")

    dup = find_duplicate(props)
    if dup is not None:
        fail(EXIT_MODEL, f"Atomic proposition '{dup}' is declared more than once.")
    dup = find_duplicate(initial)
    if dup is not None:
        fail(EXIT_MODEL, f"Initial state '{dup}' is listed more than once.")

    if not initial:
        fail(EXIT_MODEL, "'initial_states' must contain at least one state.")
    for s in initial:
        if s not in states:
            fail(EXIT_MODEL, f"Initial state '{s}' is not declared in 'states'.")

    declared_props = set(props)
    for state_id, state in states.items():
        labels = state["labels"]
        transitions = state["transitions"]

        dup = find_duplicate(labels)
        if dup is not None:
            fail(EXIT_MODEL, f"State '{state_id}' has duplicate label '{dup}'.")
        dup = find_duplicate(transitions)
        if dup is not None:
            fail(EXIT_MODEL, f"State '{state_id}' has duplicate transition to '{dup}'.")

        for label in labels:
            if label not in declared_props:
                fail(EXIT_MODEL, f"State '{state_id}' uses undeclared atomic proposition '{label}'.")

        if not transitions:
            fail(EXIT_MODEL,
                 f"State '{state_id}' has no outgoing transitions (use a self-loop for deadlocks).")

        for target in transitions:
            if target not in states:
                fail(EXIT_MODEL, f"State '{state_id}' references undeclared state '{target}'.")


def build_graph(data):
    graph = KripkeGraph()
    graph.atomic_propositions = frozenset(data["atomic_propositions"])
    for state_id, state in data["states"].items():
        graph.nodes[state_id] = Node(state_id, state["labels"])
    for state_id, state in data["states"].items():
        graph.nodes[state_id].successors = [graph.nodes[t] for t in state["transitions"]]
    graph.initial = [graph.nodes[s] for s in data["initial_states"]]
    return graph


def load_model(path):
    data = load_json(path)
    validate_model_schema(data)
    validate_model_semantics(data)
    return build_graph(data)


def reachable_states(graph):
    visited = set()
    queue = deque()
    for node in graph.initial:
        if node.id not in visited:
            visited.add(node.id)
            queue.append(node)
    while queue:
        node = queue.popleft()
        for succ in node.successors:
            if succ.id not in visited:
                visited.add(succ.id)
                queue.append(succ)
    return visited


class GuardSyntaxError(Exception):
    pass


TOK_IDENT, TOK_AND, TOK_OR, TOK_NOT, TOK_LPAREN, TOK_RPAREN, TOK_END = (
    "identifier", "'&&'", "'||'", "'!'", "'('", "')'", "end of guard")


def _is_ident_start(ch):
    return ch == "_" or ("A" <= ch <= "Z") or ("a" <= ch <= "z")


def _is_ident_char(ch):
    return _is_ident_start(ch) or ("0" <= ch <= "9")


def tokenize_guard(text):
    tokens = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch == "(":
            tokens.append((TOK_LPAREN, ch, i))
            i += 1
        elif ch == ")":
            tokens.append((TOK_RPAREN, ch, i))
            i += 1
        elif ch == "!":
            tokens.append((TOK_NOT, ch, i))
            i += 1
        elif text.startswith("&&", i):
            tokens.append((TOK_AND, "&&", i))
            i += 2
        elif text.startswith("||", i):
            tokens.append((TOK_OR, "||", i))
            i += 2
        elif _is_ident_start(ch):
            start = i
            while i < n and _is_ident_char(text[i]):
                i += 1
            tokens.append((TOK_IDENT, text[start:i], start))
        else:
            raise GuardSyntaxError(f"invalid character '{ch}' at position {i}")
    tokens.append((TOK_END, None, n))
    return tokens


class GuardParser:
    def __init__(self, text, keyword_false):
        self.tokens = tokenize_guard(text)
        self.pos = 0
        self.keyword_false = keyword_false

    def peek(self):
        return self.tokens[self.pos][0]

    def advance(self):
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def error(self, expected):
        kind, value, where = self.tokens[self.pos]
        found = kind if value is None else f"'{value}'"
        raise GuardSyntaxError(f"expected {expected} but found {found} at position {where}")

    def parse(self):
        if self.peek() == TOK_END:
            raise GuardSyntaxError("guard is empty")
        node = self.parse_or()
        if self.peek() != TOK_END:
            self.error("an operator or end of guard")
        return node

    def parse_or(self):
        node = self.parse_and()
        while self.peek() == TOK_OR:
            self.advance()
            node = ("or", node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_unary()
        while self.peek() == TOK_AND:
            self.advance()
            node = ("and", node, self.parse_unary())
        return node

    def parse_unary(self):
        if self.peek() == TOK_NOT:
            self.advance()
            return ("not", self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        kind = self.peek()
        if kind == TOK_LPAREN:
            self.advance()
            node = self.parse_or()
            if self.peek() != TOK_RPAREN:
                self.error("')'")
            self.advance()
            return node
        if kind == TOK_IDENT:
            name = self.advance()[1]
            if name == "true":
                return ("const", True)
            if name == "false" and self.keyword_false:
                return ("const", False)
            return ("var", name)
        self.error("an identifier, '!' or '('")


def parse_guard(text, atomic_propositions):
    try:
        return GuardParser(text, "false" not in atomic_propositions).parse()
    except RecursionError:
        raise GuardSyntaxError("guard is nested too deeply")


def eval_guard(node, labels):
    op = node[0]
    if op == "var":
        return node[1] in labels
    if op == "const":
        return node[1]
    if op == "not":
        return not eval_guard(node[1], labels)
    if op == "and":
        return eval_guard(node[1], labels) and eval_guard(node[2], labels)
    return eval_guard(node[1], labels) or eval_guard(node[2], labels)


class BuchiAutomaton:
    def __init__(self):
        self.states = []
        self.initial = []
        self.accepting = frozenset()
        self.outgoing = {}


def validate_property_schema(data):
    check_object(data, "Property top-level value")
    check_keys(data, PROPERTY_TOP_KEYS, "Property top-level object")
    check_string_list(data["states"], "Property 'states'")
    check_string_list(data["initial_states"], "Property 'initial_states'")
    check_string_list(data["accepting_states"], "Property 'accepting_states'")
    transitions = data["transitions"]
    if not isinstance(transitions, list):
        fail(EXIT_SCHEMA, f"Property 'transitions' must be an array, got {type_name(transitions)}")
    for i, tr in enumerate(transitions):
        where = f"Property transition #{i}"
        check_object(tr, where)
        check_keys(tr, PROPERTY_TRANSITION_KEYS, where)
        for key in ("from", "to", "guard"):
            check_string(tr[key], f"{where} '{key}'")


def validate_property_semantics(data):
    states = data["states"]
    declared = set(states)

    def check_state_list(key):
        items = data[key]
        if not items:
            fail(EXIT_PROPERTY, f"Property '{key}' must contain at least one state.")
        dup = find_duplicate(items)
        if dup is not None:
            fail(EXIT_PROPERTY, f"Property '{key}' lists state '{dup}' more than once.")
        for q in items:
            if q not in declared:
                fail(EXIT_PROPERTY, f"Property '{key}' references undeclared state '{q}'.")

    if not states:
        fail(EXIT_PROPERTY, "Property declares no states ('states' is empty).")
    dup = find_duplicate(states)
    if dup is not None:
        fail(EXIT_PROPERTY, f"Property state '{dup}' is declared more than once.")
    check_state_list("initial_states")
    check_state_list("accepting_states")

    for i, tr in enumerate(data["transitions"]):
        for key in ("from", "to"):
            if tr[key] not in declared:
                fail(EXIT_PROPERTY,
                     f"Property transition #{i} '{key}' references undeclared state '{tr[key]}'.")


def build_automaton(data, atomic_propositions):
    automaton = BuchiAutomaton()
    automaton.states = list(data["states"])
    automaton.initial = list(data["initial_states"])
    automaton.accepting = frozenset(data["accepting_states"])
    automaton.outgoing = {q: [] for q in automaton.states}
    for i, tr in enumerate(data["transitions"]):
        try:
            ast = parse_guard(tr["guard"], atomic_propositions)
        except GuardSyntaxError as e:
            fail(EXIT_GUARD, f"Property transition #{i} ({tr['from']} -> {tr['to']}) "
                             f"has malformed guard \"{tr['guard']}\": {e}")
        automaton.outgoing[tr["from"]].append((i, ast, tr["to"]))
    return automaton


def load_property(path, graph):
    data = load_json(path)
    validate_property_schema(data)
    validate_property_semantics(data)
    return build_automaton(data, graph.atomic_propositions)


class Product:
    def __init__(self, graph, automaton):
        self.graph = graph
        self.automaton = automaton
        self.initial = [(s.id, q) for s in graph.initial for q in automaton.initial]
        self._succ_cache = {}
        self._guard_cache = {}

    def is_accepting(self, state):
        return state[1] in self.automaton.accepting

    def _guard_holds(self, index, ast, node):
        key = (index, node.id)
        value = self._guard_cache.get(key)
        if value is None:
            value = eval_guard(ast, node.labels)
            self._guard_cache[key] = value
        return value

    def successors(self, state):
        cached = self._succ_cache.get(state)
        if cached is not None:
            return cached
        s, q = state
        s_node = self.graph.nodes[s]
        
        q_targets = []
        for index, ast, q_next in self.automaton.outgoing[q]:
            if q_next not in q_targets and self._guard_holds(index, ast, s_node):
                q_targets.append(q_next)
        result = []
        seen = set()
        for s_next in s_node.successors:
            for q_next in q_targets:
                target = (s_next.id, q_next)
                if target not in seen:
                    seen.add(target)
                    result.append(target)
        self._succ_cache[state] = result
        return result


def find_accepting_cycle(product):
    outer_visited = set()
    inner_visited = set()

    def inner_dfs(seed):
        inner_visited.add(seed)
        stack = [iter(product.successors(seed))]
        while stack:
            for u in stack[-1]:
                if u == seed:
                    return True
                if u not in inner_visited:
                    inner_visited.add(u)
                    stack.append(iter(product.successors(u)))
                    break
            else:
                stack.pop()
        return False

    for root in product.initial:
        if root in outer_visited:
            continue
        outer_visited.add(root)
        stack = [(root, iter(product.successors(root)))]
        while stack:
            v, it = stack[-1]
            for u in it:
                if u not in outer_visited:
                    outer_visited.add(u)
                    stack.append((u, iter(product.successors(u))))
                    break
            else:
                stack.pop()
                if product.is_accepting(v) and inner_dfs(v):
                    return v
    return None


def _rebuild_path(parent, end):
    path = [end]
    while parent[path[-1]] is not None:
        path.append(parent[path[-1]])
    path.reverse()
    return path


def shortest_prefix(product, target):
    parent = {}
    queue = deque()
    for v in product.initial:
        if v not in parent:
            parent[v] = None
            queue.append(v)
    while queue:
        v = queue.popleft()
        if v == target:
            return _rebuild_path(parent, v)
        for u in product.successors(v):
            if u not in parent:
                parent[u] = v
                queue.append(u)
    return None


def shortest_cycle(product, target):
    parent = {}
    queue = deque()
    for u in product.successors(target):
        if u == target:
            return [target, target]
        if u not in parent:
            parent[u] = None
            queue.append(u)
    while queue:
        v = queue.popleft()
        for u in product.successors(v):
            if u == target:
                return [target] + _rebuild_path(parent, v) + [target]
            if u not in parent:
                parent[u] = v
                queue.append(u)
    return None


def compact_lasso(prefix, cycle):
    # Guards read L(s) of the source state, so the product reaches the accepting
    # state one step after the violating system state. Projected to system
    # states this can repeat the cycle's tail at the end of the prefix
    # (e.g. s_off -> s_on -> s_on). Roll the lasso back while that happens;
    # the infinite system run it describes stays the same.
    prefix = list(prefix)
    cycle = list(cycle)
    while len(prefix) >= 2 and prefix[-2] == cycle[-2]:
        prefix.pop()
        cycle = [prefix[-1]] + cycle[:-1]
    return prefix, cycle


def run_parse(path):
    graph = load_model(path)
    reachable = reachable_states(graph)
    total = len(graph.nodes)
    print(f"[PARSER]: Loaded {path} successfully.")
    print(f"[METRICS]: Total declared states: {total}")
    print(f"[METRICS]: Total transitions found: {graph.transition_count()}")
    print(f"[REACHABILITY]: Reachable states from initial node(s): {len(reachable)}")
    print(f"[DIAGNOSTICS]: Unreachable states detected: {total - len(reachable)}")


def run_check(model_path, property_path):
    graph = load_model(model_path)
    automaton = load_property(property_path, graph)

    print(f"[MODEL]: Loaded {model_path} successfully.")
    print(f"[PROPERTY]: Loaded {property_path} successfully.")

    product = Product(graph, automaton)
    accepting = find_accepting_cycle(product)
    if accepting is None:
        print("[RESULT]: SATISFIED")
        return

    prefix = shortest_prefix(product, accepting)
    cycle = shortest_cycle(product, accepting)
    prefix, cycle = compact_lasso([s for s, _ in prefix], [s for s, _ in cycle])
    print("[RESULT]: VIOLATED")
    print("[COUNTEREXAMPLE]:")
    print("Prefix: " + ARROW.join(prefix))
    print("Cycle: " + ARROW.join(cycle))


def main():
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 10000))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(sys.argv)
    global _mode
    _mode = args[0]
    if args[0] == "parse":
        run_parse(args[1])
    else:
        run_check(args[1], args[2])
    sys.exit(EXIT_OK)


if __name__ == "__main__":
    main()
