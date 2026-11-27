"""JSON Schema incremental prefix state machine and token masker."""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass
class DFAState:
    state_id: int
    transitions: Dict[str, int] = field(default_factory=dict)
    accepting: bool = False


class EnumTrieDFA:
    """Character-level DFA compiled from a finite set of allowed literal strings."""

    def __init__(self, literals: List[str]):
        if not literals:
            raise ValueError("EnumTrieDFA requires at least one literal")
        self.states: List[DFAState] = [DFAState(state_id=0)]
        for lit in literals:
            curr = 0
            for ch in lit:
                if ch not in self.states[curr].transitions:
                    nxt = len(self.states)
                    self.states.append(DFAState(state_id=nxt))
                    self.states[curr].transitions[ch] = nxt
                curr = self.states[curr].transitions[ch]
            self.states[curr].accepting = True

    def step(self, state_id: int, ch: str) -> Optional[int]:
        return self.states[state_id].transitions.get(ch)

    def allowed_chars(self, state_id: int) -> Set[str]:
        return set(self.states[state_id].transitions.keys())

    def is_accepting(self, state_id: int) -> bool:
        return self.states[state_id].accepting

    def accepts_prefix(self, prefix: str) -> Tuple[bool, Optional[int]]:
        curr = 0
        for ch in prefix:
            nxt = self.step(curr, ch)
            if nxt is None:
                return False, None
            curr = nxt
        return True, curr


def compile_enum_dfa(values: List[Any]) -> EnumTrieDFA:
    """Compiles JSON string literal representations for enum values into a DFA."""
    import json
    return EnumTrieDFA([json.dumps(v) for v in values])


class _Frame:
    def __init__(self, kind: str, schema: Dict[str, Any]):
        self.kind = kind
        self.schema = schema
        self.phase = "start"
        self.buffer = ""
        self.escaped = False
        self.current_key: Optional[str] = None
        self.seen_keys: Set[str] = set()
        self.item_count = 0
        self.has_dot = False
        self.has_exp = False
        self.exp_digits = 0
        self.digits = 0
        self.enum_dfa: Optional[EnumTrieDFA] = None
        self.enum_state: int = 0
        self.literal_target: str = ""


