-- ----------------------------------------------------------------------------
-- MySQL/MariaDB schema for Marketplace Scraper Service cache.
--
-- This file is OPTIONAL — if DB_TYPE=mysql and connection credentials are
-- valid, the service will auto-create these tables on first startup via
-- SQLAlchemy's metadata.create_all().
--
-- Setup quick-start:
--   CREATE DATABASE scraper_cache CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
--   CREATE USER 'scraper'@'%' IDENTIFIED BY 'strong-password-here';
--   GRANT ALL PRIVILEGES ON scraper_cache.* TO 'scraper'@'%';
--   FLUSH PRIVILEGES;
--   mysql -u scraper -p scraper_cache < schema_mysql.sql
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS seen_products (
    platform       VARCHAR(32)   NOT NULL,
    product_id     VARCHAR(128)  NOT NULL,
    first_seen_at  DOUBLE        NOT NULL COMMENT 'unix epoch seconds',
    last_seen_at   DOUBLE        NOT NULL COMMENT 'unix epoch seconds',
    sold_count     INT           DEFAULT 0,
    is_detail      TINYINT(1)    DEFAULT 0,
    data_json      MEDIUMTEXT    NOT NULL,
    PRIMARY KEY (platform, product_id),
    INDEX idx_last_seen (last_seen_at),
    INDEX idx_platform_last_seen (platform, last_seen_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS kv_store (
    k VARCHAR(128) NOT NULL PRIMARY KEY,
    v MEDIUMTEXT   NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
