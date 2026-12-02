# Coccolith: it's not even really a shell

`coccolith` is a very simple templating language for argument vectors (`argv`).

Python makes manipulating complex data structures easy and convenient, but the price of this convenience comes due when we call `subprocess.run`: lists, dictionaries, optional values and boolean flags all need to be translated into command-line arguments.

We could use a templating language like Jinja2, Cheetah, or even `str.format`, but these produce strings rather than argument vectors. Most command-line arguments follow a small number of predictable structural patterns, suggesting that a concise and readable shorthand should exist.

`coccolith` provides one such shorthand. It takes advantage of the lexical conventions of a shell and the structural conventions of Python.


## Example
<table>
<tr>
<th colspan="2">Structured arguments in Python</th>
</tr>
<tr>

<td colspan="2">

```python
from coccolith import command

image = "python:3.12-slim"
platform = "linux/amd64"
volumes = [
    "/data/input:/input:ro",
    "/data/output:/output",
]
environment = [
    "THREADS=8",
    "PYTHONUNBUFFERED=1",
]
opts = {
    "name": "analysis",
    "workdir": "/output",
}
rm = True
```

</td>
</tr>

<tr>
<th>coccolith</th>
<th>Python list</th>
</tr>
<tr>
<td>

```python
argv = command.compile("""
docker run
    --??rm
    --**opts
    --volume=*volumes
    --env=*environment
    --&platform
    $image
    python --version
""").argv(locals())
```

</td>
<td>

```python
argv = [
    "docker", "run",
    *(["--rm"] if rm else []),
    *(a for k, v in opts.items() for a in (f"--{k}", v)),
    *(f"--volume={v}" for v in volumes),
    *(f"--env={e}" for e in environment),
    '--platform', platform,
    image,
    "python", "--version",
]
```

</td>
</tr>

<tr>
<th colspan="2">Expected argv</th>
</tr>
<tr>
<td colspan="2">


```python
[
    'docker', 'run',
    '--rm',
    '--name', 'analysis', '--workdir', '/output',
    '--volume=/data/input:/input:ro', '--volume=/data/output:/output',
    '--env=THREADS=8', '--env=PYTHONUNBUFFERED=1',
    '--platform', 'linux/amd64',
    'python:3.12-slim', 
    'python', '--version'
]
 ```

 </td>
</tr>
</table>

# How it works

The goal is to generate a list of Python strings from a template. So we allow each token (which should look roughly like a command line option or argument) to emit zero or more strings in the final list. We call this step "expansion" and each expansion is handled by an operator taking the form of a shell-character you would have to escape anyway: `$`, `&`, `*`, `**` (with predicates: `?` and `!`).

From this we can state that we intend to "expand" the token from our namespace and "map" any prefixes and suffixes across the expansion. That is to say, string concatenation maps over as many entries as are connected.