class JsonSchemaMasker:
    """Incremental JSON Schema prefix validator and candidate token masker."""

    WHITESPACE = set(" \t\n\r")
    DIGITS = set("0123456789")

    def __init__(self, schema: Dict[str, Any]):
        if not isinstance(schema, dict) or not schema:
            raise ValueError("Schema must be a non-empty dict")
        self.schema = schema

    def _make_frame(self, schema: Dict[str, Any]) -> _Frame:
        if "enum" in schema:
            f = _Frame("enum", schema)
            f.enum_dfa = compile_enum_dfa(schema["enum"])
            return f
        t = schema.get("type", "string")
        if t == "object":
            return _Frame("object", schema)
        if t == "array":
            return _Frame("array", schema)
        if t == "string":
            return _Frame("string", schema)
        if t == "integer":
            return _Frame("integer", schema)
        if t == "number":
            return _Frame("number", schema)
        if t == "boolean":
            return _Frame("boolean", schema)
        if t == "null":
            return _Frame("null", schema)
        raise ValueError(f"Unsupported schema type: {t}")

    def _run_prefix(self, prefix: str) -> Tuple[bool, List[_Frame], bool]:
        """Simulates prefix against schema. Returns (valid, stack, complete)."""
        stack: List[_Frame] = [self._make_frame(self.schema)]
        idx = 0
        n = len(prefix)
        completed_root = False

        while idx < n:
            ch = prefix[idx]
            if not stack:
                if ch in self.WHITESPACE:
                    idx += 1
                    continue
                return False, stack, False

            top = stack[-1]
            if top.kind == "enum":
                assert top.enum_dfa is not None
                if top.phase == "start" and ch in self.WHITESPACE:
                    idx += 1
                    continue
                top.phase = "matching"
                nxt = top.enum_dfa.step(top.enum_state, ch)
                if nxt is None:
                    return False, stack, False
                top.enum_state = nxt
                idx += 1
                if top.enum_dfa.is_accepting(top.enum_state) and not top.enum_dfa.allowed_chars(top.enum_state):
                    stack.pop()
                    if not stack:
                        completed_root = True
                elif top.enum_dfa.is_accepting(top.enum_state):
                    # Could continue or stop if next char is delimiter
                    if idx < n and prefix[idx] not in top.enum_dfa.allowed_chars(top.enum_state):
                        stack.pop()
                        if not stack:
                            completed_root = True
            elif top.kind == "string":
                if top.phase == "start":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch != '"':
                        return False, stack, False
                    top.phase = "body"
                    idx += 1
                elif top.phase == "body":
                    if top.escaped:
                        if ch not in set('"\\/bfnrtu'):
                            return False, stack, False
                        top.escaped = False
                        top.buffer += ch
                        idx += 1
                    elif ch == "\\":
                        top.escaped = True
                        idx += 1
                    elif ch == '"':
                        min_len = top.schema.get("minLength", 0)
                        max_len = top.schema.get("maxLength")
                        if len(top.buffer) < min_len:
                            return False, stack, False
                        if max_len is not None and len(top.buffer) > max_len:
                            return False, stack, False
                        stack.pop()
                        idx += 1
                        if not stack:
                            completed_root = True
                    else:
                        if ord(ch) < 0x20:
                            return False, stack, False
                        max_len = top.schema.get("maxLength")
                        if max_len is not None and len(top.buffer) + 1 > max_len:
                            return False, stack, False
                        top.buffer += ch
                        idx += 1
            elif top.kind in ("integer", "number"):
                if top.phase == "start":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == "-":
                        top.phase = "sign"
                        idx += 1
                    elif ch == "0":
                        top.phase = "zero"
                        top.digits += 1
                        idx += 1
                    elif ch in set("123456789"):
                        top.phase = "int"
                        top.digits += 1
                        idx += 1
                    else:
                        return False, stack, False
                elif top.phase == "sign":
                    if ch == "0":
                        top.phase = "zero"
                        top.digits += 1
                        idx += 1
                    elif ch in set("123456789"):
                        top.phase = "int"
                        top.digits += 1
                        idx += 1
                    else:
                        return False, stack, False
                elif top.phase in ("zero", "int", "frac", "exp_sign", "exp"):
                    if top.phase == "int" and ch in self.DIGITS:
                        top.digits += 1
                        idx += 1
                    elif top.kind == "number" and ch == "." and not top.has_dot and not top.has_exp and top.phase in ("zero", "int"):
                        top.has_dot = True
                        top.phase = "frac_start"
                        idx += 1
                    elif top.kind == "number" and ch in ("e", "E") and not top.has_exp and top.phase in ("zero", "int", "frac"):
                        top.has_exp = True
                        top.phase = "exp_sign"
                        idx += 1
                    elif top.phase == "frac" and ch in self.DIGITS:
                        idx += 1
                    elif top.phase == "exp_sign" and ch in ("+", "-"):
                        top.phase = "exp_start"
                        idx += 1
                    elif top.phase == "exp_sign" and ch in self.DIGITS:
                        top.phase = "exp"
                        top.exp_digits += 1
                        idx += 1
                    elif top.phase == "exp" and ch in self.DIGITS:
                        top.exp_digits += 1
                        idx += 1
                    elif ch in self.WHITESPACE or ch in (",", "]", "}"):
                        if top.phase in ("zero", "int", "frac", "exp"):
                            stack.pop()
                            if not stack:
                                completed_root = True
                            # do not consume delimiter
                        else:
                            return False, stack, False
                    else:
                        return False, stack, False
                elif top.phase == "frac_start":
                    if ch in self.DIGITS:
                        top.phase = "frac"
                        idx += 1
                    else:
                        return False, stack, False
                elif top.phase == "exp_start":
                    if ch in self.DIGITS:
                        top.phase = "exp"
                        top.exp_digits += 1
                        idx += 1
                    else:
                        return False, stack, False
            elif top.kind == "boolean":
                if top.phase == "start":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == "t":
                        top.literal_target = "true"
                        top.buffer = "t"
                        top.phase = "lit"
                        idx += 1
                    elif ch == "f":
                        top.literal_target = "false"
                        top.buffer = "f"
                        top.phase = "lit"
                        idx += 1
                    else:
                        return False, stack, False
                else:
                    nxt_pos = len(top.buffer)
                    if nxt_pos < len(top.literal_target) and ch == top.literal_target[nxt_pos]:
                        top.buffer += ch
                        idx += 1
                        if len(top.buffer) == len(top.literal_target):
                            stack.pop()
                            if not stack:
                                completed_root = True
                    else:
                        return False, stack, False
            elif top.kind == "null":
                if top.phase == "start":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == "n":
                        top.literal_target = "null"
                        top.buffer = "n"
                        top.phase = "lit"
                        idx += 1
                    else:
                        return False, stack, False
                else:
                    nxt_pos = len(top.buffer)
                    if nxt_pos < 4 and ch == top.literal_target[nxt_pos]:
                        top.buffer += ch
                        idx += 1
                        if len(top.buffer) == 4:
                            stack.pop()
                            if not stack:
                                completed_root = True
                    else:
                        return False, stack, False
            elif top.kind == "array":
                if top.phase == "start":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch != "[":
                        return False, stack, False
                    top.phase = "first_or_end"
                    idx += 1
                elif top.phase == "first_or_end":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == "]":
                        min_items = top.schema.get("minItems", 0)
                        if top.item_count < min_items:
                            return False, stack, False
                        stack.pop()
                        idx += 1
                        if not stack:
                            completed_root = True
                    else:
                        max_items = top.schema.get("maxItems")
                        if max_items is not None and top.item_count >= max_items:
                            return False, stack, False
                        top.item_count += 1
                        top.phase = "after_item"
                        item_schema = top.schema.get("items", {"type": "string"})
                        stack.append(self._make_frame(item_schema))
                elif top.phase == "after_item":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == ",":
                        max_items = top.schema.get("maxItems")
                        if max_items is not None and top.item_count >= max_items:
                            return False, stack, False
                        top.item_count += 1
                        item_schema = top.schema.get("items", {"type": "string"})
                        stack.append(self._make_frame(item_schema))
                        idx += 1
                    elif ch == "]":
                        min_items = top.schema.get("minItems", 0)
                        if top.item_count < min_items:
                            return False, stack, False
                        stack.pop()
                        idx += 1
                        if not stack:
                            completed_root = True
                    else:
                        return False, stack, False
            elif top.kind == "object":
                props = top.schema.get("properties", {})
                required = set(top.schema.get("required", []))
                addl = top.schema.get("additionalProperties", True)
                if top.phase == "start":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch != "{":
                        return False, stack, False
                    top.phase = "key_or_end"
                    idx += 1
                elif top.phase == "key_or_end":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == "}":
                        if not required.issubset(top.seen_keys):
                            return False, stack, False
                        stack.pop()
                        idx += 1
                        if not stack:
                            completed_root = True
                    elif ch == '"':
                        top.phase = "key_body"
                        top.buffer = ""
                        top.escaped = False
                        idx += 1
                    else:
                        return False, stack, False
                elif top.phase == "need_key":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == '"':
                        top.phase = "key_body"
                        top.buffer = ""
                        top.escaped = False
                        idx += 1
                    else:
                        return False, stack, False
                elif top.phase == "key_body":
                    if ch == '"':
                        key = top.buffer
                        if key in top.seen_keys:
                            return False, stack, False
                        if props and key not in props and addl is False:
                            return False, stack, False
                        top.current_key = key
                        top.seen_keys.add(key)
                        top.phase = "colon"
                        idx += 1
                    else:
                        if ord(ch) < 0x20 or ch == "\\":
                            return False, stack, False
                        candidate_key = top.buffer + ch
                        if props and addl is False:
                            if not any(k.startswith(candidate_key) and k not in top.seen_keys for k in props):
                                return False, stack, False
                        top.buffer = candidate_key
                        idx += 1
                elif top.phase == "colon":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch != ":":
                        return False, stack, False
                    top.phase = "after_val"
                    val_schema = props.get(top.current_key or "", {"type": "string"})
                    stack.append(self._make_frame(val_schema))
                    idx += 1
                elif top.phase == "after_val":
                    if ch in self.WHITESPACE:
                        idx += 1
                        continue
                    if ch == ",":
                        if props and addl is False and top.seen_keys.issuperset(props.keys()):
                            return False, stack, False
                        top.phase = "need_key"
                        idx += 1
                    elif ch == "}":
                        if not required.issubset(top.seen_keys):
                            return False, stack, False
                        stack.pop()
                        idx += 1
                        if not stack:
                            completed_root = True
                    else:
                        return False, stack, False

        # Handle top-level completed number/enum without trailing char
        if len(stack) == 1:
            t = stack[0]
            if t.kind in ("integer", "number") and t.phase in ("zero", "int", "frac", "exp"):
                completed_root = True
            elif t.kind == "enum" and t.enum_dfa is not None and t.enum_dfa.is_accepting(t.enum_state):
                completed_root = True
        if not stack:
            completed_root = True
        return True, stack, completed_root

    def accepts_prefix(self, prefix: str) -> bool:
        valid, _, _ = self._run_prefix(prefix)
        return valid

    def is_complete(self, text: str) -> bool:
        valid, _, complete = self._run_prefix(text)
        return valid and complete

    def allowed_next_chars(self, prefix: str, alphabet: Optional[str] = None) -> Set[str]:
        chars = alphabet if alphabet is not None else 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789{}[]":,.-+eE_ \n\t\\/'
        if not self.accepts_prefix(prefix):
            return set()
        return {ch for ch in chars if self.accepts_prefix(prefix + ch)}

    def mask_candidates(self, prefix: str, candidates: List[str]) -> List[str]:
        """Filters candidate token strings that preserve prefix validity."""
        if not self.accepts_prefix(prefix):
            return []
        return [tok for tok in candidates if self.accepts_prefix(prefix + tok)]
