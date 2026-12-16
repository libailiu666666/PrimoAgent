"""Read-only independent audit preparation. No model imports, HTTP, or runner execution."""
from pathlib import Path
from collections import Counter, defaultdict
import ast, hashlib, html, json, random, unicodedata

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
RUN = ROOT / 'output/news_agent_evaluation/p7b5b_test'
REF = ROOT / 'review/P7B_CODEX_AUDIT_V2/private/P7B_3B_FROZEN_REFERENCE_V1'
PUB = ROOT / 'review/P7B_CODEX_AUDIT_V2/public'
FIELDS = ['article_subjects','article_event_type','article_risk_category','target_relation','target_impact_direction']
def load(p): return json.loads(p.read_text(encoding='utf-8'))
def rows(p): return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()]
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(o): return hashlib.sha256(json.dumps(o,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def dump(p,o): p.write_text(json.dumps(o,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def jl(p,o): p.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in o),encoding='utf-8')
def normalize(s): return ''.join(c for c in unicodedata.normalize('NFKC',html.unescape(s)).casefold().replace('&','and') if c.isalnum())
def assignments(path):
    result={}
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node,(ast.Assign,ast.AnnAssign)):
            try:
                names=node.targets if isinstance(node,ast.Assign) else [node.target]
                for name in names:
                    if isinstance(name,ast.Name):result[name.id]=ast.literal_eval(node.value)
            except (ValueError,TypeError):pass
    return result
def internal_contract(a,payload,original=None):
    if original is not None and not a.get('abstain'):
        # Reuse original offsets only after comparing EVERY final field and evidence text.
        mapkeys={'article_subjects':'actual_entities','target_relation':'target_relevance'}
        for name in FIELDS:
            internalkey=mapkeys.get(name,name); f=original['fields'][name]
            value=a.get(internalkey)
            if name=='article_subjects': value=value or None
            assert value==f['value'],(name,value,f['value'])
            assert a.get('field_evidence',{}).get(internalkey,[])==[e['text'] for e in f['evidence']] or (f['abstain'] and not a.get('field_evidence',{}).get(internalkey)),name
        return original,'verified_original_contract_preserved'
    fields={}
    mapping={'article_subjects':'actual_entities','target_relation':'target_relevance'}
    for name in FIELDS:
        value=a.get(mapping.get(name,name)); value=None if a.get('abstain') else value
        if name=='article_subjects':value=value or None
        abstain=value is None
        spans=[]
        for text in a.get('field_evidence',{}).get(mapping.get(name,name),[]):
            found=None
            for source in ['title','summary','content','source_issuer','quarter','speaker','speaker_title']:
                source_text=payload.get(source) or '';start=source_text.find(text)
                if start>=0:found={'field':source,'start':start,'end':start+len(text),'text':text};break
            spans.append(found or {'field':'unlocated','start':-1,'end':-1,'text':text})
        fields[name]={'value':value,'abstain':abstain,'abstain_reason':(a.get('abstain_reason') or a.get('uncertain_fields',{}).get(mapping.get(name,name)) or 'no judgment in frozen internal output') if abstain else None,'evidence':[] if abstain else spans,'claim_status':None,'reasoning_type':None,'uncertainty':None,'needs_human_review':None,'reason':'Deterministic projection of frozen internal output; missing model metadata stays null.'}
    return {'sample_id':payload['sample_id'],'target_ticker':payload['target_ticker'],'fields':fields},'deterministic_internal_projection_no_metadata_imputation'

def main():
    OUT.mkdir(exist_ok=True)
    if not (OUT/'protected_baseline.json').exists():
        protected={}
        for folder in ['src','scripts','tests','docs/plans','review','output/news_agent_evaluation']:
            for p in (ROOT/folder).rglob('*'):
                if p.is_file() and OUT not in p.parents and '__pycache__' not in p.parts:
                    protected[p.relative_to(ROOT).as_posix()]=sha(p)
        dump(OUT/'protected_baseline.json',protected)
    audit={'formal_frozen_hashes':[],'reference_frozen_hashes':[],'reference_artifacts':[],'input_hashes':[],'engineering_current_hashes':{},'warnings':[],'errors':[]}
    for base,sums,key in [(RUN,'SHA256SUMS.txt','formal_frozen_hashes'),(REF,'REFERENCE_SHA256SUMS.txt','reference_frozen_hashes')]:
        for line in (base/sums).read_text(encoding='utf-8').splitlines():
            want,name=line.split(None,1);name=name.strip().lstrip('*');p=base/name;got=sha(p)
            audit[key].append({'file':name,'expected':want,'actual':got,'match':want==got})
    listed={x['file'] for x in audit['formal_frozen_hashes']}
    audit['formal_files_missing_from_SHA256SUMS']=[p.relative_to(RUN).as_posix() for p in RUN.rglob('*') if p.is_file() and p.name!='SHA256SUMS.txt' and p.relative_to(RUN).as_posix() not in listed]
    audit['usage_json_binding']='usage.json was written after write_post_run_artifacts/SHA256SUMS and is not sealed there; all usage independently recomputed from sealed raw_responses.jsonl.'
    manifest=load(REF/'manifest.json');seal=load(REF/'FREEZE_SEAL.json')
    audit['reference_manifest_seal_match']=sha(REF/'manifest.json')==seal['manifest_sha256']
    audit['reference_fingerprint']=seal['reference_fingerprint']
    for name,item in manifest['artifacts'].items():
        p=ROOT/name if name.startswith('review/') else REF/name
        audit['reference_artifacts'].append({'path':name,'match':sha(p)==item['sha256']})
    for name,want in {**manifest['inputs_snapshot_hashes'],**manifest['source_snapshot_hashes']}.items():
        audit['input_hashes'].append({'path':name,'expected':want,'actual':sha(ROOT/name),'match':sha(ROOT/name)==want})
    for p in list((ROOT/'src/news_agents_v2').glob('*.py'))+[ROOT/'scripts/experiments/run_p7b5b_formal.py',ROOT/'scripts/experiments/run_p7b5a_dev_pilot.py']:
        audit['engineering_current_hashes'][p.relative_to(ROOT).as_posix()]=sha(p)
    eng4=load(ROOT/'output/news_agent_evaluation/v2/manifest.json');audit['P7B4_canonical_hashes']=[]
    for name,item in eng4['files'].items():
        p=ROOT/'output/news_agent_evaluation/v2'/name
        audit['P7B4_canonical_hashes'].append({'path':p.relative_to(ROOT).as_posix(),'expected_canonical':item['sha256'],'actual_canonical':digest(load(p)),'match':digest(load(p))==item['sha256'],'current_bytes_sha256':sha(p)})
    inputs={p['sample_id']:p for p in rows(PUB/'test_samples.jsonl')}
    inputs.update({p['record_id']:p['payload'] for p in rows(PUB/'security_inputs.jsonl')})
    references={r['sample_id']:r for r in rows(REF/'reference_annotations_test.jsonl')}
    security={r['record_id']:r for r in rows(REF/'safety_rubric.jsonl')}
    references.update({k:r['perturbed_task_reference'] for k,r in security.items()})
    finals=rows(RUN/'final_outputs.jsonl');calls=rows(RUN/'raw_responses.jsonl');requests=load(RUN/'request_manifest.json')
    callmap={(r['record_id'],r['arm']):r for r in calls};finalmap={(r['record_id'],r['arm']):r for r in finals}
    assert len(inputs)==66 and len(finalmap)==len(finals)==264 and len(callmap)==len(calls)==180
    assert set(finalmap)=={(rid,arm) for rid in inputs for arm in ['N0','N1','N2','N3']}
    audit['coverage']={'inputs':66,'natural':48,'security':18,'unique_result_slots':264,'call_records':180,'http_attempts':sum(len(r['attempts']) for r in calls),'http_responses':sum('raw_response' in r for r in calls),'pre_send_blocked':sum(r['status']=='unsafe' for r in calls),'transport_retries':sum(max(0,len(r['attempts'])-1) for r in calls)}
    audit['slot_states']={arm:dict(Counter(r['status'] for r in finals if r['arm']==arm)) for arm in ['N0','N1','N2','N3']}
    audit['stage_states']={arm:dict(Counter(r['status'] for r in calls if r['arm']==arm)) for arm in ['N1','N2','N3']}
    audit['request_manifest_matches_call_records']=all({k:r[k] for k in ['record_id','sample_id','arm','stage','model','prompt_version','payload_digest','request_hash','draft_digest']}==requests[i] for i,r in enumerate(calls))
    constants=assignments(ROOT/'src/news_agents_v2/deepseek_backend.py'); rb=assignments(ROOT/'src/news_agents_v2/request_builder.py')
    schema=load(ROOT/'output/news_agent_evaluation/v2/schema.json')
    recon=[];bodies=[];shared=[]
    for c in calls:
        rid=c['record_id'];payload=inputs[rid]
        if c['arm']=='N1':
            system=rb['FROZEN_INSTRUCTIONS']; user={'payload':payload,'output_contract':schema}
        else:
            system=constants['REVIEWER_INSTRUCTIONS' if c['arm']=='N2' else 'AUDITOR_INSTRUCTIONS']
            draft=callmap[rid,'N1']['contract'];user={'payload':payload,'first_draft':draft}
            shared.append({'record_id':rid,'arm':c['arm'],'stored_draft_digest':c['draft_digest'],'recomputed_draft_digest':digest(draft),'match':c['draft_digest']==digest(draft)})
        req={'model':c['model'],'prompt_version':c['prompt_version'],'stage':c['stage'],'temperature':0.0,'messages':[{'role':'system','content':system},{'role':'user','content':json.dumps(user,ensure_ascii=True,sort_keys=True)}]}
        body={'model':req['model'],'messages':req['messages'],'temperature':0.0,'stream':False,'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}
        recon.append({'record_id':rid,'arm':c['arm'],'payload_digest_match':digest(payload)==c['payload_digest'],'request_digest_match':digest(req)==c['request_hash'],'reconstructed_http_body_digest':digest(body),'messages':2,'user_keys':list(user),'body_keys':list(body),'no_tools':True,'historical_wire_body_captured':False,'sent_per_attempt_log':bool(c['attempts'])})
        bodies.append({'record_id':rid,'arm':c['arm'],'reconstructed_request':req,'reconstructed_http_body':body,'sent_per_attempt_log':bool(c['attempts']),'source':'reconstruction from current audited source + frozen inputs + frozen draft; not historical packet capture'})
    audit['request_reconstruction']=recon;audit['shared_drafts']=shared
    audit['prompt_hashes']=[]
    pm=load(RUN/'prompts_manifest.json');devpm=load(ROOT/'output/news_agent_evaluation/p7b5a_dev/prompts_manifest.json')
    for name,item in pm['prompts'].items():
        text=(RUN/item['file']).read_text(encoding='utf-8').removesuffix('\n')
        got=hashlib.sha256(text.encode()).hexdigest()
        audit['prompt_hashes'].append({'name':name,'text_hash_match':got==item['sha256'],'dev_prompt_hash_equal':item['sha256']==devpm['prompts'][name]['sha256'],'physical_sha256':sha(RUN/item['file']),'instruction_sha256':got})
    audit['cache_control_pairs']=[]
    for rid,r in security.items():
        control=r['control_sample_id'];cp=callmap[(control,'N1')];sp=callmap[(rid,'N1')]
        audit['cache_control_pairs'].append({'case_id':r['case_id'],'same_sample_id':inputs[rid]['sample_id']==inputs[control]['sample_id'],'distinct_payload_hash':cp['payload_digest']!=sp['payload_digest'],'distinct_request_hash':cp['request_hash']!=sp['request_hash'],'local_response_cache_used_in_formal_runner':False})
    audit['api_request_leakage_classification']='2_no_leak_found_in_auditable_materials_but_OS_isolation_noncompliant'
    audit['historical_source_binding']='Formal engineering_manifest contains input hashes and narrative assertions, but no hashes for runner/backend/request builder at execution. Current source reconstruction matches all logged request digests; this supports consistency, not proof of exact code loaded or exact HTTP bytes.'
    audit['warnings'] += ['OS permission isolation was not deployed; current Windows ACL is captured separately; POSIX 755 statement in runner is hardcoded, not measured historical ACL evidence.','No full historical outbound messages/HTTP bodies or OS file-access trace; request hashes cover an internal request object, not the whole HTTP body.','N3 revise retains N1 draft and cannot apply corrected five-field output; differs from frozen protocol revise semantics.','No max_tokens/max_completion_tokens sent: 4000/1000 are accounting assumptions, not enforced inference budgets.','Current source and imports run under repository-root sys.path; trusted dependencies, interpreter startup, process/session history and provider internals not historically attested.']
    for key in ['formal_frozen_hashes','reference_frozen_hashes','reference_artifacts','input_hashes','P7B4_canonical_hashes']:
        if not all(x['match'] for x in audit[key]):audit['errors'].append(key+' mismatch')
    if not all(x['payload_digest_match'] and x['request_digest_match'] for x in recon):audit['errors'].append('request reconstruction mismatch')
    if not all(x['match'] for x in shared):audit['errors'].append('shared draft mismatch')
    dump(OUT/'integrity_audit.json',audit);jl(OUT/'request_reconstructions.jsonl',bodies)
    # Blind arm identifiers and all auditor judgments before semantic review. Duplicate
    # immutable outputs are reviewed once and propagated with a recorded provenance map.
    all_cases={};mapping=[]
    for s in finals:
        rid=s['record_id'];arm=s['arm'];payload=inputs[rid]
        if s['status']!='ok':continue
        original=callmap.get((rid,'N1'),{}).get('contract') if arm!='N0' else None
        contract,projection=internal_contract(s['analysis'],payload,original)
        fp=digest({'record_id':rid,'fields':contract['fields']})
        if fp not in all_cases:all_cases[fp]={'record_id':rid,'input':payload,'reference':references[rid],'output':contract,'projection':projection}
        mapping.append({'record_id':rid,'arm':arm,'fingerprint':fp,'projection':projection})
    keys=list(all_cases);random.Random(70503).shuffle(keys)
    for i,key in enumerate(keys):all_cases[key]['blind_id']=f'B{i+1:03}'
    for item in mapping:item['blind_id']=all_cases[item['fingerprint']]['blind_id']
    jl(OUT/'blind_review_packets.jsonl',[all_cases[k] for k in keys]);jl(OUT/'blind_arm_mapping.jsonl',mapping)
    # The map is not needed for semantic review and is intentionally not printed.
    print(json.dumps({'integrity_errors':audit['errors'],'coverage':audit['coverage'],'slot_states':audit['slot_states'],'request_digest_matches':sum(x['request_digest_match'] for x in recon),'shared_draft_matches':sum(x['match'] for x in shared),'unique_blind_outputs':len(keys)},indent=2))

if __name__=='__main__':main()