The steps are:
1. Separate logical tokens by whitespace, respecting shell-style quoting and escaping.
   (There is an exception to permit [map groups](#map-groups).)
2. Interpret each token as either a literal argument or an expansion of the form:

   ```
   <prefix><operator [delimiters]><predicate><varname><suffix>
   ```

   The prefix, operator, delimiters, predicate and suffix are optional.
   An expansion must contain an operator or a predicate. The operator
   determines how many [delimiters](#delimiters) it accepts.

3. Resolve the variable from the Python namespace, evaluate the predicate and expand the value according to the operator.

   - For positional expansions, the prefix and suffix are applied to each value.
   - For named expansions, the prefix is applied to the key and the suffix to the value.
   - For name-only expansions, the prefix and suffix are applied to the name.

That's the full mental model you will need.

We find that there are some useful prefixes, including, but not limited to:
-  `--`
-  `./`
-  `--param=`

As well as suffixes (with similar terms and conditions):
- `/`
- `.txt`
- `/Untitled(1)_final.zip`.


## Operators

There are only 4 operators in `coccolith`:

|                | **Singular** | **Plural** |
|----------------|--------------|------------|
| **Positional** | `$`          | `*`        |
| **Named**      | `&`          | `**`       |

### `$` — Inline

Produce a single argument from a Python value.

```python
input = "my_dir"
output = "backup"

command.compile("rsync $input/ $output/").argv(locals())
# ['rsync', 'my_dir/', 'backup/']
```

### `&` — Named

Produce two arguments, one for the name and one for the value.

```python
input = "my complicated data"

command.compile("process --&input").argv(locals())
# ['process', '--input', 'my complicated data']
```

### `*` — Sequence

Produce one argument for each element of an iterable.
Passing a string directly to `*` raises `TypeError`. For a single string
argument, use `$` or pass a one-item list.

```python
args = ["file1.txt", "file2.txt", "directory1/"]

command.compile("git add *args").argv(locals())
# ['git', 'add', 'file1.txt', 'file2.txt', 'directory1/']
```

### `**` — Mapping

Produce a name-value pair for each item in a mapping.

```python
kwargs = {
    "threads": 2,
    "input": "a.txt",
    "output": "result.bin",
    "include": "./lib",
}

command.compile("fancy-tool --**kwargs").argv(locals())
# ['fancy-tool', '--threads', '2', '--input', 'a.txt',
#  '--output', 'result.bin', '--include', './lib']
```

### Delimiters

Place delimiters from `=`, `:`, `,`, `/`, and `+` immediately after the
operator and before the predicate, as in `--&=?threads`. Each delimiter
joins the innermost part of the expansion after applying the prefix and
suffix.

| Operator | Maximum delimiters | What they join |
|---|---|---|
| `$` | 0 | |
| `*` | 1 | All values into one argument |
| `&` | 1 | The name and value into one argument |
| `**` | 2 | The first joins each pair. The second joins the resulting arguments. |

```python
threads = 8
images = {"worker": "latest", "helper": "stable"}

command.compile("program --&=threads --image=**:images").argv(locals())
# ['program', '--threads=8', '--image=worker:latest', '--image=helper:stable']
```

```python
dirs = ["src", "tests"]
config = {"a": 1, "b": 2}

command.compile("program (--search-path ./*:dirs) (--set **=,config)").argv(locals())
# ['program', '--search-path', './src:./tests', '--set', 'a=1,b=2']
```

Joining an empty collection emits zero arguments. A collection containing
one empty string joins to one empty argument.


## Predicates

Predicates conditionally permit expansion based on the value of a variable.
If the predicate is not satisfied, the token produces no arguments.

| Predicate | Condition           | Meaning |
|-----------|---------------------|---------|
| `?`       | `value is not None` | Exists  |
| `??`      | `bool(value)`       | Truthy  |
| `?!`      | `not bool(value)`   | Falsy   |

Predicates can be combined with any expansion operator:

- `--&?threads`: provide `--threads <val>`  if `threads` is not `None`.
- `$??message`: provide the message if it is nonempty.
- `*?files`: expand a collection of files if it is not `None`.
- `--**?options`: expand a mapping if it is not `None`.

When used without an expansion operator, predicates produce the variable
name itself, with any prefix and suffix applied. This is particularly
useful for boolean flags.

```python
verbose = True
keep = False
threads = None

command.compile("""
    program --??verbose --no-?!keep --&?threads
""").argv(locals())

# ['program', '--verbose', '--no-keep']
```
whereas
```python
verbose = False
keep = True
threads = 0

command.compile("""
    program --??verbose --no-?!keep --&?threads
""").argv(locals())

# ['program', '--threads', '0']
```


Values such as `0`, `False`, and `""` are preserved by
`?` but omitted by `??`.



### Big Table
| Expansion | Unconditional | Exists  | Truthy | Falsy  |
|-----------|---------------|---------|--------|--------|
| String    | `<literal>`   | `?`     | `??`   | `?!`   |
| Scalar    | `$`           | `$?`    | `$??`  | `$?!`  |
| Named     | `&`           | `&?`    | `&??`  | `&?!`  |
| Sequence  | `*`           | `*?`    | `*??`  | `*?!`  |
| Mapping   | `**`          | `**?`   | `**??` | `**?!` |

## Variable names

Variable names are read greedily until a non-identifier character
is encountered. For example, `$sample.txt` resolves `sample`,
whereas `$sample_sorted.txt` resolves `sample_sorted`.

Parentheses can be used to explicitly delimit a variable name:

```python
sample = "sample01"

command.compile("process $(sample)_sorted.bam").argv(locals())
# ['process', 'sample01_sorted.bam']
```

Parenthesized names also allow hyphens. These are converted to
underscores for namespace lookup, while the original name is
preserved in the resulting argument.

```python
minimum_hit_groups = 3
use_names = True

command.compile("""
    kraken2 --&(minimum-hit-groups) --??(use-names)
""").argv(locals())

# ['kraken2', '--minimum-hit-groups', '3', '--use-names']
```

This is particularly useful for bridging Python's `snake_case`
and the `kebab-case` convention used by many command-line tools.


## Map groups

Wrap one or more tokens in parentheses to bind them as a group. A group
may contain one expansion. The surrounding literal tokens form the group's
prefix and suffix, which add whole arguments around each expansion result.
A literal-only group emits its arguments once.
Groups wrap the results after any delimiter joins. With `*` or `**`, the
group normally emits its arguments once per item, in order. A join that
reduces the entire collection to one argument makes the group emit once.
With a singular expansion, the group emits once when the predicate passes.

| Template | Arguments with `foo = [1, 2, 3]` | `foo = []`
|---|---|---|
| `--foo *foo` | `["--foo", "1", "2", "3"]` | `["--foo"]`
| `--??foo *foo` | `["--foo", "1", "2", "3"]` | `[]`
| `--foo=*foo` | `["--foo=1", "--foo=2", "--foo=3"]` | `[]`
| `(--foo *foo)` | `["--foo", "1", "--foo", "2", "--foo", "3"]` | `[]`

While in many cases these can be synonymous to a modern command line parser, there are many command line parsers in the world so the distinction occasionally matters a great deal.

A failed predicate or an empty collection emits zero arguments for the
whole group.

For example, `(-o $?output)` emits both `-o` and the output
path when `output` has a value. In `(--include *(sample-paths).txt)`,
the inner parentheses delimit the variable name and `.txt` applies to
each value.

### Group alternatives

Join groups with `:` to try them in order. Place the colon directly
between the closing and opening parentheses, as in `(...):(...)`.
The first group to emit at least one argument supplies the whole result.
If every group falls through, the chain emits zero arguments.

```python
output_command = command.compile("program (-o $?output):(--skip-output)")

output_command.argv({"output": "results.tsv"})
# ['program', '-o', 'results.tsv']

output_command.argv({"output": None})
# ['program', '--skip-output']
```

Every group must contain at least one token. Each branch before the last
must be able to emit zero arguments. Literal-only groups and `$` or `&`
expansions without a predicate always emit arguments on successful
binding, so they can only appear as the final alternative.

Coccolith compiles every branch up front and resolves every referenced
variable before binding, including names in later branches. During
binding, only branches reached evaluate predicates, dereference values,
or expand collections.

## Escape hatch

If needed `*args` can always be used to interpolate an arbitrary raw argument vector without templating prefixes and suffixes (but you may as well skip the template entirely as it no longer communicates useful structure).

```python
args = ['--foo', '1', '1$1', 'replace=', 'x+1']
command.compile("""
    odd-program *args
""").argv(locals())

# ['odd-program', '--foo', '1', '1$1', 'replace=', 'x+1']
```




## Prepared commands

Commands can be compiled independently of their execution.
A compiled command contains the structure of the template,
but does not hold any of its values.

```python
from coccolith import command

cmd = command.compile("""
    samtools sort -@ $threads
    -o $output.bam $input.bam
""")
```

The same command can be resolved repeatedly against different
namespaces, without recompiling the template.

```python
namespace = {
    "threads": 8,
    "input": "sample",
    "output": "sample.sorted",
}

cmd.argv(namespace)
# ['samtools', 'sort', '-@', '8',
#  '-o', 'sample.sorted.bam', 'sample.bam']
```

A compiled command exposes its parsed `command.Token`, `command.Group`,
and `command.Alternatives` objects through `cmd.sequence`. The
`cmd.variables` property includes every referenced name, including
those in every branch of an alternative chain.

```python
cmd.variables
# frozenset({'threads', 'input', 'output'})
```

For debugging, logging, or manually executing a command in
a POSIX shell, a shell-compatible representation is available:

```python
cmd.shell(namespace)
# 'samtools sort -@ 8 -o sample.sorted.bam sample.bam'
```

`argv()` and `shell()` do not execute the command.


## Running commands

`command.run()` accepts a template or a prepared command and executes
the resulting argument list with `subprocess.run()`. It returns a
`subprocess.CompletedProcess` with standard output and standard error
captured as text. A nonzero exit status raises `subprocess.CalledProcessError`.

By default, `command.run()` resolves variables from the caller's
local and global namespaces, with local variables taking precedence.

```python
threads = 8

def sort_sample(input, output):
    return command.run("""
        samtools sort -@ $threads -o $output $input
    """)
```

You can also supply the namespace explicitly. Pass `friendly=False` to
skip the executable check and the message that prints the arguments.

```python
import sys

result = command.run(
    '$python -c "print(2 + 2)"',
    namespace={"python": sys.executable},
    friendly=False,
)
print(result.stdout, end="")
# 4
```

Every referenced variable must resolve in the namespace, even when a
predicate is used. An optional variable can be explicitly assigned `None`.

For full control over subprocess options, pass `cmd.argv(namespace)`
directly to `subprocess.run()`.


## Dereferencing

By default, values are converted into arguments using `str()`.
For many Python objects, this is all that is needed.

Sometimes an object represents something that has a more useful
command-line representation than its string representation.
A custom dereference function can be supplied for such cases.

```python
from dataclasses import dataclass
from pathlib import Path

@dataclass
class CustomFile:
    path: Path
    checksum: str

def dereference(value):
    if isinstance(value, CustomFile):
        return str(value.path)
    return str(value)
```

```python
reference = CustomFile(
    path=Path("reference.fasta"),
    checksum="...",
)

command.compile("samtools faidx $reference").argv(
    {"reference": reference},
    dereference=dereference,
)

# ['samtools', 'faidx', 'reference.fasta']
```

Dereferencing is applied to individual values after predicate
evaluation and collection unpacking, but before prefix and suffix
composition.

The dereference function will not receive any contextual information. Its API should match `str()`.

## Limitations

`coccolith` is a templating language for argument vectors,
not a shell or a general-purpose programming language.

It does not provide:

- Pipes or redirection.
- Globbing, environment, or home directory expansion.
- Arbitrary expressions
- General-purpose loops or control flow within templates.
- Recursive expansion.
- Multiple expansions within a single token or map group.

Shell-style quoting and escaping are used for tokenization only.
Quoting does not suppress `coccolith` expansion.

Values supplied through a namespace are never parsed again.
This means that whitespace, quotes and reserved characters
can safely be supplied as ordinary Python values.

```python
command.compile("grep -E $pattern $file").argv(
    {"pattern": "foo|bar$", "file": "example.txt"}
)
```

Where more complicated argument construction is required,
Python itself is generally the most convenient solution.

And, of course, `subprocess.run()` via a custom list can always be used.
