    
INSERT INTO {mult_res_annual}
WITH meta_filtered AS (
	SELECT meta."in.county",
    	meta."in.weather_file_city",
        meta."in.weather_file_longitude",
	    meta."in.state",
		chars.group_ann,
		sum(meta."out.electricity.heating.energy_consumption" + meta."out.electricity.heating_hp_bkup.energy_consumption") as heating_elec,
        -- Upgrades 4 and 9 (ASHP with existing fossil system as backup) report fossil heating in
        -- heating_hp_bkup. Their heating column only has homes the upgrade doesn't apply to.
        sum(CASE WHEN chars.upgrade IN ('4', '9') THEN meta."out.natural_gas.heating_hp_bkup.energy_consumption" ELSE meta."out.natural_gas.heating.energy_consumption" END) as heating_ng,
        sum(CASE WHEN chars.upgrade IN ('4', '9') THEN meta."out.fuel_oil.heating_hp_bkup.energy_consumption" ELSE meta."out.fuel_oil.heating.energy_consumption" END) as heating_fo,
        sum(CASE WHEN chars.upgrade IN ('4', '9') THEN meta."out.propane.heating_hp_bkup.energy_consumption" ELSE meta."out.propane.heating.energy_consumption" END) as heating_prop,
		sum(meta."out.electricity.cooling.energy_consumption") as cooling
	FROM "{meta_res}" as meta
		INNER JOIN res_ann_hvac as chars ON meta."in.heating_fuel" = chars."in.heating_fuel"
		AND meta."in.hvac_cooling_type" = chars."in.hvac_cooling_type"
		AND cast(meta.upgrade as varchar) = chars.upgrade
	WHERE cast(meta.upgrade as varchar) IN (SELECT DISTINCT upgrade FROM res_ann_hvac)
	AND group_ann NOT IN ('res_hvac_ann_52','res_hvac_ann_84','res_hvac_ann_87')
	GROUP BY 
		meta."in.county",
		meta."in.weather_file_city",
        meta."in.weather_file_longitude",
		meta."in.state",
		chars.group_ann
),

geo_totals AS (
    SELECT "in.county",
    	"in.weather_file_city",
        "in.weather_file_longitude",
        "in.state",
        group_ann,
        heating_elec,
        sum(heating_elec) OVER (PARTITION BY "in.state", group_ann) as heating_elec_total,
        heating_ng,
        sum(heating_ng) OVER (PARTITION BY "in.state", group_ann) as heating_ng_total,
        heating_fo,
        sum(heating_fo) OVER (PARTITION BY "in.state", group_ann) as heating_fo_total,
        heating_prop,
        sum(heating_prop) OVER (PARTITION BY "in.state", group_ann) as heating_prop_total,
        cooling,
        sum(cooling) OVER (PARTITION BY "in.state", group_ann) as cooling_total
FROM meta_filtered
)

-- Electric heating multiplier: use direct electric consumption where available
SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    heating_elec / heating_elec_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Electric' AS fuel
FROM geo_totals
WHERE heating_elec_total > 0

UNION ALL

-- Fallback: for state+group_ann combos where BuildStock has no electric heating output
-- (e.g. fossil->ASHP upgrade groups in sparse states, or baseline fossil groups with
-- near-zero HP backup electricity), use the fossil fuel county distribution as a proxy.
-- These are the same homes, so their geographic distribution is identical.
SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    (heating_fo + heating_ng + heating_prop) / (heating_fo_total + heating_ng_total + heating_prop_total) AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Electric' AS fuel
FROM geo_totals
WHERE heating_elec_total = 0
  AND (heating_fo_total + heating_ng_total + heating_prop_total) > 0

UNION ALL

SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    heating_ng / heating_ng_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Natural Gas' AS fuel
FROM geo_totals
WHERE heating_ng_total > 0

UNION ALL

-- Fallback: NG backup output is zero for this state+group (e.g. ASHP w/ NG backup in warm states
-- where backup never fires). Use the electric HP county distribution as proxy since it's the same homes.
SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    heating_elec / heating_elec_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Natural Gas' AS fuel
FROM geo_totals
WHERE heating_ng_total = 0
  AND heating_elec_total > 0  -- only for upgrade groups with HP electricity output

UNION ALL

SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    heating_fo / heating_fo_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Distillate/Other' AS fuel
FROM geo_totals
WHERE heating_fo_total > 0

UNION ALL

-- Fallback: no Distillate/Other sample for this state+group; use combined fossil distribution as proxy.
SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    (heating_fo + heating_ng + heating_prop) / (heating_fo_total + heating_ng_total + heating_prop_total) AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Distillate/Other' AS fuel
FROM geo_totals
WHERE heating_fo_total = 0
  AND (heating_fo_total + heating_ng_total + heating_prop_total) > 0

UNION ALL

SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    heating_prop / heating_prop_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Propane' AS fuel
FROM geo_totals
WHERE heating_prop_total > 0

UNION ALL

-- Fallback: no Propane sample for this state+group; use combined fossil distribution as proxy.
SELECT 
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    (heating_fo + heating_ng + heating_prop) / (heating_fo_total + heating_ng_total + heating_prop_total) AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Heating (Equip.)' AS end_use,
    'Propane' AS fuel
FROM geo_totals
WHERE heating_prop_total = 0
  AND (heating_fo_total + heating_ng_total + heating_prop_total) > 0

UNION ALL

SELECT
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    cooling / cooling_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Cooling (Equip.)' AS end_use,
    'Electric' AS fuel
FROM geo_totals
WHERE cooling_total > 0

UNION ALL

-- Fallback: Scout's reference-case measures (e.g. "Ref. Case <fuel> Heat, No Cooling")
-- report nonzero Cooling (Equip.) energy for "no cool" groups even with no HVAC measure
-- applied (original_ann = measure_ann), presumably modeling assumed future AC adoption
-- in currently-no-cool homes. BuildStock's "no cool" characteristic group has zero
-- electric cooling equipment by definition, so there's no real distribution to draw
-- from -- use the fossil heating distribution as a proxy instead (same homes, and
-- fossil heat correlates with climate zones that need cooling).
SELECT
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    (heating_fo + heating_ng + heating_prop) / (heating_fo_total + heating_ng_total + heating_prop_total) AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Cooling (Equip.)' AS end_use,
    'Electric' AS fuel
FROM geo_totals
WHERE cooling_total = 0
  AND (heating_fo_total + heating_ng_total + heating_prop_total) > 0

UNION ALL

SELECT
    "in.county",
    "in.weather_file_city",
    "in.weather_file_longitude",
    group_ann,
    cooling / cooling_total AS multiplier_annual,
    'res' AS sector,
    "in.state",
    'Cooling (Equip.)' AS end_use,
    'Natural Gas' AS fuel
FROM geo_totals
WHERE cooling_total > 0
;
