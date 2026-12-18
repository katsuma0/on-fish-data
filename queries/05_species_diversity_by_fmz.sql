-- =============================================================================
-- 05 · Which Fisheries Management Zones are the most species-diverse?
--
-- Technique: Shannon diversity index H' = -SUM(p_i * ln p_i) computed in SQL
--            with a windowed total, Pielou evenness (H' / ln S), DENSE_RANK,
--            and "signature" species found in a zone far more often than
--            province-wide (a location-quotient style ratio).
-- Caveat:    richness tracks survey effort - compare surveyed_waters too.
-- =============================================================================
WITH occ AS (                           -- one row per zone x species
    SELECT p.fmz_key, p.species_key, count(*)::numeric AS n
    FROM fact_species_presence p
    JOIN dim_species s USING (species_key)
    WHERE p.fmz_key IS NOT NULL AND NOT s.is_taxon_group
    GROUP BY 1, 2
),
shares AS (
    SELECT o.*,
           n / sum(n) OVER (PARTITION BY fmz_key)   AS p_zone,       -- share within the zone
           sum(n) OVER (PARTITION BY species_key) / sum(n) OVER () AS p_province
    FROM occ o
),
diversity AS (
    SELECT fmz_key,
           count(*)                         AS richness,
           -sum(p_zone * ln(p_zone))        AS shannon
    FROM shares
    GROUP BY fmz_key
),
signature AS (                          -- most over-represented species (min. 10 records)
    SELECT DISTINCT ON (fmz_key) fmz_key, species_key, p_zone / p_province AS location_quotient
    FROM shares
    WHERE n >= 10
    ORDER BY fmz_key, p_zone / p_province DESC
),
effort AS (
    SELECT fmz_key, count(DISTINCT ara_summary_id) AS surveyed_waters
    FROM fact_species_presence
    GROUP BY fmz_key
)
SELECT z.fmz_id,
       e.surveyed_waters,
       d.richness,
       dense_rank() OVER (ORDER BY d.richness DESC)                 AS richness_rank,
       round(d.shannon, 2)                                          AS shannon_index,
       round(d.shannon / ln(d.richness::numeric), 2)                AS evenness,
       sp.species_name                                              AS signature_species,
       round(sg.location_quotient, 1)                               AS times_province_rate
FROM diversity d
JOIN dim_fmz z USING (fmz_key)
JOIN effort e USING (fmz_key)
JOIN signature sg USING (fmz_key)
JOIN dim_species sp ON sp.species_key = sg.species_key
ORDER BY d.shannon DESC;
