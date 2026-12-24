import sys
import sqlite3
import numpy as np
import pandas as pd
from pathlib import Path
db=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+"?mode=ro",uri=True)
db.execute('pragma query_only=1')
idx=pd.read_sql("select date,open_raw,close_raw from index_daily where symbol='sh000300' and date>=20160101 order by date",db)
cal=idx.date.to_numpy()
print(cal[[0,-1]],flush=True)
idx.to_csv('calendar.csv',index=False)
def shift(x,n=1):
    a=np.roll(x,n);a[:n]=0;return a
def roll(x,n,k='mean'):return getattr(pd.Series(x).rolling(n),k)().to_numpy()
def sma(x,a):return pd.Series(x).ewm(alpha=a,adjust=False).mean().to_numpy()
def cross(a,b):return (a>b)&(shift(a)<=shift(b))
def filt(x):
    y=x.copy()
    for j in np.flatnonzero(x):
        if y[j]:y[j+1:j+6]=False
    return y
def rows(sql):return np.array(db.execute(sql,(sym,)).fetchall(),float)
def calc(sym,board,name=''):
    bars=rows('select date,open_raw,high_raw,low_raw,close_raw,amount_yuan,volume_shares from daily_prices where symbol=? and date>=20160101 and volume_shares>0 order by date')
    if len(bars)<61:return
    dt,o,h,l,c,a,v=bars.T
    d=dt.astype(int);n=len(c);ii=np.arange(n)
    pos=cal.searchsorted(d)
    ev=rows('select date,m_factor,c_amount from adjust_events where symbol=? and date>=20160101 order by date, seq')
    prev=shift(c);prev[0]=c[0]
    for day,m,cash in ev:
        j=d.searchsorted(day)
        if 0<j<n:prev[j]=(prev[j]-cash*100)/m
    if np.any(prev<=0):raise ValueError(sym)
    scale=np.cumprod(np.r_[1,c[:-1]/prev[1:]])
    C=c*scale/100;H=h*scale/100;L=l*scale/100;O=o*scale/100
    cap=rows('select date,float_a_shares from share_capital where symbol=? order by date')
    if not len(cap):return
    mv=np.r_[0,cap[:,1]][cap[:,0].searchsorted(d,'right')]*c/1e10
    fin=rows('select avail_date,f242,f239,f264,report_date,f314 from financials where symbol=? and avail_date>0 and f242>0 order by avail_date,report_date')
    gd=g1=g2=top=flt=np.zeros(n)
    if len(fin):
        f314=fin[:,5]
        ann=np.where((f314>0)&(f314<991231),20000000.0+f314,0.0)
        known=np.maximum(fin[:,0],ann)
        order=np.lexsort((fin[:,4],known))
        fin=fin[order];known=known[order]
        k=known.searchsorted(d,'left')
        gd,g1,g2=[np.r_[0,fin[:,1]][np.maximum(k-j,0)] for j in range(3)]
        flt,top=[np.r_[0,fin[:,j]][k] for j in (2,3)]
    if not len(fin):return
    avail=np.r_[0,fin[:,0]][k];report=np.r_[0,fin[:,4]][k]
    prior=np.r_[0,fin[:,4]][np.maximum(k-1,0)]
    ok=(ii>=59)&(d>=20180101)&(mv>0)&(mv<=500)&~(gd>150000)
    if not ok.any():return
    M=lambda t:roll(C,t)
    m3,m5,m6,m10,m12,m13,m20,m24,m32,m60=map(M,[3,5,6,10,12,13,20,24,32,60])
    ch=np.diff(C,prepend=C[0]);mov=sma(abs(ch),1/14)
    rsi=np.where(mov>0,100*sma(ch.clip(0),1/14)/np.maximum(mov,1e-6),50)
    bavg=(C/m6+C/m24+C/m32)/3-1
    devadj=C/m20-1
    repair=cross(roll(C/m13-1,3),np.zeros(n))&(roll(roll(C/M(34)-1,3)<-.15,8,'sum')>1)
    start=(roll(bavg<=-.20,10,'max')>0)&cross(m3,m5)&(C<m60)
    turn=cross(C,m5)&(C>O)
    lift=(C>shift(C))&(C>O)&(v>=roll(v,5))
    avg=roll(a,20);vr=a/np.maximum(avg,1);dist=C/roll(H,250,'max')-1;r=C/np.maximum(shift(C,20),.0001)-1;dev=C/m20-1
    gate=ok&board.endswith('MAIN')&(ii>=259)&(gd>0)&(avg>=5e7)&(dist<=-.25)&(r<=.2)&(rsi<=75)&~((vr>=1.5)&(C<1.03*shift(C)))&(roll(H/C>=1.04,20,'sum')<2)
    base=ok&(mv<=150)&(gd>0)&(gd<=100000)&(ii>=259)&(avg>=5e7)
    ids=np.flatnonzero(base&np.isin(d,ends)&((dist<=-.25)|(rsi<=35)|(devadj<=-.08)|(bavg<=-.10)))

    if not len(ids):return
    between=lambda x,u,w:(x>=u)&(x<=w)
    tech=np.where(C>m20,8,3)+np.where(m5>m10,4,1)+3*(m10>m20)+np.select([between(dev,-.05,.1),between(dev,-.1,.15),dev<-.1],[10,7,4],2)+np.select([between(rsi,45,65),between(rsi,35,70)],[10,7],4)+np.select([between(vr,.6,1.5),between(vr,.3,2.5)],[5,3],1)
    bot=np.floor(np.clip(-40*dist,10,20))+np.select([r<=-.1,r<=0,r<=.1],[10,7,5],2)
    gr=gd/np.maximum(g1,1)-1;valid=(gd>0)&(g1>0)
    gp=np.where(valid,np.minimum(30,np.select([gr<=t for t in [-.1,-.05,0,.1,.25]],[30,26,22,16,12],8)+2*((gd<g1)&(g1<g2))),12)
    st=np.maximum.reduce([m5,m10,m20])<=1.08*np.minimum.reduce([m5,m10,m20])
    pb=between(roll(L,10,'min'),.97*m20,1.03*m20)&(C>=.98*m20)&(abs(dev)<=.15)
    duck=(m5>m10)&(m10>m20)&(m20>shift(m20,5))&(C>m60)&(C<=1.3*m60)
    score=tech+bot+gp+np.minimum(10,5*st+5*pb+5*duck)
    prefer=gate&between(dev,-.05,.02)&valid&(gr<0)&(st|pb)
    out=dict(date=d,gate=gate,score=score,dist=dist,prefer=prefer,mv=mv,gd=gd,gp=gp,g1=g1,g2=g2,gr=gr,report=report,prior=prior,avail=avail,tech=tech,bot=bot,bonus=score-tech-bot-gp,rsi=rsi,dev=devadj,bavg=bavg,r=r,vr=vr,st=st,pb=pb,duck=duck,price=c/100,stall=(vr>=1.5)&(C<1.03*shift(C)),fade=roll(H/C>=1.04,20,"sum")>=2,turn=turn,lift=lift)
    lim=np.where((board=='STAR')|((board=='CHINEXT')&(d>=20200824)),.2,.1)
    is_st=('ST' in str(name).upper()) or ('退' in str(name))
    if is_st:
        lim=np.where(~((board=='STAR')|((board=='CHINEXT')&(d>=20200824))),.05,lim)
    buy=ids+1;ix=buy.clip(max=n-1)
    good=(buy<n)&(pos[ix]==pos[ids]+1)&(o[ix]<np.floor(prev[ix]*(1+lim[ix])+.5))
    sell=np.minimum.accumulate(np.where(o>np.floor(prev*(1-lim)+.5),ii,n)[::-1])[::-1]
    df=pd.DataFrame({k:x[ids] for k,x in out.items()});df['symbol']=sym
    df['entry']=np.where(good,d[ix],0)
    for t in (5,20):
        ex=np.r_[sell,n][d.searchsorted(cal[(pos[ids]+1+t).clip(max=len(cal)-1)])]
        done=good&(ex<n)&(pos[ids]+1+t<len(cal));ex=ex.clip(max=n-1)
        df[f'exit{t}']=np.where(done,d[ex],0)
        df[f'r{t}']=np.where(done,O[ex]/O[ix]-1-.003,np.nan)
    for key,signal in dict(repair=repair,start=start,turn=turn,lift=lift).items():
        nextbar=np.minimum.accumulate(np.where(signal,ii,n)[::-1])[::-1]
        j=np.r_[nextbar,n][ids+1]
        keep=(j<n)&(pos[j.clip(max=n-1)]<=pos[ids]+20)
        df[key+'date']=np.where(keep,d[j.clip(max=n-1)],0)
        ix=(j+1).clip(max=n-1)
        entered=keep&(j+1<n)&(pos[ix]==pos[j.clip(max=n-1)]+1)&(o[ix]<np.floor(prev[ix]*(1+lim[ix])+.5))
        ex=np.r_[sell,n][np.minimum(n,pos.searchsorted(pos[ix]+20))]
        done=entered&(ex<n);ex=ex.clip(max=n-1)
        df[key+'exit']=np.where(done,d[ex],0)
        df[key+'ret']=np.where(done,O[ex]/O[ix]-1-.003,np.nan)
    return df
if __name__=='__main__':
    week=pd.to_datetime(cal.astype(str)).to_period('W-FRI')
    ends=cal[~week.duplicated(keep='last')]
    pool=[]
    for i,(sym,board,name) in enumerate(db.execute("select symbol,board,name from stocks where board in ('SH_MAIN','SZ_MAIN') order by symbol").fetchall()):
        if i%500==0:print(i,flush=True)
        x=calc(sym,board,name or '')
        if x is not None:pool.append(x)
    z=pd.concat(pool,ignore_index=True)
    z['tie']=z.dist.round(3)
    z=z.sort_values(['date','score','tie','symbol'],ascending=[True,False,True,True])
    z.to_csv('features.csv.gz',index=False,compression=dict(method='gzip',compresslevel=1))
    print(len(z),z.date.max())
