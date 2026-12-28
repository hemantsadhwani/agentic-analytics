"""The learning loop (ADR-0046): new names for things the product already knows. OFF: its proof has not run.

    collect   a word nobody understood, and what the person turned out to mean   (every question)
    group     words with one meaning become one item, with its different people  (the monthly run)
    propose   a model drafts one change for each item
    route     code decides: safe, or the owner's
    test      every test question must still be read the same way
    ask       a tested word waits until a named person says yes or no
    release   a new version of the names with a yes, for a few people first; going back is one number

It never learns a formula, a new metric, what belongs to what, or who may see what.
OFF unless ``LEARNING_ENABLED=1`` (Terraform ``learning_enabled``, default false). Without the person, both
proofs FAILED and two false names went live. How well a person keeps false names out is not measured.
"""
