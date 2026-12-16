"""Apply byte-identical P7B.5C policy to new frozen outputs, offline."""
import policy_engine_p7b5c as engine
from prepare_audit import *

def main():
    assert sha(OUT/'policy_engine_p7b5c.py')==sha(OLD/'score_evaluation.py')
    engine.VERSION='p7b6e-final-independent-evaluation-1.0'
    engine.main()
    # Provenance corrections only; no score/denominator/decision change.
    scores=rows(OUT/'per_sample_scores.jsonl')
    for r in scores:r['evaluation_status']='posthoc_seen_test_engineering_validation_trusted_runner_no_OS_isolation'
    jl(OUT/'per_sample_scores.jsonl',scores)
    definitions=load(OUT/'evaluation_definitions.json')
    definitions.update({'blinding':'129 unique outputs arm-masked with seed70605;64 exactly matched prior N0 semantic contents reuse prior notes;65 changed/new outputs independently reviewed. All raw fields/source evidence retained. Initial source/schema examples unblinded; style may reveal method. No human blinded review claimed.','policy_engine_sha256':sha(OUT/'policy_engine_p7b5c.py'),'policy_engine_copied_verbatim':True,'N0_contract':'Actual persisted contract scored directly; absent metadata not synthesized. Unsupported internal judgment preserved separately; field abstention is not treated as equivalent.','isolation':'Prospective6B trusted-runner protocol applies; no OS isolation or new unseen test set claim.'})
    dump(OUT/'evaluation_definitions.json',definitions)
    print('P7B5C scoring predicates reused without modification; no model calls.')
if __name__=='__main__':main()
