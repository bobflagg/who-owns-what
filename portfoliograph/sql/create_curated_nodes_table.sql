-- The nodes each curated entry (data/curated_connections.json) matched, with the
-- evidence for linking them. Filled by "portfoliograph/edges.py" when curation is
-- on, and recreated with the edges table it belongs to, so it's empty otherwise.
-- The nodeids are only meaningful for the landlords_with_connections table these
-- were built from.
DROP TABLE IF EXISTS watchline_curated_nodes;

CREATE TABLE watchline_curated_nodes (
    entry_id text NOT NULL,
    label text NOT NULL,
    evidence text NOT NULL,
    nodeid bigint NOT NULL,
    source_file text NOT NULL,
    PRIMARY KEY (entry_id, nodeid)
);
