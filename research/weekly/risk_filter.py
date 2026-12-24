"""财务风险标记和周池回测。Python 3.12 + pandas + numpy。"""
from pathlib import Path
import argparse
import sqlite3
import pandas as pd
import numpy as np

def flag(events,fin):
    fin=fin.copy()
    ann=pd.to_datetime((fin.f314.fillna(0).astype(int)+20000000).astype(str),format='%Y%m%d',errors='coerce').dt.strftime('%Y%m%d').astype(float)
    fin['known']=np.maximum(ann,fin.avail_date).where((ann>fin.report_date)&(fin.avail_date>0))
    prev=fin.copy()
    prev.report_date+=10000
    f=fin.merge(prev,on=['symbol','report_date'],suffixes=('','_y'),how='left',validate='1:1')
    # 先找当时按统一截止日应可见的最新报告，再核实公告日与去年同期，未核实则标为未知。
    z=pd.merge_asof(events.sort_values('date'),f.sort_values(['avail_date','report_date']),by='symbol',left_on='date',right_on='avail_date',allow_exact_matches=False)
    ok=(z.known<z.date)&(z.known_y<z.date)&(z.f074_y>0)&(z.f074>=0)&z[['f096','f096_y','f107','f107_y']].notna().all(axis=1)
    z['valid']=ok
    z['sales']=ok&(z.f074<=.9*z.f074_y)
    z['profit']=ok&((z.f096<0)|((z.f096_y>0)&(z.f096<=.7*z.f096_y)))
    z['cash']=ok&(z.f107<0)&(z.f107<z.f107_y)
    z['count']=z[['sales','profit','cash']].sum(axis=1)
    z['risk']=(z['count']>=2).astype(int)
    assert not z.duplicated(['date','symbol']).any()
    assert ((z.loc[ok,'known']<z.loc[ok,'date'])&(z.loc[ok,'known_y']<z.loc[ok,'date'])).all()
    return z

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--db',required=True)
    p.add_argument('--events',default='../放开旧过滤明细.csv')
    p.add_argument('--features',default='../features.csv.gz')
    a=p.parse_args()
    db=sqlite3.connect(Path(a.db).resolve().as_uri()+'?mode=ro',uri=True)
    fin=pd.read_sql('select symbol, report_date, avail_date, f314, f074, f096, f107 from financials where report_date>=20160101 and avail_date>0',db)
    db.close()
    events=pd.read_csv(a.events)
    z=flag(events,fin)
    feat=pd.read_csv(a.features,usecols=['date','symbol','r5','r20','exit5','exit20'])
    z=z.merge(feat,on=['date','symbol'],validate='1:1')
    assert len(z)==len(events)
    rows=[]
    for stage,lo,hi in [('开发',20180101,20240101),('验证',20240101,20250101),('留出',20250101,20261212)]:
        x=z[(z.date>=lo)&z.exit20.between(lo,hi-1)&z.exit5.between(lo,hi-1)].copy()
        x['fall']=(x.r5<0)&(x.r20<x.r5)&(x.r20<=-.10)
        x['loss']=x.r20<=-.10
        x['win']=x.r20>0
        means=lambda b:b.groupby('date')[['r20','fall','win','loss']].mean()
        base=means(x)
        for n,m in [('原池',x.date>0),('未知',~x.valid),('标记',x.risk==1),('保留',x.risk==0),('仅资料全且通过',x.valid&(x.risk==0)),('剔除营收降',~x.sales),('剔除利润差',~x.profit),('剔除现金差',~x.cash),('三项全过',x.valid&(x['count']==0))]:
            b=x[m];v=means(b)
            diff=(v-base).dropna()
            rows.append([stage,n,len(b),len(v),b.win.mean(),b.r20.mean(),b.r20.quantile(.05),v.r20.mean(),v.fall.mean(),v.loss.mean(),diff.r20.mean(),diff.fall.mean()])
    out=pd.DataFrame(rows,columns='阶段 方案 笔数 周数 逐笔胜率 逐笔均值 逐笔下5分位 等周收益 等周持续跌 等周亏10 同周收益差 同周持续跌差'.split())
    z[['symbol','date','risk']].to_csv('risk.csv',index=False)
    z.to_csv('audit.csv.gz',index=False)
    out.to_csv('summary.csv',index=False)
    print('events',len(z),'risk',z.risk.sum(),'unknown',sum(~z.valid),flush=True)
    print(out.round(5).to_string(index=False))
    print(z[z.date==z.date.max()][['symbol','valid','risk','sales','profit','cash']].to_string(index=False))
if __name__=='__main__':main()
