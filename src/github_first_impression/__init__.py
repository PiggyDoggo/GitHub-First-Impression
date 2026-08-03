"""GitHub First Impression."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("github-first-impression")
except PackageNotFoundError:  # Running directly from an unpackaged source tree.
    __version__ = "0+unknown"
