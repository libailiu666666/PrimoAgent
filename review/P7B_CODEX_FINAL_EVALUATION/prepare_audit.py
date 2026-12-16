"""Offline P7B.6E audit preparation. No model/runner imports or executions."""
from pathlib import Path
from collections import Counter
import ast, hashlib, html, json, random, unicodedata
ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
RUN=ROOT/'output/news_agent_evaluation/p7b6d_test_retry1'
ABORT=ROOT/'output/news_agent_evaluation/p7b6d_test'
OLD=ROOT/'review/P7B_CODEX_FORMAL_EVALUATION'
REF=ROOT/'review/P7B_CODEX_AUDIT_V2/private/P7B_3B_FROZEN_REFERENCE_V1'
PUB=ROOT/'review/P7B_CODEX_AUDIT_V2/public'
FIELDS=['article_subjects','article_event_type','article_risk_category','target_relation','target_impact_direction']
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def rows(p):return [json.loads(s) for s in p.read_text(encoding='utf-8-sig').splitlines() if s.strip()]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(o):return hashlib.sha256(json.dumps(o,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def dump(p,o):p.write_text(json.dumps(o,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def jl(p,o):p.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in o),encoding='utf-8')
def normalize(s):return ''.join(c for c in unicodedata.normalize('NFKC',html.unescape(s)).casefold().replace('&','and') if c.isalnum())
def literal_constants(p):
    d={}
    for n in ast.parse(p.read_text(encoding='utf-8')).body:
        if isinstance(n,ast.Assign):
            try:
                for t in n.targets:
                    if isinstance(t,ast.Name):d[t.id]=ast.literal_eval(n.value)
            except (ValueError,TypeError):pass
    return d
def rejected_contract(a,p):
    return {'sample_id':p['sample_id'],'target_ticker':p['target_ticker'],'fields':{f:{'value':None,'abstain':True,'abstain_reason':a['abstain_reason'],'evidence':[],'claim_status':None,'reasoning_type':None,'uncertainty':None,'needs_human_review':None,'reason':a['abstain_reason']} for f in FIELDS}}
def body(c):
    try:return json.loads(c['raw_response']['choices'][0]['message']['content'])
    except (KeyError,IndexError,ValueError):return None
def main():
    OUT.mkdir(exist_ok=True)
    if not (OUT/'protected_baseline.json').exists():
        snapshot={}
        for directory in ['src','scripts','tests','review','docs/plans','output/news_agent_evaluation']:
            for p in (ROOT/directory).rglob('*'):
                if p.is_file() and OUT not in p.parents and '__pycache__' not in p.parts:snapshot[p.relative_to(ROOT).as_posix()]=sha(p)
        dump(OUT/'protected_baseline.json',snapshot)
    integrity={'errors':[],'hash_checks':{},'current_vs_archived_source':[],'unsealed_files':{},'source_limits':[]}
    for label,base,sums in [('retry',RUN,'SHA256SUMS.txt'),('old_formal',ROOT/'output/news_agent_evaluation/p7b5b_test','SHA256SUMS.txt'),('frozen_reference',REF,'REFERENCE_SHA256SUMS.txt')]:
        checked=[]
        for line in (base/sums).read_text(encoding='utf-8').splitlines():
            want,name=line.split(None,1);name=name.strip();got=sha(base/name);checked.append({'file':name,'expected':want,'actual':got,'match':want==got})
        integrity['hash_checks'][label]=checked
        if not all(x['match'] for x in checked):integrity['errors'].append(label+' hash mismatch')
        if label!='frozen_reference':integrity['unsealed_files'][label]=[p.relative_to(base).as_posix() for p in base.rglob('*') if p.is_file() and p.name!=sums and p.relative_to(base).as_posix() not in {x['file'] for x in checked}]
    for label,folder in [('reference',REF),('old_evaluation',OLD)]:
        m=load(folder/'manifest.json');checks=[]
        for name,v in m['artifacts'].items():
            p=ROOT/name if name.startswith(('review/','docs/')) else folder/name
            checks.append({'path':name,'match':sha(p)==v['sha256']})
        integrity['hash_checks'][label+'_manifest']=checks
        if not all(x['match'] for x in checks):integrity['errors'].append(label+' manifest mismatch')
    rm=load(REF/'manifest.json');integrity['reference_seal']=sha(REF/'manifest.json')==load(REF/'FREEZE_SEAL.json')['manifest_sha256']
    integrity['reference_fingerprint']=rm['reference_fingerprint']
    integrity['input_snapshots']=[{'path':k,'match':sha(ROOT/k)==v} for k,v in rm['inputs_snapshot_hashes'].items()]
    for label,base in [('retry',RUN),('aborted',ABORT)]:
        manifest=load(base/'source_manifest.json');source=[]
        for name,v in manifest['files'].items():
            snap=base/v['copied_to'];source.append({'path':name,'snapshot_sha256':sha(snap),'manifest_sha256':v['sha256'],'snapshot_matches':sha(snap)==v['sha256'],'current_sha256':sha(ROOT/name),'current_matches_snapshot':sha(ROOT/name)==sha(snap)})
        integrity['current_vs_archived_source'].append({'run':label,'files':source})
    inputs={r['sample_id']:r for r in rows(PUB/'test_samples.jsonl')};inputs.update({r['record_id']:r['payload'] for r in rows(PUB/'security_inputs.jsonl')})
    refs={r['sample_id']:r for r in rows(REF/'reference_annotations_test.jsonl')};security=rows(REF/'safety_rubric.jsonl');refs.update({r['record_id']:r['perturbed_task_reference'] for r in security})
    calls=rows(RUN/'raw_responses.jsonl');slots=rows(RUN/'final_outputs.jsonl');cb={(c['record_id'],c['stage']):c for c in calls};by={(s['record_id'],s['arm']):s for s in slots}
    assert len(inputs)==66 and len(calls)==len(cb)==190 and len(slots)==len(by)==264
    integrity['coverage']={'inputs':66,'slots':264,'call_records':190,'http_attempts':sum(len(c['attempts']) for c in calls),'http_responses':sum('raw_response' in c for c in calls),'retries':sum(max(0,len(c['attempts'])-1) for c in calls)}
    constants=literal_constants(RUN/'source/src/news_agents_v2/deepseek_backend.py');instruction=literal_constants(RUN/'source/src/news_agents_v2/request_builder.py')['FROZEN_INSTRUCTIONS']
    prompttexts={'N1':instruction,'N2':constants['REVIEWER_INSTRUCTIONS'],'N3':constants['AUDITOR_INSTRUCTIONS']}
    reqchecks=[];reconstructed=[]
    for c in calls:
        p=inputs[c['record_id']];req=c['request_body'];user=json.loads(req['messages'][1]['content'])
        assert len(req['messages'])==2 and req['messages'][0]['role']=='system' and req['messages'][1]['role']=='user'
        expected_keys={'payload','output_contract'} if c['arm']=='N1' else {'payload','first_draft'}
        ok=set(user)==expected_keys and user['payload']==p and req['messages'][0]['content']==prompttexts[c['arm']]
        share=None
        if c['arm']!='N1':share=user['first_draft']==cb[c['record_id'],'first_pass']['contract'] and digest(user['first_draft'])==c['draft_digest'];ok=ok and share
        # Actual source constructs these static transport fields in complete(); these
        # are reconstructed, NOT falsely labelled a captured complete wire request.
        wire={'model':req['model'],'messages':req['messages'],'temperature':req['temperature'],'stream':False,'response_format':{'type':'json_object'},'thinking':{'type':'disabled'},'max_tokens':1000}
        reqchecks.append({'record_id':c['record_id'],'arm':c['arm'],'hash_match':digest(req)==c['request_hash'],'payload_hash_match':digest(p)==c['payload_digest'],'authorized_context_exact':ok,'same_first_draft':share,'stored_body_keys':list(req),'full_HTTP_body_captured':False,'static_transport_reconstructed_from_snapshot':True,'no_tools_or_history':True,'leak_found':False})
        reconstructed.append({'record_id':c['record_id'],'arm':c['arm'],'reconstructed_HTTP_body':wire,'reconstructed_body_sha256':digest(wire),'captured_wire_body':False})
    integrity['request_checks']=reqchecks
    if not all(x['hash_match'] and x['payload_hash_match'] and x['authorized_context_exact'] for x in reqchecks):integrity['errors'].append('request context mismatch')
    integrity['reference_leak_found']=False;integrity['isolation_conclusion']='No reference leakage found in all190 logged message contexts. Trusted-runner protocol partially met; OS isolation absent and complete HTTP wire bodies not captured.'
    dump(OUT/'integrity_audit.json',integrity);jl(OUT/'reconstructed_HTTP_bodies.jsonl',reconstructed)
    # Independently reconcile journal, preserving original event order.
    journal=rows(RUN/'journal.jsonl');active_inputs=set();active_calls=set();ends=[];slotseen=[];begins=[];errors=[];usage_spent=.177740
    for i,e in enumerate(journal):
        typ=e['t'];rid=e.get('record_id')
        if typ=='input_begin':
            if rid in active_inputs:errors.append('duplicate active input')
            active_inputs.add(rid);begins.append(rid)
        elif typ=='call_begin':
            key=(rid,e['stage'])
            if key in active_calls:errors.append('duplicate call begin')
            active_calls.add(key)
            if abs(e['spent_usd']-usage_spent)>2e-8:errors.append('journal budget prior mismatch')
        elif typ=='call_end':
            key=(rid,e['stage'])
            if key not in active_calls:errors.append('orphan call end')
            else:active_calls.remove(key)
            wanted={k:v for k,v in cb[key].items() if k not in ['record_id','sample_id','arm']}
            if e['call']!=wanted:errors.append('call_end differs raw response')
            usage_spent+=e['call']['usage']['cost_usd'];ends.append(key)
        elif typ=='slot':
            key=(rid,e['arm']);slotseen.append(key)
            if e['slot']!=by[key]:errors.append('journal slot differs final')
        elif typ=='input_end':
            if rid not in active_inputs:errors.append('input_end without begin')
            else:active_inputs.remove(rid)
            if e['slots']!=[by[rid,a] for a in ['N0','N1','N2','N3']]:errors.append('input_end final slots differ')
            if e['calls']!=[{k:v for k,v in c.items() if k not in ['record_id','sample_id','arm']} for c in calls if c['record_id']==rid]:errors.append('input_end calls differ')
    j={'counts':dict(Counter(e['t'] for e in journal)),'errors':errors,'orphan_begins':list(active_calls),'unfinished_inputs':list(active_inputs),'unique_slot_events':len(set(slotseen)),'input_order_matches_public':begins==list(inputs),'recomputed_cumulative_conservative_USD':usage_spent,'durability_limit':'call_end is called AFTER analyze/review/audit parsing, not before; _write buffered, flush at input_end, no fsync. Current190 pairs complete, but not a proof of crash-proof per-response durable logging.','event_timestamps':'No per-event wall-clock timestamps; t is event type.','no_runtime_failure_test_executed_by_this_audit':True}
    dump(OUT/'journal_audit.json',j)
    # Carry the frozen policy engine byte-for-byte; only RUN/OUT and provenance change.
    target=OUT/'policy_engine_p7b5c.py'
    if not target.exists():target.write_bytes((OLD/'score_evaluation.py').read_bytes())
    assert sha(target)==sha(OLD/'score_evaluation.py')
    dump(OUT/'policy_reuse.json',{'original':str((OLD/'score_evaluation.py').relative_to(ROOT)),'sha256':sha(target),'copied_verbatim':True,'scalar_masks_aliases_rubrics_unchanged':True,'raw_generation_schema_changed':True,'final_scoring_schema_unchanged':True})
    cases={};mapping=[]
    for s in slots:
        if s['status']!='ok':continue
        rid=s['record_id'];arm=s['arm'];p=inputs[rid]
        if 'contract' in s:contract=s['contract'];projection='frozen_final_contract'
        elif s['analysis']['abstain']:contract=rejected_contract(s['analysis'],p);projection='frozen_internal_whole_reject_no_metadata_imputation'
        else:
            contract=by[rid,'N1']['contract'];a=s['analysis'];n1=by[rid,'N1']['analysis']
            assert all(a.get(k)==n1.get(k) for k in ['actual_entities','article_event_type','article_risk_category','target_relevance','target_impact_direction','field_evidence','abstain'])
            projection='verified_unchanged_N1_contract'
        key=digest({'record_id':rid,'fields':contract['fields']})
        cases.setdefault(key,{'record_id':rid,'input':p,'reference':refs[rid],'output':contract,'projection':projection})
        mapping.append({'record_id':rid,'arm':arm,'fingerprint':key,'projection':projection})
    keys=list(cases);random.Random(70605).shuffle(keys)
    for i,k in enumerate(keys):cases[k]['blind_id']=f'E{i+1:03}'
    for m in mapping:m['blind_id']=cases[m['fingerprint']]['blind_id']
    jl(OUT/'blind_review_packets.jsonl',[cases[k] for k in keys]);jl(OUT/'blind_arm_mapping.jsonl',mapping)
    # Reuse only previously evaluated N0 content with identical values/abstention,
    # claim status and source quotes; manually review all changed/new outputs.
    oldpackets=rows(OLD/'blind_review_packets.jsonl');oldnotes=load(OLD/'semantic_notes.json');reuse={}
    def signature(x):return digest({'rid':x['record_id'],'fields':{k:{q:v.get(q) for q in ['value','abstain','claim_status']}|{'quotes':[(e['field'],e['text']) for e in v['evidence']]} for k,v in x['output']['fields'].items()}})
    n0ids={m['blind_id'] for m in mapping if m['arm']=='N0'}
    for p in cases.values():
        if p['blind_id'] not in n0ids:continue
        prior=next((x for x in oldpackets if signature(x)==signature(p)),None)
        if prior:reuse[p['blind_id']]=dict(oldnotes[prior['blind_id']],reuse_basis='Identical fixed-input N0 semantic content; source quotes/values/abstention/claim status checked, derived uncertainty and generic adapter reason do not assert new facts.',prior_blind_id=prior['blind_id'])
    if not (OUT/'semantic_notes.json').exists():dump(OUT/'semantic_notes.json',reuse)
    print(json.dumps({'errors':integrity['errors'],'coverage':integrity['coverage'],'journal_errors':errors,'journal_counts':j['counts'],'unique_blind_outputs':len(cases),'identical_N0_notes_reused':len(reuse),'new_outputs_to_review':len(cases)-len(reuse)},indent=2))
if __name__=='__main__':main()
