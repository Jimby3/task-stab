INSERT OR IGNORE INTO calibrations
  (version, width_px, height_px, dpi, margin_px, title_start_px, title_min_px,
   description_px, provisional, feed_lines)
VALUES
  ('munbyn-itpp047-2026-10-24', 576, 480, 203, 16, 112, 56, 28, 0, 5);

UPDATE settings
SET active_calibration='munbyn-itpp047-2026-10-24'
WHERE id=1
  AND active_calibration='provisional-1'
  AND NOT EXISTS (SELECT 1 FROM snapshots)
  AND NOT EXISTS (SELECT 1 FROM print_jobs);
