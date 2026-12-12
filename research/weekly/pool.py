import sys,numpy as np
from pathlib import Path
import pandas as pd,sqlite3
db=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+"?mode=ro",uri=True)
fin=pd.read_sql("select symbol,report_date,avail_date,f314,f242 from financials where report_date>=20161231 and f242>0 order by symbol,report_date",db)
fin['ann']=pd.to_datetime((fin.f314.fillna(0).astype(int)+20000000).astype(str),format='%Y%m%d',errors='coerce').dt.strftime('%Y%m%d').astype(float)
fin=fin[fin.ann>fin.report_date].copy()
fin['known']=fin[['avail_date','ann']].max(axis=1)
fin['q']=fin.report_date//10000*4+fin.report_date%10000//100//3
fin.to_csv('公告.csv',index=False)
print(len(fin),sum(fin.ann>fin.avail_date))

x=pd.read_csv("features.csv.gz")
fin=pd.read_csv('公告.csv')
x['q']=x.report//10000*4+x.report%10000//100//3
for i in range(3):
    f=fin[['symbol','q','known','f242']].copy()
    f.q+=i
    x=x.merge(f.rename(columns={'known':f'k{i}','f242':f'f{i}'}),on=['symbol','q'],how='left',validate='m:1')
ok=(x.k0<x.date)&(x.k1<x.date)&(x.gd==x.f0)&(x.g1==x.f1)
x['down']=ok&(x.gr<0)
x['twice']=x.down&(x.k2<x.date)&(x.f1<x.f2)
x['oversold']=(x.rsi<=35)|(x.dev<=-.08)
x['deep']=(x.rsi<=30)|(x.bavg<=-.15)
x['both']=x.down&x.oversold
x['pref']=x.both&(x.gr<=-.05)
x['oldrank']=x.gate.groupby(x.date).cumsum().where(x.gate,0)
x['newscore']=np.minimum(30,(-x.gr*200).clip(lower=0))+10*x.twice+np.clip(45-x.rsi,0,25)+np.clip(-x.dev*100,0,15)+10*x.turn+10*x.lift
def head(g,key='score'):
    return g.sort_values(['date',key,'tie','symbol'],ascending=[True,False,True,True]).groupby('date').head(50)

g=head(x[x.both],'newscore')
g[['date','symbol','newscore','gd','g1','gr','twice','rsi','dev','entry','exit20','r20']].to_csv('放开旧过滤明细.csv',index=False)
