import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import ChainMap
from dataclasses import dataclass
from itertools import chain


__all__ = ["command"]


_QUOTED_OR_ESCAPED = re.compile(
    r"""
    \\.
    | '[^']*(?:'|\Z)
    | "(?:[^"\\]|\\.)*(?:"|\\?\Z)
    """,
    re.VERBOSE | re.DOTALL,
)


def _template_parts(template):
    """Yield (text, grouped) spans for shlex to tokenize."""
    if not isinstance(template, str) or "(" not in template:
        yield template, False
        return

    # Hide quoted or escaped syntax while preserving offsets into the template.
    masked = _QUOTED_OR_ESCAPED.sub(lambda span: "x" * len(span[0]), template)
    whitespace = " \t\r\n"
    start = depth = 0
    for parenthesis in re.finditer(r"[()]", masked):
        index = parenthesis.start()
        if parenthesis[0] == "(":
            if index == start or masked[index - 1] in whitespace:
                if depth:
                    raise ValueError("Nested map groups are not supported.")
                yield template[start:index], False
                start = index + 1
                depth = 1
            elif depth:
                depth += 1
        elif depth:
            depth -= 1
            if not depth:
                end = parenthesis.end()
                if end < len(template) and template[end] not in whitespace:
                    raise ValueError("A map group must end at an argument boundary.")
                yield template[start:index], True
                start = end

    if depth:
        raise ValueError("Unclosed map group.")
    yield template[start:], False


