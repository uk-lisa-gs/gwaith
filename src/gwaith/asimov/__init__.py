"""gwaith's integration with asimov.

Importing this package imports asimov, so nothing in gwaith imports it: asimov
loads it through the ``asimov.strategies`` entry point (see ``pyproject.toml``)
when a blueprint asks for ``strategy: {type: round-robin}``.
"""
from .strategy import RoundRobinStrategy, graph_documents

__all__ = ["RoundRobinStrategy", "graph_documents"]
