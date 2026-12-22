# Investigation graph scalability

## Audit

The frontend uses React Flow (@xyflow/react), content-sized cards, a custom hierarchical, clustered, radial and chronological layout, and orthogonal edge routing. The canvas already supports selection, provenance panels, search, filters, shortest paths, zoom, minimap and JSON export.

The intelligence page and dashboard request the complete graph through `GET /api/analysis/{investigation_id}/graph`. The backend builds the response in `build_evidence_graph` in the analysis route. The frontend has JSON export and no graph JSON import workflow. The API and investigative algorithms are unchanged.

Previously, the client laid out and routed the entire visible network. Routing examines obstacles for each edge, and rendering and hover updates grew with the number of nodes and edges. Fitting a large network made text difficult to read.

## Approach

Small graphs retain the detailed canvas. Above configurable node or relationship limits, the canvas opens a cluster overview. The defaults are 80 nodes or 160 relationships, 40 records per page and 120 displayed connections. Callers can supply `graphLimits`.

Clusters use exact record type, primary source, case ID or transaction ID. Missing attributes are grouped as unassigned. Distinct original IDs remain separate. Overview connections are grouped by endpoint clusters and relationship type, with counts. Selecting a connection opens its original records. Internal and undisplayed relationships remain available through the relationship browser and full JSON export.

Exploration opens one cluster or a one- or two-level neighborhood. Pagination, history, search and filters provide access to the rest of the data. Selection preserves the layout. The overview adapts to narrow screens. Existing structured attack chains remain available in pages.

Indexes, adjacency and search text are memoized. Search is debounced. Layout and routing operate on the bounded projection, React Flow culls offscreen elements, and hover updates are delayed during navigation. No additional graph library or worker is required for the bounded layout.

## Measurements

One local headless Microsoft Edge run against the Vite development server, at 1440 × 900, using deterministic synthetic records. Times exclude API requests and fixture generation. Mount is measured from the graph mount mark to the first visible card. Interactive click includes an actual card click and browser automation overhead. For 50 records the mount measurement also includes the All Nodes action. Search includes the 180 ms debounce. Expansion and filter timings include automation overhead. FPS samples cover a scripted pan and wheel zoom. Heap is JavaScript used heap after garbage collection, excluding browser and GPU memory.

| Records | Relationships | Mount ms | Interactive click ms | Overview DOM nodes | Heap MiB | Pan/zoom FPS | Search ms | Expand ms | Filter ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50 | 57 | 2303 | 2772 | 50 | 15.9 | 61.6 | — | — | — |
| 250 | 314 | 456 | 902 | 7 | 11.4 | 58.4 | 267 | 589 | 186 |
| 1000 | 1277 | 420 | 836 | 7 | 11.8 | 58.4 | 254 | 288 | 222 |
| 5000 | 6410 | 448 | 881 | 7 | 14.7 | 58.3 | 284 | 321 | 201 |

These are single-run observations, not production latency guarantees. The 50-record detailed routing and the 40-record expansion are the main observed costs. A separate five-cycle expand/overview check on 5000 records measured 18.0 to 19.7 MiB after collection. This short check cannot establish absence of leaks.

Run the harness with the frontend dev server on port 5179 and open `/benchmarks/graph.html?size=5000`. For automated measurements, make `playwright-core` and a Chromium executable available to Node, then run `node benchmarks/run.cjs` from `frontend`. Set `GRAPH_BROWSER` to the executable path, `GRAPH_BENCH_URL` to the harness URL, and optionally `GRAPH_BENCH_REPORT` to an output file. The harness intercepts unrelated workspace API calls.

## Visual checks

[50 records](graph-scale-50.png) · [250 records](graph-scale-250.png) · [1000 records](graph-scale-1000.png) · [5000 records](graph-scale-5000.png) · [Expanded cluster](graph-scale-expanded.png) · [Mobile](graph-scale-mobile.png)

## Regression coverage and limitations

Frontend tests cover grouping, original identity and relationship preservation, filters, search, paths and all four sizes. Browser checks covered group navigation, search, two-level expansion, relationship browsing and full JSON export. The production build and lint pass.

The backend still returns the entire graph. Network transfer, server graph generation, and memory for the original data remain proportional to graph size. Graph JSON import is not provided by the existing application. Grouping uses the primary source when multiple sources are present. The overview can omit connections from the drawing when the display budget is reached, with the omitted count and relationship browser available. Large or dense production investigations and long-running sessions require further profiling.
