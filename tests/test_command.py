import subprocess
import sys
import unittest

from coccolith import command


PYTHON = sys.executable
message = "module message"


class TestCommand(unittest.TestCase):
    def test_quoted_literal_arguments(self):
        cmd = command.compile("""
            program --with literal args 'multiple words'
        """)
        expected = ["program", "--with", "literal", "args", "multiple words"]

        self.assertEqual(
            [token.literal for token in cmd.sequence], expected
        )
        self.assertEqual(cmd.variables, frozenset())
        self.assertEqual(cmd.argv({}), expected)
        self.assertEqual(
            cmd.shell({}), "program --with literal args 'multiple words'"
        )

    def test_empty_literal_and_exclamation_mark(self):
        cmd = command.compile('program "" "hello!"')

        self.assertIsInstance(cmd.sequence[1], command.Token)
        self.assertEqual(repr(cmd.sequence[1]), "<Token ''>")
        self.assertEqual(cmd.variables, frozenset())
        self.assertEqual(cmd.argv({}), ["program", "", "hello!"])
        self.assertEqual(cmd.shell({}), "program '' 'hello!'")

    def test_scalar_expansion(self):
        cmd = command.compile("program $input $output")

        self.assertEqual(cmd.variables, {"input", "output"})
        self.assertEqual(
            cmd.argv({"input": "in", "output": "out"}), ["program", "in", "out"]
        )

    def test_scalar_expansion_with_prefix_and_suffix(self):
        cmd = command.compile("program ./$input/results.txt ./$output/")

        self.assertEqual(cmd.variables, {"input", "output"})
        self.assertEqual(
            cmd.argv({"input": "in", "output": "out"}),
            ["program", "./in/results.txt", "./out/"],
        )

    def test_named_binding(self):
        cmd = command.compile("program --&flag --message $msg")

        self.assertEqual(cmd.variables, {"flag", "msg"})
        self.assertEqual(
            cmd.argv({"flag": "foo", "msg": "send this message"}),
            ["program", "--flag", "foo", "--message", "send this message"],
        )

    def test_attached_scalar_and_named_binding(self):
        cmd = command.compile("program --threads=$threads --&threads")

        self.assertEqual(cmd.variables, {"threads"})
        self.assertEqual(
            cmd.argv({"threads": 8}), ["program", "--threads=8", "--threads", "8"]
        )

    def test_exists_predicate_on_named_and_scalar_expansions(self):
        cmd = command.compile("program --&?encrypt $?msg $?alt")

        self.assertEqual(cmd.variables, {"encrypt", "msg", "alt"})
        self.assertEqual(
            cmd.argv({"encrypt": None, "msg": "send this message", "alt": None}),
            ["program", "send this message"],
        )
        self.assertEqual(
            cmd.argv({"encrypt": "b64", "msg": None, "alt": "--help"}),
            ["program", "--encrypt", "b64", "--help"],
        )

    def test_parenthesized_hyphenated_name(self):
        cmd = command.compile("program --&?(annoying-flag) $?msg $?alt")

        binding = cmd.sequence[1]
        self.assertEqual(binding.key, "annoying-flag")
        self.assertEqual(binding.lookup, "annoying_flag")
        self.assertEqual(cmd.variables, {"annoying_flag", "msg", "alt"})
        self.assertEqual(
            cmd.argv({"annoying_flag": "yep", "msg": None, "alt": None}),
            ["program", "--annoying-flag", "yep"],
        )
        self.assertEqual(
            cmd.argv({"annoying_flag": None, "msg": "hello world", "alt": None}),
            ["program", "hello world"],
        )

    def test_falsy_predicate_on_flag(self):
        cmd = command.compile("program --no-?!keep")

        self.assertEqual(cmd.variables, {"keep"})
        self.assertEqual(cmd.argv({"keep": False}), ["program", "--no-keep"])
        self.assertEqual(cmd.argv({"keep": True}), ["program"])

    def test_mapping_expansion_with_prefix(self):
        cmd = command.compile("program --**(regular_flags)")
        namespace = {"regular_flags": {"foo": "a b c", "bar": "e f g"}}

        self.assertEqual(cmd.variables, {"regular_flags"})
        self.assertEqual(
            cmd.argv(namespace), ["program", "--foo", "a b c", "--bar", "e f g"]
        )
        self.assertEqual(
            cmd.shell(namespace), "program --foo 'a b c' --bar 'e f g'"
        )

    def test_mapping_expansion_with_punctuation_in_keys(self):
        cmd = command.compile("program **(odd_flags)")
        namespace = {"odd_flags": {"+a": 1, "$b": 2}}

        self.assertEqual(cmd.variables, {"odd_flags"})
        self.assertEqual(cmd.argv(namespace), ["program", "+a", "1", "$b", "2"])
        self.assertEqual(cmd.shell(namespace), "program +a 1 '$b' 2")

    def test_repeated_mapping_expansion(self):
        cmd = command.compile("""
            program
            --**(regular_flags)
            --**(regular_flags)
        """)
        namespace = {"regular_flags": {"foo": "a", "bar": "b"}}

        self.assertEqual(cmd.variables, {"regular_flags"})
        self.assertEqual(
            cmd.argv(namespace),
            ["program", "--foo", "a", "--bar", "b", "--foo", "a", "--bar", "b"],
        )

    def test_sequence_expansion(self):
        cmd = command.compile("program --example *args")
        namespace = {"args": ("a 1", "b 2", "c 3")}

        self.assertEqual(cmd.variables, {"args"})
        self.assertEqual(
            cmd.argv(namespace), ["program", "--example", "a 1", "b 2", "c 3"]
        )
        self.assertEqual(
            cmd.shell(namespace), "program --example 'a 1' 'b 2' 'c 3'"
        )

    def test_sequence_expansion_rejects_a_single_string(self):
        cmd = command.compile("program *args")

        for value in ("--verbose", ""):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    TypeError, r"Sequence expansion '\*args' received a string"
                ):
                    cmd.argv({"args": value})
                self.assertEqual(cmd.argv({"args": [value]}), ["program", value])

    def test_map_group_repeats_the_flag_for_each_value(self):
        cmd = command.compile("program (--foo *args)")

        self.assertEqual(cmd.variables, {"args"})
        self.assertEqual(
            cmd.argv({"args": [1, 2, 3]}),
            ["program", "--foo", "1", "--foo", "2", "--foo", "3"],
        )
        self.assertEqual(cmd.argv({"args": []}), ["program"])

    def test_map_group_with_parenthesized_name_and_suffix(self):
        cmd = command.compile("program (--include *(my-lookup).txt --end)")

        group = cmd.sequence[1]
        self.assertEqual(group.prefix, (command.Token.from_token("--include"),))
        self.assertEqual(group.suffix, (command.Token.from_token("--end"),))
        self.assertEqual(cmd.variables, {"my_lookup"})
        self.assertEqual(str(cmd), "program (--include *(my-lookup).txt --end)")
        self.assertEqual(
            cmd.argv({"my_lookup": ["sample one", "sample two"]}),
            [
                "program", "--include", "sample one.txt", "--end",
                "--include", "sample two.txt", "--end",
            ],
        )

    def test_map_group_respects_quotes_and_escapes(self):
        cmd = command.compile(
            r"program '(hello world)' \(literal\) escaped\ (space) "
            r"""'hello $name' (--foo *args "end \")\"")"""
        )

        self.assertEqual(
            cmd.argv({"name": "Alice", "args": ["one value"]}),
            ["program", "(hello world)", "(literal)", "escaped (space)", "hello Alice",
             "--foo", "one value", 'end ")"'],
        )

    def test_map_group_predicate_governs_the_whole_group(self):
        cmd = command.compile("program (-o $?output) (--??quiet --no-warnings)")

        self.assertEqual(cmd.variables, {"output", "quiet"})
        self.assertEqual(cmd.argv({"output": None, "quiet": False}), ["program"])
        self.assertEqual(
            cmd.argv({"output": "", "quiet": True}),
            ["program", "-o", "", "--quiet", "--no-warnings"],
        )

    def test_named_expansion_delimiters(self):
        for delimiter in "=:,/+":
            with self.subTest(delimiter=delimiter):
                cmd = command.compile(
                    f"program --&{delimiter}?(file-name).txt **{delimiter}options"
                )
                self.assertEqual(
                    cmd.argv({"file_name": "in file", "options": {"a": 1, "b": 2}}),
                    ["program", f"--file-name{delimiter}in file.txt",
                     f"a{delimiter}1", f"b{delimiter}2"],
                )
                self.assertEqual(
                    cmd.argv({"file_name": None, "options": {}}), ["program"]
                )

    def test_sequence_delimiter_joins_values_after_affixes(self):
        cmd = command.compile("program (--search-path ./*:?dirs.txt)")

        self.assertEqual(
            cmd.argv({"dirs": iter(["src", "test fixtures"])}),
            ["program", "--search-path", "./src.txt:./test fixtures.txt"],
        )
        self.assertEqual(cmd.argv({"dirs": None}), ["program"])

    def test_delimiter_distinguishes_empty_items_from_no_items(self):
        cmd = command.compile("program (--values *,values --end)")

        self.assertEqual(cmd.argv({"values": []}), ["program"])
        self.assertEqual(cmd.argv({"values": [""]}), ["program", "--values", "", "--end"])
        self.assertEqual(cmd.argv({"values": ["", ""]}), ["program", "--values", ",", "--end"])

    def test_mapping_delimiters_join_pairs_then_entries(self):
        cmd = command.compile("program (--set opt-**=,?config.txt --end)")

        self.assertEqual(cmd.variables, {"config"})
        self.assertEqual(str(cmd), "program (--set opt-**=,?config.txt --end)")
        self.assertEqual(
            cmd.argv({"config": {"a": 1, "b": "two words"}}),
            ["program", "--set", "opt-a=1.txt,opt-b=two words.txt", "--end"],
        )
        for config in (None, {}):
            with self.subTest(config=config):
                self.assertEqual(cmd.argv({"config": config}), ["program"])

    def test_group_wraps_a_singular_binding_once(self):
        cmd = command.compile("program (--set &foo) (--set &=foo)")

        self.assertEqual(
            cmd.argv({"foo": 8}), ["program", "--set", "foo", "8", "--set", "foo=8"]
        )

    def test_delimiters_cannot_exceed_operator_rank(self):
        for token in ("$=value", "*,=values", "--&=,value", "**=,+options"):
            with self.subTest(token=token):
                with self.assertRaisesRegex(ValueError, "Too many delimiters"):
                    command.compile(f"program {token}")

    def test_map_group_with_joined_mapping(self):
        cmd = command.compile("git (-c **=?config) status")

        self.assertEqual(
            cmd.argv({"config": {"core.editor": "code --wait", "color.ui": "always"}}),
            ["git", "-c", "core.editor=code --wait", "-c", "color.ui=always", "status"],
        )
        for config in (None, {}):
            with self.subTest(config=config):
                self.assertEqual(cmd.argv({"config": config}), ["git", "status"])

    def test_map_group_with_separate_mapping_pairs(self):
        cmd = command.compile("program (--prefix **pairs --suffix)")

        self.assertEqual(
            cmd.argv({"pairs": {"a": 1, "b": 2}}),
            ["program", "--prefix", "a", "1", "--suffix",
             "--prefix", "b", "2", "--suffix"],
        )

    def test_group_alternatives_emit_the_first_complete_result(self):
        template = (
            "program (--include *?paths):(--manifest $?manifest):(--manifest default.tsv)"
        )
        cmd = command.compile(template)

        self.assertEqual(cmd.variables, {"paths", "manifest"})
        self.assertEqual(str(cmd), template)
        self.assertEqual(
            cmd.argv({"paths": ["part one", "part two"], "manifest": None}),
            ["program", "--include", "part one", "--include", "part two"],
        )
        self.assertEqual(
            cmd.argv({"paths": [], "manifest": "files.tsv"}),
            ["program", "--manifest", "files.tsv"],
        )
        self.assertEqual(
            cmd.argv({"paths": None, "manifest": None}),
            ["program", "--manifest", "default.tsv"],
        )

    def test_group_alternatives_count_an_empty_string_as_an_argument(self):
        cmd = command.compile("program ($?first):($?second)")
        values = []

        def dereference(value):
            values.append(value)
            return str(value)

        self.assertEqual(
            cmd.argv({"first": "", "second": "unused"}, dereference), ["program", ""]
        )
        self.assertEqual(values, [""])
        self.assertEqual(cmd.argv({"first": None, "second": None}), ["program"])

    def test_group_alternatives_require_all_variables_before_binding(self):
        cmd = command.compile("program $header ($?first):($?second):(default)")

        def dereference(value):
            self.fail(f"Dereferenced {value!r} before resolving the namespace")

        for first in ("would win", None):
            with self.subTest(first=first):
                with self.assertRaisesRegex(ValueError, "Undefined variable 'second'"):
                    cmd.argv({"header": "label", "first": first}, dereference)

    def test_argv_resolves_each_referenced_name_once(self):
        cmd = command.compile("program $first ($?first):($?second)")
        events = []

        class Namespace(dict):
            def __getitem__(self, name):
                events.append(("lookup", name))
                return super().__getitem__(name)

            def __missing__(self, name):
                if name == "second":
                    return None
                raise KeyError(name)

        def dereference(value):
            events.append(("dereference", value))
            return str(value)

        self.assertEqual(
            cmd.argv(Namespace(first="value"), dereference), ["program", "value", "value"]
        )
        self.assertEqual(
            events,
            [("lookup", "first"), ("lookup", "second"),
             ("dereference", "value"), ("dereference", "value")],
        )

    def test_group_alternatives_respect_join_delimiters_and_literal_colons(self):
        cmd = command.compile(
            "program (--path *:?dirs):(--path 'fallback:src') : ('literal ):( text')"
        )

        self.assertEqual(cmd.variables, {"dirs"})
        self.assertEqual(
            cmd.argv({"dirs": ["src", "tests"]}),
            ["program", "--path", "src:tests", ":", "literal ):( text"],
        )
        self.assertEqual(
            cmd.argv({"dirs": []}),
            ["program", "--path", "fallback:src", ":", "literal ):( text"],
        )

    def test_invalid_map_groups(self):
        for template, message in [
            ("program ()", "at least one token"),
            ("program ($one *many)", "at most one expansion"),
            ("program ((--foo *args))", "Nested map groups"),
            ("program (--foo *args", "Unclosed map group"),
            ("program (--foo *args).txt", "argument boundary"),
        ]:
            with self.subTest(template=template):
                with self.assertRaisesRegex(ValueError, message):
                    command.compile(template)

    def test_invalid_group_alternatives(self):
        for template, message in [
            ("program (default):($value)", "Only the final alternative"),
            ("program ($?value):(default):($other)", "Only the final alternative"),
            ("program (-o $output):(--skip-output)", "Only the final alternative"),
            ("program (--&output):(default)", "Only the final alternative"),
            ("program ($?value):(--&=output):(default)", "Only the final alternative"),
            ("program ($value):()", "at least one token"),
            ("program ($value):($one $two)", "at most one expansion"),
            ("program ($value): ($other)", "argument boundary"),
            ("program ($value):($other", "Unclosed map group"),
        ]:
            with self.subTest(template=template):
                with self.assertRaisesRegex(ValueError, message):
                    command.compile(template)

    def test_group_alternatives_allow_unconditional_plural_expansions(self):
        cmd = command.compile("program (*args):(**=,options):(--&=threads)")

        self.assertEqual(
            cmd.argv({"args": ["provided"], "options": {}, "threads": 8}),
            ["program", "provided"],
        )
        self.assertEqual(
            cmd.argv({"args": [], "options": {"mode": "dev", "verbose": 1}, "threads": 8}),
            ["program", "mode=dev,verbose=1"],
        )
        self.assertEqual(
            cmd.argv({"args": [], "options": {}, "threads": 8}),
            ["program", "--threads=8"],
        )

    def test_invalid_token(self):
        with self.assertRaisesRegex(ValueError, r"^Invalid token: 'evil\?!'$"):
            command.compile("bad statement evil?! foo")

    def test_docker_template(self):
        cmd = command.compile("""
            docker run --??rm
                --**options
                --volume=*volumes
                (--env **=environment)
                $image
                python --version
        """)
        namespace = {
            "image": "python:3.12-slim",
            "volumes": ["/data/input:/input:ro", "/data/output:/output"],
            "environment": {"THREADS": 8, "PYTHONUNBUFFERED": 1},
            "options": {"name": "analysis", "workdir": "/output"},
            "rm": True,
        }

        self.assertEqual(cmd.variables, frozenset(namespace))
        self.assertEqual(
            cmd.argv(namespace),
            [
                "docker",
                "run",
                "--rm",
                "--name",
                "analysis",
                "--workdir",
                "/output",
                "--volume=/data/input:/input:ro",
                "--volume=/data/output:/output",
                "--env",
                "THREADS=8",
                "--env",
                "PYTHONUNBUFFERED=1",
                "python:3.12-slim",
                "python",
                "--version",
            ],
        )

    def test_run_uses_caller_locals_and_globals(self):
        message = "local message with spaces"

        result = command.run(
            '$PYTHON -c "import sys; print(sys.argv[1])" $message', friendly=False
        )

        self.assertIsInstance(result, subprocess.CompletedProcess)
        self.assertEqual(result.args[0], PYTHON)
        self.assertEqual(result.stdout, f"{message}\n")

    def test_run_binds_prepared_command_with_explicit_namespace(self):
        cmd = command.compile(
            '$python -c "import sys; print(sys.argv[1], file=sys.stderr)" $message'
        )

        def dereference(value):
            return f"number {value}" if isinstance(value, int) else str(value)

        result = command.run(
            cmd,
            namespace={"python": PYTHON, "message": 3},
            dereference=dereference,
            friendly=False,
        )

        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "number 3\n")

    def test_run_rejects_empty_command(self):
        with self.assertRaisesRegex(ValueError, r"^Empty command\.$"):
            command.run(" ", namespace={}, friendly=False)

    def test_run_checks_exit_status(self):
        with self.assertRaises(subprocess.CalledProcessError) as error:
            command.run('$PYTHON -c "raise SystemExit(3)"', friendly=False)

        self.assertEqual(error.exception.returncode, 3)
