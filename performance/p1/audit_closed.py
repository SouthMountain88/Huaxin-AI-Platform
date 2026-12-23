from pathlib import Path
import csv, json,collections
D=Path('evidence/phase5/final-p1')
def get(n):return list(csv.DictReader((D/(n+'.csv')).open(encoding='utf-8-sig')))
b=get('batches')

import hashlib, datetime
src=[(D/x).read_bytes() for x in ['live.jsonl','live-b.jsonl']]
runs=[[json.loads(t) for t in s.splitlines()] for s in src]
events=sum(runs,[])
def rows(a,k):return [x for x in a if x['event']==k]
assert rows(events,'carry')[0]['prior_sha']==hashlib.sha256(src[0]).hexdigest()
assert [x['batch'] for x in rows(events,'open')]==list(range(1,25))
assert [x['batch'] for x in rows(events,'close')]==list(range(1,24))
assert json.loads((D/'summary.json').read_text())['ledger_verified']
audit=[]
for a in runs:
 db=rows(a,'final_db')[0]
 paid=[x for x in db['rows'] if x['status']=='succeeded']
 reject=[x for x in db['rows'] if x['status']=='rejected']
 assert all(x['error_type']=='busy' and x['total_tokens'] is None for x in reject)
 assert len(db['rows'])==len({x['rid'] for x in db['rows']})==len(paid)+len(reject)
 assert all(x['token_source']=='actual' for x in paid)
 assert db['daily']==[len(paid),sum(x['total_tokens'] for x in paid)]
 assert [x for e in rows(a,'database') for x in e['rows']]==paid
 assert all(x['differences']==0 for x in rows(a,'database'))
 m=rows(a,'monitor')
 last=m[-1]
 assert last['idle'] and not last['gw'] and not any(sum(q) for q in last['queues'])
 direct=[x for x in rows(a,'request') if b[x['batch']-1]['path']=='direct']
 assert sum(x['actual'] for x in rows(a,'close'))==db['daily'][1]+sum(x['tokens'] for x in direct)
 print(datetime.datetime.fromtimestamp(last['sample_time']), last['temperatures'])
 audit.append(dict(closed=len(rows(a,'close')),actual=db['daily'],busy_rejections=len(reject),raw_differences=db['differences'],direct=len(direct),direct_tokens=sum(x['tokens'] for x in direct),last_gateway=last['gw'],last_queues=last['queues'],wal_delta=last['wal']-m[0]['wal'],pg_delta=[end-start for start,end in zip(m[0]['pg'],last['pg'])],last_sample=last['sample_time'],cleanup=rows(a,'after')[0]))
print([(x['actual'],x['direct_tokens'],x['pg_delta'],x['wal_delta']) for x in audit])
(D/'reconciliation.json').write_text(json.dumps(audit,indent=2))
for r in b:
 n=int(r['batch'])
 if n>24:continue
 req=[x for x in rows(events,'request') if x['batch']==n]
 busy=len(reject) if n==24 else 0
 peak=max((sum(y['utc']<=x['utc']<y['utc']+y['ms']/1000 for y in req) for x in req),default=None)
 r.update(client_inflight_peak=peak,busy_db=busy,db_reject_per_submission=busy/int(r['debits']) if r['path']!='direct' else None,client_cancelled=sum(x.get('error')=='CancelledError' for x in req))
with (D/'batches.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=b[0].keys());w.writeheader();w.writerows(b)
print([x.get('client_inflight_peak') for x in b[18:24]])
print(max(float(x['disk_pct']) for x in get('system')))
