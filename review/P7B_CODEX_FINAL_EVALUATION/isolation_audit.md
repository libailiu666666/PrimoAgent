# P7B.6E 请求隔离最终审计（私有）

依据2026-12-12事前修订：本轮适用“可信runner+白名单输入+冻结提示词/通用契约+共享N1初稿+无外部工具”，不是OS隔离盲测。旧P7B.5B的OS协议偏差不追溯豁免。

全部190份request_body逐条解析：仅两条system/user消息；N1用户对象仅payload和通用output_contract，二轮仅payload和对应N1 first_draft。payload逐字匹配冻结13键输入，124条二轮draft与N1契约及摘要一致；没有私有参考、rubric、评分、历史会话或工具载荷。请求对象与payload SHA均匹配。未发现实际参考泄漏，未触发停止有效性评分的泄漏分支。

限制：所谓request_body不是完整实际HTTP传输体。它含prompt_version/stage等内部字段，不含stream/response_format/thinking/max_tokens。client.complete在源码另构造真实POST对象。静态参数可以从19份匹配快照/配置重建，本轮把重建体明确标作reconstructed_HTTP_body；不能冒称历史网络抓包。认证头/API key未被导出，不输出凭据。无独立网络端或供应商隐藏上下文认证。

19份source_manifest快照物理hash全部匹配当前源文件，核心请求路径无参考读取/动态拼接；但数据契约等传递依赖、第三方包及Python启动环境没有全部镜像认证。运行时probe显式open/read(0)访问私有文件做权限探测，不能笼统称从未打开private；没有读取标签内容的路径证据。DELL三条路径均可打开，OS isolation=blocked。Windows stat0o777不能替代真实ACL解释。按事前修订，OS未部署是明确保留限制，不是本轮新违反强制启动条件。

“不读取私有答案”的可核验结论只限封存源码/请求；不能保证所有宿主历史会话/进程未见过答案。实验使用已见测试集作事后工程验证，不能称新独立测试。Codex本轮明确访问私有参考和模型输出，所有裁决为AI辅助，无人工Gold或双人盲审。

旧P7B.5B清单5文件漂移：execution_config、isolation_evidence、reviewer/auditor提示词、prompts_manifest；旧raw/final及P7B.5C成绩仍匹配封存hash。新增加的旧目录未封文件另列integrity_audit。归因未知，不擅自回滚/覆盖、不伪造历史。该问题限制旧运行完整复现，但不应把仍匹配的旧成绩事后改写。
