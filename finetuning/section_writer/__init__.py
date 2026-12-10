"""Fine-tuning a section writer on what this product's reviewers approved (ADR-0027).

    gate decisions (agentic_reporting/reviews.py)   bronze.py (no person, every check passed)
                    \\                                /
                     build_dataset.py -> train.jsonl, test.jsonl, manifest.json
                                     |
                     evaluate.py: arms B0, B1, B2, B3, FT on the test months
                                     |
                     gate.py: G1 data, G2 headroom, G3 promotion -> ship FT or B2

| File | Its job |
|---|---|
| ``config.py`` | every threshold, the time split, the Nova settings |
| ``asof.py`` | a copy of the warehouse as it was at the end of a past month |
| ``bronze.py`` | runs the report flow for each month; keeps sections that passed every check |
| ``dataset.py``, ``build_dataset.py`` | grades, re-checks, splits by time, writes Nova JSONL |
| ``style_rules.py`` | B1's written rules, from the train months' edits |
| ``metrics.py``, ``evaluate.py`` | the arms and their numbers |
| ``gate.py`` | the go / no-go rules, PASS or FAIL with a reason |
| ``train_job.py`` | the Bedrock job request; a dry run unless ``--submit`` |

Plain Python. No call to AWS or to a model happens unless a command is given a real provider
(or ``--submit``); every test uses the offline fake.
"""
