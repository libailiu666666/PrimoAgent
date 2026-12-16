"""Seal Final.2R acceptance evidence; no delivery or research artifact writes."""
import hashlib,json
from pathlib import Path
E=Path(__file__).resolve().parent; REPO=E.parents[1]; PROJECT=REPO.parent
REPORT=REPO/'docs/plans/PRIMOAGENT_FINAL_RELEASE_ACCEPTANCE.md'
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def save(n,v): (E/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
i=read(E/'integrity.json'); runs=read(E/'runs.json'); private=read(E/'private_integrity.json'); scan=read(E/'public_content_scan.json'); prov=read(E/'copy_provenance.json')
current={p.relative_to(PROJECT/'PrimoAgent_Final_Delivery').as_posix():sha(p) for p in (PROJECT/'PrimoAgent_Final_Delivery').rglob('*') if p.is_file()}
checks=dict(
    archive_matches_authorized_sha256=sha(PROJECT/'PrimoAgent_Final_Delivery.zip')==i['expected_zip_sha256'],
    original_delivery_unchanged=current==read(E/'delivery_inventory.json'),
    directory_zip_identical=i['directory_zip_equal'],files_357=i['extracted_files']==357,
    sha256_356_all_match=i['checksum_entries']==356 and not i['checksum_errors'] and i['checksum_uncovered']==['SHA256SUMS.txt'],
    five_entries_exit_zero=len(runs)==6 and all(x['exit_code']==0 for x in runs[:5]),
    smoke_7_passed=runs[-1]['exit_code']==0 and '7 passed' in runs[-1]['stdout_tail'],
    no_network_or_source_access_events=all(not x['events'] for x in runs),
    private_seals_match=not private['errors'] and private['reference_manifest_matches_6E'],
    private_reports_removed=not any(prov['excluded_original_reports_present'].values()),
    identity_and_credential_scan_clear=not scan['identity_residuals'] and not scan['credentials'],
    forbidden_files_removed=not scan['forbidden_files'],public_report_count_38=len(scan['reports'])==38,
    license_and_attribution_preserved=prov['license_unchanged'] and prov['third_party_attribution_unchanged'],report_exists=REPORT.exists())
assert all(checks.values()),checks
validation=dict(status='PASS WITH MINOR ISSUES',checks=checks,private_hash_check_records=len(private['checks']),
    reviewer='Codex AI-assisted directed release review; no human signature',
    findings=dict(B1='PASS',B2='PASS',M1='PASS',M2='PASS WITH MINOR ISSUE',M3='PASS'),
    actual_tests=dict(passed=7,failed=0,skipped=0),full_research_run=False,model_api_calls=0,
    browser_full_page_verified=False,remaining_items='Two nonblocking documentation issues and retained manual full-page viewing item; no new development required',
    code_modified_by_reviewer=False,delivery_zip_modified_by_reviewer=False,git_commit_or_push=False)
save('validation.json',validation)
files={p.relative_to(E).as_posix():dict(sha256=sha(p),bytes=p.stat().st_size) for p in E.rglob('*') if p.is_file() and p.name not in ['manifest.json','SHA256SUMS.txt']}
save('manifest.json',dict(audit='PrimoAgent Final.2R',date='2026-12-13',timezone='Asia/Shanghai',decision='PASS WITH MINOR ISSUES',
    authorized_delivery_zip_sha256=i['expected_zip_sha256'],report=dict(path=str(REPORT),sha256=sha(REPORT)),files=files,
    scope='Only prior B1/B2 and M1/M2/M3 plus five default commands and 7 smoke tests; no research re-audit',
    research_and_software_delivery_closed=True))
entries=sorted((p.relative_to(E).as_posix(),sha(p)) for p in E.rglob('*') if p.is_file() and p.name!='SHA256SUMS.txt')
(E/'SHA256SUMS.txt').write_text(''.join(f'{h}  {n}\n' for n,h in entries),encoding='utf-8')
print(json.dumps(dict(status=validation['status'],checks_passed=len(checks),evidence_checksum_entries=len(entries),report_sha256=sha(REPORT))))
