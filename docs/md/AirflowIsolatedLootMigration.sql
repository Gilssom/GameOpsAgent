-- Agent database only; does not access GameDB or Airflow metadata.
CREATE TABLE IF NOT EXISTS airflow_isolated_loot_daily (
  event_date DATE NOT NULL PRIMARY KEY,
  pickup_count INT UNSIGNED NOT NULL,
  unexpected_count INT UNSIGNED NOT NULL,
  processed_utc DATETIME(6) NOT NULL,
  CHECK (unexpected_count <= pickup_count)
) ENGINE=InnoDB;
