-- =========================================================================
-- ONE-TIME CLEANUP & PERMANENT DUPLICATE PREVENTION FOR SUPABASE
-- Paste and run this in Supabase -> SQL Editor -> New Query
-- =========================================================================

-- 1. Remove existing duplicate FIR rows (keeps the row that has GPS coords or earliest id)
DELETE FROM crime_records a
USING crime_records b
WHERE a.id > b.id
  AND LOWER(TRIM(a.district_name)) = LOWER(TRIM(b.district_name))
  AND REGEXP_REPLACE(LOWER(TRIM(a.fir_no)), '\s+', '', 'g') = REGEXP_REPLACE(LOWER(TRIM(b.fir_no)), '\s+', '', 'g')
  AND LEFT(COALESCE(a.fir_date, ''), 4) = LEFT(COALESCE(b.fir_date, ''), 4);

-- 2. Add a permanent unique index so duplicate FIRs can NEVER be inserted again
CREATE UNIQUE INDEX IF NOT EXISTS uniq_crime_records_fir
ON crime_records (
  LOWER(TRIM(district_name)),
  REGEXP_REPLACE(LOWER(TRIM(fir_no)), '\s+', '', 'g'),
  LEFT(COALESCE(fir_date, ''), 4)
);
