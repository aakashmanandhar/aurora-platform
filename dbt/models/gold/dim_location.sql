-- One row per city on the dashboard.
-- The geocoder can hand a city a different ID on a later run (Singapore has two
-- near-identical entries). A location with no weather that shares its name and
-- country with a location that has weather is that kind of duplicate, so it is left out.
with locations as (
    select * from {{ source('silver', 'locations') }}
),

with_weather as (
    select distinct location_id from {{ source('silver', 'weather_daily') }}
),

kept as (
    select l.*
    from locations l
    where l.location_id in (select location_id from with_weather)
       or not exists (
            select 1
            from locations other
            join with_weather w on w.location_id = other.location_id
            where other.city = l.city
              and other.country_code = l.country_code
              and other.location_id <> l.location_id
       )
)

select
    location_id,
    city,
    country_code,
    country,
    region,
    latitude,
    longitude,
    elevation_m,
    timezone,
    population,
    case when latitude >= 0 then 'Northern' else 'Southern' end as hemisphere,
    case
        when abs(latitude) < 23.5 then 'Tropical'
        when abs(latitude) < 66.5 then 'Temperate'
        else 'Polar'
    end as latitude_band
from kept
