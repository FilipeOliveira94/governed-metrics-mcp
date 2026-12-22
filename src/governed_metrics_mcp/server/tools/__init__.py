"""One module per tool, each with `register(server, context)`.

`TOOLS` is what the real server offers. `query_metric` is not in it: it runs SQL, and nothing
connects to a warehouse before the policy, limits and audit log exist (GMM-8 to GMM-11).
"""

from __future__ import annotations

from governed_metrics_mcp.server.tools import list_metrics

TOOLS = (list_metrics.register,)
