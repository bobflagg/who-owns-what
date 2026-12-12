-- Every connection between the nodes of landlords_with_connections, one row per
-- pair and type, with the lower nodeid as the source. A pair keeps all of its
-- types here; the portfolio graphs are built from this table and use only one.
-- The `mask` parameter leaves out address matches where either node is at a
-- masked address (name matches stay). CONNECTED_BY_SPLINK, CONNECTED_BY_COMPANY,
-- CONNECTED_BY_DEED and CONNECTED_BY_CURATION rows are added by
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
    least(node.nodeid, other.nodeid),
    greatest(node.nodeid, other.nodeid),
    edge_type,
    max((match->>'weight')::numeric)
FROM landlords_with_connections AS node
CROSS JOIN LATERAL (
    VALUES
        ('CONNECTED_BY_NAME', node.name_match_info),
        ('CONNECTED_BY_ADDRESS', node.bizaddr_match_info)
) AS matches(edge_type, info)
CROSS JOIN LATERAL json_array_elements(info) AS match
JOIN landlords_with_connections AS other
    ON other.nodeid = (match->>'nodeid')::bigint
WHERE NOT (
    %(mask)s
    AND edge_type = 'CONNECTED_BY_ADDRESS'
    -- Either node, since a missing apt matches any suite.
    AND (node.is_masked OR other.is_masked)
)
GROUP BY 1, 2, 3;

CREATE INDEX ON wow_edges (target_nodeid);
