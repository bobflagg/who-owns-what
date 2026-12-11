-- The latest deed of each of the given lots: its grantors, grantee and amount.
WITH latest AS (
    SELECT DISTINCT ON (btrim(l.bbl))
        btrim(l.bbl) AS bbl, m.documentid AS doc, m.docamount
    FROM real_property_master AS m
    JOIN real_property_legals AS l ON l.documentid = m.documentid
    WHERE m.doctype ILIKE '%%DEED%%'
        AND coalesce(m.docdate, m.recordedfiled) <= %(as_of)s
        AND btrim(l.bbl) = ANY(%(bbls)s)
    ORDER BY btrim(l.bbl), coalesce(m.docdate, m.recordedfiled) DESC NULLS LAST, m.documentid DESC
),
parties AS (
    SELECT
        documentid,
        array_agg(DISTINCT name) FILTER (WHERE partytype = 1) AS grantors,
        -- Several grantees are run together, so they match no single entity.
        string_agg(DISTINCT name, '|') FILTER (WHERE partytype = 2) AS grantee
    FROM real_property_parties
    WHERE documentid IN (SELECT doc FROM latest) AND partytype IN (1, 2)
    GROUP BY documentid
)
SELECT latest.bbl, latest.doc, parties.grantors, parties.grantee, latest.docamount
FROM latest
LEFT JOIN parties ON parties.documentid = latest.doc
