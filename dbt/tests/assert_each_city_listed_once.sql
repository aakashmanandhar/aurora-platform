-- The dashboard must never list a city twice, even if the geocoder returns it under two IDs.
select city, country_code, count(*) as entries
from {{ ref('city_summary') }}
group by city, country_code
having count(*) > 1
