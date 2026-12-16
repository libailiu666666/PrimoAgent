"""Seal acceptance evidence without modifying any delivery artifact."""
import hashlib
import json
from pathlib import Path

E = Path(__file__).resolve().parent
PROJECT = E.parents[2]
REPORT = PROJECT / 'repo/docs/plans/PRIMOAGENT_FINAL_INDEPENDENT_DELIVERY_ACCEPTANCE.md'
# E is repo/review/<audit>; parents[2] is the project parent.
def h(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(n): return json.loads((E/n).read_text(encoding='utf-8'))
def save(n,v): (E/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')

old=read('original_inventory.json')
original=PROJECT/'PrimoAgent_Final_Delivery'
now={p.relative_to(original).as_posix():h(p) for p in original.rglob('*') if p.is_file()}
i=read('integrity.json'); runs=read('runs.json'); page=read('page_audit.json')
validation=dict(
    evaluation='Codex AI-assisted independent software delivery acceptance',
    delivery_acceptance='BLOCKED',
    original_directory_unchanged=old==now,
    original_zip_unchanged=h(PROJECT/'PrimoAgent_Final_Delivery.zip')==i['archive_sha256'],
    sha256_verified_entries=i['checksum_entries'], sha256_errors=len(i['checksum_bad'])+len(i['checksum_missing']),
    all_six_entries_attempted=all(x in {r['label'] for r in runs} for x in ['demo','results','news','passport','research','verify']),
    successful_default_entries=[r['label'] for r in runs if r['label'] in ['demo','results','news','passport','research','verify'] and r['exit_code']==0],
    observed_light_tests=dict(passed=7,failed=0,skipped=0,exit_code=next(r['exit_code'] for r in runs if r['label']=='light_tests')),
    full_test_collection_only=493, full_test_suite_executed=False,
    network_or_source_guard_events=[dict(label=r['label'],events=r['events']) for r in runs if r['events']],
    page_images_decoded=page['image_count'], page_tables=page['table_count'], page_missing_resources=page['missing_resources'],
    full_browser_render_verified=False,
    quantitative_return_checks=18,
    all_return_rounding_checks_pass=all(x['rounding_matches'] for x in read('quantitative_consistency.json')),
    credential_candidates=8, confirmed_credentials_found=0,
    confirmed_private_report_disclosure=True, final_research_document_conflicts=True,
    blocking_issues=['B1: private assessment/reference content and identity paths in public package','B2: contradictory final research descriptions'],
    report_exists=REPORT.exists(), research_experiments_run=False,paid_model_api_calls=0,
    frozen_references_modified=False,delivery_source_modified=False,git_commit_or_push=False)
assert validation['original_directory_unchanged'] and validation['original_zip_unchanged']
assert validation['all_six_entries_attempted'] and validation['sha256_errors']==0
assert not validation['network_or_source_guard_events']
assert validation['observed_light_tests']['exit_code']==0 and REPORT.exists()
save('validation.json',validation)
files={p.relative_to(E).as_posix():dict(sha256=h(p),bytes=p.stat().st_size) for p in E.rglob('*') if p.is_file() and p.name not in ['manifest.json','SHA256SUMS.txt']}
manifest=dict(audit='PrimoAgent Final.2',date='2026-12-13',timezone='Asia/Shanghai',status='BLOCKED',
    reviewer='Codex AI-assisted independent evaluator; no human sign-off',
    audited_zip_sha256=i['archive_sha256'],extracted_root=i['extracted_root'],
    report=dict(path=str(REPORT),sha256=h(REPORT)),files=files,
    privacy='Audit evidence is outside the delivery directory and ZIP. Private research reports were not republished in this acceptance report.',
    stopped_after_acceptance=True)
save('manifest.json',manifest)
entries=[(p.relative_to(E).as_posix(),h(p)) for p in E.rglob('*') if p.is_file() and p.name!='SHA256SUMS.txt']
(E/'SHA256SUMS.txt').write_text(''.join(f'{value}  {name}\n' for name,value in sorted(entries)),encoding='utf-8')
print(json.dumps(dict(status='BLOCKED',evidence_files=len(entries)+1,report_sha256=h(REPORT),directory_unchanged=True,zip_unchanged=True),ensure_ascii=False))
