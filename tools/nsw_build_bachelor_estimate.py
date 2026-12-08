"""Estimate NSW district bachelor-or-higher share (persons 15+) from the NSWPL 'Tertiary qualifications' column, which
also counts diplomas. Calibration: aggregate district tertiary to 2025 federal divisions with AEC SA1 vote weights, regress
the ABS census bachelor+ share by division (claude/CENSUS_DEMOGRAPHICS method) on it, apply the line to districts."""
import sys,os,json,numpy as np,pandas as pd
sys.path.insert(0,os.path.expanduser("~/mnt/State Model/nsw_irv_model/tools"))
import nsw_build_on_strength_senate as s
H=os.path.expanduser("~/mnt/State Model/"); R=H+"nsw_irv_model/data/nsw/"
W=pd.DataFrame(s.district_division_weights()).T.fillna(0)          # district x division votes
W=W.drop([i for i in W.index if str(i).startswith('Migratory')])
cen=pd.read_csv(H+'nsw_2027_ground_work/data/raw/nsw_census2021_by_district_2021_boundaries.csv').set_index('district')
tert=cen['Tertiary qualifications [Percentage (2021)]'].astype(str).str.rstrip('%').astype(float)
divt=(W.mul(tert.loc[W.index],axis=0)).sum()/W.sum()
dem=json.load(open(H+'otm-federal-launch/data/electorate-demographics.json'))['seats']
bach=pd.Series({v[0]['Seat name']:float(next(r['Value'] for r in v if r['Indicator ID']=='bachelor_plus')) for k,v in dem.items() if not k.startswith('vic-') and v[0].get('State')=='NSW'})
j=pd.DataFrame({'tert':divt,'bach':bach}).dropna()
b,a=np.polyfit(j.tert,j.bach,1); r=np.corrcoef(j.tert,j.bach)[0,1]; res=j.bach-(a+b*j.tert)
print(f'divisions {len(j)}: bachelor+ = {a:.2f} + {b:.3f} x tertiary; r={r:.3f}; residual SD {res.std():.2f} pp')
out=pd.DataFrame({'tertiary_nswpl_pct':tert.loc[W.index],'bachelor_plus_est_pct':(a+b*tert.loc[W.index]).round(2)})
out.index.name='district'; out.to_csv(R+'nsw_bachelor_plus_estimate.csv'); print(out.describe().round(2).to_string())
