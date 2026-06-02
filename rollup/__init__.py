"""rollup - Weekly Jira status report tool."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("rollup")
except PackageNotFoundError:
    # Running from source (e.g. bundled into a Lambda zip) without installed
    # package metadata.
    __version__ = "0.0.0+source"
