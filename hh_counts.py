import os
import ast
import json
import numpy as np
import pandas as pd
from concurrent.futures import ProcessPoolExecutor

total_bldgs_cdiv = pd.read_csv('map_meas/com floor areas.csv')
state_share_bldgs = pd.read_csv('map_meas/com state floor area shares.csv')

# number of scenarios processed in parallel; each worker holds one Scout JSON in memory
# (up to ~2 GB for the largest files), so lower this if memory is tight
N_WORKERS = 4


def read_workflow_config(names, path='bss_workflow.py'):
    """Read literal settings from bss_workflow.Config without importing bss_workflow
    (importing it loads boto3 and rpy2/R, which is slow and crashes outside the bss env)."""
    tree = ast.parse(open(path).read())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Config')
    found = {}
    for node in cls.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    found[target.id] = ast.literal_eval(node.value)
    missing = set(names) - set(found)
    if missing:
        raise KeyError(f"not found as literals in Config in {path}: {sorted(missing)}")
    return found


# scenarios and Scout JSON folder follow the main workflow so the counts match the current Scout vintage
_cfg = read_workflow_config(['TURNOVERS', 'SCOUT_IN_JSON'])
scenarios = _cfg['TURNOVERS']
scout_json_dir = _cfg['SCOUT_IN_JSON']

# the only parts of the Scout JSON the counts use; everything else is skipped while parsing
STOCK_METRICS = {
    'Baseline Stock (units equipment)',
    'Measure Stock (units equipment)',
    'Baseline Stock (TBtu heating served)',
    'Measure Stock (TBtu heating served)',
}
STOCK_END_USES = {'Heating (Equip.)'}


def scout_to_df_stock(filename):
    """Flatten the heating stock metrics of a Scout JSON into one row per
    meas/adoption_scn/metric/reg/bldg_type/end_use/fuel/year."""
    with open(filename, 'r') as fname:
        json_df = json.load(fname)
    meas = list(json_df.keys())[:-1]

    rows = []
    for mea in meas:
        for scn, by_metric in json_df[mea]["Markets and Savings (by Category)"].items():
            for metric, by_reg in by_metric.items():
                if metric not in STOCK_METRICS:
                    continue
                for reg, by_bldg in by_reg.items():
                    for bldg, by_eu in by_bldg.items():
                        for eu, by_fuel in by_eu.items():
                            if eu not in STOCK_END_USES:
                                continue
                            for fuel, by_year in by_fuel.items():
                                if isinstance(by_year, dict):
                                    for year, value in by_year.items():
                                        rows.append((mea, scn, metric, reg, bldg, eu, fuel, year, value))
                                else:
                                    # measures without a fuel key: by_fuel is year -> value; treat as Electric
                                    rows.append((mea, scn, metric, reg, bldg, eu, 'Electric', fuel, by_year))

    return pd.DataFrame(rows, columns=[
        'meas', 'adoption_scn', 'metric',
        'reg', 'bldg_type', 'end_use',
        'fuel', 'year', 'value'])


# calculates the number of commercial buildings per state and the number of buildings with electric heating
def calc_com_buildings(df):
    fractions = (df
        .query('end_use == "Heating (Equip.)" & metric.isin(["Measure Stock (TBtu heating served)", "Baseline Stock (TBtu heating served)"])')
        .groupby(['reg', 'year', 'fuel', 'metric', 'meas', 'scenario'], as_index=False)['value']
        .sum()
        .rename(columns={'value': 'TBtu'})
        .pivot_table(
            index=['reg', 'year', 'meas', 'scenario'],
            columns=['fuel', 'metric'],
            values='TBtu',
            fill_value=0
        )
        .reset_index()
    )

    # Flatten the multi-level column names from pivot
    fractions.columns = ['_'.join(col).strip('_') if isinstance(col, tuple) else col 
                   for col in fractions.columns.values]
    
    baseline_cols = [col for col in fractions.columns 
                     if 'Baseline Stock (TBtu heating served)' in col]
    
    fractions['baseline_total'] = fractions[baseline_cols].sum(axis=1)


    # Electric-heated stock, same rule as calc_hh_counts: a measure with electric baseline
    # stock keeps it all electric (same-fuel upgrades stay electric); a measure without
    # one (fuel switching) adds the stock that adopted it, which Scout keys under Electric.
    # The old rule (electric baseline minus electric measure stock) relied on v1 Scout's
    # near-zero measure stock for reference-case measures; in v2 measure stock follows
    # stock turnover, so subtracting it removed nearly all electric heat by 2050.
    fractions['elec_heat'] = np.where(
        fractions['Electric_Baseline Stock (TBtu heating served)'] > 0,
        fractions['Electric_Baseline Stock (TBtu heating served)'],
        fractions['Electric_Measure Stock (TBtu heating served)']
    )

    fractions = (fractions
        .groupby(['reg', 'year', 'scenario'], as_index=False)
        .agg({
            'elec_heat': 'sum',
            'baseline_total': 'sum'
        })
        .assign(share_elec=lambda x: x['elec_heat'] / x['baseline_total'])
    )

    nbldgs = (total_bldgs_cdiv
        .merge(state_share_bldgs, how='outer')
        .assign(N_bldgs_state=lambda x: x['N_bldgs_CDIV'] * x['cdiv_share'])
        .groupby(['year', 'in.state'], as_index=False)['N_bldgs_state']
        .sum()
        .assign(year=lambda x: x['year'].astype(int))  # Convert to int
        .merge(
            fractions.assign(year=lambda x: x['year'].astype(int)),  # Convert to int
            how='right', 
            left_on=['in.state', 'year'], 
            right_on=['reg', 'year']
        )
        .assign(N_bldgs_state_elec=lambda x: x['N_bldgs_state'] * x['share_elec'])
    )    
    
    nbldgs = nbldgs[['year', 'in.state', 'scenario', 'N_bldgs_state', 'N_bldgs_state_elec']].rename(
        columns={
            'in.state': 'state',
            'N_bldgs_state': 'N_bldgs',
            'N_bldgs_state_elec': 'N_bldgs_elec_heat'
        }
    )
    
    return(nbldgs)


