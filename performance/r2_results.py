"""Reduce attended P1 evidence only. Never combine offline and live rows."""
import csv,math,json,statistics,re,hashlib
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
import sys
sys.path.insert(0,str(Path(__file__).parent/'p1r2'))
from verify import OUT

def read():
    data=[]
    for file in ('live-r.jsonl',):
        if (OUT/file).exists():
            rows=(OUT/file).read_bytes().splitlines(keepends=True)
            data.extend(json.loads(x) for x in rows if x.endswith(b'\n'))
    return data
def group(a,k):return [x for x in a if x['event']==k]
def save(name,rows):
    if not rows:return
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        w.writeheader()
        w.writerows(rows)
def percent(rows,key):
    v=sorted(x[key] for x in rows if x.get(key)!=None)
    d={key+'_n':len(v)}
    if v:
        for p in [50,95,99]:
            d[key+'_p'+str(p)]=round(v[math.ceil(p*len(v)/100)-1],3)
        d[key+'_max']=max(v)
        d[key+'_min']=min(v)
    return d
def resources(events,monitors):
    per=[]
    for n in range(1,33):
        starts=group(events[n],'open')
        if not starts:continue
        start=starts[0]['utc']
        end=(group(events[n],"close") or [{"utc":monitors[-1]['sample_time']}])[0]["utc"]
        before=[x for x in monitors if x['sample_time']<=start][-1:]
        during=[x for x in monitors if start<x["sample_time"]<=end]
        if not before or not during:continue
        left,right=before[-1],during[-1]
        if n==7: during=[r for r in during if r['batch']==7] or during
        def delta(label):
            def scalar(row):
                data=[float(x.rsplit(" ",1)[1]) for x in row['queue_hist'] if x.startswith('vllm:request_queue_time_seconds_'+label+'{')]
                return sum(data) if data else None
            a,b=scalar(left),scalar(right)
            if a!=None and b!=None and b>=a:return b-a
        count,total=delta("count"),delta("sum")
        rec=dict(batch=n,samples=len(during),queue_events=count,queue_mean_ms=total*1000/count if count and total!=None else None,
            kv_peak_pct=max(x["kv_peak"] for x in during)*100,preemptions=right["preemptions_delta"]-left["preemptions_delta"],
            peak_running=max(sum(y[0] for y in x["queues"]) for x in during),peak_waiting=max(sum(y[1] for y in x["queues"]) for x in during),
            gateway_peak=max(x["gw"] for x in during),gateway_last=right["gw"],pg_connections=max(x['pg'][0] for x in during),
            wal_bytes=right['wal']-left['wal'],cpu_peak_pct=max(x['host']['cpu_pct'] for x in during),
            rss_peak_mib=max(x['rss'] for x in during)/1048576,ram_peak_gib=max(x['host']['memory_used_bytes'] for x in during)/1073741824)
        for i,k in enumerate(['commits','inserts','updates','deletes'],1):rec[k]=right["pg"][i]-left["pg"][i]
        for i in range(4):
            cards=[next(c for c in x['cards'] if c['gpu_index']==i) for x in during]
            for k in ['temperature_c','power_w','utilization_pct','memory_used_bytes']:rec['gpu'+str(i)+'_'+k]=max(x[k] for x in cards)
        per.append(rec)
    save("resources.csv",per)

