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


@dataclass(frozen=True)
class command:
    sequence: tuple["command.Token", ...]

    @classmethod
    def compile(cls, command):
        return cls(tuple(cls.Token.from_token(token) for token in shlex.split(command)))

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
        return frozenset(token.lookup for token in self.sequence if token.varname)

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

        _COMPILER = re.compile(r"""
            (?P<prefix>[^&*$?!]*)
            (?=[&*$?])
            (?P<operator>\*\*|[&*$])?
            (?P<predicate>\?[?!]?)?
            (?P<varname>\([^\s()]+\)|[a-zA-Z_]\w*)
            (?P<suffix>[^&*$?!]*)
            |
            (?P<literal>[^&*$?]*)
        """, re.VERBOSE)

        @classmethod
        def from_token(cls, token):
            match = command.Token._COMPILER.fullmatch(token)
            if match is None:
                raise ValueError(f"Invalid token: {token!r}")
            return cls(**match.groupdict(default=""))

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
                f"{self.prefix}{self.operator}{self.predicate}"
                f"{self.varname}{self.suffix}"
            )

        def __repr__(self):
            if not self.varname:
                return f"<Token {str(self)!r}>"

            fields = {
                "operator": self.operator,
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
            if not self.varname:
                return [self.literal]
            try:
                value = namespace[self.lookup]
            except KeyError as exc:
                raise ValueError(
                    f"Undefined variable {self.lookup!r} in token {str(self)!r}"
                ) from exc

            if not self.check_predicate(value):
                return []

            p, s, k = self.prefix, self.suffix, self.key
            match self.operator:
                case "":
                    return [p + k + s]
                case "$":
                    return [p + dereference(value) + s]
                case "*":
                    return [p + dereference(v) + s for v in value]
                case "&":
                    return [p + k, dereference(value) + s]
                case "**":
                    return [arg for key, val in value.items()
                            for arg in (p + key, dereference(val) + s)]
            raise ValueError(f"Invalid operator: {self.operator!r}")
