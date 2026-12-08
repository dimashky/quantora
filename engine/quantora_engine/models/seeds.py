"""The one sample-seed mix shared by spikes, the Kronos adapter, and baselines."""

from __future__ import annotations


def seed_for(run_seed: int, first_sample: int) -> int:
    """31-bit seed for sample `first_sample` of a run.

    The Kronos worker has the same formula. A change here without that copy
    makes a repeat draw a different path.
    """
    return ((run_seed * 0x9E3779B1) ^ (first_sample * 0x85EBCA6B)) & 0x7FFFFFFF
