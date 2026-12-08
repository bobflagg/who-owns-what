-- The table `wow_landlords` is created starting from
-- `landlords_to_standardize.sql` to get a contact from hpd
-- registration/contacts for each bbl/registration, then standardizing their
-- business addresses in `standardize.py`. Now we can use that table to join
-- with itself to create all the connections (edges) between contacts (nodes)
-- based on matching names and business addresses (details inline below). Then
-- we also use those matching critera to set a weight representing our
-- confidence in the connections that will be used later by the algorithm
-- splitting the intial connected components. This query is called in
-- "portfoliograph/graph.py" where the data gets translated into graph network.


-- http://blog.scoutapp.com/articles/2016/07/12/how-to-make-text-searches-in-postgresql-faster-with-trigram-similarity
-- http://www.postgresonline.com/journal/archives/169-Fuzzy-string-matching-with-Trigram-and-Trigraphs.html

CREATE EXTENSION IF NOT EXISTS pg_trgm;


-- Shared offices (management companies, registered agents, mail drops) put
-- unrelated landlords at one address. Nodes at an address listed in the
-- temporary table `masked_addresses` get `is_masked`; their matches are all
-- kept here, and create_edges_table.sql can leave out the address ones. The
-- table is loaded by "portfoliograph/masked_addresses.py".

-- "network" entries are a bizaddr, including any apt, without ", CITY NY".
CREATE OR REPLACE FUNCTION pg_temp.network_address_key(address text)
RETURNS text AS $$
	SELECT btrim(regexp_replace(
		regexp_replace(upper(btrim(address)), ',\s*[A-Z ]+\s+NY\s*$', ''),
		'\s+', ' ', 'g'
	))
$$ LANGUAGE sql IMMUTABLE;

-- "mail_drop" entries are a whole building (house number and street), spelled
-- differently from Geosupport's output, so both sides get normalized. An entry
-- with a city_state is only for rows without a ZIP in that city.
CREATE OR REPLACE FUNCTION pg_temp.building_address_key(address text)
RETURNS text AS $$
DECLARE
	key text := upper(address);
	spelling text[];
BEGIN
	key := replace(key, '-', ' ');
	key := regexp_replace(key, '[^\w\s]', '', 'g');
	key := btrim(regexp_replace(key, '\s+', ' ', 'g'));
	key := regexp_replace(key, '\m(\d+)(ST|ND|RD|TH)\M', '\1', 'g');
	FOREACH spelling SLICE 1 IN ARRAY ARRAY[
		['STREET', 'ST'], ['AVENUE', 'AVE'], ['ROAD', 'RD'], ['BOULEVARD', 'BLVD'],
		['PLACE', 'PL'], ['DRIVE', 'DR'], ['COURT', 'CT'], ['LANE', 'LN'],
		['TERRACE', 'TER'], ['PARKWAY', 'PKWY'], ['HIGHWAY', 'HWY'], ['SQUARE', 'SQ'],
		['PENN PLAZA', 'PENNSYLVANIA PLAZA']
	] LOOP
		key := regexp_replace(key, '\m' || spelling[1] || '\M', spelling[2], 'g');
	END LOOP;
	RETURN regexp_replace(key, '^ONE ', '1 ');
END
$$ LANGUAGE plpgsql IMMUTABLE;


DROP TABLE IF EXISTS landlords_grouped;
CREATE TEMPORARY TABLE IF NOT EXISTS landlords_grouped AS (
	SELECT
		grouped.*,
		coalesce(
			pg_temp.network_address_key(bizaddr) IN (
				SELECT pg_temp.network_address_key(address)
				FROM masked_addresses WHERE source = 'network'
			)
			OR (pg_temp.building_address_key(bizhousestreet), coalesce(bizzip, '')) IN (
				SELECT pg_temp.building_address_key(address), zip
				FROM masked_addresses WHERE source = 'mail_drop' AND city_state = ''
			)
			OR (
				coalesce(bizzip, '') = ''
				AND (
					pg_temp.building_address_key(bizhousestreet),
					-- The "CITY STATE" after the last comma.
					btrim(regexp_replace(upper(regexp_replace(bizaddr, '^.*,', '')), '\s+', ' ', 'g'))
				) IN (
					SELECT pg_temp.building_address_key(address), city_state
					FROM masked_addresses WHERE source = 'mail_drop' AND city_state != ''
				)
			),
			false
		) AS is_masked
	FROM (
		SELECT 
			-- Ordered by the grouping columns, so rebuilding from the same
			-- wow_landlords gives the same ids.
			row_number() OVER (
				ORDER BY name COLLATE "C", bizaddr COLLATE "C",
					bizhousestreet COLLATE "C", bizapt COLLATE "C", bizzip COLLATE "C"
			) AS nodeid,
			name,
			bizaddr,
			bizhousestreet,
			bizapt,
			regexp_replace(bizapt, '\D','','g') AS bizaptnum,
			bizzip,
			array_agg(bbl) AS bbls
		FROM wow_landlords
		WHERE bbl IS NOT NULL
		GROUP BY name, bizaddr, bizhousestreet, bizapt, bizaptnum, bizzip
	) AS grouped
);

