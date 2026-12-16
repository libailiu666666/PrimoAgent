# AI Safety Stage 2 — Event Study + Case Study

**当前31个Gold事件能够完成可复核的Event Study与案例分析，但不支持稳定的Market Impact Prediction。** 全样本三个窗口的平均CAR均没有在公司聚类bootstrap下形成明确同向结果；去Tesla后短窗变为负值，去自动驾驶后中期波动变化接近零。少数事件、公司结构、市场模型基线和同期其他消息明显影响解释。局部分层区间不跨零，也不足以建立可外推的预测规律。本轮只估计事件研究统计基线，没有训练预测器或接入PrimoAgent。

## 1. 冻结输入与行情覆盖

使用 **gold-v1-20261004**：31个独立事件、22 incident、9 hazard、10家公司；2018—2026，不取原30股交集。TSLA 13/31、自动驾驶23/31、安全关键失效24/31。没有重新合并、删除或改变日期和severity。输入SHA-256如下，全部Gold文件与原主线文件的前后核验见 `validation.json`。

- `data/ai_safety/gold/gold_events.json`：`75629e2f90dfc501773ccb0abc6abbaa2d14e411dbf46fbb657d1e3a2a6ea35e`
- `data/ai_safety/gold/gold_features.json`：`fb17ada15028f33d4f5a867f37b51052853afad9f0ed697aa64042289ab8b861`
- `docs/plans/AI_SAFETY_GOLD_DATASET_REPORT.md`：`a6d1c0677f5bc9e84501a4b89a7fec19bddf9682d6aab601228d7e0503fe2372`

全部 **31/31** 通过行情匹配。股票与SPY统一采用Yahoo Finance公开可访问chart接口的 `indicators.adjclose[0].adjclose`；每个事件按SPY真实交易日检查 **[-130,+25]共156个价格观测**，缺失0、填补0。100个估计收益均有前一日价格。其余公司及SPY各2451条、XPEV上市后1532条，总计26042条报价记录；前者2017-01-03—2026-10-02，XPEV 2020-08-27—2026-10-02。

本轮行情retrieved_at为 **2026-10-04T13:50:56.024186+00:00 至 2026-10-04T13:51:36.317884+00:00**。逐ticker URL、响应hash、检索尝试和使用说明在 `market_source_manifest.json`；完整交易日期、缺失审计在 `market_coverage.json`。公开可访问不等于开放授权，行情仅作本地研究缓存。历史复权价格来自当前供应商版本，**不是供应商历史版本级PIT价格**；本轮PIT保证针对冻结信息可用日与前置估计窗，不声称取得当年行情快照。

## 2. 事先固定的统计协议

协议和六案例在 **2026-10-04T13:48:08.526360+00:00** 冻结，早于本轮行情下载与收益计算；记录见 `protocol.json` 和 `case_study_selection.json`。

- **T0**：严格沿用Gold的 `eligible_trading_date`，并验证是date-only known_at之后第一真实SPY交易日。不能默认当天可交易。
- **主模型**：调整后收盘简单日收益；用 **[-120,-21]共100个收益**单次OLS估计截距α与SPY斜率β。`AR = R_stock - (α + β R_SPY)`；CAR按日AR算术求和，**[0,+1]/[0,+5]/[0,+20]分别含2/6/21个收益**。这属于用户指定的事件研究基线估计，不是Market Impact Prediction训练。
- **敏感性**：同时保留日度stock−SPY之和及两者分别复利后持有收益之差；不替换主CAR。
- **波动**：pre **[-20,-1]20个收益**；post **[0,+5]6个、[0,+20]21个收益**；样本标准差ddof=1乘√252，post−pre以年化百分点报告。六收益短窗估计很不稳定，年化只是统一表达。
- **MDD**：从T0收盘价开始，`min(P_t / 历史截至t最大P - 1)`，分别用T0…T0+5及T0…T0+20价格；负号表示下行幅度。它**不含T0前一收盘到T0的首个隔夜收益**，与CAR/波动的首日收益口径区别已预先写入协议。不额外加入volume指标。
- **统计**：事件等权均值、中位数、样本SD；按公司有放回抽取公司、每次保留被抽公司的全部事件，10000次percentile 95% CI，主seed=20261004，子组按冻结顺序加序号。公司抽样保留公司内依赖，重抽样事件总数可以变化；不是事件独立bootstrap。单公司/单事件组不生成推断区间。均值及中位数CI均写入CSV，正文展示均值CI。没有p-value筛选。

