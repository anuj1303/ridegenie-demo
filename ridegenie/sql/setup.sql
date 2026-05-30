-- ============================================================
-- India RideGenie Workshop -- Data Layer Setup
-- Run in the Databricks SQL Editor (or a SQL notebook).
-- PREREQUISITE: first upload ride_zones.csv and rides.csv to the Volume
--   /Volumes/{{CATALOG}}/{{SCHEMA}}/{{VOLUME}}/   (see Module 2 of the guide)
-- Creates: schema + volume + ride_zones + rides_raw + rides_enriched + pickup_hotspots
-- ============================================================

CREATE SCHEMA IF NOT EXISTS {{CATALOG}}.{{SCHEMA}}
  COMMENT 'India ride-hailing geospatial workshop (synthetic data)';

CREATE VOLUME IF NOT EXISTS {{CATALOG}}.{{SCHEMA}}.{{VOLUME}}
  COMMENT 'Raw CSV landing for synthetic ride data';

-- 1) PIN-code zones (lat/lon, locality, city/district) across India
CREATE OR REPLACE TABLE {{CATALOG}}.{{SCHEMA}}.ride_zones
  COMMENT 'PIN-code zones (lat/lon, locality, city/district) across India' AS
SELECT CAST(pincode AS STRING) pincode, CAST(lat AS DOUBLE) lat, CAST(lon AS DOUBLE) lon,
       locality, city, state, zone_type,
       CAST(city_weight AS INT) city_weight, CAST(pop_weight AS INT) pop_weight
FROM read_files('/Volumes/{{CATALOG}}/{{SCHEMA}}/{{VOLUME}}/ride_zones.csv',
                format => 'csv', header => true);

-- 2) Raw synthetic ride-hailing trips (keys + metrics)
CREATE OR REPLACE TABLE {{CATALOG}}.{{SCHEMA}}.rides_raw
  COMMENT 'Synthetic ride-hailing trips (raw)' AS
SELECT ride_id,
       CAST(pickup_ts AS TIMESTAMP) pickup_ts, CAST(dropoff_ts AS TIMESTAMP) dropoff_ts,
       CAST(pickup_pincode AS STRING) pickup_pincode, CAST(dropoff_pincode AS STRING) dropoff_pincode,
       vehicle_type, payment_method,
       CAST(distance_km AS DOUBLE) distance_km, CAST(duration_min AS DOUBLE) duration_min,
       CAST(fare_inr AS DOUBLE) fare_inr, CAST(surge_multiplier AS DOUBLE) surge_multiplier,
       CAST(rating AS INT) rating, driver_id, customer_id
FROM read_files('/Volumes/{{CATALOG}}/{{SCHEMA}}/{{VOLUME}}/rides.csv',
                format => 'csv', header => true);

-- 3) Enriched fact table (joins zones for coordinates, locality, city + derived metrics)
CREATE OR REPLACE TABLE {{CATALOG}}.{{SCHEMA}}.rides_enriched
  COMMENT 'Indian ride-hailing trips enriched with geo + trip metrics' AS
SELECT
  r.ride_id, r.pickup_ts, r.dropoff_ts,
  CAST(r.pickup_ts AS DATE)                          AS pickup_date,
  date_format(r.pickup_ts, 'EEEE')                   AS pickup_day_of_week,
  hour(r.pickup_ts)                                  AS pickup_hour,
  CASE
    WHEN hour(r.pickup_ts) BETWEEN 5  AND 11 THEN 'Morning'
    WHEN hour(r.pickup_ts) BETWEEN 12 AND 16 THEN 'Afternoon'
    WHEN hour(r.pickup_ts) BETWEEN 17 AND 21 THEN 'Evening'
    ELSE 'Night'
  END                                                AS time_of_day,
  CASE WHEN date_format(r.pickup_ts,'EEEE') IN ('Saturday','Sunday')
       THEN 'Weekend' ELSE 'Weekday' END             AS day_type,
  r.vehicle_type, r.payment_method, r.distance_km, r.duration_min, r.fare_inr,
  r.surge_multiplier,
  CASE WHEN r.surge_multiplier > 1.0 THEN true ELSE false END AS is_surge,
  ROUND(r.fare_inr / NULLIF(r.distance_km,0), 2)     AS fare_per_km_inr,
  r.rating, r.driver_id, r.customer_id,
  r.pickup_pincode, r.dropoff_pincode,
  pu.lat AS pickup_lat, pu.lon AS pickup_lon, pu.locality AS pickup_locality,
  pu.city AS pickup_city, pu.state AS pickup_state,
  do.lat AS dropoff_lat, do.lon AS dropoff_lon, do.locality AS dropoff_locality,
  do.city AS dropoff_city,
  CASE WHEN pu.locality = do.locality THEN 'Intra-locality' ELSE 'Inter-locality' END AS trip_type
FROM {{CATALOG}}.{{SCHEMA}}.rides_raw r
LEFT JOIN {{CATALOG}}.{{SCHEMA}}.ride_zones pu ON r.pickup_pincode  = pu.pincode
LEFT JOIN {{CATALOG}}.{{SCHEMA}}.ride_zones do ON r.dropoff_pincode = do.pincode;

-- 4) Pickup hotspots view (PIN-level aggregate with coordinates, for maps & the app)
CREATE OR REPLACE VIEW {{CATALOG}}.{{SCHEMA}}.pickup_hotspots
  COMMENT 'PIN-code level pickup aggregates with coordinates for maps & the app' AS
SELECT pickup_pincode AS pincode, pickup_lat AS lat, pickup_lon AS lon, pickup_locality AS locality,
       pickup_city AS city, pickup_state AS state,
       COUNT(*) AS rides, ROUND(AVG(fare_inr),0) AS avg_fare, ROUND(AVG(distance_km),2) AS avg_distance,
       ROUND(SUM(fare_inr),0) AS gmv, ROUND(AVG(surge_multiplier),2) AS avg_surge
FROM {{CATALOG}}.{{SCHEMA}}.rides_enriched
WHERE pickup_lat IS NOT NULL
GROUP BY 1,2,3,4,5,6;
