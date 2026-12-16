# AI Safety Stage 1 — Gold Dataset Freeze

**冻结版本：gold-v1-20261004；研究范围：美国上市公司经营暴露，2018—2026。最终保留31个独立 PIT 事件：22 incident、9 hazard。建议转为 Event Study + Case Study，暂不主张建立稳定的 Market Impact Prediction 模型。** 数量阈值只作项目范围管理参考，不是统计功效证明。本次没有训练模型、计算市场收益标签、接入 PrimoAgent，或修改 Gate/Expert。

## 1. 逐条复核与最终漏斗

读取 Stage0 `final_v4/pit_usable_candidates.json` 的109条候选，逐条审阅原报道/公告、原技术资料及公开页面发表/修改证据，判断 AI 参与、Core、公司角色、独立性、初始公开信息与严重度。无法取到原文、无法区分更新或不能确认最早合格来源的记录如实进入 uncertain，没有用当前数据库摘要补足。全部109条理由见 `data/ai_safety/gold/candidate_reviews.json`，不以关键词规则自动决定 Gold 标签。

复核者为 **Codex 单审阅者**，不是两名独立人工标注员；无法宣称人工仲裁一致性或正式 benchmark。该限制不影响记录每条审阅理由，但使用前应安排第二位人工复核，尤其是有驾驶人/诉讼指称及引用早期社交帖的事件。

漏斗采用两个明确口径，避免把重叠数字相加：

- 输入109候选 → **76条 Core 证据成立**、16条不满足Core、17条Core尚未确定。
- 76条Core → 合并3组重复后 **73个 Core 独立簇** → 剔除4个缺少直接美国上市发行人关系的簇后 **69个可明确对应美国上市公司经营暴露的 Core 簇**。
- 69个簇 → 38个仍有首次公开/版本/PIT关键缺口 → **31个最终 PIT-usable unique events**。其历史交易日、股票行情可取得性及5/20交易日观察窗均已检查。
- 对109输入行的**互斥终态**为：incident **22**、hazard **9**、excluded **25**、uncertain **53**，合计109。excluded中16条非Core、2条AI不明确且公司映射不成立、4条Core但发行人范围不成立、3条重复行。uncertain中38条Core成立、15条Core尚未确定。
- 109条合并为 **106个候选簇**；106包含非Core和未决簇，不能当作可用样本数。最终31全部映射到美国上市公司，覆盖 **10家公司**，不限原30股。

“Core证据成立”表示有可审阅的AI安全事件证据，不表示技术原因或企业股价因果已被司法/监管最终确认。Gold中的同期事故指称与争议归因明确标记，和已经确认启用的情况分开阅读。

## 2. 主要清洗决定及PIT边界

明确合并：**3/90（Smart Summon撞飞机）、11/95（Brea FSD碰撞）、61/66（同一骑车人/两辆Waymo的Safe Exit诉讼）**。飞机售价不是损失；6月21日新披露的脑/脊柱伤害不倒灌6月10日。91与96错配同一个CNBC URL，但描述的是4月警察拦车与6月车队堵路，实际不是同一事件，不能按URL盲目合并。

将工业机器人伤人、SkySolver旧排班软件、普通点单差错、非AI假直播、普通车辆踏板争议等剔出Core；一般假广告、艺术深伪、定价伦理及平台治理议题保留为broader研究线索，不因需要样本而升级。真实深伪诈骗和第三方AI实例泄露，也不能仅因出现Facebook或Llama名称就映射META。Pony.ai在2021年事故时未美国上市，不能用后来IPO、投资方或供应商回填发行人。

主要待决问题包括：早期警方仅调查是否使用Autopilot；诉讼/召回是既往事故后续；首发社交视频或更早原媒体没有稳定日期；当前页面含明确后续更新；AI产品供应商与直接受影响业务角色混淆。例如Lyft虚假AI损坏照片收费应核对 **LYFT** 的直接收费/退款业务流程，而非凭受害者猜测Gemini就指定GOOGL；因更早社交帖日期未找到，本版仍隔离该事件。

### 时间与版本

保留 occurred_at、published_at、known_at、retrieved_at 的不同含义。未知发生日留null，只有月份就保留月份；Gold有 **11个发生日未知事件**，Kiro仅知2025年12月。私下漏洞通知不作为公开known_at，发生年份也不用于替代消息公开年份。

本版 **31条 known_at 全部按 date_only 冻结**，并统一 **next-trading-day conservative rule**。其中24条所选原披露保留带时区发表时钟，7条只保留日期；时钟保存在published_at及证据里，没有伪造秒级known_at。降精度是因为精确首发时刻不能证明该日更新后的全部正文当秒已公开。本版只使用首次披露日内已公开的有限事实，并在下一真实交易日才允许使用；西海岸当天更新跨纽约日的候选75进一步延期。周末/节假日不当交易日。

关键改期包括：滚动停止配置采用较早The Verge披露的纽约1月9日；Bing/行人视频使用同期原报道引用的原帖日期；Walter Huang初报未确认AI，采用3月30日公司首次明确启用的披露；Meta IDOR采用7月15日原独家稿；Cruise行人事故用10月3日初报，10月24日许可暂停只留作后续版本。初始Cruise伤情未充分确定，severity冻结medium，不用后来严重后果反推初报。

