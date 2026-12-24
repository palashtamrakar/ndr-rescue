"""The Reader part. Entry point: build(ctx). Contract: docs/system-design.md, section 7.

Importing this package needs no database and loads nothing until build() is called.
"""


def build(ctx):
    """-> a Reader (core.types.Reader). It needs nothing from ctx: it reads the two files in classifier/."""
    from nlu.reader import Reader

    return Reader()
