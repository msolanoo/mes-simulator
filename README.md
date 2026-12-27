# MES simulator: a fictional semiconductor fab in Python

An open-source MES (manufacturing execution system) simulator for a fictional semiconductor fab, written in Python. It simulates the factory and writes every event of a run to a SQLite database, much like the records an MES keeps. It is not an MES you can run a real factory with: it makes the kind of data that one would hold.

**[Watch a recorded run in your browser](https://msolanoo.github.io/mes-simulator/)**, with nothing to install.

It is for anyone who wants realistic-looking factory data without a real factory: to practise SQL, test a dashboard, or see how a factory reacts when you change it.

**Everything in it is fictional.** The products, tools, routes, times, prices and failure rates are made up, and none of them describe a real factory.

This is the first piece of a larger project. Further pieces will follow.

## Quick start

You need Python 3.10 or newer. Download or clone this repository and open a terminal in its folder.

Windows (PowerShell):

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -e ".[test]"

If PowerShell refuses to run the activation script, use Command Prompt and `.venv\Scripts\activate.bat` instead.

Mac or Linux:

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e ".[test]"

Then simulate four days:

    python -m fabsim.simulate --days 4

**This replaces any `fab.db` in the current folder.** To keep it, give another name: `python -m fabsim.simulate quarter.db --days 91`.

It has been tested on Windows with Python 3.12. Mac and Linux are untested.

## What you get

The command above writes `fab.db` and prints this:

    Ran 4.0 days
    Lots: 62 complete, 5 on_hold, 1 queued, 54 running, 7 scrapped
    Late: 0 of 62 finished
    Days to finish: normal 1.4, hot 1.4
    Holds: 67, reworks 12, tool breakdowns 77, queue limits missed 0
    Tools ready but nobody free: day 0.0 h, night 4.8 h, shift changes 61.0 h
    Average wait per visit:
      Testing         2 min
      Exposure        1 min
      Coating         1 min
      Cleaning        1 min
      Measuring       1 min
      Etching         1 min
      Deposition      1 min

Now you can ask the database anything. For example, which tools broke down most:

    SELECT t.name, COUNT(*) AS breakdowns
    FROM event e JOIN tool t ON t.id = e.tool_id
    WHERE e.kind = 'tool_down'
    GROUP BY t.id ORDER BY breakdowns DESC, t.id LIMIT 3;

| name | breakdowns |
|---|---|
| Deposition 5 | 4 |
| Deposition 9 | 3 |
| Coating 2 | 3 |

A 91-day run has about 600,000 events and makes a file of about 40 MB.

## The control panel

    python -m fabsim.panel

This opens a page in your browser that only this computer can reach. Choose the products' demand and layers, the tools, the people and which kinds of trouble are on, then press **Run the factory**. The page shows deliveries against demand, how each product did, and a replay of the run. Each run replaces `fab.db`, or the file you name after the command. Press Ctrl+C in the terminal to stop the panel.

To watch the last run without the panel:

    python -m fabsim.replay

It reads `fab.db`, or the file you name, and writes `replay.html` next to it.

## Documents

- [Configuration](docs/configuration.md): every setting, with its default, range and effect
- [How it works](docs/how-it-works.md): products, tools, rules and trouble
- [The database](docs/database.md): every table and column, with example queries
- [Contributing](CONTRIBUTING.md), [code of conduct](CODE_OF_CONDUCT.md) and [security](SECURITY.md)
- [Changelog](CHANGELOG.md)

## Known limits

- The numbers are made up and not fitted to any real factory, so do not use the results to plan one.
- The factory starts empty, so the first days are quieter than the rest.
- With the usual settings, Thistle, the hardest product, loses about a fifth of its lots to scrap and ships less than its schedule.
- People are needed only to start a lot. Repairs and maintenance do not use them, and there is no travel time between tools.
- Every layer has the same standard steps.

[How it works](docs/how-it-works.md#what-is-left-out) has the full list.

## Project layout

- `fabsim/settings.py`: products, demand, layers, tool counts and every switch
- `fabsim/seed.py` and `schema.sql`: the routes, tools, lots, due dates and tables
- `fabsim/simulate.py`: how the factory behaves
- `fabsim/dispatch.py`: which waiting lot goes next
- `fabsim/queries.py`: read-only questions about a run
- `fabsim/panel.py` and `panel.html`: the control panel
- `fabsim/replay.py` and `replay.html`: the replay
- `tests/`: the tests, and `docs/`: the documents

## Tests

    python -m pytest

They take a few minutes.

## Author and licence

Author: Mario Solano made with Claude

[MIT](LICENSE)
