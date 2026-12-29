"""The sales data pipeline (ADR-0047): raw, silver and gold, with a balance check on every run.

    incoming/  a sender puts a file here
      land       approved source, hash, exact copy                          -> raw/
      plan       which files count, and the version they make; nothing new: go to load
      silver     types, one id, repeats, quarantine, checks against history -> silver/<version>/
      gold       the agreed tables, month totals from the governed formulas -> gold/<version>/
      balance    count and add again from the stored files; not equal: stop
      publish    compare with the live version, then move one pointer       -> gold/live.json
      load       bring the warehouse to the live version (ADR-0050); none is set up: nothing to do
      refresh    copy the live version to the folder the Glue tables read    -> live/

    python -m sales_pipeline run --store .sales                 # on a folder, offline
    python -m sales_pipeline trace --store .sales --order SO43697 --line 1

The same steps run on AWS: one Lambda (``handler``) called by a state machine
(``infra/modules/app/sales.tf``), off by default. No model is called anywhere here.
"""
