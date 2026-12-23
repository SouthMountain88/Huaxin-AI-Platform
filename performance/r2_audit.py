from pathlib import Path
import csv, json,collections
D=Path('evidence/phase5/final-p1r2')
def get(n):return list(csv.DictReader((D/(n+'.csv')).open(encoding='utf-8-sig')))
b=get('batches')


a=[json.loads(t) for t in (D/"live-r.jsonl").read_bytes().splitlines(keepends=True) if t.endswith(b'\n')]
def events(name):return [x for x in a if x['event']==name]
rec=get('reconciliation')
plan=list(csv.DictReader(Path("performance/p1r/approved.csv").open(encoding="utf-8-sig")))
audit=[]
for p,r in zip(plan,b):
 n=int(p['batch'])
 q=[x for x in rec if int(x['batch'])==n]
 def num(k):return int(r[k] or 0)
 def total(d):return sum(int(x['tokens']) for x in q if (x['gateway']=='bypass')==d and x['tokens'])
 missing=sum(not x['tokens'] for x in q)
 gateway=[x for x in q if x['gateway']!='bypass']
 audit.append(dict(batch=n,status=r['status'],tier=p['concurrency'],inference=num('debits'),tokenizer=num('probes'),known_gateway=total(False),known_direct=total(True),no_usage=missing,unreleased_or_unverified=sum(x['released']!='True' for x in gateway),cap=int(p['total_tokens']),reserved=num('token_reserved'),within_cap=num('debits')<=int(p['inference']) and num('probes')<=int(p['tokenize']) and max(total(True)+total(False),num('token_reserved'))<=int(p['total_tokens']),unique_submissions=len(set(x['cid'] for x in q))==len(q)==num('debits'),closed_match=not missing and total(False)+total(True)==num('token_spent') if r['status']=='CLOSED' else None))
with (D/'batch-audit.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(audit[0]));w.writeheader();w.writerows(audit)
print('issues',[x for x in audit if x['status']!='NOT RUN' and (not x['within_cap'] or not x['unique_submissions'] or not x['closed_match'] or x['unreleased_or_unverified'])])
print({k:sum(x[k] for x in audit) for k in ('inference','tokenizer','known_gateway','known_direct','no_usage','unreleased_or_unverified','reserved')})
print('daily',[(x['batch'],x['daily'],x['differences']) for x in events('database')[-1:]])

phases=collections.defaultdict(dict)
for x in events('server'):
 phases[x['rid']][x['stage']]=x['utc']
for x in events('image_probe'):
 if x['phase']=='visible':phases[x['rid']]['visible']=x['utc']
stages=[]
for row in rec:
 if row['gateway']=='bypass':continue
 t=phases[row['rid']]
 def interval(x,y):
  return round((t[y]-t[x])*1000,3) if x in t and y in t else None
 stages.append(dict(batch=row['batch'],rid=row['rid'],received=t.get('received'),registered=t.get('registered'),sent=t.get('sent'),terminal=t.get('terminal'),pre_ms=interval('received','sent'),upstream_visible_ms=interval('sent','visible'),db_end_ms=interval('received','terminal')))
def save(name,rows):
 if rows:
  with (D/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
   w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
save("stages",stages)
peaks=[]
for row in b:
 part=[x for x in stages if x['batch']==row['batch']]
 if not part:continue
 def peak(k):
  pts=sorted(v for x in part if x[k] and x['terminal'] for v in [(x[k],1),(x['terminal'],-1)])
  a=p=0
  for _,d in pts:a+=d;p=max(p,a)
  return p
 peaks.append(dict(batch=row['batch'],received_to_terminal=peak('received'),registered_to_terminal=peak('registered'),sent_to_terminal=peak('sent'),no_terminal=sum(not x['terminal'] for x in part)))
save('overlap',peaks)
print(peaks[-1:])

import math
waves=[]
def describe(rows):
 r={}
 for name in ['ttft_ms','ms','op','ip','tpot_ms']:
  vals=sorted(x[name] for x in rows if x.get(name)!=None)
  for p in (50,95,99):
   if vals:r[name+'_p'+str(p)]=round(vals[math.ceil(len(vals)*p/100)-1],3)
 return r
steady=[]
for i in range(20,25):
 if b[i-1]['status']!='CLOSED':continue
 rr=sorted([x for x in events('request') if x['batch']==i],key=lambda x:x['utc'])
 assert len(rr)==30 and all(x['ok'] for x in rr)
 steady.extend(rr)
 for start in (0,10,20):
  rows=rr[start:start+10]
  assert len({x['idx'] for x in rows})==10
  waves.append(dict(batch=i,wave=start//10+1,first=rows[0]['utc'],span_s=max(x['utc']+x['ms']/1000 for x in rows)-rows[0]['utc'],n=len(rows),output=sum(x['op'] for x in rows),**describe(rows)))
save('waves',waves)
if steady:
 active=sum(float(x["seconds"]) for x in b if x['scene']=='steady' and x['status']=='CLOSED')
 elapsed=max(x['utc']+x['ms']/1000 for x in steady)-min(x['utc'] for x in steady)
 print(len(steady),describe(steady),active,elapsed,len(steady)/active,len(steady)/elapsed,sum(x['op'] for x in steady)/active,max(x['span_s'] for x in waves))



def f(v):return f'{float(v):.2f}' if v else '—'
def pct(x,k):
 return '/'.join(f(x[k+'_p'+str(i)]) for i in (50,95,99)) if x[k+'_n']!='0' else '—'
lines=[]
def append_row(line):lines.append(line)
append_row('|批|场景 / 链路 / 目标并发|模型|成功/观测|输入/输出 P50|首字 P50/95/99 ms|完整 P50/95/99 ms|TPOT P50 ms|批成功请求/s|批输出 Token/s|')
append_row('|---|---|---|---|---|---|---|---|---|---|')
last=0
for x in get('metrics'):
 n=int(x['batch'])
 r=b[n-1]
 append_row('|'+ '|'.join([str(n),r['scene']+' / '+r['path']+' / '+r['tier'],x['kind'],x['success']+'/'+x['n'],(x['ip_p50'] or '—')+'/'+(x['op_p50'] or '—'),pct(x,'ttft_ms'),pct(x,'ms'),f(x['tpot_ms_p50']),f(r['success_rps']) if n!=last else '同批',f(r['output_tps']) if n!=last and r['output_tps']!='0.0' else '—'])+'|')
 last=n
(D/'matrix.md').write_text('\n'.join(lines)+'\n',encoding='utf8')