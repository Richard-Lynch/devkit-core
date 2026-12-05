"""The version is the distribution's.

Seeded by template-core: yours.
"""

from importlib.metadata import version

import devkit_core


def test_version_matches_the_distribution() -> None:
    assert devkit_core.__version__ == version("devkit-core")
