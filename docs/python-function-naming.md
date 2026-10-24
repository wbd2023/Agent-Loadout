# Naming Python Functions

A useful function name lets a reader predict the result, refusal mode, and side effects at the call
site. Use descriptive `lower_case_with_underscores`. [PEP 8] says public names should reflect usage
rather than implementation, and [Google's Python style guide] recommends descriptive names without
ambiguous abbreviations. Neither requires every function to start with a verb. Project consistency
matters more than a grammatical rule.

These are review heuristics for Python code in this rewrite, not a new linter or a demand to rename
working interfaces. Use the terms in the [domain glossary] instead of inventing synonyms for
Provider, Source, Library, or Loadout.

## Choose a name from the contract

First ask what the function accepts, returns, refuses, and changes. Then choose the smallest name
that makes those facts apparent at a call site:

- `parse_*` interprets external input into a validated domain value, possibly returning
  `LoadoutError`. For example, `parse_desired(data)` checks an entire human-owned document.
- `decode_*` handles a representation rather than domain policy. `decode_json(data)` checks JSON
  syntax and values; it does not decide whether a Provider or Loadout is valid.
- `check_*` validates without normalising or constructing a replacement value. Record validators
  return the original value or an error value; internal filesystem checks may raise an exception and
  return `None`. `_check_name` validates a clean name rather than looking one up. Return annotations
  and docstrings make the refusal mode visible.
- `normalise_*` transforms an accepted representation without I/O. Do not use it for a function
  that only checks a value, or add a separate function when normalisation belongs to parsing.
- `encode_*` produces bytes or text from a value. If exact canonical bytes matter, state that
  guarantee in the interface and docstring. `encode_desired(policy) -> bytes` returns canonical
  schema-v1 JSON; its byte format is part of the identity contract.
- `read_*` or `load_*` signals I/O. Distinguish loading a file from parsing bytes already read.
  `open_*` signals resource acquisition; `with open_directory_root(root)` holds and closes a pinned
  descriptor. `write_*` and `apply_*` should likewise signal mutation.
- `is_*` and `has_*` should answer a boolean question, not return a parsed object or an error value.

A noun is also appropriate when the call asks for a pure derived value or constructs a value.
`desired_id(policy)` returns an identity; `Address.render()` produces a diagnostic path.
A fixture such as `desired_record()` builds a value; `write_skill_tree(parent)` mutates files.
Do not invent an awkward verb just to satisfy a verb-first rule. Factories such as
`_record_error(path, message)` name the value produced.

## Read the call, not just the definition

`parse_desired(raw_document)` signals validation of external input,
`encode_desired(policy)` produces canonical bytes, and `desired_id(policy)` derives an identity.
These are different contracts even though none performs file I/O. Their return annotations tell the
caller whether to expect bytes, an ID, or a possible `LoadoutError`.

Assess a name in its module, receiver and call-site context. Avoid repeating context already
supplied there. Prefer direct imports for frequent, unambiguous types; qualify names where that
resolves a real collision. Retain units and domain distinctions rather than shortening them to fit.

A helper that mutates supplied state should make that effect clear at its call site. Prefer a
purpose-based operation name to a list of internal steps. Keep ownership and ordering constraints
beside the implementation rather than making them naming rules.

When a name is weak, inspect its callers, return type, errors, and established owner before
renaming it. Migrate every caller, test, and document together; do not retain a second alias solely
for spelling. Avoid helpers whose only purpose is to shorten or reformat a call. Consistency means
similar responsibilities share vocabulary, not that every function has the same grammatical shape.

Name values by their actual roles. A retained markdown prefix may contain frontmatter and body text;
it is neither extracted frontmatter nor a declared name. An `Address` identifies a diagnostic record
location, not a filesystem path. A `hasher` accumulates bytes; its `digest()` returns digest bytes.
Distinguish `pinned_fd` from `readable_fd`, and make byte and character units explicit.
Keep short locals when their scope already makes their role clear.

Use `draft` and `drafts` for private mutable policy construction, rather than naming temporary
objects as finished Source policies.

## Parameter roles

Keep the main input positional and label rules or metadata when position alone obscures their role:

- `file_node_digest(content_sha256, mode=mode)` and `directory_node_digest(children, mode=mode)`
  take data first and require permissions by keyword.
- `_check_hex(value, address, width=width)` pairs the value with its diagnostic address; width is
  keyword-only.
- `_check_fields(value, address, spec=spec)` labels the structural specification rather than relying
  on argument position.

Do not reorder natural parent/child pairs such as `(parent_fd, name)`, or namespace/payload pairs
such as `(domain, payload)`, merely to apply one pattern everywhere.

## Declaration order

Keep value types in dependency and domain order. In operation modules, put cohesive public
operations first, after constants and types required by evaluated annotations. Follow them with
private helpers grouped by the actual setup, traversal, streaming and validation phases; keep
shared leaf checks and refusal factories near the end. Do not sort declarations alphabetically or
force a strict dependency order through recursive helpers.

Move complete decorated declarations without changing field order, closures, resource scopes or
validation order. Keep test fixtures before their test classes, and group test methods by behaviour
rather than the order in which regressions were added. Keep scenario-local helpers inside their
owning tests.

## Local flow

Use keyword class patterns when they make a variant's small payload clear, such as
`GitSelection(revision=revision)` or `Archived(reason=reason)`. Keep the owner reference when
mutating its entries; do not bind every field merely to imitate another language.

Blank lines separate validation, accepted-value continuation and encoding phases. Keep each
validation beside its refusal. A blank line before a successful return, insertion or publication can
make the normal path distinct from an early refusal, including after a completed entry is inserted.
Separate path/hash, state/former-name, and selection/state work where those transitions matter;
keep trivial wrappers and small loop bodies compact, and avoid decorative alignment.
Use one blank line between cases in matches with substantial branch bodies; keep tiny dispatches
compact.

Put comments about a single statement inline, separated from the code by two spaces.
Keep comments about a block or phase above that group, separated from the preceding phase.
Respect the configured line length without dropping the reason for a comment. Leave tool directives
in their required positions.

## Error wording

The message-owning modules keep fixed wording in private constants, grouped by responsibility.
Names describe refusal reasons, not arbitrary message numbers. Contextual messages use named
templates and explicit `.format(...)` at the call site; preserve conversions such as `{name!a}`
for untrusted filesystem names.

Keep error category, diagnostic location and exception handling with their current owners. Do not
introduce a global message dictionary or formatter, or treat protocol keys and identity domains as
messages. Tests assert consumer behaviour independently rather than importing production wording.
Readable wrapping still takes precedence over forcing every return onto one line.

## Sources

- [PEP 8]: function/variable naming, public usage, and project-level consistency.
- [Google's Python style guide]: descriptive names, scope-appropriate detail, and test naming.

[pep 8]: https://peps.python.org/pep-0008/#naming-conventions
[google's python style guide]: https://google.github.io/styleguide/pyguide.html#s3.16-naming
[domain glossary]: ../CONTEXT.md