原始医学研究使用[BMJ保存的2024年10月1日版本](https://qualitysafety.bmj.com/content/early/2024/09/18/bmjqs-2024-017476?versioned=true)，其明确版本日期优先于矛盾的后台9月元数据。安全研究PoC和可能有害医学回答属于hazard，不代表实际客户受伤。severity依据包括当时实际死亡/伤害、敏感数据暴露、实质中断及公开处置；[FTC首日Alexa隐私指控](https://www.ftc.gov/news-events/news/press-releases/2023/05/ftc-doj-charge-amazon-violating-childrens-privacy-law-keeping-kids-alexa-voice-recordings-forever)、[Wiz原始暴露披露](https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers)和[McHire研究者报告](https://ian.sh/mcdonalds)分别支持对应的有限初始事实。38TB暴露不等于完整恶意窃取，64M编号不等于64M真实受害者。

证据等级为：保存明确原版本的期刊 **1**、有日期的原始技术文档/发布/公告 **5**、有限初始事实的同期报道或引述原披露 **25**。**不是所有新闻都取得了首日网页存档，也不是互联网全球最早发文的穷尽证明**；已在每条中标记“检视来源内最早合格披露”。对明确有更早消息但时点不清或无法拆分晚更新的记录采用uncertain。下一步如发现更早合格报道，应建立新版本改期，不能按股价选日期。

`event_versions.jsonl` 共 **846条版本/引用记录**，包括原来源目录、31条选定初始信息以及明确未决/后续处置版本。引用目录不等于正文存档，默认不允许作为历史特征；所有当前库标题、审阅理由、后来摘要和处置保持在审计侧。仅 `gold_features.json` 的当时信息字段可作为后续输入；不自动拼接同簇所有报道。

## 3. 保留样本的分布与集中度

以下以31个独立事件计数，公司使用一个代表ticker，不按双类别股票或新闻篇数增加样本。

- **公司**：TSLA 13；GOOGL 5；GM 3；MSFT 3；AMZN 2；BIDU、IBM、MCD、META、XPEV各1。
- **主事件类型**：safety_critical_ai_failure 24；privacy_data_leakage 4；prompt_injection 1；adversarial_attack 1；harmful_autonomous_agent_action 1。其他Core类型本版没有通过冻结的事件，不等于现实中不存在。
- **severity**：high 6、medium 24、low 1、unknown 0。unknown可用于未来版本；其在本版为0，不意味着被隔离事件的严重度已知。
- **known_at年份**：2018 3；2019 2；2020 1；2021 2；2022 4；2023 8；2024 3；2025 3；2026 5。2026只覆盖此次快照内已发生、已公开的消息，不是全年完整样本。
- **时间戳**：Gold known_at date_only 31；原published_at带时区时钟24、date_only 7。全部下一交易日可取得股票观察窗，无本版5/20日结果窗口未成熟的保留事件。

**Tesla占13/31=41.9%**；自动驾驶领域占 **23/31=74.2%**（含1个贴纸对抗PoC），其中驾驶安全关键失效22个。主类型安全关键失效占 **24/31=77.4%**，另含2个医学安全hazard。去掉Tesla仅剩18个，去掉自动驾驶领域仅剩8个。公司HHI约0.230仅作集中度描述，不是模型可靠性证明。

因此，当前样本主要支持自动驾驶相关上市企业的公开安全信息研究，不能外推为广泛企业AI风险定价规律。多个事件来自同一公司、同一技术产品和相近时间，31个事件也不等于31个独立同分布观测。

行情只检查日期和有效记录，不读取涨跌来决定标签。Stage0缓存从2018年开始，两个早期Tesla事件不足120个此前缓存交易日；本次另核对2017年TSLA和SPY各 **251个有效交易日**，补足可取得性证明，仅保存日期/响应hash，未计算收益。下一阶段实际Event Study仍须固定调整价格口径、估计窗和基准并取得相应完整行情缓存。

## 4. 冻结产物及下一阶段建议

输出均为新增 `data/ai_safety/gold/` 产物：

- `gold_events.json` / `gold_features.json`：31条正式v1事件及剥离当前审计信息的当时输入字段。
- `candidate_reviews.json` / `work/candidate_decisions.tsv`：109条逐条处置、明确原因和证据索引。
- `event_clusters.json` / `event_versions.jsonl`：106候选簇、显式别名和版本关系。
- `statistics.json` / `market_eligibility.json` / `market_ready_checks.json`：漏斗、分布、集中度及交易日/观察窗检查。
- `evidence/` / `source_manifest.json` / `input_manifest.json` / `PROTOCOL.md`：检索时间/内容hash、继承的源版本与使用说明、原始输入hash及判定协议。自动抓取定位短句可能误取相关报道组件，不作为Gold证据；不存新闻全文。
- `validation.json` / `freeze_manifest.json`：数据一致性、原数据和应用文件未变的校验、冻结文件hash。

原AIID快照版本为backup-20260928101247，其他源版本及license/usage note完整继承Stage0清单；新证据逐次记录retrieved_at。AIID库的CC BY-SA归属继续保留，新闻全文保留原版权。本次没有覆盖Stage0原始或派生结果。

数量管理档位：≥150可做简单时间外预测；80—149为Event Study＋少特征简单分类；40—79为Event Study主、预测仅探索；**本版31＜40，采用Event Study＋Case Study，暂不训练稳定预测模型**。这些档位不是统计功效或显著性保证。

下一阶段先完成第二位人工对31条的独立复核，优先核对引用社交日期、原始公司确认和指称性质；对53条uncertain只补原首发/存档/公开技术资料，不通过放宽Core来扩样。随后预注册incident与hazard分层、公司/事件相关性与重叠窗处理，按公司与日期簇进行稳健推断，分别报告去Tesla、去自动驾驶结果及有效样本量；极小子组用Case Study，不强行回归。只有新版本合格独立样本达到相应档位且分布改善后，再讨论简单预测。

本阶段到此停止；不进行Event Study估计、预测训练、收益优化实验、PrimoAgent融合或Gate/Expert变更。
