"""Purpose: hold the package version used by imports and wheel metadata.
Open Obligations:
  To Do: None
  Hacks: None
  Future Enhancements: None.
"""  # noqa: D205  -- the API contract is one continuous invariant, not summary-and-body prose

# A local build: 0.9.4 with the pool start repairs, on a host carrying the clause GC and index fill
# repairs, labelled so no environment can take it for PyPI's 0.9.4 while ==0.9.4 still admits it.
# native.1 was the pool-only shakedown; each different source tree takes the next number.
# am[implements a-integrate-fixed-native-build-receipt-1018@13b4a9]
__version__ = "0.9.4+goalchainer.native.2"
