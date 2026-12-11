-- Co-op and condo lots, by PLUTO building class or by what most HPD contacts say.
-- A fragment: "portfoliograph/deed_edges.py" puts it into the deed queries.
coop AS (
    SELECT trim(bbl) AS bbl
    FROM pluto_latest
    WHERE upper(trim(bldgclass)) IN ('C6', 'C8', 'D0', 'D4')
        OR upper(trim(bldgclass)) LIKE 'R%%'
    UNION
    SELECT g.bbl
    FROM hpd_contacts AS c
    JOIN hpd_registrations_grouped_by_bbl_with_contacts AS g
        ON g.registrationid = c.registrationid
    WHERE c.type IN ('HeadOfficer', 'IndividualOwner', 'CorporateOwner')
    GROUP BY g.bbl
    HAVING avg(CASE WHEN c.contactdescription IN ('CO-OP', 'CONDO') THEN 1.0 ELSE 0.0 END) > 0.5
)