def analyze(a):
    events=defaultdict(list)
    for e in a:events[e.get('batch')].append(e)
    rows=list(csv.DictReader((Path(__file__).parent/'p1r2/approved.csv').open(encoding='utf-8-sig')))
    charges=[x for x in a if x['event'] in ['start','open','reserve','carry','tokenize','gateway','direct','close']]
    resources(events,group(a,'monitor'))
    save('ledger.csv',charges)
    save('requests.csv',group(a,'request'))
    save('history.csv',group(a,'history'))
    devices=[];system=[]
    for e in group(a,'monitor'):
        t=dict(utc=e['sample_time'],batch=e['batch'])
        for card in e['cards']:
            devices.append(t|{k:v for k,v in card.items() if k!='processes'})
        system.append(t|e['host']|{k:e.get(k) for k in ('rss','read_bytes','write_bytes','gw','pg_active','wal','kv_peak','preemptions_delta','waiting_growth_seconds','queue_hist')}|dict(zip(('pg_connections','commits','inserts','updates','deletes'),e.get('pg',[])))|dict(llm_running=e['queues'][0][0],llm_waiting=e['queues'][0][1],queues=e["queues"]))
    save('gpu.csv',devices);save('system.csv',system)
    known={}
    for e in group(a,'database')+group(a,'final_db'):
        known.update({x["rid"]:x for x in e["rows"]})
    save('database.csv',list(known.values()))
    summaries=[];metrics=[]
    for r in rows:
        n=int(r['batch'])
        b=events[n]
        status='CLOSED' if group(b,'close') else 'INCOMPLETE' if group(b,'open') else 'NOT RUN'
        key=dict(batch=n,scene=r['scene'],path=r['path'],tier=r['concurrency'],status=status)
        order=group(b,'request')
        settled=[known[x['rid']] for x in group(b,'reserve') if x['rid'] in known]
        duration=group(b,'work')
        seconds=duration[-1]['seconds'] if duration else None
        if n==1:
            order=[dict(ok=x['status']=='succeeded',kind=x['model_id'],ip=x['input_tokens'],op=x['output_tokens'],tokens=x['total_tokens'],ms=x['latency_ms'],ttft_ms=x['ttft_ms'],rid=x['rid']) for x in settled]
        for x in order:
            if r["scene"]=="image-text": x['kind']="image" if x.get('images') else 'text'
            if r['scene']=='summary':x['kind']='merge' if x.get('step')==2 else 'segment'
            if r['scene']=='web-service' and x['kind']=='llm':
                x['kind']=['web-short','web-medium','web-image','api','service'][x['idx']%5]
        done=[x for x in order if x['ok']]
        rejected=sum(x.get('http')==429 for x in order)
        all_ok=status=='CLOSED'
        calls=len(group(b,'gateway'))+len(group(b,'direct'))
        entry=key|dict(debits=calls,probes=len(group(b,'tokenize')),client_observed=len(order),accepted=sum(x['status']!='rejected' for x in settled),db_success=sum(x['status']=='succeeded' for x in settled),responses_ok=len(done),http429=rejected,errors=len(order)-len(done)-rejected,token_reserved=sum(x['ip']+x['op'] for x in group(b,'reserve')),token_spent=group(b,'close')[0]['actual'] if all_ok else None,seconds=seconds)
        if seconds and all_ok:entry.update(transactions_s=int(r['transactions'])/seconds,success_rps=len(done)/seconds,output_tps=sum(x.get("op") or 0 for x in done)/seconds if any(x.get("op")!=None for x in done) else None)
        summaries.append(entry)
        for kind in sorted({x['kind'] for x in order}):
            part=[x for x in order if x['kind']==kind]
            good=[x for x in part if x['ok']]
            p=key|dict(kind=kind,n=len(part),success=len(good),rate=len(good)/len(part),limit_rate=sum(x.get('http')==429 for x in part)/len(part),errors=dict(Counter(x.get('error') for x in part if not x['ok'])),length_stops=sum(x.get('finish')=='length' for x in good))
            for k in ['ms','ttft_ms','tpot_ms','ip','op','tokens','visual','parse_ms','plan_ms']:p.update(percent(good,k))
            metrics.append(p)
    save('batches.csv',summaries);save('metrics.csv',metrics)
    seals=group(a,'ledger_seal')
    synced=None
    if seals and len(group(a,'start'))==len(seals):
        synced=True
        offset=0
        for seal in seals:
            chunk=charges[offset:offset+seal['count']]
            offset+=len(chunk)
            synced=synced and seal['count']==len(chunk) and seal['digest']==hashlib.sha256(''.join(json.dumps(x)+'\n' for x in chunk).encode()).hexdigest()
        synced=synced and offset==len(charges)
    final=group(a,'final_db')
    dbfinal=dict(daily=[sum(x["daily"][i] for x in final) for i in range(2)],differences=sum(x['differences'] for x in final)) if final else {}
    report=dict(closed=len(group(a,'close')),halts=group(a,'halt'),inference=len(group(a,'gateway'))+len(group(a,'direct')),probes=len(group(a,'tokenize')),reserved=sum(x['ip']+x['op'] for x in group(a,'reserve')),closed_tokens=sum(x['actual'] for x in group(a,'close')),db_daily=dbfinal.get('daily'),diff=dbfinal.get('differences'),ledger_verified=synced,monitor_samples=len(system),gpu_rows=len(devices),after=group(a,'after'))
    (OUT/'summary.json').write_text(json.dumps(report,indent=2))
    print({k:v for k,v in report.items() if k!='after'})

