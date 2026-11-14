"""Builds one project's knowledge graph with Graphify. Code structure only (AST): no model is called, so it costs nothing.

Run as a separate process, one per project (Graphify keeps per-root caches in the process):
    python graph_build.py <src_dir> <out_dir>
Writes <out_dir>/graph.json (compact, for prompts) and <out_dir>/graph.html (interactive, for the owner),
and prints one JSON line with the counts.
"""
import json
import re
import sys
from pathlib import Path


def slug(rel):
    """Graphify's id for a file: its path without the extension, every non-alphanumeric run as one underscore."""
    return re.sub(r"[^a-z0-9]+", "_", str(Path(rel).with_suffix("")).lower()).strip("_")


def build(src, out):
    from graphify.extract import collect_files, extract
    src, out = Path(src).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = collect_files(src)
    ex = extract(files, cache_root=out, root=src, parallel=False) if files else {"nodes": [], "edges": []}
    # Graphify labels nodes with the bare file name; the real path is recovered from the node id
    by_id = {slug(f.relative_to(src)): f.relative_to(src).as_posix() for f in files}
    owners = sorted(by_id, key=len, reverse=True)

    def path_of(node_id):
        return next((by_id[o] for o in owners if node_id == o or node_id.startswith(o + "_")), None)

    nodes = [{"id": n["id"], "label": n.get("label") or n["id"], "file": path_of(n["id"]), "is_file": n["id"] in by_id} for n in ex["nodes"]]
    known = {n["id"] for n in nodes}
    edges = [{"s": e["source"], "t": e["target"], "rel": e.get("relation")} for e in ex["edges"] if e["source"] in known and e["target"] in known]
    stats = {"nodes": len(nodes), "edges": len(edges), "files": len(by_id), "communities": 0}
    html = out / "graph.html"
    if html.exists():
        html.unlink()
    if nodes:
        try:  # the picture is a bonus: a failure here must not lose the map agents use
            from graphify.build import build_from_json
            from graphify.cluster import cluster
            from graphify.export import to_html
            g = build_from_json(ex, root=str(src))
            communities = cluster(g)
            stats["communities"] = len(communities)
            to_html(g, communities, str(html))
        except Exception as e:
            stats["html_error"] = str(e)[:200]
    (out / "graph.json").write_text(json.dumps({"nodes": nodes, "edges": edges, "stats": stats}), encoding="utf-8")
    return stats


if __name__ == "__main__":
    print(json.dumps(build(sys.argv[1], sys.argv[2])))
