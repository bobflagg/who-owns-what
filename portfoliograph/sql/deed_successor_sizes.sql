-- How many lots each of the given entities has ever been the second party for, to
-- tell single-purpose companies from established owners. Names are compared with
-- everything but letters and digits removed.
SELECT
    regexp_replace(upper(p.name), '[^A-Z0-9]', '', 'g') AS entity,
    count(DISTINCT btrim(l.bbl))
FROM real_property_parties AS p
JOIN real_property_legals AS l ON l.documentid = p.documentid
WHERE p.partytype = 2
    AND regexp_replace(upper(p.name), '[^A-Z0-9]', '', 'g') = ANY(%(entities)s)
GROUP BY 1