def observations(a):
    data=group(a,"image_probe")
    save("queue-events.csv",data)
    index=defaultdict(dict)
    for e in data:index[e['rid']][e['phase']]=e
    for e in group(a,"server"):index[e["rid"]][e["stage"]]=e
    req={x.get('rid'):x for x in group(a,'request') if x.get('rid')}
    photos=[]
    for rid,x in index.items():
        if not ('enter' in x or 'reject' in x):continue
        def delta(start,end):
            if start in x and end in x:return round((x[end]['utc']-x[start]['utc'])*1000,3)
        enter=x.get('enter',{})
        timing=req.get(rid,{})
        job=x.get('worker',{})
        photos.append(dict(batch=next(iter(x.values()))['batch'],rid=rid,images=job.get("images",timing.get('images')),wait_ms=x.get('slot',{}).get('wait_ms'),decode_ms=job.get('decode_ms'),active=x.get('slot',{}).get('active'),waiting=enter.get('waiting'),queued_bytes=enter.get('queued_bytes'),error=x.get('reject',{}).get('reason'),worker=job.get('status'),released='free' in x,pre_ms=delta('received','sent'),upstream_visible_ms=delta('sent','visible'),client_ttft_ms=timing.get("ttft_ms"),end_ms=timing.get("ms"),http=timing.get("http")))
    save("image-requests.csv",photos)
    agg=[]
    for n in sorted({x['batch'] for x in photos}):
        part=[x for x in photos if x['batch']==n]
        ev=[x for x in data if x['batch']==n and 'active' in x]
        r=dict(batch=n,n=len(part),peak_slots=max((x["active"] for x in ev),default=None),last_active=ev[-1]['active'] if ev else None,peak_waiting=max((x.get("waiting",0) for x in ev),default=None),peak_bytes=max((x.get("queued_bytes",0) for x in ev),default=None),queue_timeout=sum(x["error"]=="image_queue_timeout" for x in part),busy=sum(x["error"] in ("image_queue_full","image_queue_bytes","busy") for x in part),decode_timeout=sum(x["worker"]=="timeout" for x in part))
        for k in ("wait_ms","decode_ms","pre_ms","upstream_visible_ms","client_ttft_ms","end_ms"):r.update(percent(part,k))
        agg.append(r)
    save("image-summary.csv",agg)
    from outcomes import reduce_events
    rows=reduce_events(a)
    save("reconciliation.csv",rows)
    save("cleanup.csv",group(a,"after"))
    print(Counter((r["status"],r["source"],r['layer']) for r in rows))
    print("Known total",sum(r["tokens"] for r in rows if r["tokens"]!=None))

if __name__=="__main__":
    a=read()
    if group(a,"open"):
        analyze(a)
        observations(a)
