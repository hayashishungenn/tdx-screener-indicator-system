"""从研究目录运行。按周末入池，收盘确认后次开执行。"""
from pathlib import Path
import pandas as pd
import numpy as np
import argparse
p=argparse.ArgumentParser()
p.add_argument('--risk',type=Path)
p.add_argument('--themes',type=Path)
args=p.parse_args()
keys=['symbol','date']
pool=pd.read_csv('放开旧过滤明细.csv')
z=pool[keys].merge(pd.read_csv('features.csv.gz'),on=keys,validate='1:1')
assert len(z)==len(pool)
if args.risk:
    audit=pd.read_csv(args.risk)
    audit['strict']=audit.valid & audit['count'].eq(0)
    z=z.merge(audit[keys+['risk','strict']],on=keys,validate='1:1',how='left')
    assert z.risk.notna().all()
else:z['risk']=0;z['strict']=False
if args.themes:
    th=pd.read_csv(args.themes)
    z=z.merge(th[keys+['edge']],on=keys,validate='1:1',how='left')
else:z['edge']=np.nan
cal=pd.read_csv('calendar.csv').date.to_numpy()
z=z.sort_values('date')
idx=pd.read_csv('calendar.csv').set_index('date')
strong=idx.close_raw>idx.close_raw.rolling(60).mean()
rows=[]
for tag,mask in {'全体':z.date>0,'排雷':z.risk.ne(1),'风险':z.risk.eq(1),'严格':z.strict}.items():
    if not args.risk and tag!='全体':continue
    for stage,lo,hi in [('开发',20180101,20240101),('验证',20240101,20250101),('近两年',20250101,20261212),('2026',20260101,20261212),('近60日',cal[-60],20261212)]:
        for key in ['直接','turn','lift','repair','start']:
            dt,ex,r=('date','exit20','r20') if key=='直接' else (key+'date',key+'exit',key+'ret')
            b=z[mask&(z.date>=lo)&(z[dt]>=lo)&(z[ex]>z[dt])&(z[ex]<hi)].copy()
            b=b.drop_duplicates(['symbol',dt],keep='last')
            h=b.groupby(dt)[r].mean()
            lag=cal.searchsorted(b[dt])-cal.searchsorted(b.date)
            assert ((lag>=0)&(lag<=20)).all()
            rows.append([tag,stage,key,len(b),len(h),b[r].gt(0).mean(),h.gt(0).mean(),b[r].mean(),h.mean(),b[r].quantile(.05),np.mean(lag) if len(b) else None,strong.reindex(h.index).sum(),h[strong.reindex(h.index)].mean(),h[~strong.reindex(h.index)].mean()])
t=pd.DataFrame(rows,columns='范围 阶段 时点 笔数 天数 胜率 盈利日比 逐笔 等日 P05 等待天数 强市日 强市均 弱市均'.split())
t.to_csv('买点.csv',index=False)
print(t[t.范围!='风险'].round(4).to_string(index=False))
if args.themes:
    rows=[]
    for period in [5,20]:
        u=z[(z.date>=20261012)&(z['exit'+str(period)]>0)]
        for label,a in [('全体',u),('排雷',u[u.risk.ne(1)]),('严格',u[u.strict])]:
            for group,g in [('全部',a),('强',a[a.edge>0]),('弱',a[a.edge<=0]),('未知',a[a.edge.isna()])]:
                v=g['r'+str(period)]
                h=v.groupby(g.date).mean()
                rows.append([period,label,group,len(g),len(h),v.gt(0).mean(),h.mean(),(h-a.groupby('date')['r'+str(period)].mean()).mean()])
    j=pd.DataFrame(rows,columns='持期 范围 题材 笔数 周数 胜率 等周 同周增量'.split())
    j.to_csv('题材.csv',index=False)
    print(j.round(4).to_string(index=False))
