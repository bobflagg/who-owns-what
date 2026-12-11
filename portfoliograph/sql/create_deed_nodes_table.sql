-- The nodes each deed linked, so a CONNECTED_BY_DEED edge can be traced to its ACRIS
-- documents. Filled by "portfoliograph/edges.py" when deed edges are on, and
-- recreated with the edges table it belongs to, so it's empty otherwise. The nodeids
-- are only meaningful for the landlords_with_connections table these were built from.
DROP TABLE IF EXISTS watchline_deed_nodes;

CREATE TABLE watchline_deed_nodes (
    documentid text NOT NULL,
    nodeid bigint NOT NULL,
    PRIMARY KEY (documentid, nodeid)
);
