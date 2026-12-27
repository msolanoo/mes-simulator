# How the factory works

Every number here is made up. Where a time is called an average, each one is drawn at random around it (from an exponential distribution).

## Products and layers

A lot is 25 wafers of one product. A chip is built up in layers, and each layer repeats the same steps, so a product with more layers visits the same tools more often.

| Product | Layers | Steps | Exposure passes | Processing time | Units per lot | Price per unit |
|---|---|---|---|---|---|---|
| Bluebird | 5 | 48 | 5 | 26 hours | 2,500 | $5 |
| Marigold | 7 | 66 | 7 | 36 hours | 1,500 | $12 |
| Thistle | 20 | 189 | 22 | 105 hours | 1,000 | $60 |

## Steps

Each layer has nine steps:

| Step | Tools | Minutes | Must start within |
|---|---|---|---|
| Clean | Cleaning | 30 | |
| Deposit film | Deposition | 60 | 4 hours |
| Check film | Measuring | 15 | |
| Coat resist | Coating | 30 | |
| Expose pattern | Exposure | 45 (Thistle 50) | 3 hours |
| Check pattern | Measuring | 15 | |
| Etch | Etching | 50 | |
| Strip resist | Cleaning | 30 | |
| Inspect layer | Measuring | 15 | |

Thistle's last two layers do the coat, expose and check steps twice before etching. With only one layer, that layer is done twice.

After the last layer come a final clean (30 minutes), an electrical test (90 minutes, or 150 for Thistle) and shipping, which takes no tool and no time.

## Starting lots and due dates

Demand is set for each 91-day quarter. It is turned into lots, plus 4% extra to cover scrap, and those are started evenly: about 32 a day with the usual settings.

Each lot is due after a random multiple of its processing time: 1.6 to 2.4 times for a normal lot and 1.4 to 1.8 times for a hot one. A tenth of the lots are hot.

The panel compares deliveries with a schedule that spreads demand evenly. A product's first deliveries are scheduled after three times its processing time. Two scores show the result:

- **Volume:** all units shipped against all units scheduled.
- **Line items on schedule:** the share of products that shipped at least their schedule. It shows a missed product that good volume can hide.

## Tools

| Group | Tools | Busy by plan |
|---|---|---|
| Exposure | 10 | 82% |
| Etching | 11 | 77% |
| Coating | 7 | 75% |
| Deposition | 14 | 73% |
| Cleaning | 15 | 72% |
| Measuring | 11 | 70% |
| Testing | 4 | 54% |

Any tool in a group can do that group's steps. Each works on one lot at a time. "Busy by plan" is the share of the day a tool must run to follow the plan, before any trouble. Exposure is the tightest on purpose.

## Which lot goes next

A free tool takes the first waiting lot in this order. The same order decides who gets the next free person.

1. A lot whose timer is in its last hour, the soonest to run out first
2. Hot lots
3. The protected product, if there is one
4. The earliest due date

A lot already on a tool is never interrupted for another.

## Timers

Two steps must start soon after the step before: deposition within 4 hours of cleaning, and exposure within 3 hours of coating. The timer counts from the moment the lot joins the line. If it runs out, the lot goes back and repeats the step before.

## People

A person is needed for the first 10 minutes of every step on a tool. Then the tool runs alone. A tool can stand ready with a lot and nobody to start it.

| Time | People, by default |
|---|---|
| 06:00 to 06:30 | None: shift change |
| 06:30 to 18:00 | 40, and 39 during meal breaks from 11:00 to 13:00 |
| 18:00 to 18:30 | None: shift change |
| 18:30 to 06:00 | 25, and 24 during meal breaks from 23:00 to 01:00 |

A shift never drops below one person for meal breaks. Someone already starting a lot when the shift ends finishes that first.

## Breakdowns

A tool wears only while it runs and breaks after 40 hours of running on average. A repair takes 3 hours on average. The lot stays on the tool and carries on afterwards.

## Planned maintenance

Every tool stops for 1 hour every 14 days. The dates are spread out so that tools take turns. If a tool has a lot when maintenance is due, it finishes that lot first. Maintenance does not make breakdowns rarer.

## Failed checks, rework and scrap

Each film check, pattern check and layer inspection has a 4% chance of putting the lot on hold, for 4 hours on average. Then the lot is:

| Check | Released | Reworked | Scrapped |
|---|---|---|---|
| Check pattern | 25% | 70% | 5% |
| Check film, Inspect layer | 90% | never | 10% |

A released lot carries on. A reworked lot goes back two steps, to coating. A scrapped lot leaves the factory. More layers mean more checks, so harder products lose more lots.

## What is left out

- The factory starts empty. There is no warm-up period and no work left from before.
- There is no travel time between tools, and no setup time when a tool changes product.
- Tools do not break while idle.
- Repairs and maintenance do not use the people on shift.
- Tools in a group are all alike, and each works on one lot at a time.
- Lots are never split or merged, and no single wafers are lost.
- Every layer has the same standard steps, whatever the product.
