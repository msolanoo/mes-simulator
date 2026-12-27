# Contributing

Ideas, bug reports and changes are welcome.

## The one firm rule

**All data must stay fictional.** Do not add real company, product or tool names, real process times or recipes, or anything from your employer or a customer, even as an example or in a test. If you are not sure whether something is public, leave it out.

## Set up

Follow the [quick start](README.md#quick-start). It installs the simulator so that your edits take effect at once, along with pytest.

## Run the tests

    python -m pytest

They take a few minutes. To run one file:

    python -m pytest tests/test_seed.py

## Propose a change

1. For anything larger than a small fix, open an issue first and say what you want to change and why.
2. Make the change in a fork, on its own branch.
3. Add or update a test when the factory's behaviour changes.
4. Update the documents that describe it, and add a line to the [changelog](CHANGELOG.md).
5. Run the tests, then open a pull request that says what changed.

For a bug, include the command or settings you used and the seed. The same settings and seed repeat the same run.

By contributing, you agree that your work is shared under the [MIT licence](LICENSE). Please follow the [code of conduct](CODE_OF_CONDUCT.md). Report security problems as described in [SECURITY.md](SECURITY.md), not in a public issue.