@dataclass(frozen=True)
class command:
    sequence: tuple["command.Token | command.Group", ...]

    @classmethod
    def compile(cls, command):
        sequence = []
        for text, grouped in _template_parts(command):
            tokens = tuple(cls.Token.from_token(word) for word in shlex.split(text))
            if grouped:
                sequence.append(cls.Group.from_tokens(tokens))
            else:
                sequence.extend(tokens)
        return cls(tuple(sequence))

    @classmethod
    def run(cls, command, *, namespace=None, dereference=str, friendly=True):
        """Bind and execute a template or a prepared command."""
        if namespace is None:
            frame = sys._getframe(1)
            namespace = ChainMap(frame.f_locals, frame.f_globals)
            del frame

        if isinstance(command, str):
            command = cls.compile(command)

        argv = command.argv(namespace, dereference)
        if not argv:
            raise ValueError("Empty command.")

        if friendly:
            program, *args = argv
            if shutil.which(program) is None:
                if shutil.which(program, mode=os.F_OK):
                    raise PermissionError(f"{program!r} is not executable.")
                raise FileNotFoundError(f"{program!r} could not be found.")
            print(f"Running {program!r} with arguments: {args!r}")

        return subprocess.run(argv, check=True, capture_output=True, text=True)

    @property
    def variables(self):
        variables = set()
        for token in self.sequence:
            if isinstance(token, self.Group):
                token = token.expansion
            if token.varname:
                variables.add(token.lookup)
        return frozenset(variables)

    def __iter__(self):
        return iter(self.sequence)

    def __len__(self):
        return len(self.sequence)

    def argv(self, namespace, dereference=str):
        return list(chain.from_iterable(
            token.bind(namespace, dereference) for token in self
        ))

    def shell(self, namespace, dereference=str):
        argv = self.argv(namespace, dereference)
        return shlex.join(argv)

    def __str__(self):
        return " ".join(map(str, self))

    def __repr__(self):
        return f"<command {str(self)!r}>"

    @dataclass(frozen=True)
    class Token:
        prefix: str
        operator: str
        predicate: str
        varname: str
        suffix: str
        literal: str
        delimiter: str = ""

        _COMPILER = re.compile(r"""
            (?P<prefix>[^&*$?!]*)
            (?=[&*$?])
            (?:(?P<operator>\*\*|[&*$])(?P<delimiter>[=:,/+]*))?
            (?P<predicate>\?[?!]?)?
            (?P<varname>\([^\s()]+\)|[a-zA-Z_]\w*)
            (?P<suffix>[^&*$?!]*)
            |
            (?P<literal>[^&*$?]*)
        """, re.VERBOSE)

        @classmethod
        def from_token(cls, token):
            match = cls._COMPILER.fullmatch(token)
            if match is None:
                raise ValueError(f"Invalid token: {token!r}")
            fields = match.groupdict(default="")
            rank = {"*": 1, "&": 1, "**": 2}.get(fields["operator"], 0)
            if len(fields["delimiter"]) > rank:
                raise ValueError(f"Too many delimiters in token {token!r}")
            return cls(**fields)

        @property
        def key(self):
            return self.varname.removeprefix("(").removesuffix(")")

        @property
        def lookup(self):
            return self.key.replace("-", "_")

        def __str__(self):
            if not self.varname:
                return self.literal
            return (
                f"{self.prefix}{self.operator}{self.delimiter}{self.predicate}"
                f"{self.varname}{self.suffix}"
            )

        def __repr__(self):
            if not self.varname:
                return f"<Token {str(self)!r}>"

            fields = {
                "operator": self.operator,
                "delimiter": self.delimiter,
                "lookup": self.lookup,
                "key": self.key if self.key != self.lookup else "",
                "prefix": self.prefix,
                "suffix": self.suffix,
                "predicate": self.predicate,
            }
            details = " ".join(f"{name}={value!r}"
                               for name, value in fields.items() if value)

            return f"<Token {str(self)!r} | {details}>"

        def check_predicate(self, value):
            match self.predicate:
                case "":
                    return True
                case "?":
                    return value is not None
                case "??":
                    return bool(value)
                case "?!":
                    return not bool(value)

            raise ValueError(f"Invalid predicate: {self.predicate!r}")

        def bind(self, namespace, dereference=str):
            return list(chain.from_iterable(self._bind_items(namespace, dereference)))

        def _bind_items(self, namespace, dereference):
            items = self._expand_items(namespace, dereference)
            delimiter = self.delimiter
            if delimiter and self.operator in ("&", "**"):
                pair_delimiter, delimiter = delimiter[0], delimiter[1:]
                items = ((pair_delimiter.join(item),) for item in items)

            if delimiter:
                arguments = list(chain.from_iterable(items))
                if arguments:
                    yield (delimiter.join(arguments),)
            else:
                yield from items

        def _expand_items(self, namespace, dereference):
            if not self.varname:
                yield (self.literal,)
                return
            try:
                value = namespace[self.lookup]
            except KeyError as exc:
                raise ValueError(
                    f"Undefined variable {self.lookup!r} in token {str(self)!r}"
                ) from exc

            if not self.check_predicate(value):
                return

            p, s, k = self.prefix, self.suffix, self.key
            match self.operator:
                case "":
                    yield (p + k + s,)
                case "$":
                    yield (p + dereference(value) + s,)
                case "*":
                    for item in value:
                        yield (p + dereference(item) + s,)
                case "&":
                    yield self._bind_pair(k, value, dereference)
                case "**":
                    for key, item in value.items():
                        yield self._bind_pair(key, item, dereference)
                case _:
                    raise ValueError(f"Invalid operator: {self.operator!r}")

        def _bind_pair(self, key, value, dereference):
            return (self.prefix + key, dereference(value) + self.suffix)

    @dataclass(frozen=True)
    class Group:
        prefix: tuple["command.Token", ...]
        expansion: "command.Token"
        suffix: tuple["command.Token", ...]

        @classmethod
        def from_tokens(cls, tokens):
            expansions = [index for index, token in enumerate(tokens) if token.varname]
            if len(expansions) != 1:
                raise ValueError("A map group must contain exactly one expansion.")
            index, = expansions
            return cls(
                tuple(tokens[:index]),
                tokens[index],
                tuple(tokens[index + 1:]),
            )

        def bind(self, namespace, dereference=str):
            prefix = tuple(token.literal for token in self.prefix)
            suffix = tuple(token.literal for token in self.suffix)
            return [
                arg
                for item in self.expansion._bind_items(namespace, dereference)
                for arg in (*prefix, *item, *suffix)
            ]

        def __str__(self):
            words = (
                *(shlex.quote(token.literal) for token in self.prefix),
                str(self.expansion),
                *(shlex.quote(token.literal) for token in self.suffix),
            )
            return f"({' '.join(words)})"
