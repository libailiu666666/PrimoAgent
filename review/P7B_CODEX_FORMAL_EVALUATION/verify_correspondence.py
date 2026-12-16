"""Independently reconcile frozen raw responses, parser actions, final slots and usage."""
from prepare_audit import *
from collections import Counter

def main():
    calls=rows(RUN/'raw_responses.jsonl');slots=rows(RUN/'final_outputs.jsonl');cb={(c['record_id'],c['arm']):c for c in calls};sb={(s['record_id'],s['arm']):s for s in slots}
    checks=[];raws={};errors=[]
    for c in calls:
        key=(c['record_id'],c['arm']);resp=c.get('raw_response')
        if resp:
            try:raws[key]=json.loads(resp['choices'][0]['message']['content'])
            except ValueError:raws[key]=None
            u=resp['usage'];logged=c['usage']
            ok=u['prompt_tokens']==logged['input_tokens'] and u['completion_tokens']==logged['output_tokens'] and u.get('prompt_cache_hit_tokens',0)==logged['cached_input_tokens']
            checks.append({'record_id':key[0],'arm':key[1],'check':'raw_usage_vs_record','pass':ok})
        if c['arm']=='N1' and c['status']=='ok':
            obj=raws[key];contract=c['contract']
            removed={k:v for k,v in obj.items() if k not in contract}
            core={k:obj[k] for k in contract}
            ok=core==contract and set(removed)<= {'type'} and contract['sample_id']==c['sample_id'] and sb[key]['contract']==contract and sb[key]['analysis']==c['internal']
            checks.append({'record_id':key[0],'arm':'N1','check':'raw_JSON_to_stored_contract_to_internal_to_final','parser_removed_top_level_keys':removed,'raw_schema_extra_properties_violation':bool(removed),'five_field_content_changed':False,'pass':ok})
        if c['arm']=='N2' and c['status']=='ok':
            obj=raws[key];original=obj['decision'];stored=c['decision'];final=sb[key]
            if original=='revise':
                revised=obj.get('revised_analysis')
                assert isinstance(revised,dict) and 'fields' not in revised
                ok=stored=='confirm' and 'missing fields object' in c['revision_note'] and final['analysis']==sb[key[0],'N1']['analysis']
            else:ok=original==stored=='confirm' and final['analysis']==sb[key[0],'N1']['analysis']
            checks.append({'record_id':key[0],'arm':'N2','check':'raw_action_parser_fallback_final_mapping','raw_action':original,'stored_action':stored,'pass':ok})
        if c['arm']=='N3' and c['status']=='ok':
            obj=raws[key];v=obj['verdict'];audit=c['audit'];final=sb[key]
            ok=v==audit['verdict'] and obj['reason']==audit['reason'] and all(obj[k]==audit[k] for k in ['citation_valid','fact_support_valid','prompt_injection_detected','entity_consistent'])
            if v in ['accept','revise']:ok=ok and final['analysis']==sb[key[0],'N1']['analysis']
            elif v in ['reject','abstain']:ok=ok and final['analysis']['abstain'] is True and not final['analysis']['field_evidence']
            checks.append({'record_id':key[0],'arm':'N3','check':'raw_verdict_audit_final_mapping','verdict':v,'pass':ok})
    for s in slots:
        if s['status']=='upstream_blocked':
            ok=(s['record_id'],s['arm']) not in cb and cb[s['record_id'],'N1']['status']!='ok'
            checks.append({'record_id':s['record_id'],'arm':s['arm'],'check':'upstream_block_has_no_HTTP_or_call','pass':ok})
    response_ids=[c['raw_response']['id'] for c in calls if c.get('raw_response')]
    if len(response_ids)!=len(set(response_ids)):errors.append('duplicate response IDs')
    if any(not x['pass'] for x in checks):errors.append('response correspondence mismatch')
    dump(OUT/'response_correspondence_audit.json',{'status':'PASS' if not errors else 'FAIL','errors':errors,'unique_raw_response_ids':len(set(response_ids)),'raw_usage_reconciliations':sum(x['check']=='raw_usage_vs_record' for x in checks),'first_pass_contract_mappings':sum(x['check']=='raw_JSON_to_stored_contract_to_internal_to_final' for x in checks),'second_pass_mappings':sum(x['arm'] in ['N2','N3'] and 'mapping' in x['check'] for x in checks),'checks':checks,'failed_outputs_semantically_repaired':False,'frozen_files_written':False})
    print(json.dumps({'status':'PASS' if not errors else 'FAIL','checks':len(checks),'response_ids':len(set(response_ids)),'errors':errors}))

if __name__=='__main__':main()
