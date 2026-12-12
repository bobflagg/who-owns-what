-- The corporations that linked nodes through CONNECTED_BY_COMPANY: one row per
-- shared corporation and node, for each node in the two Splink owners that
-- nlr's feedback pass merged through it. Filled by "portfoliograph/edges.py" when
-- company edges are on, and recreated with the edges table it belongs to, so it's
-- empty otherwise. The nodeids are only meaningful for the
-- landlords_with_connections table these were built from.
DROP TABLE IF EXISTS watchline_company_nodes;

CREATE TABLE watchline_company_nodes (
    corporation text NOT NULL,
    nodeid bigint NOT NULL,
    PRIMARY KEY (corporation, nodeid)
);
