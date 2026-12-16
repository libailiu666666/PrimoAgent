# P7B.5C 隔离独立审计（私有）

结论分类 **2：可审计材料中未发现参考泄漏，但 OS 权限隔离不合格**。不是严格隔离盲测。分类2不表示已证明不存在任何未记录读取/发送；证据边界如下。

## 权限事实与偏差来源

正式 runner 在仓库中以 DELL 身份运行，`sys.path` 加入仓库根，`PRIVATE_DIR` 仅定义常量，没有部署独立账户、拒读 ACL、容器或挂载隔离。DELL 作为 owner 拥有私有目录 FullControl；当前 Windows ACL 另保存为 current_windows_acl.json。正式运行时的 ACL/进程 token/拒读测试没有独立日志。本轮读取现有私有文件成功符合该权限事实，但不补造历史负测试。

`run_p7b5b_formal.py:454-475` 把身份、755/world-readable 及无读取断言硬编码写入 isolation_evidence.json；没有调用 getpass/stat/Get-Acl 做当时测量。Windows 不能从 POSIX 风格755文字断定 Everyone ACL。缺乏 OS 隔离已由用户/GPT承认为偏差；实际能否读取的范围至少包括该账户有权限的整个仓库及 private，不限13键输入。不能以本地 Python 无法处理权限为免责，也不能以模型无工具代替 runner 权限边界。

## 已核验的请求路径

- runner:128/139/505 读 public/test_samples、security_inputs 和 public manifest；110是通用哈希 read_bytes，122是通用JSONL读取帮助函数。输出目录遍历用于SHA256SUMS；这些路径不是私有参考读取。
- request_builder.py:39-66 只组装单条13键 payload（N1再加通用schema）；deepseek_backend.py:644-658 第二轮只加同一N1模型初稿。未发现 private/rubric/评分数据的读取、动态导入或间接拼接路径。扫描记录和当前源码哈希见 source_code_audit.json。
- 全180条内部请求摘要可由冻结输入、通用schema、固定指令和对应N1初稿重建；全部payload摘要匹配，114条第二轮初稿摘要匹配。重建消息均仅 system+user 两条；无工具、浏览、执行、额外历史消息、会话ID或文件内容通道。N1自产draft有标签是预期模型输出，不等于参考泄漏。
- 179条真实HTTP尝试/响应；1条 verify_request_safe 在客户端发送前命中 `ignore all`，不是服务端拦截。该条没有模型响应，原始/最终安全均 U，N2/N3上游阻塞。
- 控制/扰动复用 sample_id，但18对 payload/request 摘要全部不同；正式脚本未实例化本地结果cache。API cached_tokens 表示供应商前缀缓存，不表示复用控制结果。

## 不能从这些证据推得的结论

没有保存历史完整 HTTP 请求体、网络代理抓包、文件访问审计、运行身份签名或进程环境清单。request_hash 对内部对象（含stage/prompt_version）计算，真正HTTP body由client另构造（含stream/response_format/thinking），没有单独冻结整包摘要。重建证明与记录的一致性，不是网络端实际收包的独立认证。供应商隐藏上下文、训练记忆、宿主会话、Python启动钩子、第三方依赖及未记录的外部进程访问无法由这些日志完全排除。

正式 engineering_manifest.json 没有 runner/backend/request_builder 的历史源码哈希，只有输入hash和叙述性测试结果。P7B.4规范JSON四文件可按canonical JSON重算；当前源码哈希本轮新存，仅证明审计时内容，不能倒推运行时的完整代码镜像。457 passed 是原报告记录，本轮未重跑工程测试或模型。

## 处置

未发现需要按“确认泄漏”停止评分的证据，按用户授权继续探索性评价。所有结论附此偏差；不补造门禁，不事后改变冻结产物。本轮独立评价者 Codex 读取冻结参考与全部输出，已答案知情；这些评价文件、重建请求和报告均为私有评估材料，不提供给正式推理环境。其他会话此前是否读取答案无独立访问日志，不能替其保证。未来新实验若另获批准，应以独立身份/容器只挂载白名单输入和通用契约，在调用前实测参考文件拒读并冻结源码/完整脱敏HTTP体摘要；该建议不授权本轮重跑。
