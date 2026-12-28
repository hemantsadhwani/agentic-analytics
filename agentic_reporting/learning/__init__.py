"""The learning loop (ADR-0046): new names for things the product already knows. OFF: both proofs FAILED.

    collect   a word nobody understood, and what the person turned out to mean   (every question)
    group     words with one meaning become one item, with its different people  (the monthly run)
    propose   a model drafts one change for each item
    route     code decides: safe, or the owner's
    test      every test question must still be read the same way
    release   a new version of the learned names, for a few people first; going back is one number

It never learns a formula, a new metric, what belongs to what, or who may see what.
OFF unless ``LEARNING_ENABLED=1`` (Terraform ``learning_enabled``, default false). It does not keep false
names out: two went live in the second proof.
"""
