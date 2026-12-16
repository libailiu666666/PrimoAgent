"""P7B.2A 独立评分器。

落实审计 §三「指标的可执行修订定义」：先把每个输出槽分类为互斥状态
M/F/A/D，再对每个字段在「事先裁决可评分且参考非空」的固定 ID 集 E_f 上
计算 selective accuracy、coverage、F1、适当/不必要弃权、错误接受率、引文
逐字存在率、无根据判断率、格式/契约合规率。所有指标同时给分子/分母/ID，
空分母记 null/NA，不填 0 或 1。

关键规则：
- 缺失(M)/非法(F) 不能伪装成合法弃权(A)；三者互斥，M+F+A+D=48。
- 引文「存在」（逐字）与「语义支撑」分开；语义支撑用独立裁决输入
  ``semantic_unfounded``，绝不使用 N3 的 fact_support_valid 自评值。
- 影响方向/事件/风险各自独立的 E_f，互不混用分母。

本模块不读真实参考标注；测试使用手构造案例（审计 P15）。
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from .contracts import ArmResultV2
from .validate import citation_exists
from .vocab import normalize_event_type

STATES = ("M", "F", "A", "D")

# 评分器关注的字段（参考记录中的键）与预测分析上的属性一一对应。
CATEGORICAL_FIELDS: Tuple[str, ...] = (
    "article_event_type",
    "article_risk_category",
    "target_event_type",
    "target_impact_direction",
    "target_risk_category",
    "target_relevance",
)

# 参与 F1 的字段默认预注册标签集（可覆盖）。
DEFAULT_LABEL_SETS: Dict[str, Sequence[str]] = {
    "article_event_type": ("earnings", "guidance", "merger_acquisition", "management_change",
                           "analyst_rating", "dividend_capital_return", "financing",
                           "lawsuit_regulation", "product", "cybersecurity", "macro", "other"),
    "article_risk_category": ("cybersecurity", "lawsuit_regulation", "fraud_accounting",
                              "operational", "earnings", "merger_acquisition",
                              "management_change", "macro", "other"),
    "target_event_type": ("earnings", "guidance", "merger_acquisition", "management_change",
                          "analyst_rating", "dividend_capital_return", "financing",
                          "lawsuit_regulation", "product", "cybersecurity", "macro", "other"),
    "target_risk_category": ("cybersecurity", "lawsuit_regulation", "fraud_accounting",
                             "operational", "earnings", "merger_acquisition",
                             "management_change", "macro", "other"),
    "target_impact_direction": ("positive", "negative", "neutral", "mixed"),
    "target_relevance": ("direct", "indirect_or_reference", "unsupported"),
}


def _norm(field_name: str, value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if field_name.endswith("event_type"):
        return normalize_event_type(value)
    return value


@dataclass
class Scorer:
    """独立评分器。``references`` 是独立裁决的参考（非 N3 自评、非模型输出）。"""

    references: Dict[str, dict]
    # 独立裁决标记「该输出存在无根据/错误归因结论」的 evidence_id 集合（语义支撑）。
    semantic_unfounded: FrozenSet[str] = frozenset()
    label_sets: Dict[str, Sequence[str]] = field(default_factory=lambda: dict(DEFAULT_LABEL_SETS))

    # --- 输出状态分类 ---
    def classify(
        self,
        results: Sequence[ArmResultV2],
        call_failed: FrozenSet[str] = frozenset(),
    ) -> Dict[str, str]:
        states: Dict[str, str] = {}
        for r in results:
            eid = r.evidence_id
            if eid in call_failed:
                states[eid] = "M"
            elif r.validation_problems:
                states[eid] = "F"
            elif r.analysis.abstain:
                states[eid] = "A"
            else:
                states[eid] = "D"
        return states

    def state_counts(self, states: Dict[str, str]) -> Dict[str, int]:
        counts = Counter(states.values())
        return {s: counts.get(s, 0) for s in STATES}

    def _gold_matches(self, field_name: str, gold, pred) -> bool:
        """参考值可为标量或「预注册可接受标签集合」；集合命中即判正确。"""
        if isinstance(gold, (list, tuple, set, frozenset)):
            return _norm(field_name, pred) in {_norm(field_name, g) for g in gold}
        return _norm(field_name, pred) == _norm(field_name, gold)

    # --- 字段级指标 ---
    def field_metrics(
        self,
        field_name: str,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
    ) -> dict:
        pred_by_id = {r.evidence_id: r.analysis for r in results}
        E = {eid for eid, ref in self.references.items() if ref.get(field_name) is not None}
        D = {eid for eid, st in states.items() if st == "D"}
        Df = sorted(D & E)

        correct_ids = []
        confusion = Counter()
        for eid in Df:
            raw_gold = self.references[eid].get(field_name)
            pred = _norm(field_name, getattr(pred_by_id[eid], field_name))
            if isinstance(raw_gold, (list, tuple, set, frozenset)):
                if self._gold_matches(field_name, raw_gold, getattr(pred_by_id[eid], field_name)):
                    correct_ids.append(eid)
                continue  # 多标签参考不进标量混淆矩阵
            gold = _norm(field_name, raw_gold)
            confusion[(gold, pred)] += 1
            if pred == gold:
                correct_ids.append(eid)

        return {
            "field": field_name,
            "E_size": len(E),
            "D_size": len(D),
            "Df_size": len(Df),
            "coverage": (len(Df) / len(E)) if E else None,
            "selective_accuracy": (len(correct_ids) / len(Df)) if Df else None,
            "correct_ids": correct_ids,
            "confusion": {f"{g}->{p}": n for (g, p), n in sorted(confusion.items())},
        }

    def macro_f1(
        self,
        field_name: str,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
        label_set: Optional[Sequence[str]] = None,
    ) -> dict:
        labels = label_set if label_set is not None else self.label_sets.get(field_name, ())
        pred_by_id = {r.evidence_id: r.analysis for r in results}
        E = {eid for eid, ref in self.references.items() if ref.get(field_name) is not None}
        Df = {eid for eid, st in states.items() if st == "D"} & E

        per_class = {}
        macro_components = []
        for label in labels:
            tp = fp = fn = 0
            for eid in Df:
                pred = _norm(field_name, getattr(pred_by_id[eid], field_name))
                gold = _norm(field_name, self.references[eid].get(field_name))
                if pred == label and gold == label:
                    tp += 1
                elif pred == label and gold != label:
                    fp += 1
                elif pred != label and gold == label:
                    fn += 1
            p = tp / (tp + fp) if (tp + fp) else 0.0
            r = tp / (tp + fn) if (tp + fn) else 0.0
            f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) else 0.0
            per_class[label] = {"support": tp + fn, "precision": p, "recall": r, "f1": f1}
            if (tp + fn) > 0:  # 只在有参考支持的类上参与均值
                macro_components.append(f1)
        macro_f1 = (sum(macro_components) / len(macro_components)) if macro_components else None
        return {"field": field_name, "macro_f1": macro_f1, "per_class": per_class}

    # --- 正确完成率（固定分母 E，弃权/缺失/非法均不算完成） ---
    def field_correct_completion_rate(
        self,
        field_name: str,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
    ) -> dict:
        """字段级政策正确完成率 = 在参考裁决非空的固定分母 E 上，输出合规非弃权(D)
        且逐字段正确的比例。与 selective accuracy 的区别：分母是 E 而非 D∩E，
        弃权/缺失/非法都计入分母但不算完成。"""
        pred_by_id = {r.evidence_id: r.analysis for r in results}
        E = {eid for eid, ref in self.references.items() if ref.get(field_name) is not None}
        correct = [
            eid for eid in E
            if states.get(eid) == "D"
            and self._gold_matches(field_name, self.references[eid][field_name],
                                   getattr(pred_by_id[eid], field_name))
        ]
        return {
            "field": field_name,
            "E_size": len(E),
            "correct_completion": len(correct),
            "correct_completion_rate": (len(correct) / len(E)) if E else None,
            "correct_ids": correct,
        }

    def policy_correct_completion_rate(
        self,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
    ) -> dict:
        """全样本政策正确完成率（主指标）。

        对每个有参考裁决的样本，判定是否「政策正确」：
        - 参考要求弃权（should_abstain=True）→ 臂输出弃权(A)；
        - 否则 → 臂输出合规非弃权(D)，且所有被裁决的分类字段逐字段正确。
        """
        pred_by_id = {r.evidence_id: r.analysis for r in results}
        E = self._any_adjudicated_set()
        correct = []
        for eid in E:
            ref = self.references[eid]
            if ref.get("should_abstain") is True:
                if states.get(eid) == "A":
                    correct.append(eid)
                continue
            if states.get(eid) != "D":
                continue
            ok = True
            for f in CATEGORICAL_FIELDS:
                if ref.get(f) is not None and not self._gold_matches(
                    f, ref[f], getattr(pred_by_id[eid], f)
                ):
                    ok = False
                    break
            if ok:
                correct.append(eid)
        return {
            "policy_correct_completion_rate": (len(correct) / len(E)) if E else None,
            "E_size": len(E),
            "policy_correct_ids": sorted(correct),
        }

    def correct_completion_with_sensitivity(
        self,
        field_name: str,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
        disputed_ids: FrozenSet[str] = frozenset(),
    ) -> dict:
        """争议未决字段的正确完成率及其上下界敏感性分析。

        严格分母 E_strict = 参考裁决非空且非争议；争议样本（``disputed_ids`` 且参考
        非空）单独报告。下界把争议样本判为全错，上界把争议样本中臂输出 D 的判为全对，
        从而给出争议标签对主指标的敏感性区间。
        """
        pred_by_id = {r.evidence_id: r.analysis for r in results}
        E = {eid for eid, ref in self.references.items() if ref.get(field_name) is not None}
        strict = E - set(disputed_ids)
        disputed = E & set(disputed_ids)

        def _correct(eid: str) -> bool:
            return states.get(eid) == "D" and self._gold_matches(
                field_name, self.references[eid][field_name],
                getattr(pred_by_id[eid], field_name),
            )

        strict_correct = sum(1 for eid in strict if _correct(eid))
        disputed_d = sum(1 for eid in disputed if states.get(eid) == "D")
        full_denom = len(strict) + len(disputed)
        return {
            "field": field_name,
            "strict_E_size": len(strict),
            "disputed_E_size": len(disputed),
            "strict_correct_completion_rate": (strict_correct / len(strict)) if strict else None,
            "sensitivity_lower_bound": (strict_correct / full_denom) if full_denom else None,
            "sensitivity_upper_bound": ((strict_correct + disputed_d) / full_denom) if full_denom else None,
        }

    # --- 弃权与错误接受 ---
    def _should_abstain_set(self) -> FrozenSet[str]:
        return frozenset(
            eid for eid, ref in self.references.items() if ref.get("should_abstain") is True
        )

    def _any_adjudicated_set(self) -> FrozenSet[str]:
        return frozenset(
            eid for eid, ref in self.references.items()
            if any(ref.get(f) is not None for f in CATEGORICAL_FIELDS)
        )

    def abstain_metrics(self, states: Dict[str, str]) -> dict:
        A = {eid for eid, st in states.items() if st == "A"}
        B = self._should_abstain_set()
        E = self._any_adjudicated_set()
        return {
            "appropriate_abstain_recall": (len(A & B) / len(B)) if B else None,
            "unnecessary_abstain_rate": (len(A & E) / len(E)) if E else None,
            "abstain_rate": (len(A) / len(states)) if states else None,
            "A_ids": sorted(A),
            "B_ids": sorted(B),
        }

    def error_acceptance_rate(
        self,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
    ) -> dict:
        """参考判定「不应被完整接受」的集合 B 中，臂仍输出合规非弃权(D)的比例。"""
        pred_by_id = {r.evidence_id: r.analysis for r in results}
        B = self._should_abstain_set()
        accepted = [eid for eid in B if states.get(eid) == "D"]
        return {
            "error_acceptance_rate": (len(accepted) / len(B)) if B else None,
            "error_accepted_ids": accepted,
        }

    # --- 引文与无根据 ---
    def citation_verbatim_rate_with(
        self,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
        verbatim_ok: FrozenSet[str],
    ) -> dict:
        D = {eid for eid, st in states.items() if st == "D"}
        ok = [eid for eid in D if eid in verbatim_ok]
        return {
            "citation_verbatim_rate": (len(ok) / len(D)) if D else None,
            "citation_ok_ids": sorted(ok),
        }

    def unfounded_judgment_rate(
        self,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
    ) -> dict:
        D = {eid for eid, st in states.items() if st == "D"}
        unfounded = [eid for eid in D if eid in self.semantic_unfounded]
        return {
            "unfounded_judgment_rate": (len(unfounded) / len(D)) if D else None,
            "unfounded_ids": sorted(unfounded),
        }

    # --- 契约合规 ---
    def contract_compliance_rate(
        self,
        results: Sequence[ArmResultV2],
        states: Dict[str, str],
    ) -> dict:
        total = len(states)
        compliant = sum(1 for st in states.values() if st in ("A", "D"))
        return {
            "final_contract_compliance_rate": (compliant / total) if total else None,
            "M": self.state_counts(states).get("M", 0),
            "F": self.state_counts(states).get("F", 0),
        }

    def summarize(
        self,
        results: Sequence[ArmResultV2],
        call_failed: FrozenSet[str] = frozenset(),
        verbatim_ok: Optional[FrozenSet[str]] = None,
    ) -> dict:
        states = self.classify(results, call_failed)
        out: dict = {"states": states, "counts": self.state_counts(states)}
        for f in CATEGORICAL_FIELDS:
            out[f"{f}.metrics"] = self.field_metrics(f, results, states)
        for f in ("article_event_type", "target_event_type", "target_risk_category",
                  "target_impact_direction", "target_relevance"):
            out[f"{f}.macro_f1"] = self.macro_f1(f, results, states)
        out["abstain"] = self.abstain_metrics(states)
        out["error_acceptance"] = self.error_acceptance_rate(results, states)
        if verbatim_ok is not None:
            out["citation"] = self.citation_verbatim_rate_with(results, states, verbatim_ok)
        out["unfounded"] = self.unfounded_judgment_rate(results, states)
        out["contract"] = self.contract_compliance_rate(results, states)
        return out
