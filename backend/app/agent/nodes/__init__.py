"""The graph's nodes, one module per phase. Each node is `async (state, tracer, deps) -> dict`
and returns the state keys it changes; `graph.py` only wires them together."""
