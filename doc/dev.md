# Development

## Layout

```
univention_domain_join/
    config.py          # versioned INI schema (intent)
    state.py           # observed state + cached DC data
    dc.py              # DcSession: single owner of SSH/UDM/UCR access
    context.py         # JoinContext passed to join steps
    runner.py          # config/state <-> join steps glue
    exit_codes.py      # 0 ok, 1 error, 2 usage, 3 requires DC
    cli.py, tui.py, gui.py   # entry points
    utils/managed.py   # idempotent, reversible file edits
    join_steps/        # per-family configuration steps
    distributions/     # per-family joiners
packaging/{lib,cli,tui,gui}/   # independent source packages
```

## Testing

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install .[dev] pytest
pytest -q
flake8 univention_domain_join scripts tests
mypy univention_domain_join
```

## Adding a distribution

1. Add an entry to `KNOWN_DISTRIBUTIONS` in
   `univention_domain_join/utils/distributions.py` with the family (`ubuntu`
   or `rocky`).
2. Only add a new `distributions/<family>.py` module when the join steps really
   differ; otherwise the family reuses an existing joiner.
3. Add the target to the CI matrix and to the supported list in the README.

## Adding a feature

Features are configuration keys, not flags:

1. Add the field to `JoinConfig` (and to `_dict_to_parser`/`_parser_to_dict`).
2. Add a join step that writes through `ManagedFiles` inside a
   `with context.files.feature('<name>'):` block.
3. Add the matching `revert_*` call in `revert_disabled_features` so turning the
   feature off restores the machine.
4. Add tests for apply, idempotency and revert.
