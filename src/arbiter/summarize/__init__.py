"""Shrink big output before any AI sees it. Plain code, zero tokens."""

from arbiter.summarize.compressor import Compressed, compress

__all__ = ["Compressed", "compress"]
