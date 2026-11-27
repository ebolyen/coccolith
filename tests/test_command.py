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

    def test_invalid_token(self):
        with self.assertRaisesRegex(ValueError, r"^Invalid token: 'evil\?!'$"):
            command.compile("bad statement evil?! foo")

    def test_docker_template(self):
        cmd = command.compile("""
            docker run --??rm
                --**options
                --volume=*volumes
                --env=*environment
                $image
                python --version
        """)
        namespace = {
            "image": "python:3.12-slim",
            "volumes": ["/data/input:/input:ro", "/data/output:/output"],
            "environment": ["THREADS=8", "PYTHONUNBUFFERED=1"],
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
                "--env=THREADS=8",
                "--env=PYTHONUNBUFFERED=1",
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
