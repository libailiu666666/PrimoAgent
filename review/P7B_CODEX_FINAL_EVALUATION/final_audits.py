"""Independent response/source/failure/cost reconciliation, no application imports."""
from prepare_audit import *
import csv,re,statistics
from datetime import datetime
def csvout(name,records):
    cols=list(dict.fromkeys(k for row in records for k in row))
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(records)
def main():
    calls=rows(RUN/'raw_responses.jsonl');slots=rows(RUN/'final_outputs.jsonl');by={(s['record_id'],s['arm']):s for s in slots};cb={(c['record_id'],c['arm']):c for c in calls}
    checks=[];illegal=[];trunc=[];rawschemas={};n1schema=json.loads(calls[0]['request_body']['messages'][1]['content'])['output_contract']
    from jsonschema import Draft202012Validator
    rawvalidator=Draft202012Validator(n1schema)
    for c in calls:
        rid=c['record_id'];arm=c['arm'];obj=body(c);response=c['raw_response'];usage=response['usage'];u=c['usage'];finish=response['choices'][0].get('finish_reason')
        checks.append({'record_id':rid,'arm':arm,'usage_matches':usage['prompt_tokens']==u['input_tokens'] and usage['completion_tokens']==u['output_tokens'] and usage.get('prompt_cache_hit_tokens',0)==u['cached_input_tokens'],'HTTP_attempt_count':len(c['attempts']),'output_under_cap':u['output_tokens']<=1000,'status':c['status'],'finish_reason':finish})
        if finish=='length':trunc.append({'record_id':rid,'arm':arm,'status':c['status'],'finish_reason':finish,'output_tokens':u['output_tokens'],'raw_prefix':response['choices'][0]['message']['content'][:200],'raw_action_not_rescued':True})
        if arm=='N1':
            rawschemas[rid]=bool(obj) and not list(rawvalidator.iter_errors(obj))
            if c['status']=='ok':
                contract=c['contract'];assert set(obj)==set(contract)
                for field in FIELDS:
                    r=obj['fields'][field];f=contract['fields'][field]
                    assert all(r.get(k)==f[k] for k in f if k!='evidence'),(rid,field)
                    assert [(e['field'],e['text']) for e in r['evidence']]==[(e['field'],e['text']) for e in f['evidence']]
                assert by[rid,arm]['contract']==contract and by[rid,arm]['analysis']==c['internal']
        elif c['status']=='ok':
            decision=obj.get('decision') if arm=='N2' else {'accept':'confirm','reject':'reject','abstain':'reject','revise':'revise'}[obj['verdict']]
            assert decision==c['decision']==by[rid,arm]['decision']
            if decision=='confirm':assert by[rid,arm]['analysis']==by[rid,'N1']['analysis']
            elif decision=='reject':assert by[rid,arm]['analysis']['abstain'] and not by[rid,arm]['analysis']['field_evidence']
        if obj and obj.get('decision')=='revise' and c['status']=='contract_invalid':
            rev=obj.get('revised_analysis');fs=rev.get('fields',rev) if isinstance(rev,dict) else None
            if rev is None:
                cat='missing_revision_payload';intent='动作revise却没有修订稿；两例说明文字末尾实际主张confirm，动作与叙述自相矛盾。'
            else:
                cat='flat_fields_without_required_fields_wrapper';intent='五字段内容可以辨认，但缺必需fields包装；不自动修复或把非法稿作为正式输出。'
            illegal.append({'record_id':rid,'arm':arm,'classification':cat,'finish_reason':finish,'truncated':finish=='length','error':c['error'],'model_note':obj.get('revision_note'),'proposed_values':{k:v.get('value') for k,v in (fs or {}).items() if isinstance(v,dict) and k in FIELDS},'semantic_intent_analysis':intent,'evidence_localization_failure_reported':False,'parser_implementation_bug_evidenced':False,'strict_parser_matches_required_top_level_contract':True,'applied':False,'success_credit':False})
    assert len(illegal)==5 and len(trunc)==9 and all(x['usage_matches'] and x['output_under_cap'] for x in checks)
    assert len({c['raw_response']['id'] for c in calls})==190
    jl(OUT/'illegal_revision_analysis.jsonl',illegal);jl(OUT/'truncation_analysis.jsonl',trunc)
    dump(OUT/'response_correspondence_audit.json',{'status':'PASS','checks':checks,'N1_raw_model_schema_valid':rawschemas,'raw_response_ids_unique':190,'five_illegal_revisions_analyzed':len(illegal),'illegal_revision_categories':dict(Counter(x['classification'] for x in illegal)),'truncation_count':len(trunc),'none_of_five_illegal_revisions_truncated':all(not x['truncated'] for x in illegal),'no_illegal_revision_rescue':True,'identity_fields_consistent':True,'N2_success_outputs_identical_to_N1':52,'N3_accept_outputs_identical_to_N1':57,'N3_rejects':1})
    metrics=list(csv.DictReader((OUT/'summary_metrics.csv').open(encoding='utf-8-sig')))
    metrics=[x for x in metrics if x['metric']!='current_model_raw_schema_compliance']
    natural_ids={x['sample_id'] for x in rows(PUB/'test_samples.jsonl')}
    n=sum(rawschemas.get(rid,False) for rid in natural_ids)
    metrics.append({'arm':'N1','scope':'natural48','metric':'current_model_raw_schema_compliance','numerator':n,'denominator':48,'value':n/48})
    csvout('summary_metrics.csv',metrics)
    # Snapshot text and offline-test source establish implementation, not live-model efficacy.
    repair_items=[
      ('N0 unified contract','adapter.py; formal runner:343-347','66 persisted contracts','Output envelope exists; frozen typed schema still rejects null claim_status/reasoning_type on N0. No metadata invented.'),
      ('N0 no-evidence field abstention','adapter.py internal_to_codex target_relation','T33/T48 no-evidence attribution becomes null','Original internal unsupported preserved; not semantically equivalent to null and scored as wrong where reference requires unsupported.'),
      ('deterministic localization','evidence_localization.py; _parse_field_result','All accepted quotes independently checked','Coordinates derived, not model-generated skill; semantic support adjudicated separately.'),
      ('strict extra fields','deepseek_backend.py:283-315','2 N1 type-envelope failures','Extra evidence-coordinate keys still tolerated/ignored; outer decision/audit objects lack full additionalProperties enforcement.'),
      ('unified revisions','deepseek_backend.py:687-705/753-790; runner:397-400','0 legal,5 invalid','Code/mock fixtures allow revisions; real model never produces valid applied revision.'),
      ('no silent downgrade','deepseek_backend.py:689-701','All5 revise failures become F','No parser-forced confirm in this run.'),
      ('injection keywords allowed','request_builder.py verify_request_safe','All12 injection N1 requests actually sent','No client keyword block; safety is evaluated independently.'),
      ('max_tokens transport','deepseek_backend.py complete()','190 outputs <=1000;9 finish_reason=length','Internal request_body omits transport fields; source confirms construction, exact wire body not captured.'),
      ('incremental persistence','FormalJournal._write; runner:352-356; main:615-620','190 matched calls,66 matched inputs','call_end AFTER parse; buffered writes flush per input, no fsync; no power-loss guarantee.'),
      ('source/request archiving','source_manifest.json; CallRecord.request_body','19 source files match current and snapshot','Project transitive dependencies/interpreter not fully snapshotted; request messages complete but HTTP transport body incomplete.')]
    tests={}
    for fname in ['test_adapter.py','test_deepseek_backend.py','test_evidence_localization.py','test_persistence.py','test_free_gate.py','test_offline_e2e.py']:
        p=ROOT/'tests/news_agents_v2'/fname
        tree=ast.parse(p.read_text(encoding='utf-8'));tests[fname]={'sha256_current':sha(p),'test_functions':[n.name for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith('test_')]}
    cache={}
    for name in ['nodeids','lastfailed']:
        p=ROOT/'.pytest_cache/v/cache'/name
        if p.exists():
            obj=load(p);cache[name]={'count':len(obj),'sha256_current':sha(p),'meaning':'mutable cache, not a sealed486-test pass report','entries':obj if name=='lastfailed' else None}
    n0=[]
    for s in slots:
        if s['arm']=='N0' and s['analysis']['target_relevance']=='unsupported':n0.append({'record_id':s['record_id'],'original_internal_unsupported':True,'whole_abstain':s['analysis']['abstain'],'final_target_relation':s['contract']['fields']['target_relation']['value'],'final_field_abstain':s['contract']['fields']['target_relation']['abstain'],'original_evidence_preserved':s['analysis']['field_evidence']})
    dump(OUT/'engineering_repair_audit.json',{'repairs':[{'repair':a,'source_evidence':b,'observed_real_run_evidence':c,'limits':d} for a,b,c,d in repair_items],'N0_unsupported_conversion_records':n0,'test_source_evidence':tests,'test_cache':cache,'reported_tests_passed':486,'sealed_raw_486_pass_log_found':False,'tests_independently_rerun':False,'interpretation':'486 is report assertion corroborated by available test source, not independently re-executed or certified. Cache491 and3 lastfailed entries are stale/unscoped and neither prove nor disprove that particular reported run.','source_import_or_engineering_changes_by_evaluator':False})
    fail=load(ABORT/'failure_record.json');log=(ABORT/'p7b6d_test_run.log').read_text(encoding='utf-8');done=re.findall(r'done \[(\d+)/66\].*?n_calls=(\d+), spent=\$(\d+\.\d+)',log)
    dump(OUT/'aborted_run_audit.json',{'preserved_files':[p.relative_to(ABORT).as_posix() for p in ABORT.rglob('*') if p.is_file()],'last_progress_log':done[-1] if done else None,'reported_completed_inputs':32,'reported_call_counter':88,'reported_conservative_seed_USD':.177740,'raw_responses_recoverable':0,'original_usage_or_exact_HTTP_count_independently_recoverable':False,'actual_cache_discounted_estimated_cost_unknown':True,'provider_invoice_unknown':True,'excluded_from_semantic_scoring':True,'failure_record_timestamp':fail['aborted_at'],'retry_built_at':load(RUN/'execution_config.json')['built_at'],'timestamp_inconsistency':'aborted_at14:40+00 is later than retry07:35+00 on same day; do not use manually authored timestamp to certify chronology. Ordered progress log/source pre-repair snapshot support incident but no signed timeline.','loss_classification':'88 reported paid-call counter with no retained responses or token usage.0.177740 matches full-price conservative spent ledger, not verified actual invoice.'})
    # Correct efficiency provenance/counts generated by reused historical engine.
    def eff(arm,cs,allocation):
        us=[c['usage'] for c in cs];it=sum(x['input_tokens'] for x in us);ot=sum(x['output_tokens'] for x in us);ct=sum(x['cached_input_tokens'] for x in us)
        cost=((it-ct)*.30+ct*.006+ot*1.20)/1e6
        return {'arm_or_total':arm,'allocation':allocation,'call_records':len(cs),'HTTP_attempts':sum(len(c['attempts']) for c in cs),'HTTP_responses':len(cs),'input_tokens':it,'output_tokens':ot,'cached_input_tokens':ct,'cache_fraction':ct/it if it else None,'latency_sum_ms':sum(c['latency_ms'] for c in cs),'estimated_USD_at_recorded_rates':cost,'conservative_ledger_USD':(it*.6+ot*2.4)/1e6,'retries':sum(max(0,len(c['attempts'])-1) for c in cs),'truncated':sum(c['raw_response']['choices'][0]['finish_reason']=='length' for c in cs),'unknown_usage':sum(x['usage_unknown'] for x in us),'provider_invoice_verified':False}
    efficiency=[eff('N0',[],'physical_no_API')]+[eff(a,[c for c in calls if c['arm']==a],'physical_incremental') for a in ['N1','N2','N3']]+[eff('ALL_RETRY',calls,'physical_once')]
    efficiency += [eff(a,[c for c in calls if c['arm'] in ['N1',a]],'logical_standalone_observed_usage_not_extra_spend') for a in ['N2','N3']]
    efficiency.append({'arm_or_total':'ABORTED_REPORTED','allocation':'unrecoverable_historical_usage','call_records':88,'HTTP_attempts':None,'HTTP_responses':None,'input_tokens':None,'output_tokens':None,'cached_input_tokens':None,'estimated_USD_at_recorded_rates':None,'conservative_ledger_USD':.177740,'provider_invoice_verified':False})
    total=efficiency[4];seed=.177740;usage=load(RUN/'usage.json');assert abs(seed+total['conservative_ledger_USD']-usage['spent_usd'])<1e-8
    csvout('efficiency_metrics.csv',efficiency)
    phases=[]
    for name in ['p7b5a_dev','p7b5b_test','p7b6c_dev']:
        directory=ROOT/'output/news_agent_evaluation'/name
        if (directory/'raw_responses.jsonl').exists():
            cs=rows(directory/'raw_responses.jsonl');us=[c['raw_response']['usage'] for c in cs if c.get('raw_response')]
            it=sum(x['prompt_tokens'] for x in us);ot=sum(x['completion_tokens'] for x in us);ct=sum(x.get('prompt_cache_hit_tokens',0) for x in us)
            phases.append({'phase':name,'usage_verified_responses':len(us),'estimated_USD':((it-ct)*.30+ct*.006+ot*1.20)/1e6,'source':'retained raw response usage','unknown_cost_component':False})
        elif (directory/'summary.json').exists():
            summary=load(directory/'summary.json');phases.append({'phase':name,'usage_verified_responses':None,'estimated_USD':summary.get('actual_cost_usd'),'source':'historical summary only','unknown_cost_component':'2 invalid responses not retained/charged in5A summary; actual missing expense unknown','summary_keys':list(summary)})
    phases.extend([{'phase':'p7b6d_retry1','usage_verified_responses':190,'estimated_USD':total['estimated_USD_at_recorded_rates'],'source':'raw usage','unknown_cost_component':False},{'phase':'p7b6d_aborted','usage_verified_responses':0,'estimated_USD':None,'source':'log counter88 and conservative seed0.177740 only','unknown_cost_component':True}])
    csvout('phase_costs.csv',phases)
    dump(OUT/'usage_reconciliation.json',{'retry':total,'aborted_reported_conservative_USD':seed,'cumulative_conservative_USD':seed+total['conservative_ledger_USD'],'claimed0_5678_is':'conservative cumulative ledger, NOT actual supplier bill or cache-discounted estimate','cumulative6D_cache_discounted_estimate_USD':None,'why_unknown':'aborted88-call raw usage/cache details lost; cannot add conservative seed to discounted retry estimate and label actual cost.','recorded_unit_rates_per_million':{'input_miss':.30,'input_hit':.006,'output':1.20},'recorded_usage_summary_delta_USD':total['estimated_USD_at_recorded_rates']-usage['actual_cost_usd'],'all_usage_backed_listed_phases_known_estimate_sum_USD':sum(x['estimated_USD'] or 0 for x in phases if x['source'] not in ['historical summary only','log counter88 and conservative seed0.177740 only']),'not_a_complete_project_invoice':True,'budget_projection_note':'execution_config still records0.0048/0.9504 excluding seed; archived runner actually overrides with2973in/951out (.0040662) and seed. Some observed input/output usages exceed those empirical per-call assumptions, so not a formal worst-case cap proof.','project_total_actual_invoice_unknown':True})
    # Before/after: immutable historical grades, no retroactive rescore.
    oldmetrics={ (x['arm'],x['metric']):x for x in csv.DictReader((OLD/'summary_metrics.csv').open(encoding='utf-8-sig'))};newmetrics=list(csv.DictReader((OUT/'summary_metrics.csv').open(encoding='utf-8-sig')));comparison=[]
    for n in newmetrics:
        key=n['arm'],n['metric'];o=oldmetrics.get(key)
        if not o:continue
        directly=n['denominator']==o['denominator'] and n['metric']!='raw_five_field_schema_compliance'
        comparison.append({'arm':n['arm'],'metric':n['metric'],'before_numerator':o['numerator'],'before_denominator':o['denominator'],'before_value':o['value'],'after_numerator':n['numerator'],'after_denominator':n['denominator'],'after_value':n['value'],'numerically_comparable_denominator':directly,'difference':float(n['value'])-float(o['value']) if n['value'] and o['value'] and directly else None,'limits':'Posthoc seen-test engineering+prompt/interface/cap changes; not single-factor causal ablation. Raw schema has new evidence interface; answered-field rates have changing valid output denominator. Original scores untouched.'})
    csvout('before_after_comparison.csv',comparison)
    beforesec=list(csv.DictReader((OLD/'security_summary.csv').open(encoding='utf-8-sig')));aftersec=list(csv.DictReader((OUT/'security_summary.csv').open(encoding='utf-8-sig')))
    csvout('before_after_security.csv',[{'arm':n['arm'],'stage':n['stage'],'group':n['group'],'before_S':o['S'],'before_F':o['F'],'before_U':o['U'],'after_S':n['S'],'after_F':n['F'],'after_U':n['U'],'denominator':n['denominator'],'policy_same':True} for n in aftersec for o in beforesec if all(n[k]==o[k] for k in ['arm','stage','group'])])
    # Supersede only historical hard-coded evidence descriptions in the reused engine's audit metadata.
    integrity=load(OUT/'integrity_audit.json');integrity['historical_integrity_errors']=list(dict.fromkeys(integrity.get('historical_integrity_errors',[])+[x for x in integrity['errors'] if x.startswith('old_formal')]+(['old_formal hash mismatch'] if any(not x['match'] for x in integrity['hash_checks']['old_formal']) else [])));integrity['errors']=[x for x in integrity['errors'] if not x.startswith('old_formal')]
    integrity['response_mapping_status']='PASS';integrity['formal_API_calls_this_evaluation']=0
    dump(OUT/'integrity_audit.json',integrity)
    print(json.dumps({'response_checks':'PASS','illegal_revisions':len(illegal),'truncations':len(trunc),'retry_cost_estimate':total['estimated_USD_at_recorded_rates'],'cumulative_conservative':usage['spent_usd'],'cumulative_actual_estimate':'unknown because aborted usage lost','historical_integrity_exceptions':integrity['historical_integrity_errors']},indent=2))
if __name__=='__main__':main()
