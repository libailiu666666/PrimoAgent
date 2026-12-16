"""Static, data, privacy and offline-render checks on the extracted ZIP only."""
import collections
import csv
import hashlib
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding='utf-8')
E = Path(__file__).resolve().parent
I = json.loads((E / 'integrity.json').read_text(encoding='utf-8'))
R = Path(I['extracted_root'])
W = Path(I['work'])
def save(name, value):
    (E / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def stable(v): return hashlib.sha256(json.dumps(v, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()

class Page(HTMLParser):
    def __init__(self):
        super().__init__(); self.images=[]; self.tables=0; self.refs=[]; self.scripts=[]; self.headings=[]; self.text=[]
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=='img': self.images.append(a)
        if tag=='table': self.tables+=1
        if tag=='script': self.scripts.append(a)
        for name in ['src','href']:
            if a.get(name): self.refs.append(a[name])
    def handle_data(self, data): self.text.append(data)

p=Page(); html=(R/'demo/index.html').read_text(encoding='utf-8'); p.feed(html)
from PIL import Image
imgs=[]
for a in p.images:
    path=R/'demo'/a['src']
    with Image.open(path) as im:
        dims=im.size; im.load()
    with Image.open(path) as check:
        check.verify()
    imgs.append(dict(path=a['src'], exists=path.exists(), dimensions=dims, bytes=path.stat().st_size))
page=dict(images=imgs, image_count=len(imgs), table_count=p.tables, script_count=len(p.scripts),
    missing_resources=[x for x in p.refs if not x.startswith(('http:','https:','#','data:')) and not (R/'demo'/x).exists()],
    external_resources=[x for x in p.refs if x.startswith(('http:','https:','//'))],
    source_sha256=digest(R/'demo/index.html'), five_domain_labels=[x for x in ['金融数据','风险管理','新闻','Passport','研究成果'] if x in html])
save('page_audit.json', page)

fr=json.loads((R/'demo/data/frozen_results.json').read_text(encoding='utf-8'))
quant=[]
aliases={'b0':'b0_spy_hold','b1':'b1_equal_weight_30','b2':'b2_technical','b3':'b3_fundamental','w0':'w0_equal_fusion','w1':'w1_static_fusion','w2':'w2_rolling_fusion','w3':'w3_regime_fusion'}
for filename,key in [('p3_results.csv','deterministic_p3'),('p5b_results.csv','deterministic_p5b')]:
    rows=list(csv.DictReader((R/'demo/data'/filename).open(encoding='utf-8')))
    for strategy in sorted({x['strategy'] for x in rows}):
        rs=[x for x in rows if x['strategy']==strategy and float(x['cost_bps'])==10]
        got=math.prod(1+float(x['total_return']) for x in rs)-1
        shown=fr[key]['strategies'][aliases[strategy] if key=='deterministic_p3' else strategy]['return']
        quant.append(dict(source=filename,strategy=strategy,fold_count=len(rs),pooled_return=got,display_return=shown,rounding_matches=round(got,4)==shown))
save('quantitative_consistency.json',quant)

passports=[]
for path in (R/'demo/data/passports').glob('*.json'):
    for item in json.loads(path.read_text(encoding='utf-8')):
        b=item['decision_body']; dt=b['data_time']; risk=b['risk']; ex=item['execution']
        expectedid=stable(dict(base=b['base'],mode=risk['risk_method'],fold_id=int(dt['fold_id']),anchor_id=int(dt['anchor_id']),cost_bps=float(b['cost_bps']),data_version=dt['data_version']))[:16]
        expectedhash=stable(dict(base=b['base'],mode=risk['risk_method'],fold_id=int(dt['fold_id']),anchor_id=int(dt['anchor_id']),anchor_date=dt['anchor_date'],original_target=risk['original_target'],expert_layer=b['experts'],fusion_layer=b['fusion'],data_version=dt['data_version'],config_hash=dt['config_hash']))
        from datetime import datetime
        timeok=all(datetime.fromisoformat(f['feature_as_of'])<=datetime.fromisoformat(f['signal_generated_at'])<datetime.fromisoformat(f['execution_at']) for f in ex['fills'])
        passports.append(dict(passport_id=item['passport_id'],id_matches=expectedid==item['passport_id'],evidence_hash_matches=expectedhash==dt['input_evidence_hash'],fill_count=ex['n_fills'],fill_count_matches=ex['n_fills']==len(ex['fills']),time_order_ok=timeok,constraints=ex['constraint_checks'],commission_matches=abs(sum(f['commission'] for f in ex['fills'])-ex['total_commission'])<1e-8))
replays=[]
for path in (R/'demo/data/replay').glob('*.json'):
    item=json.loads(path.read_text(encoding='utf-8'))
    replays.append(dict(file=path.name,keys=list(item),reproducible=item.get('reproducible'),mismatches=item.get('mismatches'),pit_ok=item.get('pit_ok'),constraints_ok=item.get('constraints_ok'),passport_valid=item.get('passport_valid')))
save('passport_audit.json',dict(sample_passports=passports,replay_records=replays,scope='embedded samples and reported frozen replay validations; no re-execution of historical engine or full input re-hash'))

# Never emit candidate secret values; retain only locations, lengths and hashes.
keypatterns={
 'provider_key':re.compile(r'\bsk-[a-zA-Z0-9_-]{20,}'),
 'private_key':re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
 'aws_key':re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'),
 'named_credential':re.compile(r'''(?i)(?:api[_-]?key|api[_-]?token|access[_-]?token|client[_-]?secret|authorization|password)\s*[=:]\s*["']?([A-Za-z0-9_./+\-=]{16,})'''),
 'bearer':re.compile(r'(?i)\bBearer\s+([A-Za-z0-9_./+\-=]{20,})')}
candidates=[]; path_hits=[]; private_reports=[]; stale=[]; docx=[]; scanned=0
for path in sorted(R.rglob('*')):
    if not path.is_file(): continue
    rel=path.relative_to(R).as_posix()
    if path.suffix.lower()=='.docx':
        with zipfile.ZipFile(path) as z:
            parts=[]
            for n in z.namelist():
                if n.endswith('.xml'):
                    tree=ET.fromstring(z.read(n)); parts.append(' '.join(tree.itertext()))
            data='\n'.join(parts)
        docx.append(dict(file=rel,inner_xml_scanned=True,characters=len(data)))
    else:
        try: data=path.read_text(encoding='utf-8-sig')
        except UnicodeDecodeError: continue
    scanned+=1
    for typ, pattern in keypatterns.items():
        for match in pattern.finditer(data):
            value=match.group(1) if match.lastindex else match.group()
            candidates.append(dict(file=rel,line=data.count('\n',0,match.start())+1,type=typ,length=len(value),sha256=hashlib.sha256(value.encode()).hexdigest()))
    lines=data.splitlines()
    for n,line in enumerate(lines,1):
        if re.search(r'[A-Za-z]:[\\/]+Users[\\/]+',line): path_hits.append(dict(file=rel,line=n))
        if rel.startswith('reports/') and ('私有' in line or '仍私有' in line) and (line.startswith('#') or '完整报告' in line):
            private_reports.append(dict(file=rel,line=n,text=line))
        if (rel.startswith('docs/') or rel in ['README.md','primoagent.py']) and ('0/48' in line or '未重跑' in line):
            stale.append(dict(file=rel,line=n,text=line))
forbidden_names=[]
for path in R.rglob('*'):
    if path.name in ['.env','private','raw_responses.jsonl','final_outputs.jsonl','journal.jsonl','security_rubric.jsonl','per_sample_scores.jsonl','__pycache__','.pytest_cache','.venv','venv']:
        forbidden_names.append(path.relative_to(R).as_posix())
scan=dict(scanned_text_or_docx_files=scanned,credential_candidates=candidates,windows_user_path_count=len(path_hits),windows_user_path_files=len({x['file'] for x in path_hits}),windows_user_paths=path_hits,private_report_markers=private_reports,forbidden_names=forbidden_names,docx_scans=docx,possible_stale_claims=stale,largest_files=sorted([dict(file=x.relative_to(R).as_posix(),bytes=x.stat().st_size) for x in R.rglob('*') if x.is_file()],key=lambda x:x['bytes'],reverse=True)[:5])
save('content_scan.json',scan)

links=[]
for doc in [R/'README.md']+list((R/'docs').glob('*.md')):
    for match in re.finditer(r'(?<!!)\[[^\]]*\]\(([^)]+)\)',doc.read_text(encoding='utf-8')):
        dest=match.group(1).split('#')[0]
        if dest and not re.match(r'\w+://',dest):
            links.append(dict(file=doc.relative_to(R).as_posix(),target=dest,exists=(doc.parent/dest).exists()))
save('documentation_links.json',links)

# Browser rendering was attempted once before the policy denial. Do not retry,
# switch browser surfaces, or indirectly serve the denied local page.
save('browser_render.json',dict(
    rendered_page_verified=False,
    initial_headless_attempt='Edge local page screenshot timed out after 40 seconds; no screenshot produced',
    subsequent_browser_attempt='CUA refused file: navigation under browser URL security policy',
    retries_after_policy_denial=0,
    verification_scope='HTML structure/local resource resolution; 12 PNG decodes; two standalone chart images visually inspected'))
print(json.dumps(dict(page=page,quant_all_returns_match=all(x['rounding_matches'] for x in quant),passports=passports,replays=len(replays),credential_candidate_count=len(candidates),candidate_locations=candidates,private_report_markers=private_reports,user_path_files=scan['windows_user_path_files'],stale_claim_count=len(stale),broken_doc_links=[x for x in links if not x['exists']]),ensure_ascii=False,indent=2))