CREATE INDEX ON landlords_grouped (nodeid);
CREATE INDEX ON landlords_grouped (name);
CREATE INDEX ON landlords_grouped (bizaddr);
CREATE INDEX ON landlords_grouped (bizzip);
CREATE INDEX ON landlords_grouped (bizhousestreet, bizaptnum);
CREATE INDEX ON landlords_grouped USING gin(bizhousestreet gin_trgm_ops);

DROP TABLE IF EXISTS landlords_with_connections;
CREATE TABLE IF NOT EXISTS landlords_with_connections AS
WITH matched_names AS (
	-- In general we are less confident in name matches, so only match if in
	-- addition to exact name match there is also a close partial match on
	-- bizaddr. We require matched zipcode, use similarity on number and street
	-- name, and compare only the numbers from the apt field since apt values
	-- aren't covered by geocoder standardization.
    SELECT
        orig.nodeid,
        matched.nodeid as match_nodeid,
        coalesce(similarity(orig.bizhousestreet, matched.bizhousestreet), 0) AS bizhousestreet_similarity,
		coalesce((orig.bizaptnum = matched.bizaptnum)::int::numeric, 0) AS bizaptnum_similarity
    FROM landlords_grouped AS orig
    FULL JOIN landlords_grouped AS matched USING(name)
    WHERE orig.nodeid != matched.nodeid
	  AND orig.bizzip = matched.bizzip
	  AND (
		similarity(orig.bizhousestreet, matched.bizhousestreet) > 0.9
		OR (
			similarity(orig.bizhousestreet, matched.bizhousestreet) > 0.8 
			AND (orig.bizaptnum = matched.bizaptnum)
		)
	  )

), matched_names_agg AS (
	-- Since we are not confident in name matches generally, we start with a
	-- lower base score (1) and add the similarity score of number/street
	-- (0.8-0.99) and a small increase for matching apartment numerals (0.5)
	SELECT
		nodeid, 
		json_agg(
			json_build_object(
				'nodeid', match_nodeid, 
				'weight', (bizhousestreet_similarity + (bizaptnum_similarity * 0.5) + 1)::numeric)
		) AS name_match_info
	FROM matched_names
    GROUP BY nodeid

), matched_bizaddrs AS (
	-- Allow matches if exact on house number, street name, zipcode, and the
	-- numbers within the apt field. This allows matches when the only
	-- difference is "unit 12" vs "suite 12" or apt is missing entirely, since
	-- the geocoder standardization can't be applied to apt and these minor
	-- differences or missing values are common. We then also calculate the
	-- similarity between names for these address match cases.
    SELECT
        orig.nodeid,
        matched.nodeid AS match_nodeid,
        coalesce(similarity(orig.name, matched.name), 0)::numeric AS name_similarity
    FROM landlords_grouped AS orig
    FULL JOIN landlords_grouped AS matched 
		ON orig.bizhousestreet = matched.bizhousestreet
		  AND (orig.bizaptnum = matched.bizaptnum OR orig.bizaptnum = '' OR matched.bizaptnum = '')
		  AND orig.bizzip = matched.bizzip
    WHERE orig.nodeid != matched.nodeid

), matched_bizaddrs_agg AS (
	-- Since we are more confident about exact biz address matches, we start
	-- with a higher base score (2) and add on score for partial name match
	-- (0-1).
	SELECT
		nodeid,
		json_agg(
			json_build_object('nodeid', match_nodeid, 'weight', (name_similarity + 2)::numeric)
		) AS bizaddr_match_info
	FROM matched_bizaddrs
    GROUP BY nodeid
)
SELECT
	nodeid,
	name,
	bizaddr,
	bbls,
	n.name_match_info,
	b.bizaddr_match_info,
	l.is_masked
FROM landlords_grouped AS l
LEFT JOIN matched_names_agg AS n USING(nodeid)
LEFT JOIN matched_bizaddrs_agg AS b USING(nodeid)
ORDER BY nodeid;
