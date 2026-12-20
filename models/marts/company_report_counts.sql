SELECT registrikood, COUNT(*) AS reports, MAX(aruandeaasta::int) latest_year
FROM {{ source('business_register', 'annual_reports') }}
GROUP BY 1