**研究对象是公开事件信息之后的窗口表现。** 保守规则可能漏掉披露当日已实现的即时反应；若事故早已公开、随后才确认AI参与，测量的是该次合格披露之后的表现。例如Walter Huang案例不是从死亡发生日开始。结论不能等同于事件全程市场损失。

## 3. RQ2-1：收益、波动与回撤

| 指标 | N | 均值 | 中位数 | 样本SD | 均值bootstrap 95% CI |
| --- | --- | --- | --- | --- | --- |
| CAR[0,+1]（%） | 31 | -0.20 | -0.04 | +3.30 | [-1.14, +0.34] |
| CAR[0,+5]（%） | 31 | +0.11 | -1.04 | +6.55 | [-2.72, +1.55] |
| CAR[0,+20]（%） | 31 | +2.53 | +2.93 | +13.08 | [-1.12, +6.15] |
| Δ波动[0,+5]（年化百分点） | 31 | +1.10 | -3.48 | +23.11 | [-8.27, +7.66] |
| Δ波动[0,+20]（年化百分点） | 31 | +4.77 | +3.48 | +14.91 | [-1.39, +8.89] |
| MDD[0,+5]（%） | 31 | -4.39 | -3.44 | +4.35 | [-5.81, -2.40] |
| MDD[0,+20]（%） | 31 | -10.97 | -9.29 | +8.45 | [-14.53, -5.02] |

短窗CAR均值接近零，中期均值为正但区间仍跨零。CAR[0,+5]的中位数为−1.04%，SD为6.55%，反映分布异质、均值受正尾抵消；不能归纳“AI安全信息公开后普遍下跌”。CAR[0,+20]中位数的条件区间为[+0.37%,+4.12%]，和均值区间不同，也不是因果获利证据。

Δ波动[0,+5]均值+1.10、中位数−3.48个百分点；其中位数区间[−8.62,−1.97]，说明均值与典型事件方向也不同。Δ波动[0,+20]均值+4.77、中位数+3.48，但均值与中位数区间均跨零。MDD中期平均下行幅度10.97%、中位幅度9.29%；**没有前期MDD或匹配无事件控制基准，不能称之为异常回撤增加**。MDD按定义非正，区间为负本身不证明事件风险效应。

![CAR[0,+5]逐事件分布](../../data/ai_safety/event_study/stage2_v1/figures/car05_distribution.png)

## 4. RQ2-2/3：状态、severity与类型

| 组别 | N / 公司簇 | CAR[0,+1]均值%（95% CI） | CAR[0,+5]均值% | CAR[0,+20]均值% | Δ波动20日百分点 | MDD20日% |
| --- | --- | --- | --- | --- | --- | --- |
| Incident-only | 22 / 8 | -0.52 [-1.16, -0.08] | -0.22 | +2.57 | +6.73 | -11.70 |
| Hazard | 9 / 5 | +0.57 [-1.59, +1.71] | +0.91 | +2.43 | -0.01 | -9.18 |
| High | 6 / 4 | -0.93 [-1.36, -0.71] | +1.60 | +5.00 | +5.13 | -8.78 |
| Medium | 24 / 10 | -0.02 [-1.19, +0.65] | -0.26 | +1.85 | +5.33 | -11.59 |
| Low | 1 / 1 | -0.29 [—, —] | +0.08 | +3.98 | -10.75 | -9.29 |

incident在2收益短窗的均值为−0.52%，区间[−1.16%,−0.08%]；hazard为+0.57%，区间跨零。更长窗口两组都混合正负结果，incident的中期波动变化均值+6.73、hazard约−0.01个百分点，**没有直接估计两组差值的区间，不能把两组各自CI比较当成正式差异检验**；hazard仅9条、5公司，限制很强。

