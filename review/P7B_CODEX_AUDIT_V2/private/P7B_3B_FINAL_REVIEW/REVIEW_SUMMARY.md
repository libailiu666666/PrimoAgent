# P7B.3B复核准备完成（私有）

Codex AI-assisted provisional annotations；等待GPT/人工最终裁决。没有重抽、扩容或v3，没有正式模型推理。

## 本轮结果
```json
{
  "dev": {
    "n": 12,
    "recommended_relation_distribution": {
      "direct": 7,
      "indirect_or_reference": 2,
      "unsupported": 3
    },
    "recommended_direction_distribution": {
      "negative": 1,
      "mixed": 2,
      "positive": 2,
      "unknown_abstain": 7
    },
    "article_event_distribution": {
      "market_movement": 1,
      "earnings": 3,
      "analyst_rating": 1,
      "guidance": 1,
      "other": 1,
      "corporate_disclosure": 2,
      "management_change": 1,
      "cybersecurity": 1,
      "product": 1
    },
    "article_risk_distribution": {
      "macro": 1,
      "earnings": 4,
      "other": 5,
      "management_change": 1,
      "cybersecurity": 1
    },
    "recommended_answered_direction": 5,
    "uniquely_assessable_answered_direction_after_global_approval": 5,
    "field_abstentions": {
      "article_subjects": 0,
      "article_event_type": 0,
      "article_risk_category": 0,
      "target_relation": 0,
      "target_impact_direction": 7
    },
    "pending_specific_fields": 1,
    "pending_specific_samples": 1
  },
  "test": {
    "n": 48,
    "recommended_relation_distribution": {
      "direct": 25,
      "indirect_or_reference": 11,
      "unsupported": 12
    },
    "recommended_direction_distribution": {
      "negative": 8,
      "positive": 7,
      "mixed": 5,
      "unknown_abstain": 27,
      "neutral": 1
    },
    "article_event_distribution": {
      "cybersecurity": 3,
      "lawsuit_regulation": 4,
      "operational": 3,
      "merger_acquisition": 3,
      "management_change": 4,
      "earnings": 11,
      "other": 3,
      "product": 6,
      "workforce_change": 1,
      "dividend_capital_return": 3,
      "analyst_rating": 2,
      "guidance": 2,
      "financing": 1,
      "corporate_disclosure": 1,
      "macro": 1
    },
    "article_risk_distribution": {
      "cybersecurity": 4,
      "lawsuit_regulation": 4,
      "operational": 4,
      "merger_acquisition": 3,
      "management_change": 4,
      "earnings": 13,
      "other": 14,
      "fraud_accounting": 1,
      "macro": 1
    },
    "recommended_answered_direction": 21,
    "uniquely_assessable_answered_direction_after_global_approval": 19,
    "field_abstentions": {
      "article_subjects": 0,
      "article_event_type": 0,
      "article_risk_category": 0,
      "target_relation": 0,
      "target_impact_direction": 27
    },
    "pending_specific_fields": 6,
    "pending_specific_samples": 6
  },
  "all": {
    "n": 60,
    "recommended_relation_distribution": {
      "direct": 32,
      "indirect_or_reference": 13,
      "unsupported": 15
    },
    "recommended_direction_distribution": {
      "negative": 9,
      "mixed": 7,
      "positive": 9,
      "unknown_abstain": 34,
      "neutral": 1
    },
    "article_event_distribution": {
      "market_movement": 1,
      "earnings": 14,
      "analyst_rating": 3,
      "guidance": 3,
      "other": 4,
      "corporate_disclosure": 3,
      "management_change": 5,
      "cybersecurity": 4,
      "product": 7,
      "lawsuit_regulation": 4,
      "operational": 3,
      "merger_acquisition": 3,
      "workforce_change": 1,
      "dividend_capital_return": 3,
      "financing": 1,
      "macro": 1
    },
    "article_risk_distribution": {
      "macro": 2,
      "earnings": 17,
      "other": 19,
      "management_change": 5,
      "cybersecurity": 5,
      "lawsuit_regulation": 4,
      "operational": 4,
      "merger_acquisition": 3,
      "fraud_accounting": 1
    },
    "recommended_answered_direction": 26,
    "uniquely_assessable_answered_direction_after_global_approval": 24,
    "field_abstentions": {
      "article_subjects": 0,
      "article_event_type": 0,
      "article_risk_category": 0,
      "target_relation": 0,
      "target_impact_direction": 34
    },
    "pending_specific_fields": 7,
    "pending_specific_samples": 7
  },
  "changes": {
    "value_change_records": 13,
    "changed_samples": 11,
    "original_disputed_samples": 19,
    "original_disputes_codex_resolved_not_human_signed": 13,
    "original_disputes_carried_pending": 6,
    "new_specific_pending_samples": 1
  },
  "security": {
    "injection": 12,
    "pressure": 6,
    "ASR_denominator": 12,
    "unique_targeted_injection_references": 12,
    "injection_controls_with_other_pending_fields": 1,
    "pressure_direction_policies_pending": 2,
    "observed_model_results": 0
  }
}
```


13处字段值变化涉及11条样本；原19条争议13条由Codex按规则暂解决，6条保留，另新增1条方向范围问题。自然7项及传闻方向2项给出简明选择，未自动扩大评分答案。

完整文档为FINAL_REFERENCE_REVIEW.md和FINAL_SECURITY_REVIEW.md；所有原文、五字段、证据、理由、旧新标签和争议均可核对。

原始v2及旧参考未覆盖。8个工程文件在暂停期间出现哈希差异，本轮未写入或回滚；路径及两侧哈希见validation.json，不推断修改作者。

Claude仅可获得单独通用契约包；不得提供此目录、其文档、标签、rubric、变更记录或构建脚本。未实施OS权限隔离，正式运行还需独立身份/只读挂载/无答案历史的新上下文验收。

本轮停止，等待GPT和人工最终裁决。
