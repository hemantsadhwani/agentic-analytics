# The improvement team's cases

One case is one model call, or one question to a spec, with checks that code can decide.

- `known/<agent>/`: the agents see these. A repaired failure adds one file here, `found-<diagnosis>.yaml`.
- `hidden/<agent>/`: only the gate opens these. An agent that writes a test or a fix never sees them.
- `faults.yaml`: the 20 planted faults of the proof (`eval/improvement_proof.py`).
- `faults.sha256`: one hash over the faults, the known cases and the hidden cases. The proof stops when it does not match.

Do not change these files between the commit of the hash and the real run. A repair adds files and changes none of them.