high仅6事件、4公司，两收益CAR约−0.93%且条件区间未跨零；到六收益/21收益窗转为+1.60%/+5.00%，均值区间跨零。high与medium中期Δ波动分别+5.13/+5.33个百分点，没有稳定严重度梯度。high的波动均值条件CI下界约+0.04个百分点，不能在多窗口、多组背景下挑选为稳健证据。low唯一Bing prompt injection仅描述，SD和CI留空。

![incident和hazard的CAR与波动](../../data/ai_safety/event_study/stage2_v1/figures/incident_hazard_comparison.png)

主类型分布仍高度不均衡，下表只描述，完整均值/中位数/SD见 `event_type_descriptive.json`，不对单事件类型作推断。

| 类型 | N | CAR[0,+5]均值% | CAR[0,+20]均值% | Δ波动20日百分点 |
| --- | --- | --- | --- | --- |
| adversarial_attack | 1 | -5.34 | -22.52 | +8.22 |
| harmful_autonomous_agent_action | 1 | +0.47 | +10.04 | -6.84 |
| privacy_data_leakage | 4 | -0.70 | +1.02 | +6.66 |
| prompt_injection | 1 | +0.08 | +3.98 | -10.75 |
| safety_critical_ai_failure | 24 | +0.46 | +3.45 | +5.44 |

## 5. RQ2-4：Tesla、自动驾驶与少数事件

| 样本 | N / 公司簇 | CAR[0,+1]均值% | CAR[0,+5]均值%（95% CI） | CAR[0,+20]均值%（95% CI） | Δ波动20日百分点 | MDD20日% |
| --- | --- | --- | --- | --- | --- | --- |
| Full | 31 / 10 | -0.20 | +0.11 [-2.72, +1.55] | +2.53 [-1.12, +6.15] | +4.77 | -10.97 |
| Ex-Tesla | 18 / 9 | -0.79 | -1.59 [-3.40, -0.63] | +1.52 [-1.94, +7.60] | +0.97 | -6.70 |
| Ex-Autonomous-Driving | 8 / 5 | -0.45 | -0.67 [-1.72, +0.33] | +2.85 [+2.24, +3.18] | -0.02 | -4.34 |
| Incident-only | 22 / 8 | -0.52 | -0.22 [-3.06, +1.12] | +2.57 [-0.79, +7.26] | +6.73 | -11.70 |

自动驾驶按Gold领域判定，包含TSLA、GOOGL/Waymo、GM/Cruise、BIDU、XPEV共23条，**包含贴纸对抗PoC，不等同于删去全部safety-critical类型**。去Tesla的短窗负CAR在当前公司抽样下区间未跨零；去自动驾驶只余8事件、5公司，六收益CAR区间又跨零。非驾驶中期CAR约+2.85%，区间[+2.24%,+3.18%]较窄，仅是这8条、该聚类方法和基线的条件描述，不能外推至广泛企业AI风险，更不能据此建立稳定预测器。公司bootstrap固定保留公司内部全部事件，也不估计未观察事件的异质性。

中期Δ波动从全样本+4.77下降为去Tesla+0.97、去驾驶−0.02个百分点；MDD幅度分别10.97%、6.70%、4.34%。风险幅度明显受到驾驶与Tesla公司结构影响，不能把高波动公司的固有风险全部解释成AI安全反应。

同一主样本的简单日差额敏感性均值为−0.10%、+0.40%、+2.95%，复利持有收益差为−0.10%、+0.37%、+3.17%；去Tesla六收益差分别−1.02%/−1.06%，也为负。总体方向部分一致，但个别案例对α/β基线非常敏感，见GM与IBM案例。所有固定替代口径在 `robustness_results.csv`，仅作敏感性描述。

![去Tesla与去驾驶的CAR比较](../../data/ai_safety/event_study/stage2_v1/figures/sample_car_comparison.png)

