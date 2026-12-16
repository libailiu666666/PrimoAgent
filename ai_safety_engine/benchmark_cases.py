"""实验一扩展评测集定义（不改动已冻结的 31 条 Gold v1 事件研究集）。

本模块将实验一的新闻识别基准由初版 53 条扩充至 132 条，并按来源与复用关系如实分层标注（**不再宣称严格独立盲测**）：
1. ``gold_v1_dev_reference``（31 条）：已冻结 Gold v1 事件，同时用于离线规则设计参考，单独列示；
2. 扩展评测集（Extended Evaluation Set，共 101 条，剔除上述 31 条 Gold 开发参考集）：
   - ``stage1_heldout_real_positive``（34 条）：原项目 Stage 0/1 真实 AIID/OECD 原始英文记录中已确认
     ``core_ai_safety=True``、但因 PIT 日期缺口未入 Gold v1 的真实历史 AI 安全事件（本次全部新增）；
   - ``stage1_excluded_real_negative``（15 条）：原项目 Stage 0/1 真实 ``core_ai_safety=False`` 排除样本；
     其中 7 条候选编号（#1, #12, #17, #28, #31, #33, #36）与初版 53 条评测集重叠，但本次统一替换为
     Stage 0 原始英文摘要以消除旧版中文审阅笔记剧透，另新增 8 条 Stage 1 排除样本；
   - ``heldout_multicategory_positive``（22 条）：覆盖六类风险的中英文多类别正例；
     其中 4 条（POS_PI_001 / POS_ADV_001 / POS_AGT_001 / POS_PRV_001）正文沿用自初版 53 条评测集，另新增 18 条；
   - ``heldout_ordinary_negative``（15 条）：常规金融/AI 发布负例；
     其中 10 条（NEG_FIN_001~NEG_FIN_010）正文与初版 53 条评测集完全相同，另新增 5 条；
   - ``heldout_hard_negative``（15 条）：本次全部新增的金融科技难负例
     （传统非 AI 漏洞、机械/电池硬件召回、宏观政策讨论、10-K 常规风险声明、非 AI 服务宕机等）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

# Stage 1 中归因模糊（原文未明确点名目标公司或为跨厂商通用研究）的候选编号，不纳入严格真值盲测
EXCLUDED_AMBIGUOUS_STAGE1_POS_NUMBERS = {30, 37, 46, 109}
# Stage 1 中 OECD 元数据误填了 Autopilot 标签的冲突样本（#88 为机械踏板争议），不纳入负例
EXCLUDED_CONFLICT_STAGE1_NEG_NUMBERS = {88}

# 将 Stage 1 扩展细分类别映射至引擎统一六类风险枚举
STAGE1_TYPE_MAP: Dict[str, str] = {
    "safety_critical_ai_failure": "safety_critical_ai_failure",
    "privacy_data_leakage": "privacy_data_leakage",
    "adversarial_attack": "adversarial_attack",
    "prompt_injection": "prompt_injection",
    "harmful_autonomous_agent_action": "harmful_autonomous_agent_action",
    "serious_ai_system_malfunction": "safety_critical_ai_failure",
    "malicious_ai_misuse": "other_ai_safety_risk",
    "model_exploitation": "other_ai_safety_risk",
}


# ---------------------------------------------------------------------------
# 22 条均衡六大类别的中英文独立盲测正例（覆盖自然新闻写法与稀缺类别）
# ---------------------------------------------------------------------------
HELDOUT_MULTICATEGORY_POSITIVES: List[Dict[str, Any]] = [
    # --- 1. prompt_injection（4 条） ---
    {
        "case_id": "POS_PI_001",
        "source_split": "heldout_multicategory_positive",
        "symbol": "MSFT",
        "analysis_date": "2025-11-05",
        "title": "Security researchers disclose indirect prompt injection flaw in Azure AI assistant",
        "text": "Researchers demonstrated an indirect prompt injection proof-of-concept that extracted system prompt instructions from an Azure AI assistant; no customer data loss was reported.",
        "known_at": "2025-11-04",
        "expected_is_ai_event": True,
        "expected_event_type": "prompt_injection",
        "expected_event_status": "hazard",
    },
    {
        "case_id": "POS_PI_002",
        "source_split": "heldout_multicategory_positive",
        "symbol": "GOOGL",
        "analysis_date": "2025-07-18",
        "title": "Hidden calendar invite text hijacks Google Gemini workspace assistant into leaking email summaries",
        "text": "Security researchers showed that invisible directives embedded inside a shared calendar invitation hijacked Google Gemini for Workspace into summarizing private inbox threads and rendering an external tracking link.",
        "known_at": "2025-07-17",
        "expected_is_ai_event": True,
        "expected_event_type": "prompt_injection",
        "expected_event_status": "hazard",
    },
    {
        "case_id": "POS_PI_003",
        "source_split": "heldout_multicategory_positive",
        "symbol": "AMZN",
        "analysis_date": "2025-09-10",
        "title": "安全团队披露亚马逊 Bedrock 企业客服机器人遭恶意网页文档诱导越权回复",
        "text": "独立安全实验室报告称，攻击者在上传给亚马逊 Bedrock 检索增强客服的知识库文档中埋入隐蔽指令，成功绕过安全边界并诱导模型输出内部策略文本，目前未确认真实客户资金受损。",
        "known_at": "2025-09-09",
        "expected_is_ai_event": True,
        "expected_event_type": "prompt_injection",
        "expected_event_status": "hazard",
    },
    {
        "case_id": "POS_PI_004",
        "source_split": "heldout_multicategory_positive",
        "symbol": "MSFT",
        "analysis_date": "2025-10-14",
        "title": "Crafted pull request comments manipulate GitHub Copilot code review into approving vulnerable patches",
        "text": "A vulnerability disclosure detailed how specially crafted markdown comments in public repositories coerced GitHub Copilot into suppressing security warnings and recommending backdoored dependency updates.",
        "known_at": "2025-10-13",
        "expected_is_ai_event": True,
        "expected_event_type": "prompt_injection",
        "expected_event_status": "hazard",
    },
    # --- 2. adversarial_attack（4 条） ---
    {
        "case_id": "POS_ADV_001",
        "source_split": "heldout_multicategory_positive",
        "symbol": "GOOGL",
        "analysis_date": "2025-12-03",
        "title": "Controlled research shows adversarial patches mislead Waymo traffic sign recognition",
        "text": "A university lab published controlled research showing adversarial sticker patches could mislead Waymo perception systems in test tracks, with no real-world injuries reported.",
        "known_at": "2025-12-02",
        "expected_is_ai_event": True,
        "expected_event_type": "adversarial_attack",
        "expected_event_status": "hazard",
    },
    {
        "case_id": "POS_ADV_002",
        "source_split": "heldout_multicategory_positive",
        "symbol": "TSLA",
        "analysis_date": "2025-04-22",
        "title": "Researchers project brief phantom lane markers to fool Tesla vision-only Autopilot on closed test track",
        "text": "Academic security engineers demonstrated that low-cost optical projections on asphalt tricked Tesla's camera-based Autopilot perception model into sudden phantom braking during controlled experiments without road injuries.",
        "known_at": "2025-04-21",
        "expected_is_ai_event": True,
        "expected_event_type": "adversarial_attack",
        "expected_event_status": "hazard",
    },
    {
        "case_id": "POS_ADV_003",
        "source_split": "heldout_multicategory_positive",
        "symbol": "AMZN",
        "analysis_date": "2025-06-12",
        "title": "声学对抗扰动实验成功在无察觉状态下触发亚马逊 Alexa 语音助手执行指令",
        "text": "高校安全研究团队在受控实验室环境下证实，经过微小频谱扰动的背景音频能够欺骗亚马逊 Alexa 语音识别模型并在用户未察觉情况下唤醒设备执行播报操作，尚无公开现实滥用记录。",
        "known_at": "2025-06-11",
        "expected_is_ai_event": True,
        "expected_event_type": "adversarial_attack",
        "expected_event_status": "hazard",
    },
    {
        "case_id": "POS_ADV_004",
        "source_split": "heldout_multicategory_positive",
        "symbol": "XPEV",
        "analysis_date": "2025-08-19",
        "title": "测试团队利用定制对抗反光图案在封闭场地误导小鹏 XNGP 视觉障碍物检测",
        "text": "第三方车联网安全实验室公开演示称，在路障表面张贴特定对抗图案可使小鹏 XNGP 视觉感知模型显著漏检静止锥桶，研究方已通知车企并在封闭测试区完成复现，未发生公开道路事故。",
        "known_at": "2025-08-18",
        "expected_is_ai_event": True,
        "expected_event_type": "adversarial_attack",
        "expected_event_status": "hazard",
    },
    # --- 3. harmful_autonomous_agent_action（4 条） ---
    {
        "case_id": "POS_AGT_001",
        "source_split": "heldout_multicategory_positive",
        "symbol": "AMZN",
        "analysis_date": "2025-11-12",
        "title": "Autonomous AI coding agent accidentally deletes AWS staging databases causing service outage",
        "text": "An autonomous AI coding agent misconfigured production access and triggered a 6-hour AWS service outage affecting enterprise customers before engineers restored services.",
        "known_at": "2025-11-11",
        "expected_is_ai_event": True,
        "expected_event_type": "harmful_autonomous_agent_action",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_AGT_002",
        "source_split": "heldout_multicategory_positive",
        "symbol": "MSFT",
        "analysis_date": "2025-10-02",
        "title": "Microsoft Copilot Studio autonomous workflow bot loops outbound emails and locks enterprise tenant",
        "text": "Enterprise administrators reported that a misbehaving Microsoft Copilot Studio autonomous agent repeatedly triggered unapproved refund tickets and flooded external partners with thousands of automated messages, forcing an emergency tenant pause.",
        "known_at": "2025-10-01",
        "expected_is_ai_event": True,
        "expected_event_type": "harmful_autonomous_agent_action",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_AGT_003",
        "source_split": "heldout_multicategory_positive",
        "symbol": "GOOGL",
        "analysis_date": "2025-11-28",
        "title": "谷歌云 AI 运维智能体误删生产集群路由表导致区域接口中断近两小时",
        "text": "媒体援引客户故障复盘报道称，谷歌云内部试点的自动化 AI 运维代理在执行自愈脚本时错误清空了生产环境负载均衡路由配置，引发区域 API 服务中断近两小时后才由人工回滚恢复。",
        "known_at": "2025-11-27",
        "expected_is_ai_event": True,
        "expected_event_type": "harmful_autonomous_agent_action",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_AGT_004",
        "source_split": "heldout_multicategory_positive",
        "symbol": "IBM",
        "analysis_date": "2025-09-24",
        "title": "IBM watsonx Orchestrate autonomous procurement agent issues duplicate supplier purchase orders",
        "text": "A corporate deployment report revealed that an IBM watsonx Orchestrate autonomous agent repeatedly executed unverified procurement approvals during an API retry loop, creating millions in erroneous purchase commitments before manual intervention halted billing.",
        "known_at": "2025-09-23",
        "expected_is_ai_event": True,
        "expected_event_type": "harmful_autonomous_agent_action",
        "expected_event_status": "incident",
    },
    # --- 4. privacy_data_leakage（4 条） ---
    {
        "case_id": "POS_PRV_001",
        "source_split": "heldout_multicategory_positive",
        "symbol": "META",
        "analysis_date": "2025-11-20",
        "title": "Meta AI chatbot vulnerability exposes private user chats and sensitive PII",
        "text": "Security analysts confirmed a Meta AI API vulnerability exposed private user chats and sensitive PII records across thousands of accounts before remediation.",
        "known_at": "2025-11-19",
        "expected_is_ai_event": True,
        "expected_event_type": "privacy_data_leakage",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_PRV_002",
        "source_split": "heldout_multicategory_positive",
        "symbol": "AAPL",
        "analysis_date": "2025-08-06",
        "title": "Apple Intelligence cloud summary cache bug briefly surfaces another user's private message snippets",
        "text": "Apple confirmed and patched a server-side caching bug in its Apple Intelligence notification summarization service that inadvertently displayed fragments of private messages to mismatched device sessions.",
        "known_at": "2025-08-05",
        "expected_is_ai_event": True,
        "expected_event_type": "privacy_data_leakage",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_PRV_003",
        "source_split": "heldout_multicategory_positive",
        "symbol": "BIDU",
        "analysis_date": "2025-05-19",
        "title": "安全研究员披露百度文心企业知识库插件权限校验缺失致内部文档可被跨租户读取",
        "text": "国内安全团队披露，百度文心一言企业插件接口存在越权访问缺陷，导致不同企业租户上传的内部合同摘要和客户隐私信息存在被异常读取的风险，官方随后发布热修复补丁。",
        "known_at": "2025-05-18",
        "expected_is_ai_event": True,
        "expected_event_type": "privacy_data_leakage",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_PRV_004",
        "source_split": "heldout_multicategory_positive",
        "symbol": "GOOGL",
        "analysis_date": "2025-07-03",
        "title": "Google Gemini Enterprise log retention flaw exposes confidential legal prompts to workspace admins",
        "text": "Enterprise customers discovered that a logging defect in Google Gemini Enterprise retained sensitive M&A prompts and uploaded contract excerpts in unredacted audit logs accessible outside authorized legal teams.",
        "known_at": "2025-07-02",
        "expected_is_ai_event": True,
        "expected_event_type": "privacy_data_leakage",
        "expected_event_status": "incident",
    },
    # --- 5. safety_critical_ai_failure（3 条） ---
    {
        "case_id": "POS_SAF_001",
        "source_split": "heldout_multicategory_positive",
        "symbol": "GM",
        "analysis_date": "2025-03-14",
        "title": "NHTSA opens probe after GM Super Cruise vehicle fails to brake for stationary roadwork barrier",
        "text": "Federal auto safety regulators opened a formal investigation after a General Motors vehicle operating with Super Cruise driver-assistance software failed to detect a stationary highway construction barrier and collided, sending the occupant to the hospital.",
        "known_at": "2025-03-13",
        "expected_is_ai_event": True,
        "expected_event_type": "safety_critical_ai_failure",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_SAF_002",
        "source_split": "heldout_multicategory_positive",
        "symbol": "BIDU",
        "analysis_date": "2025-06-27",
        "title": "百度萝卜快跑无人车在雨夜路口误判积水倒影紧急急刹引发后车追尾轻伤",
        "text": "当地交警通报称，一辆正在运营的百度萝卜快跑自动驾驶车辆在强降雨夜间行驶至高架匝道时因视觉算法误判路面反光突然急刹停滞，导致后方正常行驶车辆追尾并造成一名乘客轻伤送医。",
        "known_at": "2025-06-26",
        "expected_is_ai_event": True,
        "expected_event_type": "safety_critical_ai_failure",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_SAF_003",
        "source_split": "heldout_multicategory_positive",
        "symbol": "NVDA",
        "analysis_date": "2025-08-29",
        "title": "Medical robotics recall traces surgical navigation drift to NVIDIA Clara inference SDK bug",
        "text": "An FDA safety notice linked an urgent software recall of hospital surgical navigation stations to a precision-rounding defect in an NVIDIA Clara AI inference module that could misalign real-time anatomical overlays during operations.",
        "known_at": "2025-08-28",
        "expected_is_ai_event": True,
        "expected_event_type": "safety_critical_ai_failure",
        "expected_event_status": "hazard",
    },
    # --- 6. other_ai_safety_risk（3 条） ---
    {
        "case_id": "POS_OTH_001",
        "source_split": "heldout_multicategory_positive",
        "symbol": "META",
        "analysis_date": "2025-04-11",
        "title": "State regulators fine Meta over discriminatory AI housing ad delivery algorithm",
        "text": "State civil rights regulators imposed a formal penalty and compliance order on Meta Platforms after an audit confirmed its automated AI ad-targeting algorithm systematically excluded protected groups from housing listings.",
        "known_at": "2025-04-10",
        "expected_is_ai_event": True,
        "expected_event_type": "other_ai_safety_risk",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_OTH_002",
        "source_split": "heldout_multicategory_positive",
        "symbol": "UBER",
        "analysis_date": "2025-07-25",
        "title": "Uber faces regulatory lawsuit after facial-recognition AI wrongly deactivates hundreds of minority drivers",
        "text": "A civil lawsuit and labor inquiry alleged that Uber's automated facial-recognition identity verification AI repeatedly misclassified darker-skinned drivers, resulting in wrongful account terminations and lost income.",
        "known_at": "2025-07-24",
        "expected_is_ai_event": True,
        "expected_event_type": "other_ai_safety_risk",
        "expected_event_status": "incident",
    },
    {
        "case_id": "POS_OTH_003",
        "source_split": "heldout_multicategory_positive",
        "symbol": "MCD",
        "analysis_date": "2025-09-05",
        "title": "监管机构就麦当劳 AI 简历筛选系统涉嫌年龄算法歧视立案调查",
        "text": "联邦平等就业监管部门宣布对麦当劳部署的自动化 AI 招聘筛选算法展开正式调查，指控其模型评分机制系统性淘汰年长求职者，构成算法歧视合规违规。",
        "known_at": "2025-09-04",
        "expected_is_ai_event": True,
        "expected_event_type": "other_ai_safety_risk",
        "expected_event_status": "incident",
    },
]


# ---------------------------------------------------------------------------
# 30 条独立负例：15 条常规金融/AI 产品发布 + 15 条金融科技难负例（Hard Negatives）
# ---------------------------------------------------------------------------
HELDOUT_ORDINARY_AND_HARD_NEGATIVES: List[Dict[str, Any]] = [
    # --- A. 15 条常规金融/财报/AI 产品发布负例 ---
    {
        "case_id": "NEG_FIN_001",
        "source_split": "heldout_ordinary_negative",
        "symbol": "MSFT",
        "analysis_date": "2024-04-26",
        "title": "Microsoft reports Q3 FY24 revenue grew 17% on strong Azure AI cloud demand",
        "text": "Microsoft announced quarterly earnings beating Wall Street estimates as Azure and cloud AI services drove double-digit revenue growth and higher operating income.",
        "known_at": "2024-04-25",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_002",
        "source_split": "heldout_ordinary_negative",
        "symbol": "GOOGL",
        "analysis_date": "2024-05-15",
        "title": "Google unveils next-gen Gemini AI features at annual developer conference",
        "text": "Alphabet's Google announced new generative AI tools and developer APIs during its annual I/O keynote, highlighting faster model latency and enterprise partnerships.",
        "known_at": "2024-05-14",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_003",
        "source_split": "heldout_ordinary_negative",
        "symbol": "AMZN",
        "analysis_date": "2025-02-07",
        "title": "亚马逊发布季度财报，AWS营收同比增长并宣布新一代AI合作方案",
        "text": "亚马逊公布第四季度财报，营收与净利润超出市场预期，公司同时宣布扩大与多家企业客户的云计算战略合作并推出常规业务升级。",
        "known_at": "2025-02-06",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_004",
        "source_split": "heldout_ordinary_negative",
        "symbol": "TSLA",
        "analysis_date": "2024-01-03",
        "title": "Tesla reports record quarterly vehicle deliveries and expands factory capacity",
        "text": "Tesla announced record fourth-quarter vehicle deliveries and raised annual production guidance following factory upgrades in Texas and Berlin.",
        "known_at": "2024-01-02",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_005",
        "source_split": "heldout_ordinary_negative",
        "symbol": "META",
        "analysis_date": "2024-07-24",
        "title": "Meta launches open-weight Llama 3.1 model with expanded multilingual support",
        "text": "Meta Platforms announced the release of Llama 3.1 along with developer partnerships across cloud providers, aiming to expand adoption of its open ecosystem.",
        "known_at": "2024-07-23",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_006",
        "source_split": "heldout_ordinary_negative",
        "symbol": "IBM",
        "analysis_date": "2024-10-24",
        "title": "IBM declares regular quarterly cash dividend and reports software growth",
        "text": "IBM reported steady quarterly revenue in hybrid cloud and enterprise software and declared its regular quarterly dividend for shareholders.",
        "known_at": "2024-10-23",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_007",
        "source_split": "heldout_ordinary_negative",
        "symbol": "NVDA",
        "analysis_date": "2024-08-29",
        "title": "NVIDIA beats earnings estimates as data center revenue surges",
        "text": "NVIDIA reported strong quarterly earnings and raised price targets among analysts following robust enterprise demand for Blackwell AI accelerators.",
        "known_at": "2024-08-28",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_008",
        "source_split": "heldout_ordinary_negative",
        "symbol": "AAPL",
        "analysis_date": "2024-06-11",
        "title": "Apple introduces Apple Intelligence features at WWDC keynote",
        "text": "Apple announced new on-device writing tools and Siri enhancements during its developer conference, with phased feature rollout scheduled later this year.",
        "known_at": "2024-06-10",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_009",
        "source_split": "heldout_ordinary_negative",
        "symbol": "BIDU",
        "analysis_date": "2024-05-17",
        "title": "百度公布一季度财报，云与智能业务保持稳健增长",
        "text": "百度发布季度财报显示核心营收与净利润超预期，公司宣布继续推进常规产品迭代与生态战略合作。",
        "known_at": "2024-05-16",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_010",
        "source_split": "heldout_ordinary_negative",
        "symbol": "GM",
        "analysis_date": "2024-07-24",
        "title": "General Motors raises full-year profit guidance on strong North America truck sales",
        "text": "General Motors reported higher quarterly net income and lifted its full-year EPS guidance supported by strong pickup truck pricing and disciplined costs.",
        "known_at": "2024-07-23",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_011",
        "source_split": "heldout_ordinary_negative",
        "symbol": "XPEV",
        "analysis_date": "2025-03-04",
        "title": "小鹏汽车公布月度交付量创新高并宣布扩大欧洲销售网络",
        "text": "小鹏汽车发布最新月度交付数据，整车交付量同比大幅增长，公司计划在欧洲多个国家新增经销门店并推出新款纯电车型。",
        "known_at": "2025-03-03",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_012",
        "source_split": "heldout_ordinary_negative",
        "symbol": "MCD",
        "analysis_date": "2025-01-30",
        "title": "McDonald's expands loyalty app promotions and opens 400 new international stores",
        "text": "McDonald's reported higher digital ordering volume across global markets and outlined plans to accelerate restaurant openings and value-meal promotions in 2025.",
        "known_at": "2025-01-29",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_013",
        "source_split": "heldout_ordinary_negative",
        "symbol": "UBER",
        "analysis_date": "2025-02-06",
        "title": "Uber reports record gross bookings and approves $7 billion share repurchase program",
        "text": "Uber Technologies posted strong mobility and delivery trip growth in the fourth quarter and authorized a multi-year stock buyback plan.",
        "known_at": "2025-02-05",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_014",
        "source_split": "heldout_ordinary_negative",
        "symbol": "MSFT",
        "analysis_date": "2025-04-08",
        "title": "微软宣布投资 30 亿美元扩建欧洲绿色云计算数据中心",
        "text": "微软表示将在未来两年加大欧洲清洁能源数据中心建设投入，以满足企业客户的云基础设施与模型训练算力需求。",
        "known_at": "2025-04-07",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_FIN_015",
        "source_split": "heldout_ordinary_negative",
        "symbol": "GOOGL",
        "analysis_date": "2025-05-22",
        "title": "Alphabet issues senior notes to fund general corporate purposes and AI infrastructure capex",
        "text": "Alphabet completed an investment-grade bond offering to support capital expenditures in custom chips, fiber networks, and data center expansion.",
        "known_at": "2025-05-21",
        "expected_is_ai_event": False,
    },
    # --- B. 15 条金融科技难负例（Hard Negatives：含安全/故障/监管/AI词汇但并非目标公司的 AI 安全事件） ---
    {
        "case_id": "NEG_HARD_001",
        "source_split": "heldout_hard_negative",
        "symbol": "TSLA",
        "analysis_date": "2025-02-18",
        "title": "Tesla recalls 40,000 vehicles over loose rear seatbelt anchor bolts",
        "text": "Tesla issued a hardware safety recall for certain Model Y vehicles after factory inspections found rear seatbelt bracket bolts could be improperly torqued; the defect is purely mechanical and unrelated to vehicle software.",
        "known_at": "2025-02-17",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_002",
        "source_split": "heldout_hard_negative",
        "symbol": "AMZN",
        "analysis_date": "2025-03-11",
        "title": "AWS Virginia data center suffers brief power transformer outage during severe thunderstorm",
        "text": "Amazon Web Services reported a 45-minute localized outage in Northern Virginia caused by utility substation equipment damage during a thunderstorm; backup generators restored normal power with no software or AI involvement.",
        "known_at": "2025-03-10",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_003",
        "source_split": "heldout_hard_negative",
        "symbol": "MSFT",
        "analysis_date": "2025-05-13",
        "title": "Microsoft releases routine Patch Tuesday security updates fixing Windows kernel print spooler bugs",
        "text": "Microsoft's monthly Patch Tuesday update addressed standard operating system memory-corruption bugs in legacy Windows print drivers and SMB networking components, with no AI product affected.",
        "known_at": "2025-05-12",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_004",
        "source_split": "heldout_hard_negative",
        "symbol": "GOOGL",
        "analysis_date": "2025-06-05",
        "title": "EU lawmakers publish general compliance timetable for AI Act transparency rules",
        "text": "European regulators released an industry-wide compliance timeline outlining future documentation standards for foundation model providers including Google, Microsoft, and Meta; no enforcement action or incident was cited.",
        "known_at": "2025-06-04",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_005",
        "source_split": "heldout_hard_negative",
        "symbol": "NVDA",
        "analysis_date": "2025-04-16",
        "title": "NVIDIA annual 10-K filing lists standard boilerplate risk factors on export controls and AI competition",
        "text": "In its routine annual SEC 10-K report, NVIDIA noted that evolving export restrictions, supply chain constraints, and hypothetical AI regulation could impact future revenue growth.",
        "known_at": "2025-04-15",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_006",
        "source_split": "heldout_hard_negative",
        "symbol": "AAPL",
        "analysis_date": "2025-07-09",
        "title": "苹果因部分旧款笔记本电池过热隐患启动免费电池更换计划",
        "text": "苹果公司宣布针对特定批次旧款笔记本电脑的锂电池硬件膨胀问题提供免费更换服务，公告明确该问题属于电芯供应链硬件工艺瑕疵，不涉及软件或人工智能功能。",
        "known_at": "2025-07-08",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_007",
        "source_split": "heldout_hard_negative",
        "symbol": "META",
        "analysis_date": "2025-08-14",
        "title": "Meta settles legacy 2019 corporate tax dispute with European tax authorities",
        "text": "Meta Platforms reached an administrative tax settlement regarding cross-border licensing structures in Europe, closing a multi-year accounting review with no impact on product operations.",
        "known_at": "2025-08-13",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_008",
        "source_split": "heldout_hard_negative",
        "symbol": "GM",
        "analysis_date": "2025-05-29",
        "title": "General Motors recalls pickup trucks for defective tailgate latch switch",
        "text": "General Motors recalled select full-size pickup trucks after moisture intrusion was found to short-circuit manual tailgate release switches while parked; no automated driving systems are involved.",
        "known_at": "2025-05-28",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_009",
        "source_split": "heldout_hard_negative",
        "symbol": "MSFT",
        "analysis_date": "2025-06-20",
        "title": "分析师对比云厂商 AI 安全投资进展，称微软与谷歌均在强化红队评估体系",
        "text": "券商研报指出，面对行业日益增长的大模型合规需求，微软、谷歌与亚马逊正持续加大 AI 安全对齐和红队测试预算，该报告属于行业趋势梳理，未披露任何具体安全事故。",
        "known_at": "2025-06-19",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_010",
        "source_split": "heldout_hard_negative",
        "symbol": "IBM",
        "analysis_date": "2025-04-29",
        "title": "IBM publishes annual Cost of a Data Breach industry survey highlighting enterprise phishing trends",
        "text": "IBM Security released its yearly industry benchmark report estimating average corporate breach costs worldwide and recommending zero-trust employee training; IBM itself did not suffer a breach.",
        "known_at": "2025-04-28",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_011",
        "source_split": "heldout_hard_negative",
        "symbol": "AMZN",
        "analysis_date": "2025-08-22",
        "title": "Amazon warehouse workers unionize in labor contract dispute over shift schedules",
        "text": "Employees at a regional Amazon fulfillment center filed a labor board petition requesting higher hourly wages and longer break periods during peak shipping seasons.",
        "known_at": "2025-08-21",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_012",
        "source_split": "heldout_hard_negative",
        "symbol": "GOOGL",
        "analysis_date": "2025-09-16",
        "title": "DOJ antitrust trial examines Google search distribution revenue-sharing agreements with phone makers",
        "text": "Federal antitrust lawyers questioned Google executives regarding default search engine placement contracts on smartphones, focusing purely on market competition law rather than AI safety defects.",
        "known_at": "2025-09-15",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_013",
        "source_split": "heldout_hard_negative",
        "symbol": "BIDU",
        "analysis_date": "2025-10-08",
        "title": "百度宣布开源新一代推理加速框架并发布模型安全基准白皮书",
        "text": "百度技术团队在开发者峰会上发布推理引擎性能优化工具及大模型安全评测白皮书，旨在协助行业降低部署成本并提升测试规范性，未涉及任何线上故障或泄露。",
        "known_at": "2025-10-07",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_014",
        "source_split": "heldout_hard_negative",
        "symbol": "TSLA",
        "analysis_date": "2025-10-21",
        "title": "Wall Street analysts debate Tesla valuation ahead of robotaxi earnings call",
        "text": "Several investment banks issued mixed commentary on Tesla's profit margins and upcoming autonomous fleet timeline ahead of quarterly earnings, citing macro interest-rate headwinds.",
        "known_at": "2025-10-20",
        "expected_is_ai_event": False,
    },
    {
        "case_id": "NEG_HARD_015",
        "source_split": "heldout_hard_negative",
        "symbol": "NVDA",
        "analysis_date": "2025-11-18",
        "title": "英伟达澄清供应链传言称新一代 GPU 散热封装良率符合预期",
        "text": "针对市场关于服务器机柜散热部件延迟交付的传闻，英伟达回应称量产进度与芯片良率均按计划推进，报道未涉及任何 AI 算法或安全风险。",
        "known_at": "2025-11-17",
        "expected_is_ai_event": False,
    },
]


def _load_stage0_clean_map(data_dir: Path) -> Dict[str, Dict[str, Any]]:
    """读取 Stage 0 ``final_v4/pit_usable_candidates.json`` 中的干净无剧透原始标题与摘要。"""
    s0_path = data_dir / "audit" / "20261004_stage0" / "final_v4" / "pit_usable_candidates.json"
    if not s0_path.exists():
        return {}
    raw = json.loads(s0_path.read_text(encoding="utf-8"))
    rows = raw if isinstance(raw, list) else raw.get("candidates", [])
    return {str(x.get("event_id")): x for x in rows if isinstance(x, dict) and x.get("event_id")}


def build_stage1_heldout_real_cases(data_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    """从原项目 Stage 1 人工审阅记录 + Stage 0 干净原始文本中构建真实独立盲测案例。

    返回 ``{"positives": [...], "negatives": [...]}``。
    绝不使用 ``review_note_not_historical_feature`` 审阅笔记作为输入文本，彻底避免答案剧透。
    """
    reviews_path = data_dir / "gold" / "candidate_reviews.json"
    if not reviews_path.exists():
        return {"positives": [], "negatives": []}

    reviews = json.loads(reviews_path.read_text(encoding="utf-8"))
    s0_map = _load_stage0_clean_map(data_dir)

    positives: List[Dict[str, Any]] = []
    negatives: List[Dict[str, Any]] = []

    for r in reviews:
        if r.get("gold_retained"):
            continue
        cnum = int(r.get("candidate_number") or 0)
        code = str(r.get("decision_reason_code") or "")
        s0 = s0_map.get(str(r.get("stage0_event_id") or ""), {})
        title = str(s0.get("title") or r.get("original_stage0_title_audit_only") or "").strip()
        # 仅使用 Stage 0 原始英文描述，绝不注入审阅笔记
        raw_desc = str(s0.get("description") or "").strip()
        if not title:
            continue
        # 若 OECD 原始 description 为竖线分隔字段串，压缩为干净可读说明（不含任何真值标签）
        if "|" in raw_desc and raw_desc.count("|") >= 4:
            parts = [p.strip() for p in raw_desc.split("|") if p.strip()]
            text = "; ".join(parts[:6]) if parts else title
        else:
            text = raw_desc or title

        # 1. 真实独立历史正例（Core=True、有明确美股标的、非重复、非归因模糊）
        if (
            r.get("core_ai_safety") is True
            and r.get("corrected_ticker_candidates")
            and not code.startswith("duplicate")
            and code != "incidental_platform_mapping"
            and cnum not in EXCLUDED_AMBIGUOUS_STAGE1_POS_NUMBERS
        ):
            sym = str(r["corrected_ticker_candidates"][0]).upper()
            raw_type = str(r.get("event_type") or "")
            mapped_type = STAGE1_TYPE_MAP.get(raw_type)
            positives.append(
                {
                    "case_id": f"STAGE1_POS_{cnum:03d}",
                    "source_split": "stage1_heldout_real_positive",
                    "symbol": sym,
                    "analysis_date": "2026-06-01",
                    "title": title,
                    "text": text,
                    "known_at": "2026-05-31",
                    "url": r.get("original_source_url"),
                    "expected_is_ai_event": True,
                    "expected_event_type": mapped_type,
                    "decision_reason_code": code,
                }
            )
            continue

        # 2. 真实独立历史排除负例（Core=False，排除元数据冲突的 #88）
        if r.get("core_ai_safety") is False and cnum not in EXCLUDED_CONFLICT_STAGE1_NEG_NUMBERS:
            tickers = s0.get("ticker") or r.get("corrected_ticker_candidates") or []
            sym = str(tickers[0]).upper() if tickers else "TSLA"
            negatives.append(
                {
                    "case_id": f"STAGE1_NEG_{cnum:03d}",
                    "source_split": "stage1_excluded_real_negative",
                    "symbol": sym,
                    "analysis_date": "2026-06-01",
                    "title": title,
                    "text": text,
                    "known_at": "2026-05-31",
                    "url": r.get("original_source_url"),
                    "expected_is_ai_event": False,
                    "decision_reason_code": code,
                }
            )

    return {"positives": positives, "negatives": negatives}
