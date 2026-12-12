"""运行 uv run --no-project --python 3.12 --with numpy --with pandas python 联测.py"""
from pathlib import Path
import sqlite3,json,zipfile,hashlib
import numpy as np
import pandas as pd

import sys
out=Path.cwd()
db=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+"?mode=ro",uri=True)
db.execute('pragma query_only=on')
archive=Path(sys.argv[2])
with zipfile.ZipFile(archive) as z:
    raw=z.read(next(f for f in z.namelist() if f.endswith('jiuyan_industry_library_261009.json')))
items=json.loads(raw)['items']
assert max(i['update_time'] for i in items)<'2026-10-10'
names=dict(db.execute('select name,min(symbol) from stocks where first_date<=20261009 group by name having count(*)=1'))
def edges(pairs):
    return {(id_,names[n]) for id_,kw in pairs for n in (kw or '').split() if n in names}
old=edges((i['industry_id'],i['keyword']) for i in items if str(i['is_delete'])=='0')
new=edges(db.execute('select library_id,keyword_raw from jy_library where is_delete=0'))
full=set(db.execute('select library_id,symbol from jy_member join jy_library using(library_id) where is_delete=0'))
pd.DataFrame([(k,s,(k,s) in old,(k,s) in new,(k,s) in full) for k,s in sorted(old|new|full)],columns=['library_id','symbol','oct','current_kw','current_member']).to_csv(out/'成员对照.csv',index=False)
days=np.array([x[0] for x in db.execute("select date from index_daily where symbol='sh000300' and date between 20260901 and 20261211 order by date")])
bars=pd.read_sql_query("""select p.symbol,p.date,p.open_raw,p.close_raw,s.board
from daily_prices p join stocks s using(symbol) where p.date between 20260901 and 20261211
and s.board in ('SH_MAIN','SZ_MAIN','STAR','CHINEXT') and p.volume_shares>0 and p.open_raw>0 and p.close_raw>0""",db)
syms=pd.Index(sorted(bars.symbol.unique()))
board=bars.drop_duplicates('symbol').set_index('symbol').loc[syms,'board']
lim=np.where(board.isin(['STAR','CHINEXT']),.2,.1)
def mat(df,col,fill=np.nan):
    return df.pivot(index='date',columns='symbol',values=col).reindex(index=days,columns=syms).fillna(fill).to_numpy(dtype=float)
C=mat(bars,'close_raw')
O=mat(bars,'open_raw')
events=pd.read_sql_query('select symbol,date,m_factor,c_amount from adjust_events where date between 20260901 and 20261211 and category=1',db)
assert not events.duplicated(['symbol','date']).any() and set(events.date)<=set(days)
M=mat(events,'m_factor',1)
D=mat(events,'c_amount',0)*100
# 前收盘按除权除息调整，连续乘价格相对数。停牌期间累计事件。
ref=np.full_like(C,np.nan)
for d in range(1,len(days)):
    ref[d]=(np.where(np.isfinite(C[d-1]),C[d-1],ref[d-1])-D[d])/M[d]
upper=np.floor(np.floor(ref+.5)*(1+lim)+.5000001)
lower=np.floor(np.floor(ref+.5)*(1-lim)+.5000001)
# 计算主题收益，排除自身。每个主题至少有五个其他有效样本。
pairs=sorted((k,s) for k,s in old if s in syms)
g,ids=pd.factorize(np.array([k for k,s in pairs]))
idx=syms.get_indexer([s for k,s in pairs])
def factor(r):
    valid=np.isfinite(r[idx])
    sums=np.bincount(g,weights=np.where(valid,r[idx],0))[g]-np.where(valid,r[idx],0)
    cnt=np.bincount(g,weights=valid)[g]-valid.astype(int)
    ok=cnt>=5
    n=np.bincount(idx[ok],minlength=len(syms))
    total=np.bincount(idx[ok],weights=sums[ok]/cnt[ok],minlength=len(syms))
    return np.where(n>0,total/np.maximum(n,1),np.nan),n
frames=[]
for t in np.flatnonzero(days>=20261012):
    r=np.prod(C[t-4:t+1]/ref[t-4:t+1],axis=0)-1
    r[~np.isfinite(C[t-5:t+1]).all(axis=0)]=np.nan
    peers,n=factor(r)
    if not frames:
        j=np.flatnonzero(n>0)[9]
        r2=r.copy();r2[j]=10
        assert np.isclose(factor(r2)[0][j],peers[j])
    market=np.nanmean(r)
    tradable=np.isfinite(r)
    status=np.full(len(syms),'未到期',dtype=object)
    pnl=np.full(len(syms),np.nan)
    ex=np.zeros(len(syms),int)
    if t+6<len(days):
        b=t+1
        valid=np.isfinite(O[b])&(O[b]<upper[b])
        status[~valid]='缺开盘或涨停'
        status[valid]='退出受阻'
        remain=valid.copy()
        nav=C[b]/O[b]
        for k in range(b+1,len(days)):
            if k>=t+6:
                sell=remain & (O[k]>lower[k])
                pnl[sell]=nav[sell]*O[k,sell]/ref[k,sell]-1-.003
                ex[sell]=days[k];status[sell]='成交';remain[sell]=False
                if not remain.any(): break
            nav*=np.where(np.isfinite(C[k]),C[k]/ref[k],1)
    frames.append(pd.DataFrame(dict(symbol=syms,date=days[t],r5=r,peers=peers,market=market,edge=peers-market,topics=n,status=status,exit_date=ex,net=pnl))[tradable])
panel=pd.concat(frames,ignore_index=True)
assert panel.loc[panel.net.notna(),'exit_date'].gt(panel.date[panel.net.notna()]).all()
assert not panel.duplicated(['symbol','date']).any()
sample=panel.loc[(panel.symbol=='sh600000') & (panel.date==20261012)].iloc[0]
assert abs(sample.net-(979/967-1-.003))<1e-9 and sample.exit_date==20261020
panel.to_csv(out/'市场因子.csv.gz',index=False,float_format='%.8g',compression={'method':'gzip','compresslevel':1,'mtime':0})
