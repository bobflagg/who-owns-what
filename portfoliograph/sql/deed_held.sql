-- Deeds that are still the latest deed of several lots. Using each lot's latest deed,
-- rather than a date cutoff, drops lots that were sold on and keeps old holdings.
WITH {coop},
latest AS (
    SELECT DISTINCT ON (btrim(l.bbl)) btrim(l.bbl) AS bbl, m.documentid AS doc
    FROM real_property_master AS m
    JOIN real_property_legals AS l ON l.documentid = m.documentid
    WHERE m.doctype ILIKE '%%DEED%%'
        AND coalesce(m.docdate, m.recordedfiled) <= %(as_of)s
    -- The document id breaks ties between deeds of the same date.
    ORDER BY btrim(l.bbl), coalesce(m.docdate, m.recordedfiled) DESC NULLS LAST, m.documentid DESC
)
SELECT latest.doc, array_agg(DISTINCT latest.bbl)::text[]
FROM latest
LEFT JOIN coop ON coop.bbl = latest.bbl
WHERE NOT EXISTS (
    SELECT 1 FROM real_property_parties AS p
    WHERE p.documentid = latest.doc
        AND p.partytype IN (1, 2)
        AND upper(p.name) LIKE ANY(%(keywords)s)
)
GROUP BY latest.doc
HAVING count(DISTINCT latest.bbl) BETWEEN %(min_parcels)s AND %(max_parcels)s
    AND avg(CASE WHEN coop.bbl IS NOT NULL THEN 1.0 ELSE 0.0 END) <= 0.5
