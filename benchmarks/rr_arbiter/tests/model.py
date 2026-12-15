"""Cycle reference model for specs/rr_arbiter.md."""

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Outputs:
    in_ready: int
    out_valid: bool
    out_data: int
    out_idx: int


IDLE = Outputs(in_ready=0, out_valid=False, out_data=0, out_idx=0)


class RoundRobinArbiter:
    def __init__(self, ports: int = 8, data_width: int = 32) -> None:
        if ports < 1 or data_width < 1:
            raise ValueError("ports and data_width must be positive")
        self.ports = ports
        self.data_width = data_width
        self.start = 0
        self.locked: int | None = None

    def select(self, valid):
        for offset in range(self.ports):
            index = (self.start + offset) % self.ports
            if valid & (1 << index):
                return index
        return None

    def step(
        self, *, rst: bool, in_valid: int, in_data: Sequence[int], out_ready: bool
    ) -> Outputs:
        """Sample outputs for one cycle, then update state at its rising edge.

        Bit i in in_valid and in_ready represents port i. in_data is in port
        order. The caller preserves pending valid bits and data across stalls.
        """
        if not 0 <= in_valid < (1 << self.ports):
            raise ValueError("in_valid must fit the port mask")
        if len(in_data) != self.ports or any(
            not 0 <= value < (1 << self.data_width) for value in in_data
        ):
            raise ValueError("in_data must contain one width-fitting value per port")

        if rst:
            self.start = 0
            self.locked = None
            return IDLE

        winner = self.locked
        if winner is None:
            winner = self.select(in_valid)
        if winner is None:
            return IDLE

        if out_ready:
            self.start = (winner + 1) % self.ports
            self.locked = None
        else:
            self.locked = winner
        return Outputs(
            in_ready=(1 << winner) if out_ready else 0,
            out_valid=True,
            out_data=in_data[winner],
            out_idx=winner,
        )


class FixedPriority(RoundRobinArbiter):
    def select(self, valid):
        return (valid & -valid).bit_length()-1 if valid else None
