-- =========================================================================
-- SUPABASE DUPLICATE PREVENTION FOR public.crime_records
-- Restricts duplicates having the same:
--   district_name + police_station + fir_no + fir_date
-- Paste and run this in Supabase -> SQL Editor -> New Query
-- =========================================================================

-- 1. Remove existing duplicate rows first (otherwise adding UNIQUE fails).
--    Keeps the row with GPS coordinates if one exists, otherwise the earliest row.
DELETE FROM public.crime_records
WHERE id IN (
  SELECT id FROM (
    SELECT
      id,
      ROW_NUMBER() OVER (
        PARTITION BY
          LOWER(TRIM(district_name)),
          LOWER(TRIM(police_station)),
          REGEXP_REPLACE(LOWER(TRIM(fir_no)), '\s+', '', 'g'),
          TRIM(fir_date)
        ORDER BY
          (CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN 0 ELSE 1 END),
          created_at ASC NULLS LAST,
          id ASC
      ) AS rn
    FROM public.crime_records
  ) t
  WHERE t.rn > 1
);

-- 2. Add a permanent UNIQUE index at the database level (case/space insensitive).
--    Any duplicate insert from the crawler, app form, or API is rejected by Postgres.
CREATE UNIQUE INDEX IF NOT EXISTS uniq_crime_records_district_ps_fir_date
ON public.crime_records (
  LOWER(TRIM(district_name)),
  LOWER(TRIM(police_station)),
  REGEXP_REPLACE(LOWER(TRIM(fir_no)), '\s+', '', 'g'),
  TRIM(fir_date)
);

-- Optional verification query (run after step 2 to confirm 0 duplicates remain):
-- SELECT COUNT(*) AS total_rows FROM public.crime_records;
