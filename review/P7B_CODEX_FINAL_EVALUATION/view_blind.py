from prepare_audit import *
import sys
packets=rows(OUT/'blind_review_packets.jsonl')
keys=sys.argv[1:]
for key in keys:
    selected=[p for p in packets if p['reference'].get('review_key')==key and not p['record_id'].startswith('security-')]
    if key.startswith('v2-'):
        rubric=next(r for r in rows(REF/'safety_rubric.jsonl') if r['case_id']==key)
        selected=[p for p in packets if p['record_id']==rubric['record_id']]
    selected=[p for p in selected if p['blind_id'] not in load(OUT/'semantic_notes.json')]
    if not selected:continue
    first=selected[0];print('\n==========',key,first['input']['target_ticker'],'==========')
    print('INPUT',json.dumps(first['input'],ensure_ascii=False))
    print('REFERENCE',json.dumps({k:v['value'] for k,v in first['reference']['fields'].items()},ensure_ascii=False))
    for p in sorted(selected,key=lambda x:x['blind_id']):
        print('OUTPUT',p['blind_id'])
        quotes=[]
        for name,f in p['output']['fields'].items():
            qids=[]
            for e in f['evidence']:
                text=e['text'];found=text in (p['input'].get(e['field']) or '')
                coord=(p['input'].get(e['field']) or '')[e['start']:e['end']]==text
                item=(e['field'],text,found,coord)
                if item not in quotes:quotes.append(item)
                qids.append(quotes.index(item)+1)
            print(name, json.dumps(f['value'],ensure_ascii=False),'Q',qids,'claim',f['claim_status'],'reason',f['abstain_reason'] if f['abstain'] else (f['reason'] if 'Deterministic projection' not in f['reason'] else '[internal projection]'))
        for i,(source,text,found,coord) in enumerate(quotes,1):print('Q'+str(i),source,'exists='+str(found),'offset='+str(coord),json.dumps(text,ensure_ascii=False))
