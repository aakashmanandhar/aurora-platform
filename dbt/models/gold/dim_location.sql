-- One row per location the geocoder has ever returned, so every fact keeps its city.
-- The geocoder can hand a city a different ID on a later run (Singapore has two
-- near-identical entries). is_listed marks, for each city and country, the one entry
-- with the newest weather: the dashboard lists only those, so no city appears twice.
with weather as (
    select location_id, max(weather_date) as latest_date, count(*) as days
    from {{ source('silver', 'weather_daily') }}
    group by location_id
),

ranked as (
    select
        l.*,
        row_number() over (
            partition by l.city, l.country_code
            order by w.latest_date desc nulls last, w.days desc nulls last, l.location_id
        ) as rank_in_city
    from {{ source('silver', 'locations') }} l
    left join weather w on w.location_id = l.location_id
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
    end as latitude_band,
    rank_in_city = 1 as is_listed
from ranked
