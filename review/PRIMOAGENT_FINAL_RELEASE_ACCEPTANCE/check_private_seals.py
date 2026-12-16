"""Hash-only repair of external-path resolution in the audit harness."""
import hashlib,json
from pathlib import Path
E=Path(__file__).resolve().parent
REPO=E.parents[1]
REF=REPO/'review/P7B_CODEX_AUDIT_V2/private/P7B_3B_FROZEN_REFERENCE_V1'
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
x=json.loads((E/'private_integrity.json').read_text(encoding='utf-8'))
for row in x['checks']:
    if row['group']=='reference_manifest':
        p=REPO/row['file'] if row['file'].startswith('review/') else REF/row['file']
        row['actual']=sha(p) if p.exists() else None
        row['match']=row['actual']==row['expected']
old=json.loads((REPO/'review/PRIMOAGENT_FINAL_DELIVERY_ACCEPTANCE/original_inventory.json').read_text(encoding='utf-8'))
for n in ['PRIMOAGENT_P7B_1_CODEX_INDEPENDENT_AUDIT.md','PRIMOAGENT_P7B_5C_INDEPENDENT_EVALUATION_REPORT.md','PRIMOAGENT_P7B_6E_FINAL_INDEPENDENT_EVALUATION_REPORT.md']:
    actual=sha(REPO/'docs/plans'/n); expected=old['reports/'+n]
    x['checks'].append(dict(group='original_excluded_report',file=n,expected=expected,actual=actual,match=actual==expected))
x['errors']=[r for r in x['checks'] if not r['match']]
x['check_count']=len(x['checks'])
x['note']='Hash-only directed check; no labels interpreted, no private scripts imported. External contract paths resolved relative to repository.'
(E/'private_integrity.json').write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(checks=x['check_count'],errors=len(x['errors']),reference_manifest_matches_6E=x['reference_manifest_matches_6E'])))
