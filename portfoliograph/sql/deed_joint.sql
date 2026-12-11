-- Recent deeds of several lots, with their grantees, whether or not the lots were
-- conveyed again afterwards.
WITH {coop},
joint AS (
    SELECT m.documentid AS doc, array_agg(DISTINCT btrim(l.bbl))::text[] AS bbls
    FROM real_property_master AS m
    JOIN real_property_legals AS l ON l.documentid = m.documentid
    LEFT JOIN coop ON coop.bbl = btrim(l.bbl)
    WHERE m.doctype ILIKE '%%DEED%%'
        AND coalesce(m.docdate, m.recordedfiled) BETWEEN %(min_date)s AND %(as_of)s
    GROUP BY m.documentid
    HAVING count(DISTINCT btrim(l.bbl)) BETWEEN %(min_parcels)s AND %(max_parcels)s
        AND count(DISTINCT btrim(l.bbl)) FILTER (WHERE coop.bbl IS NOT NULL)::numeric
            / count(DISTINCT btrim(l.bbl)) <= 0.5
)
SELECT joint.doc, joint.bbls, grantees.names
FROM joint
LEFT JOIN (
    SELECT documentid, array_agg(DISTINCT name) AS names
    FROM real_property_parties
    WHERE partytype = 2 AND documentid IN (SELECT doc FROM joint)
    GROUP BY documentid
) AS grantees ON grantees.documentid = joint.doc
WHERE NOT EXISTS (
    SELECT 1 FROM real_property_parties AS p
    WHERE p.documentid = joint.doc
        AND p.partytype IN (1, 2)
        AND upper(p.name) LIKE ANY(%(keywords)s)
)