`influence_diagnostics.json`保留全部事件，只描述影响：六收益绝对CAR前三为#75 TSLA +14.83%、#7 TSLA −13.30%、#76 TSLA +11.85%；21收益绝对CAR前三为#26 TSLA +32.54%、#97 XPEV +28.73%、#76 TSLA +24.08%。TSLA对全样本中期均值贡献+1.65个百分点、XPEV唯一事件贡献+0.93个百分点，而全样本均值只有+2.53%。这不是把事件删去重做最优结果。逐一留出事件的六收益均值范围[−0.38%,+0.56%]会跨方向；中期范围[+1.53%,+3.36%]仍为正，但CI、公司依赖与混杂限制保留。

## 6. 依赖、混杂与Regime

31个事件不能按IID解释。15个有[0,+20]窗口重叠，共13对；其中4对为同公司，5个事件与同公司另一事件T0相距不超过20交易日。TSLA #26/#76/#83构成2023年5月连续披露，GOOGL #55/#50也重叠。`event_level_results.*`保存同公司、重叠和相近日期事件ID，`overlap_pairs.json`逐对保留共享日期。没有因此修改Gold的独立事件簇。公司bootstrap覆盖公司内多事件相关性，**没有充分消除跨公司的共同宏观时点，也没有把α/β估计误差纳入区间**；10家公司及极小子组的区间只能作条件不确定性描述。

逐事件混杂审计共31条，最终口径为 `event_confound_audit_final.json`，每条分开标记earnings、M&A、lawsuit、launch、regulatory、macro及其他新闻，并保留日期、URL、pre/post和信息边界。28个至少匹配一条公司日历/消息，9个post窗含可在该窗交易的财报发布；统计不把末日盘后财报算作该窗反应。MSFT #34的10月30日财报在最后一日盘后，价格反应从下一日开始，已标注边界。FOMC公告只标记**政策日历暴露，不自动称为意外宏观冲击**。2018/2019旧新闻索引与直接HTTPS失败后，改用官方历史档案读取并保留补充来源；没有因网络问题猜造政策日期。

核查是有限范围，没有完成每个公司所有新闻和诉讼的穷尽检索。没有查明的分类为 `not_exhaustively_checked`，不写成“无混杂”；日历会议或常规股息也不自动称为重大冲击。#75同时有[4月23日Tesla财报](https://ir.tesla.com/)的pre背景及[4月29日中国FSD相关Reuters报道](https://finance.yahoo.com/news/baidu-tesla-agree-mapping-deal-042402833.html)；#26/#76/#83窗口重叠并覆盖[Ford 5月25日公告](https://media.ford.com/content/fordmedia/fna/us/en.relatedmedia.viewmore.article.html/content/fordmedia/fna/us/en/media-kits/2021/electric-vehicles/jcr%3Acontent/content/media_section_800b/media-section-parsys/relatedmedia_8f68.html)与[GM 6月8日充电合作](https://investor.gm.com/news-releases/news-release-details/general-motors-doubles-down-commitment-unified-charging-standard/)；#97覆盖[同期P5上市与交付公告](https://ir.xiaopeng.com/zh-hans/news-releases/news-release-details/xpeng-announces-vehicle-delivery-results-september-and-third)。#7的负尾虽有前窗财报背景，未充分识别其短窗全部公司消息，不能定归AI事故。

Cruise #78的[10月24日许可暂停](https://www.dmv.ca.gov/portal/news-and-media/dmv-statement-on-cruise-llc-suspension/)是原事件后续处置，与同日[GM财报](https://investor.gm.com/news-releases/news-release-details/gm-releases-2023-third-quarter-results)及UAW罢工背景并存。后续监管消息在结果窗口作为新信息记录，**不新增独立Gold事件，不改变10月3日known_at或medium标签**。10月30日劳工协议是后来上载的日期文件，首次公开时钟未穷尽确认，只作背景，不能当作历史输入。

Regime只读复用既有 `output/regime/regime_daily.csv`，取T0前一交易日收盘状态，核对训练截止日/feature_as_of和threshold_version；不读T0收盘来为当天开盘补标签，不重新拟合或修改定义。Bull 16、Neutral 4、Bear 3、未覆盖8；Bull/Neutral/Bear的六收益平均CAR为+2.45%/−4.14%/−2.37%，21收益为+4.93%/−1.51%/−1.28%。这些小组与公司、年份混合，Bear只有2家公司，不作Regime效应回归或可靠差异宣称。