# calculates the number of households with electric heating, cooling, and total per year, assuming that each HH has one unit of heating equipment
def calc_hh_counts(df, turnover):
        
    # Filter metrics that contain "units equipment"; also filters to res
    stock = df[df['metric'].str.contains("units equipment", na=False)]
    
    # Total heating units from baseline
    hh = (
        stock[(stock['metric'] == "Baseline Stock (units equipment)") & (stock['end_use'] == "Heating (Equip.)")]
        .groupby(['year', 'reg'], as_index=False)
        .agg(heating_units_total=('value', 'sum'))
    )
    
    # Electric heating units
    elec_heat = (
        stock[(stock['fuel'] == "Electric") & (stock['end_use'] == "Heating (Equip.)")]
        .pivot_table(index=['year', 'reg', 'meas', 'bldg_type', 'end_use', 'fuel'], columns='metric', values='value', aggfunc='first')
        .reset_index()
    )
    
    elec_heat['heating_units_elec'] = np.where(
        elec_heat['Baseline Stock (units equipment)'] > 0,
        elec_heat['Baseline Stock (units equipment)'],
        np.where(
            elec_heat['Baseline Stock (units equipment)'] == 0,
            elec_heat['Measure Stock (units equipment)'],
            np.nan
        )
    )
    
    elec_heat = (
        elec_heat.groupby(['year', 'reg'], as_index=False)
        .agg(heating_units_elec=('heating_units_elec', 'sum'))
    )
    
    # Cooling units
    cool = stock[stock['end_use'] == "Heating (Equip.)"].copy()
    cool['no_cool'] = cool['meas'].str.contains("No Cool", na=False)
    
    cool_wide = (
        cool.pivot_table(index=['year', 'reg', 'meas', 'bldg_type', 'end_use', 'fuel', 'no_cool'], columns='metric', values='value', aggfunc='first')
        .reset_index()
    )
    
    no_cool_meas = [
        "(R) Ref. Case Other Fossil Heat, No Cooling",
        "(R) Ref. Case NG Heat, No Cooling",
        "(R) Best NG Heat, No Cooling",
        "(R) Ref. Case Resist. Heat, No Cooling",
        "(R) Ref. Case Resist. Heat, No Cooling (TS)"
    ]
    
    # Measures for homes without cooling ("No Cool") that install a heat pump add cooling
    # only for the adopting units (Measure Stock). For electric HPs those units sit
    # under the Electric fuel key. Gas HPs (NGHP) also supply cooling (Scout gives them
    # gas Cooling (Equip.) energy), but their units sit under Natural Gas. The other fuel
    # rows of these measures are homes that did not adopt and still have no cooling.
    # Scout uses specific fuel keys (Natural Gas, Propane, Distillate/Other, Biomass),
    # never "Non-Electric", so test for "not Electric".
    gas_hp = cool_wide['meas'].str.contains("NGHP", na=False)
    adopts_cooling = (cool_wide['fuel'] == "Electric") | gas_hp
    cool_wide['cooling_units'] = np.where(
        cool_wide['meas'].isin(no_cool_meas),
        0,
        np.where(
            cool_wide['no_cool'] & adopts_cooling,
            cool_wide['Measure Stock (units equipment)'],
            np.where(
                cool_wide['no_cool'],
                0,
                cool_wide['Baseline Stock (units equipment)']
            )
        )
    )
    
    cool_summary = (
        cool_wide.groupby(['year', 'reg'], as_index=False)
        .agg(cooling_units=('cooling_units', 'sum'))
    )
    
    # Combine all and compute shares
    comb = (
        hh.merge(elec_heat, on=['year', 'reg'], how='left')
        .merge(cool_summary, on=['year', 'reg'], how='left')
    )
    
    comb['share_elec_heat'] = comb['heating_units_elec'] / comb['heating_units_total']
    comb['share_cooling'] = comb['cooling_units'] / comb['heating_units_total']
    comb['scenario'] = turnover

    return(comb.rename(columns={'reg': 'state'}))




def run_scenario(scen, out_dir='agg_results'):
    df = scout_to_df_stock(os.path.join(scout_json_dir, scen + '.json'))
    df['scenario'] = scen
    hh = calc_hh_counts(df, scen)
    hh.to_csv(os.path.join(out_dir, scen + '_hh_counts.tsv'), sep='\t', index=False)
    com_cust = calc_com_buildings(df)
    com_cust.to_csv(os.path.join(out_dir, scen + '_com_bldg_counts.tsv'), sep='\t', index=False)
    return scen


if __name__ == '__main__':
    os.makedirs('agg_results', exist_ok=True)
    with ProcessPoolExecutor(max_workers=min(N_WORKERS, len(scenarios))) as pool:
        for scen in pool.map(run_scenario, scenarios):
            print(scen)