"""Implement both decisions. Return (source, destination) as integer indices.
The harness handles reset, held grants, clock and empty cycles. Each call is
one NEW decision (not a stall retry), committed before the next call.
valid is a nonempty bitmask. state is a persistent dict, initially {}.
Use only integer logic, lists, dicts, loops, min/max/range/len/sum/abs/int.
Do not use imports, attribute access, I/O, recursion or other functions.
"""


def choose(valid, state, n, m):
    # Baseline: lowest active source, global destination pointer.
    src = min(i for i in range(n) if valid & (1 << i))
    dest = state['d'] if 'd' in state else 0
    state['d'] = (dest + 1) % m
    return src, dest
