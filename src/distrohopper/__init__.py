"""DistroHOPper: back up a Linux system and bring it back on any distribution."""

__version__ = "3.0.0.dev0"


def N_(message: str) -> str:
    return message


APP_ID = "distrohopper"
APP_NAME = "DistroHOPper"
TAGLINE = N_("Change Linux distribution without starting from scratch.")

# Names used before the program was called DistroHOPper: copies, settings
# folders and shell blocks with these names are still recognised.
LEGACY_ID = "migrazione-linux"
LEGACY_NAME = "Migrazione Linux"

# Layout version of a copy (manifest.json "format"). Version 2 was the
# single bash script; version 3 is this program.
FORMAT_VERSION = 3
