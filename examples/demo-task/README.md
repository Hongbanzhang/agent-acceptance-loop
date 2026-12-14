# Sample task

A realistic contract for a small feature change, showing the shapes that matter:

- a `command_output` criterion that checks user-visible behaviour (`--help`
  lists the flag),
- a second `command_output` criterion that checks the behaviour itself (dry-run
  does not execute),
- a `command` criterion that runs the existing test suite,
- a non-blocking `file_content` criterion that checks test coverage exists,
- a `scope_containment` criterion that bounds the change,
- an `unverified` list that names what this environment cannot check.

## Using it

Copy the contract into a workspace that actually contains `cli/` and `tests/`,
adjust the commands to your project, then:

```sh
acceptance-loop validate --contract acceptance.json
acceptance-loop freeze  --contract acceptance.json --reason "criteria agreed"
# ... do the work, run check, then done and evidence ...
```

The point of the sample is the shape, not the specifics: every criterion is
checkable, every check is recorded, and what is not verified is written down
rather than left for a reviewer to discover.
