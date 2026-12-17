CREATE TABLE wide_county_hourly_{turnover}_{disag_id}
WITH (
    external_location = 's3://{dest_bucket}/{disag_id}/wide/county_hourly_{turnover}_{disag_id}/',
    format = 'Parquet'
    -- partitioned_by = ARRAY['sector', 'year', 'state']
) AS
    WITH formatted_cols AS(
    SELECT 
        turnover as scenario,
        "year",
        CASE 
            WHEN sector = 'res' THEN 'Residential'
            WHEN sector = 'com' THEN 'Commercial'
            ELSE sector 
        END AS sector,
        "in.state" as state,
        "in.county" as county,
        date_parse(
            CONCAT(
                CAST(year AS VARCHAR), '-', 
                date_format(timestamp_hour, '%m-%d %H:%i:%s.%f')
            ), 
            '%Y-%m-%d %H:%i:%s.%f'
        ) AS date_time,
        end_use,
        fuel,
        county_hourly_uncal_kwh,
        county_hourly_cal_kwh
        FROM long_county_hourly_{turnover}_{disag_id}
        WHERE turnover != 'baseline'
        -- only electricity and natural gas are calibrated; other fuels stay in the long table
        AND fuel IN ('Electric', 'Natural Gas')
    )

    SELECT 
        scenario,
        county,
        date_time,
        -- the long table has one row per county, hour, sector, end use, and fuel, so each column must
        -- select both end use and fuel. MAX just picks that single value for the pivot.
        -- electricity
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Computers and Electronics' THEN county_hourly_uncal_kwh END) AS uncal_computers_electronics,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Cooking' THEN county_hourly_uncal_kwh END) AS uncal_cooking,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Cooling (Equip.)' THEN county_hourly_uncal_kwh END) AS uncal_cooling,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Heating (Equip.)' THEN county_hourly_uncal_kwh END) AS uncal_heating,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Lighting' THEN county_hourly_uncal_kwh END) AS uncal_lighting,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Other' THEN county_hourly_uncal_kwh END) AS uncal_other,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Refrigeration' THEN county_hourly_uncal_kwh END) AS uncal_refrigeration,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Ventilation' THEN county_hourly_uncal_kwh END) AS uncal_ventilation,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Water Heating' THEN county_hourly_uncal_kwh END) AS uncal_water_heating,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Computers and Electronics' THEN county_hourly_cal_kwh END) AS cal_computers_electronics,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Cooking' THEN county_hourly_cal_kwh END) AS cal_cooking,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Cooling (Equip.)' THEN county_hourly_cal_kwh END) AS cal_cooling,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Heating (Equip.)' THEN county_hourly_cal_kwh END) AS cal_heating,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Lighting' THEN county_hourly_cal_kwh END) AS cal_lighting,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Other' THEN county_hourly_cal_kwh END) AS cal_other,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Refrigeration' THEN county_hourly_cal_kwh END) AS cal_refrigeration,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Ventilation' THEN county_hourly_cal_kwh END) AS cal_ventilation,
        MAX(CASE WHEN fuel = 'Electric' AND end_use = 'Water Heating' THEN county_hourly_cal_kwh END) AS cal_water_heating,
        -- natural gas (only end uses that use gas)
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Cooking' THEN county_hourly_uncal_kwh END) AS uncal_natural_gas_cooking,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Cooling (Equip.)' THEN county_hourly_uncal_kwh END) AS uncal_natural_gas_cooling,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Heating (Equip.)' THEN county_hourly_uncal_kwh END) AS uncal_natural_gas_heating,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Other' THEN county_hourly_uncal_kwh END) AS uncal_natural_gas_other,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Water Heating' THEN county_hourly_uncal_kwh END) AS uncal_natural_gas_water_heating,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Cooking' THEN county_hourly_cal_kwh END) AS cal_natural_gas_cooking,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Cooling (Equip.)' THEN county_hourly_cal_kwh END) AS cal_natural_gas_cooling,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Heating (Equip.)' THEN county_hourly_cal_kwh END) AS cal_natural_gas_heating,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Other' THEN county_hourly_cal_kwh END) AS cal_natural_gas_other,
        MAX(CASE WHEN fuel = 'Natural Gas' AND end_use = 'Water Heating' THEN county_hourly_cal_kwh END) AS cal_natural_gas_water_heating,
        sector,
        "year",
        state
    FROM 
     formatted_cols 
     GROUP BY scenario ,
        "year",
        sector,
        state,
        county,
        date_time;