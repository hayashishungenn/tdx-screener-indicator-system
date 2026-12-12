"""Join weekly oversold candidates to point-in-time financial flags."""
import argparse
from pathlib import Path
import sqlite3
import pandas as pd
from risk_filter import flag
p=argparse.ArgumentParser()
p.add_argument('--db',type=Path,required=True)
p.add_argument('--input',required=True)
p.add_argument('--out',required=True)
p.add_argument('--themes')
a=p.parse_args()
events=pd.read_csv(a.input)
if not events.empty:
    db=sqlite3.connect(a.db.resolve().as_uri()+'?mode=ro',uri=True)
    fin=pd.read_sql('select symbol,report_date,avail_date,f314,f074,f096,f107 from financials where symbol in ('+','.join('?' for _ in events.symbol.unique())+') order by symbol,report_date',db,params=list(events.symbol.unique()))
    events=flag(events,fin)
    events['通过财务']=events.valid & events['count'].eq(0)
    events['复核原因']=events.apply(lambda x:'资料不足' if not x.valid else '、'.join(label for k,label in [('sales','收入下降'),('profit','利润恶化'),('cash','现金流恶化')] if x[k]) or '通过',axis=1)
    if a.themes:
        events=events.merge(pd.read_csv(a.themes,usecols=['date','symbol','edge','topics']),on=['date','symbol'],how='left',validate='1:1')
    print(events[['symbol','通过财务','复核原因']].to_string(index=False))
events.to_csv(a.out,index=False,mode='x')
