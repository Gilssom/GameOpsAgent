-- Isolated test schema only. Never run this against a production database.
-- Explicit schema qualification prevents dependence on the selected database.
CREATE TABLE IF NOT EXISTS S1LootTest_20261001.TestAccountSuspension (
    account_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    expires_utc DATETIME(6) NOT NULL,
    request_id BINARY(16) NOT NULL,
    created_utc DATETIME(6) NOT NULL,
    reason VARCHAR(128) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS S1LootTest_20261001.TestModerationAction (
    request_id BINARY(16) NOT NULL PRIMARY KEY,
    event_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    actor_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    character_id BIGINT UNSIGNED NOT NULL,
    account_id BIGINT UNSIGNED NOT NULL,
    duration_seconds INT UNSIGNED NOT NULL,
    reason VARCHAR(128) NOT NULL,
    status VARCHAR(20) CHARACTER SET ascii NOT NULL,
    requested_utc DATETIME(6) NOT NULL,
    processed_utc DATETIME(6) NULL,
    expires_utc DATETIME(6) NULL,
    result_code VARCHAR(32) CHARACTER SET ascii NULL,
    UNIQUE KEY uq_test_moderation_event (event_key),
    INDEX ix_test_moderation_pending (status, requested_utc),
    INDEX ix_test_moderation_account (account_id, requested_utc)
) ENGINE=InnoDB;
