"""Compare existing end-of-day signals under fixed regime and breadth gates."""
import argparse
from pathlib import Path
import pandas as pd


def run(data, out):
    c = pd.read_csv(data/'calendar.csv').set_index('date')
    z = pd.read_csv(data/'all.csv')
    assert c.index.is_unique and c.index.is_monotonic_increasing and len(c)>=60
    assert not z.duplicated(['date','symbol']).any() and z.date.isin(c.index).all()
    up = c.close_raw > c.close_raw.rolling(60).mean()
    end = int(c.index[-1])
    yr = end//10000
    stages = [('开发',20180101,20231231), ('验证',20240101,20241231),
              ('前一年',(yr-1)*10000+101,(yr-1)*10000+1231),
              ('当年',yr*10000+101,end),('近60日',int(c.index[-60]),end)]
    paired = []
    rows = []
    for tag,mask in [('XG1',z.eye),('XG2',z.wave),('XG4',z.rev),('BYPF',z['rank'].between(1,30))]:
        x = z[mask].copy()
        counts = (z[z.gate] if tag=='BYPF' else x).groupby('date').size()
        threshold = 100 if tag=='BYPF' else 10
        x['strong'] = x.date.map(up)
        x['dense'] = x.date.map(counts)>=threshold
        for t in [5,20]:
            e,r = f'exit{t}', f'r{t}'
            done = x[x[e]>0]
            assert done[r].notna().all() and (done.date<done.entry).all()
            assert ((c.index.get_indexer(done[e])-c.index.get_indexer(done.entry))>=t).all()
            for st,lo,hi in stages:
                dates = c.index[(c.index>=lo)&(c.index<=hi)]
                sub = x[x.date.isin(dates[:-t-1])]
                for name,m in [('原始',sub.date>0),('强市',sub.strong),('弱市',~sub.strong),
                               ('密集',sub.dense),('分散',~sub.dense),('强市密集',sub.strong&sub.dense)]:
                    p = sub[m]
                    y = p[p[e].between(lo,hi)]
                    if t==20:
                        both = y[y.exit5.between(lo,hi)].groupby('date')[['r5','r20']].mean()
                        paired.append([tag,st,name,len(both),both.r5.mean(),both.r20.mean(),(both.r5-both.r20).mean()])
                    d = y.groupby('date')[r].mean()
                    rel = (y[r]+1-c.open_raw.loc[y[e]].values/c.open_raw.loc[y.entry].values).groupby(y.date).mean()
                    rows.append([tag,t,st,lo,hi,name,len(p),len(y),len(d),y[r].gt(0).mean(),d.mean(),rel.mean(),y[r].quantile(.05)])
    a = pd.DataFrame(rows,columns='策略 持期 区间 起 止 条件 信号 已结 信号日 逐笔胜率 等日净收益 等日超额 单笔P05'.split())
    for col in ['已结','信号','信号日']:
        b = a.pivot(index=['策略','区间','持期'],columns='条件',values=col)
        assert b.原始.eq(b.强市+b.弱市).all() and b.原始.eq(b.密集+b.分散).all()
    out.mkdir(exist_ok=True,parents=True)
    pairs=pd.DataFrame(paired,columns='策略 区间 条件 信号日 五日 二十日 五日减二十日'.split())
    pairs.to_csv(out/'matched_horizons.csv',index=False,encoding='utf-8')
    print(pairs[pairs.条件=='原始'].round(4).to_string(index=False))
    print(c.tail(1),c.close_raw.rolling(60).mean().iloc[-1])
    a.to_csv(out/'regime_results.csv',index=False,encoding='utf-8')
    print(a[(a.持期==20)&a.条件.isin(['原始','密集','强市'])].pivot(index=['策略','条件'],columns='区间',values=['信号日','等日净收益']).round(4).to_string())
    print(a[(a.区间=='近60日')&(a.持期==5)&(a.条件=='原始')].round(4).to_string(index=False))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--data',required=True,type=Path)
    parser.add_argument('--out',type=Path,default=Path('.'))
    args = parser.parse_args()
    run(args.data,args.out)
