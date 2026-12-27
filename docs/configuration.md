# Configuration

There are three ways to set up a run:

- **Control panel:** every setting below. Its days box starts at 91.
- **Command line:** only `--days`, `--seed`, `--tools` and `--layers`.
- **Python:** every setting, through `Settings`.

A value outside its range is refused with a message.

## Every setting

| Setting | Default | Allowed | Effect |
|---|---|---|---|
| `days` | none | 1 to 365 | Stops the run after this many days, with lots still in progress. With none, the run ends when 500 lots have shipped or been scrapped. The panel always needs a number |
| `seed` | 42 | whole number, 0 to 999,999 | Different events. The same settings and seed repeat the same run. The panel calls it the luck number |
| `demand` | Bluebird 3,600,000; Marigold 1,500,000; Thistle 360,000 | 0 to 100,000,000 for each product | Units the market wants in each 91-day quarter. It decides how many lots start. In Python, give all three products |
| `layers` | Bluebird 5, Marigold 7, Thistle 20 | whole number, 1 to 20 each | Longer routes, so more work, more checks and more scrap. Due dates stretch with the work |
| `tools` | Cleaning 15, Deposition 14, Measuring 11, Coating 7, Exposure 10, Etching 11, Testing 4 | whole number, 1 to 40 each | How many lots each group can work on at the same time |
| `extra_starts_percent` | 4 | 0 to 50 | Extra lots started to cover scrap |
| `priority_product` | none | one of the products, or empty | This product goes ahead of the others, after hot lots |
| `people_needed` | on | on or off | Off: no shifts, and tools start lots without waiting for a person |
| `day_people` | 40 | whole number, 1 to 100 | People on the day shift |
| `night_people` | 25 | whole number, 1 to 100 | People on the night shift |
| `breakdowns` | `normal` | `off`, `normal`, `double` | Double: tools break twice as often for each hour they run |
| `maintenance` | on | on or off | Planned maintenance on every tool |
| `failed_checks` | on | on or off | Off: no holds, rework or scrap |
| `queue_limits` | on | on or off | The two timers. A lot that waits too long repeats the step before |
| `timers_first` | on | on or off | Lots whose timer is about to run out go to the front of the line. It does nothing when `queue_limits` is off |
| `hot_lots` | on | on or off | Marks a tenth of the lots as hot: they go first and have less time allowed |

All the demand together, with the extra lots, must need more than 0 and at most 200 new lots a day.

Any tool group or product left out of `tools` or `layers` keeps its default.

## Command line

    python -m fabsim.simulate quarter.db --days 91 --seed 7 --tools Exposure=12,Testing=9 --layers Thistle=15,Bluebird=6

In PowerShell, put quotes around lists that contain a comma: `--tools "Exposure=12,Testing=9"`.

The file name is optional and defaults to `fab.db`. An existing file with that name is replaced.

The panel has its own options: `python -m fabsim.panel other.db --port 9000 --no-browser`. The port defaults to 8765.

## Python

    from fabsim.settings import Settings
    from fabsim.simulate import simulate

    simulate("test.db", Settings(days=30, breakdowns="double", night_people=15)).close()

## Quick setups in the panel

Each button starts from the defaults and keeps your days and seed.

| Button | Changes |
|---|---|
| Normal | Nothing |
| Perfect factory | No need for people, breakdowns, maintenance, failed checks or timers |
| Skeleton crew | 20 people on days, 12 on nights |
| One exposure tool fewer | 9 exposure tools |
| Everything breaks | Double breakdowns |
| Holiday rush | 15% more demand |
| Small factory | 11 tools; 2, 3 and 4 layers; less demand; 5 people on days and 3 on nights |

## Constants in the code

These have no setting. Change them in the file.

| File | What is there |
|---|---|
| `fabsim/settings.py` | Products with units per lot, price, usual demand and layers; usual tool counts; maintenance schedule; when a timer becomes urgent |
| `fabsim/seed.py` | Steps and their times, timers, double exposure, share of hot lots, time allowed before the due date |
| `fabsim/simulate.py` | Breakdown, repair, hold, rework and scrap rates; shift times; minutes to start a lot |
