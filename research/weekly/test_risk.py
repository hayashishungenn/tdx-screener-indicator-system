from risk_filter import flag
import pandas as pd
fin=pd.DataFrame([['a',20240930,20241031,241025,100,10,1],['a',20250930,20251031,251102,89,6,2]],columns='symbol report_date avail_date f314 f074 f096 f107'.split())
ev=pd.DataFrame({'date':[20251031,20251101,20251102,20251103],'symbol':['a']*4})
r=flag(ev,fin)
assert r.risk.tolist()==[0,0,0,1]
assert r.valid.tolist()==[False,False,False,True]
assert r.sales.iloc[-1] and r.profit.iloc[-1] and not r.cash.iloc[-1]
print("OK")
