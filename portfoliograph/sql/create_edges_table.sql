-- Every connection between the nodes of landlords_with_connections, one row per
-- pair and type, with the lower nodeid as the source. Unlike the graphs in
-- wow_portfolios, a pair keeps all of its types, and no edges are lost to
-- portfolio splitting. CONNECTED_BY_SPLINK rows are added by
-- "portfoliograph/edges.py". The nodeids are only meaningful for the
-- landlords_with_connections table these were built from.
DROP TABLE IF EXISTS wow_edges;

CREATE TABLE wow_edges (
    source_nodeid bigint NOT NULL,
    target_nodeid bigint NOT NULL,
    edge_type text NOT NULL,
    weight numeric NOT NULL,
    PRIMARY KEY (source_nodeid, target_nodeid, edge_type),
    CHECK (source_nodeid < target_nodeid)
);

INSERT INTO wow_edges
SELECT
    least(nodeid, (match->>'nodeid')::bigint),
    greatest(nodeid, (match->>'nodeid')::bigint),
    edge_type,
    max((match->>'weight')::numeric)
FROM landlords_with_connections
CROSS JOIN LATERAL (
    VALUES
        ('CONNECTED_BY_NAME', name_match_info),
        ('CONNECTED_BY_ADDRESS', bizaddr_match_info)
) AS matches(edge_type, info)
CROSS JOIN LATERAL json_array_elements(info) AS match
GROUP BY 1, 2, 3;

CREATE INDEX ON wow_edges (target_nodeid);
