"""Node name -> connection target.

The manifest declares an addr for every node and nothing used it. Connecting by
name made name resolution a single point of failure for data we already held:
if the tailnet's DNS breaks, HAPI goes blind while holding every address it
needs. The declared address is the authority; the name stays the identity."""
def host_of(man, node):
    n = (man.get("nodes", {}) or {}).get(node)
    a = n.get("addr") if isinstance(n, dict) else None
    return a or node