## 7. 六个事前选定Case Study

按公司、四种类型、两状态、high/medium、2018/2019/2022/2023/2026及可取得的Bull/Bear状态选择#13、#106、#108、#22、#18、#51，覆盖5家公司；没有依据跌幅排名挑选。早期三个案例Regime未覆盖，不伪造Neutral。各图T0−20价格归一为100，阴影是T0后窗口；表述中的持有收益从T0−1收盘算至T0+20，与CAR包含首日收益保持一致。

### #13 TSLA：Tesla公开确认Walter Huang死亡碰撞中Autopilot启用

**known_at 2018-03-30 → T0 2018-04-02；incident / high；safety_critical_ai_failure；Regime 未覆盖（前一交易日 2018-03-29）。** 当时事实：公司3月30日声明确认启用；3月23日死亡事故已公开，技术原因未定。[Gold原始来源](https://www.tesla.com/blog/update-last-weeks-accident)。occurred_at为2018-03-23，不以发生日替换公开日。

CAR三个窗口依次 **+2.11% / +10.90% / +12.87%**；波动pre→post5/post20为51.44%→89.14%/56.51%，变化+37.70/+5.08年化百分点；MDD5/20为-5.25%/-8.19%。股票/SPY的[0,+20]持有收益分别+10.43%/+0.52%。

这是公司首次确认AI参与的披露，事故本身一周前已公开；[4月3日产量/交付公告](https://ir.tesla.com/_flysystem/s3/sec/000156459018007463/tsla-8k_20180403-gen_0.pdf)落在两收益主窗内。正CAR包含后来反弹，不能表述为致命事故提高价值；图中事件前已有明显下行。

![案例13：股票与SPY](../../data/ai_safety/event_study/stage2_v1/figures/case_13_TSLA.png)

### #106 TSLA：受控研究以路面贴纸干扰Autopilot车道识别

**known_at 2019-03-29 → T0 2019-04-01；hazard / medium；adversarial_attack；Regime 未覆盖（前一交易日 2019-03-29）。** 当时事实：原技术文档演示反向车道误导；是研究PoC，没有已报告实际客户伤害。[Gold原始来源](https://keenlab.tencent.com/en/2019/03/29/Tencent-Keen-Security-Lab-Experimental-Security-Research-of-Tesla-Autopilot/)。occurred_at为未知，不以发生日替换公开日。

CAR三个窗口依次 **+0.47% / -5.34% / -22.52%**；波动pre→post5/post20为38.14%→67.90%/46.36%，变化+29.76/+8.22年化百分点；MDD5/20为-8.23%/-19.42%。股票/SPY的[0,+20]持有收益分别-14.71%/+4.09%。

[4月3日盘后交付公告](https://ir.tesla.com/_flysystem/s3/sec/000156459019010743/tsla-8k_20190403-gen_0.pdf)及[4月24日盘后财报](https://ir.tesla.com/press-release/tesla-releases-first-quarter-2019-financial-results)分别污染短、中窗，不能将长期下行全部归给受控PoC；没有实际客户损害。

![案例106：股票与SPY](../../data/ai_safety/event_study/stage2_v1/figures/case_106_TSLA.png)

### #108 IBM：Watson原始报道揭示不安全治疗建议

**known_at 2018-07-25 → T0 2018-07-26；hazard / medium；safety_critical_ai_failure；Regime 未覆盖（前一交易日 2018-07-25）。** 当时事实：合成病例训练产生不安全建议的初始披露；没有已报告患者实际受伤。[Gold原始来源](https://www.statnews.com/2018/07/25/ibm-watson-recommended-unsafe-incorrect-treatments/)。occurred_at为未知，不以发生日替换公开日。

CAR三个窗口依次 **+0.10% / -1.35% / +1.83%**；波动pre→post5/post20为18.63%→8.39%/15.45%，变化-10.23/-3.18年化百分点；MDD5/20为-2.56%/-2.56%。股票/SPY的[0,+20]持有收益分别+0.22%/+0.63%。

[7月18日财报](https://www.ibm.com/investor/events/ibm-2018-q2-earnings-announcement)处于pre波动窗，7月31日常规股息公告及8月1日FOMC处于post；公司其他新闻未穷尽。简单21收益stock−SPY之和约−0.33%，而市场模型CAR为正，体现估计截距的影响。

![案例108：股票与SPY](../../data/ai_safety/event_study/stage2_v1/figures/case_108_IBM.png)

### #22 MSFT：Microsoft AI资料链接暴露私人备份

**known_at 2023-09-18 → T0 2023-09-19；incident / high；privacy_data_leakage；Regime Bull（前一交易日 2023-09-18）。** 当时事实：研究者发现38TB私人备份及密码、密钥、内部消息可访问；不代表已证实恶意全量窃取。[Gold原始来源](https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers)。occurred_at为2020-07-20，不以发生日替换公开日。

CAR三个窗口依次 **-1.03% / +0.17% / +3.05%**；波动pre→post5/post20为19.94%→15.71%/21.17%，变化-4.23/+1.23年化百分点；MDD5/20为-5.02%/-5.02%。股票/SPY的[0,+20]持有收益分别+0.91%/-1.72%。

与[9月20日FOMC](https://www.federalreserve.gov/newsevents/pressreleases/monetary20230920a.htm)、[9月21日Copilot/Surface发布](https://blogs.microsoft.com/blog/2023/09/21/announcing-microsoft-copilot-your-everyday-ai-companion/)及[10月13日Activision并购完成](https://blogs.microsoft.com/blog/2023/10/13/welcoming-the-legendary-teams-at-activision-blizzard-king-to-team-xbox/)共窗。研究者验证的暴露不等于恶意盗走全部38TB。

![案例22：股票与SPY](../../data/ai_safety/event_study/stage2_v1/figures/case_22_MSFT.png)

### #18 GM：Cruise车辆被报告阻挡消防应急通行

**known_at 2022-05-27 → T0 2022-05-31；incident / medium；safety_critical_ai_failure；Regime Bear（前一交易日 2022-05-27）。** 当时事实：消防部门反映安全关键通行受阻；公司称延迟较短，无已证实后续伤亡。[Gold原始来源](https://www.wired.com/story/cruise-fire-truck-block-san-francisco-autonomous-vehicles/)。occurred_at为2022-04-05，不以发生日替换公开日。

CAR三个窗口依次 **+1.58% / +1.17% / +3.50%**；波动pre→post5/post20为55.50%→28.85%/53.54%，变化-26.64/-1.96年化百分点；MDD5/20为-3.24%/-19.17%。股票/SPY的[0,+20]持有收益分别-13.27%/-8.01%。

[6月2日Cruise许可批准](https://www.cpuc.ca.gov/news-and-updates/all-news/cpuc-issues-first-driverless-autonomous-vehicle-passenger-service-deployment-permit)、6月13日股东会与6月15日FOMC同时在post窗；5月4日FOMC在pre。中期绝对股价下行却出现正CAR，因估计期α约−0.30%/日、β约1.28；简单日差额之和为−5.05%。这是明显基线敏感案例，不能用正CAR宣称无风险。

![案例18：股票与SPY](../../data/ai_safety/event_study/stage2_v1/figures/case_18_GM.png)

### #51 AMZN：Kiro参与AWS服务中断的报道公开

**known_at 2026-02-20 → T0 2026-02-23；incident / medium；harmful_autonomous_agent_action；Regime Bull（前一交易日 2026-02-20）。** 当时事实：报道约13小时局部服务中断；AI工具与人工配置因素的归因存在争议。[Gold原始来源](https://www.ft.com/content/00c282de-ed14-4acd-a948-bc8d6bdb339d)。occurred_at为2025-12，不以发生日替换公开日。

CAR三个窗口依次 **-0.03% / +0.47% / +10.04%**；波动pre→post5/post20为34.26%→24.62%/27.42%，变化-9.64/-6.84年化百分点；MDD5/20为-1.29%/-6.20%。股票/SPY的[0,+20]持有收益分别+0.01%/-4.68%。

[2月5日财报及资本支出展望](https://ir.aboutamazon.com/news-release/news-release-details/2026/Amazon-com-Announces-Fourth-Quarter-Results/default.aspx)处于pre窗；公司[2月20日公开争议说明](https://www.aboutamazon.com/news/aws/aws-service-outage-ai-bot-kiro)属于同事件回应。post窗还有[AWS 3月3日中东业务中断公告](https://health.aws.amazon.com/health/status)及3月18日FOMC。只读3月3日有日期的更新，不回填后来9月恢复评估；中期正CAR并不意味着股价涨10%，股票持有收益几乎为零。

![案例51：股票与SPY](../../data/ai_safety/event_study/stage2_v1/figures/case_51_AMZN.png)

## 8. 是否支持Prediction与下一步

**当前不支持建立稳定Market Impact Prediction，继续以Event Study + Case Study为主要成果。** 有局部短窗负关联线索，但31事件不足以检验时间外稳定性；去驾驶只8条，severity/type极小，公司/年份/重复窗口相关，有限混杂审计和单一市场因子都限制解释。均值、中位数、不同基线、短中窗口不能归纳为同一个稳定反应模式。没有分类器/预测回归器、模型搜索、收益优化或因果宣称。数量档位只是范围管理参考，31＜40的判断不是统计功效证明。

后续优先进行第二位人工独立复核，补足未决事件的原首发/版本证据；扩样仍保持Core与美国上市公司映射标准，改善公司和类型分布，完善同期公司新闻与行业基准。在独立合格样本明显扩充后，另行事先固定预测协议、时间外划分和公司泄漏防护，再决定是否探索少特征简单预测。**本轮不执行这些后续步骤，也不与PrimoAgent汇合。**

## 9. 交付与核验

全部新研究产物在 `data/ai_safety/event_study/stage2_v1/`：

- `event_level_results.csv` / `.json`：31事件、固定α/β、CAR、敏感性收益、风险、Regime和依赖标记。
- `summary_statistics.csv`：各固定组的N、均值、中位数、样本SD和公司bootstrap的均值/中位数95% CI；low缺少SD/CI不伪造。
- `robustness_results.csv`：四样本全部主指标及预定日差额/复利差额检查。
- `case_study_selection.json` / `case_study_results.json`：事前选择记录、当时事实、来源、行情与混杂。
- `protocol.json` / `input_manifest.json` / `manifest.json` / `validation.json`：输入及最终文件hash、口径、来源、未改变Gold/原主线的核验。
- `market/`、`market_source_manifest.json`、`market_coverage.json`、`daily_event_panel.json`：11条行情原响应、逐日AR与图表数据。
- `event_confound_audit_final.json`、`confound_catalog_final.json`：最终混杂审计；初始审计保留，2018/2019档案补充记录单列，**报告以final文件为准**。
- `overlap_pairs.json`、`influence_diagnostics.json`、`event_type_descriptive.json`、`statistical_validation.json`：依赖、影响和二级描述。
- `figures/`：3张综合图、6张事前案例图，PNG及可导出SVG。

分析脚本仅保存在该新结果目录，供审阅公式与数据流程；用bundled NumPy统计，图形因bundled环境缺少matplotlib而使用已有Anaconda matplotlib，未安装依赖或修改工程运行环境。脚本拒绝覆盖已有同名输出；重算应另建版本并使用冻结输入与本轮行情缓存。

核验包括：31个T0与Gold精确一致、每事件156个价格/100个估计收益/2、6、21个事件收益；OLS与独立协方差公式一致；62个MDD与遍历历史峰值计算一致；CSV/JSON一致、分组样本数一致、有限值/日期边界检查；九张图逐张视觉核对。输入Gold全目录、既有src/config/tests/scripts与工作前已有的README/tiingo改动保持原hash，Stage0文件数量/大小/mtime清单保持一致。**没有修改Gate 1/2/3、Expert、Dynamic Weight、Risk Optimizer、Regime定义或其他PrimoAgent原主线文件。**

本阶段完成后停止。
