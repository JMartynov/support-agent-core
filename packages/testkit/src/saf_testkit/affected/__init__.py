"""Select and run the tests that a change can affect.

``python -m saf_testkit.affected`` prints the test files with one reason each, ``--run`` runs them.
The selection reads the source only (``ast``); nothing of the repository is imported. When it is
not sure, it selects every test and says why.
"""
