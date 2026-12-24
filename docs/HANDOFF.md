# mochie-js 开发交接

2026-12-24 · 接手人可直接从第 1 节开始 · 本地分支 `mochie-js/pilot`

**第一个交付目标是修好 A1。** 插件只读取模型名就返回原对象时，Go 拿到的未修改字段应保留原值。现有 8 例中有 2 例失败。先把失败固定为可自动判定的测试，再动实现。做完这一步就能独立审查、回滚，暂时不需要改模块名、改 JIT 或把引擎接入 Mochie Connect。

**交接时的真实状态**　已完成上游功能审计、品牌试验和独立 Go 调用方验证。引擎源码仍与上游一致。A1 至 B4 均未修复。Rattle On 尚未建模、证明或冻结向量。没有创建 Mochie 远程仓库、提交本地品牌改动、发布版本或改变任何已安装的应用。本次任务止于交接，后续实施由接手人负责。

## 1. 找到正确的工作副本

本机目录是当前会话的 `outputs/mochie-js/`，本文件位于该目录下的 `docs/HANDOFF.md`。在本机直接使用现有工作副本即可。迁移到另一台机器时，先按交接包根目录的 **START.md** 恢复到空目录。单独克隆上游、仅切换分支或只拿 Git bundle 都会遗漏本地文档和外部测试。

以下命令从 **mochie-js 仓库根目录** 开始，后续各节沿用这组变量。若改到其他 worktree，重新设置 REPO，KIT 仍指向存放 replay 和 evidence 的目录。

```sh
REPO="$(git rev-parse --show-toplevel)"
KIT="$(dirname "$REPO")"
BASE=ec0de6bdb1fb450955bfd2c50950acfff9995cf7
export GOWORK=off
git status --short --branch
git rev-parse HEAD
git rev-parse 'v0.2.0-alpha.6^{commit}'
git rev-list --count HEAD
git remote -v
git config --local --get push.default
git diff --check
test -f "$KIT/replay/readonly.go"
```

| 核对项 | 交接时预期 |
|---|---|
| 分支与历史 | pilot、main、upstream/main 同指上面的 BASE，上游标签 v0.2.0-alpha.6，42 个提交 |
| 本地工作区 | README.md 和 README.zh_CN.md 有未暂存修改，docs/mochie-js.md 和本文件尚未跟踪 |
| 远程 | upstream 读取 https://github.com/MoeForge/moejs.git，无 origin。upstream 推送地址为 disabled://read-only，push.default 为 nothing |
| 工程登记 | mochie-js 尚未单独登记到 Legion，根目录没有 .legion/verification.yaml。#3004 为审计，#3005 为试验决策，#3006 为交接。三者都不是修复凭证 |
| 模块 | 仍为 github.com/MoeForge/moejs，包名 moejs。根、bench、bench/race 是三个 Go 模块 |

先查看 `git diff -- README.md README.zh_CN.md`，再直接阅读两个未跟踪文档。普通 git diff 不会列出它们。保留这四份文件后再建实现工作树；若要固化品牌文档，请把四个路径作为一次独立的本地文档变更处理。请勿清理工作区或把审计目录中的整个 Go 缓存加进仓库。

### 资料索引

- [试验决策和已跑通的 Go 示例](mochie-js.md) · [中文入口](../README.zh_CN.md) · [上游使用指南](guide.md) · [上游已知限制](../TODO.md)
- [功能审计报告](../../docs/moejs-audit.md) · [复跑说明](../../README.md) · [原始默认构建输出](../../evidence/default.txt) · [JIT 构建输出](../../evidence/tagged.txt) · [分包结果](../../evidence/packages.txt)
- [真实 Go 复现入口](../../replay/readonly.go) · [差分脚本](../../replay/audit.py) · [原始 macOS 文件系统失败](../../evidence/fs-original.txt)
- KIT 中的 SHA256SUMS.txt 只覆盖原审计材料。在 KIT 下运行 `shasum -a 256 -c SHA256SUMS.txt`。交接包另有独立清单。复现目录的每个 Go 文件单独运行，不能一起编译。
- 对照依据为 [固定源码](https://github.com/MoeForge/moejs/tree/ec0de6bdb1fb450955bfd2c50950acfff9995cf7)、[Fetch Request 构造算法](https://fetch.spec.whatwg.org/#dom-request) 和 [Streams 字节入队算法](https://streams.spec.whatwg.org/#readable-byte-stream-controller-enqueue)。Node 是差分参照，和标准有分歧时单独记录。

## 2. 先跑最短反例

审计机为 macOS arm64、Go 1.27.4、Node 24.18.0。Python 3.10+ 仅用标准库。三个 go.mod 最低版本分别为 1.25、1.26.6、1.27.2。建议先沿用审计版本。首次编译可能需要联网下载依赖。如果在原机器上离线复跑，可先使用下节列出的已有缓存。

```sh
cd "$REPO"
go version
node --version
python3 --version
go mod download
go mod verify
go run -mod=readonly "$KIT/replay/readonly.go"
go test -count=1 -run '^Test(FromGoRawJSON.*|ToGoIntoDifferential|FromGoDocumentRoundTrip)$' ./engine ./tests
```

**判读输出。** 上游相邻单测通过，但独立探针在以下两行打印 false。探针即使发现差异也可能退出 0。验收要看每一项的值，不能只看进程退出状态。

```text
id=42 raw=true hook=read preserved=false
id=9007199254740993 raw=true hook=read preserved=false
```

| 条件 | 期望 | 当前实际 |
|---|---|---|
| id 为 42，带 RawMessage，只读 model | tags 保持 null | tags 变 [] |
| id 为 9007199254740993，同样只读 | tags 为 null，id 精确不变 | tags 变 []，id 为 9007199254740992 |
| 另 6 组 | 原样返回，或去掉 RawMessage 后只读，均保真 | 均通过 |

前两行共同说明：JS 的大整数精度只能解释第二行的一部分。这里检查的是公开 Go 往返契约。普通 JS Number 并不承诺精确表示 2⁵³ 以上的所有整数。不要修改 JS 算术或将所有整数改成 BigInt。

### 原机的可选缓存

若 KIT 是本次会话的 outputs，以下路径曾经存在。迁移包不包含缓存或 Test262 工作树。只在核实本机目录后启用。

```sh
if test -d "$KIT/../work/mod" && test -d "$KIT/../work/cache"; then
  export GOMODCACHE="$(cd "$KIT/../work/mod" && pwd)"
  export GOCACHE="$(cd "$KIT/../work/cache" && pwd)"
fi
```

## 3. 第一张实施单 · A1 Go 数据往返

**对外契约。** 从 Go 传入非空 map，JS 未修改内容时，ToGo 应保留原 Go 值的语义。JS 的真实修改必须能导出，宿主原始 map 不应被普通 JS 对象写操作改写。当前调用方示例只给脚本模型名、只收回字符串，因此能保住长 ID 和空值。这是应用层规避方案，不能用来证明引擎已经修好。

### 阅读路径和容易漏掉的约束

1. [runtime.go](../runtime.go) 的 FromGo、Call、ToGo，尤其第 682–702 行。跟踪一次直接返回和一次读取兄弟字段后的返回。
2. [engine/hostlazy.go](../engine/hostlazy.go) 的 HostValue、hostUnchanged、hostValueMatches、hostChildUnchanged。展开父对象后，RawMessage 子项无法通过现有的未修改判定，父对象转入 [engine/hostconv.go](../engine/hostconv.go) 的 JS 快照导出路径。用调试或定向测试确认，不要把这一判断写死在测试里。
3. [engine/hostraw.go](../engine/hostraw.go) 与 [TestFromGoRawJSONCopied](../engine/hostraw_test.go)。RawMessage 的文本在相应转换点会复制。**不能为了保真，重新把宿主已复用的原始字节当成当时的内容。** 分开处理读取前、读取后、宿主复用缓冲区和 JS 改写嵌套对象四种状态。
4. [tests/togointo_diff_test.go](../tests/togointo_diff_test.go) 可作邻近回归。凡以 ToGo 为预期的测试，无法独立确认 ToGo 自身的正确性。

### 先把断言写对

建议新增 `tests/host_roundtrip_test.go`，以公开 API 驱动。将 8 例搬成 Go 表格测试，另加写入和删除的反向对照。原探针在调用后才序列化 input，正式测试要**在调用前深拷贝或冻结预期**，防止原件和结果同时改变而误判通过。独立检查返回值和原对象，必要时检查 Go 类型与键是否存在。比较整数不要先解码成 float64。

| 操作序列 | 必须观察到 | 可发现的错误实现 |
|---|---|---|
| 输入 → 直接导出、仅读 model → 导出 | 两者都保留长整数与 nil 切片 | 读取就无条件转成 JS 快照 |
| 仅读 → 连续导出两次 | 两次结果一致，无额外副作用 | 第一次导出改变内部状态 |
| 改 model → 导出 | 新值可见，原 Go map 不变 | 总返回输入 |
| 删除 tags、设 null、设 []，三例分别导出 | 缺键、显式空、空数组可区分 | 把三者合并 |
| 修改 extra 的深层字段 → 导出 | 修改可见，原始文本未被改写 | 只检查父节点或子对象身份 |
| 容器已展开 → 宿主复用 RawMessage 字节 → 再读取 | JS 看到转换时复制的文本 | 错误回用宿主缓冲区 |

**范围分界。** A1 的已证据化要求是“只读保真”。发生真实写入后，是否还要逐字段保持其他字段的原始 Go 类型，需另立契约，不能把设计目标写成当前 API 已承诺的行为。顶层 RawMessage 原文保留是独立的 C1。

### 用 Legion 与 Rattle On 交付

接手人负责选择长期工作目录和登记项目。若使用本机 Legion 流程，先核实项目登记、工作树布局和根分支，再为 A1 建立新的工程任务。不要复用交接任务，也不要把 Codex 临时路径固化为团队仓库地址。

- **设计。** 建议 A1 走 T2。把模型限制为一个小对象、一个嵌套对象、两类输入 ID 和明确的读写操作。独立 Python 参考实现从冻结的输入和操作求预期，精确整数用任意精度或带类型的十进制串。记录最短失败序列、应通过的对照及所需观察。
- **冻结。** 先验证模型并通过独立 Oracle，再冻结向量、摘要和 Atlas。证明不可用就记录 PROOF_PENDING。模型成立只覆盖已声明的假设。
- **回放。** 适配器调用真实 FromGo → Call → ToGo，不能复用模型代替目标。基线先失败，候选版达到约定集合零差异。针对无条件快照、总返回输入、忽略删除、忽略嵌套写入等错误版本做变异测试。对登记的有效变异逐项给出能发现它的用例。
- **交付。** 留下上游 SHA、候选 SHA、验证器版本、输入摘要、差异、跳过项、运行平台和耗时。按本机流程复核、独立审计、通过 Legion 合并。签收前确认两个路径都被测到。不要仅凭绿色单测宣称完成形式化验证。

## 4. 后续工作拆分

按影响排序。每行都可单独验证和撤回。若只用 Go 侧纯数据插件，Web API 不在其执行路径，可在决定支持流式插件时再接入它们。

| 项 | 入口和证据 | 验收口径 |
|---|---|---|
| A2 字节流 | [readable.go](../webapi/readable.go) 的 enqueue 和队列，第 449、583–589 行；[stream.go](../../replay/stream.go) | 入队后改原数组，字节流读 AB、普通流读 XB。检查所有权转移、原视图长度、非零偏移、空块及有待读者的路径 |
| A3 正文所有权 | [body.go](../webapi/body.go) 第 528–545、675–679 行；[fetch.go](../../replay/fetch.go) 的 transfer | 保存旧流再构造新请求。旧引用不能消费新正文，新请求仍读到 abc。覆盖有无 init、已锁定、已消费、失败后的源状态 |
| B1 继承正文 | 同文件第 659–679 行，fetch.go 的 matrix | 保留 44 个原本通过的组合。另 4 个新鲜正文 + GET/HEAD + 省略/null 必须抛 TypeError，原请求保持未消费。duplex 与 cache 校验另列 |
| B2 UTF-16 搜索 | [node/buffer.go](../node/buffer.go) 的 bufferIndexOf；[buffer.js](../../replay/buffer.js) | A一 中查 UTF-16LE 零字符不命中，查“一”偏移 2，查原始 [0,0] 偏移 1。覆盖正向、反向及 includes |
| B3 负零 | [engine/hostconv.go](../engine/hostconv.go) 的 jsonNumberValue；[negzero.go](../../replay/negzero.go) | 从 json.Number 与 ParseJSONString 得到的 -0、-0.0、-0e0 均保留符号，0 和 1 对照通过 |
| B4 希腊词尾 | [builtin_string.go](../engine/builtin_string.go) 的 isFinalSigma；[sigma-scan.js](../../replay/sigma-scan.js) | 同版 Unicode 数据下，基本多文种平面的 86 + 9 个反例归零。匹配属性集合大小，避免跳过字符获得假通过 |
| C1 文档边界 | [hostraw.go](../engine/hostraw.go) 与 [raw.go](../../replay/raw.go) | 空容器、标量和非空容器分别定义语义和文本保真。更新中英文文档与测试 |
| C2 Intl | [intl.go](../../replay/intl.go) 和 [locale-validation.js](../../replay/locale-validation.js) | 将无效标签校验与未实现的 Collator、语言特例分开。扩展集独立报告 |
| C3 平台差异 | [fs_diff_test.go](../node/fs_diff_test.go) 与 audit.py --fs | 按系统产生对照。区分两组 glob 链接遍历、copyFile 与 unlink 的错误码。不要忽略所有 errno 来涂绿结果 |

A2、A3 与 B1 可共享状态模型，分别保留复现与验收。B2–B4 优先使用表格、属性和穷举测试。C 项中有已公开的兼容限制，不能计为全部新缺陷。

## 5. 回归命令与历史基线

### 小范围复跑

```sh
cd "$REPO"
go run "$KIT/replay/stream.go"
go run "$KIT/replay/stream.go" -js | node
go run "$KIT/replay/fetch.go"
go run "$KIT/replay/fetch.go" -js | node
python3 "$KIT/replay/audit.py" "$REPO"
```

audit.py 返回 1 表示至少一组差异，2 表示运行器出错，0 表示所选比较一致。修复 A1 后应看到 MATCH readonly，同时其他问题仍可能让脚本返回 1。比较每项记录，尤其是原本通过的对照。--fs 只对可信检出使用，会执行仓库的文件系统用例并使用临时 Go overlay。

### 固定语料与全量检查

TC39 版本为 `045bf6f9966ce3291b8fbc1e0403cd97b9201b00`，由 [REVISION](../bench/test262/REVISION) 锁定。本机可设 `MOEJS_TEST262_DIR="$KIT/../work/tc39"`。新机器在 KIT 下独立检出，路径不存在时才执行下载段。

```sh
cd "$REPO"
TC39_REV="$(head -n 1 bench/test262/REVISION)"
if test -d "$KIT/../work/tc39/.git"; then
  export MOEJS_TEST262_DIR="$(cd "$KIT/../work/tc39" && pwd)"
else
  export MOEJS_TEST262_DIR="$KIT/tc39"
  if ! test -e "$MOEJS_TEST262_DIR"; then
    git init "$MOEJS_TEST262_DIR" &&
    git -C "$MOEJS_TEST262_DIR" fetch --depth 1 https://github.com/tc39/test262.git "$TC39_REV" &&
    git -C "$MOEJS_TEST262_DIR" checkout --detach FETCH_HEAD
  fi
fi
git -C "$MOEJS_TEST262_DIR" rev-parse HEAD
printf 'Expected %s\n' "$TC39_REV"
```

确认两行 SHA 相同再执行以下命令。逐条保存结果，尤其注意测试是否因缺少语料而跳过。不要对基线使用 -update。

```sh
export MOEJS_TEST262_WORKERS=5
cd "$REPO"
go vet ./...
go test -count=1 -timeout 25m ./...
go test -race -count=1 -timeout 25m . ./tests ./eventloop ./syntax ./compiler ./engine
(cd bench && go test -count=1 -v -run '^TestTest262$' -timeout 30m ./test262/)
(cd bench && MOEJS_JIT=1 go test -tags moejs_jit -count=1 -v -run '^TestTest262$' -timeout 30m ./test262/)
python3 "$KIT/replay/audit.py" "$REPO" --tc39 "$MOEJS_TEST262_DIR" --fs
python3 "$KIT/replay/audit.py" "$REPO" --tc39 "$MOEJS_TEST262_DIR" --fs --jit
```

| 原审计记录 | 如何使用 |
|---|---|
| 默认及 JIT 构建各 80,971 通过、0 失败、14,268 跳过 | [默认](../../evidence/test262.txt) · [启用 JIT](../../evidence/test262-jit.txt)。范围内比较用例身份和跳过变化。上游摘要的 79,385 少计 Intl 1,586 次。JIT 开启不保证每个短脚本都编译 |
| 额外 intl402/String 为 16 通过、22 失败 | 19 个文件在两种模式下执行，11 个失败文件。不要混入上面两个总数 |
| 根模块 2,012 通过、3 失败、79 跳过 | 顶层计数。Web API 单测依赖临时回环端口，首轮权限失败，独立重跑 72 项通过。node 的两个差分测试和重复包装 TestRootPath 仍失败 |
| 选定六包竞态检测共 1,755 通过、15 跳过 | engine 首轮 10 分钟超时，剩余 149 项另跑通过。不是所有包及平台都覆盖。没有单次全绿记录 |

以上是历史审计基线。pilot 另跑了根包、默认 Test262 和独立 Go 调用方，交接时重跑了 A1 探针及相邻单测。根模块的 ./... 不会递归测试两个嵌套模块。修改模块路径或基准工具时，分别进入 bench、bench/race 检查依赖、构建和可用测试，记录未安装的 C 工具链、外部语料或平台限制。

## 6. 维护、接入和退出条件

**有意保留上游路径。** 当前使用消费方的 go.mod replace，详见[示例](mochie-js.md#local)。如果消费方已经存在，在它的目录里运行 `go list -f '{{.Dir}}' github.com/MoeForge/moejs`，应指向正在测的本地检出。原机临时调用方为 KIT 的同级 work/consumer，迁移后请按示例重建。单独执行 go get 上游不能取得 pilot 改动。

**同步策略。** 对照时保留只读 BASE。先在独立工作树为新上游跑相同探针，再分别回放本地差异。品牌、协议修复、性能、模块迁移各自独立。若上游已修复，移除重复补丁但保留行为测试。若所有关键需求都能由上游和少量 Go 适配满足，优先减少长期分叉。回退试验时让独立调用方改指已验证基线，核对 go list 和复跑样例，无需触碰用户已有应用或清空工作区。

**产品边界。** 长期目标是为 AI 插件提供可预测的数据交换和执行成本。先保持 Go 对凭据、请求发送、权限、预算和原始数据的控制。插件只接收所需字段，返回允许的变更。Mochie Connect 目前没有接入，试验应保留现有无外部依赖路径。切实测量 Go 直接处理、上游和候选版三者在同一批脱敏请求上的输出、P95/P99、分配量、峰值内存、冷启动和取消延迟。以可复现的数据决定是否接入。

**后续研究，尚未实现。** 先界定取消、运行时复用、输出预算、宿主调用和异步模块完成状态，再评估确定性计费、惰性 JSON、写时复制、快照或 JIT。RunContext 已会等待取消回调结束，ReleaseCallData 不会复位模块的所有持久状态。不要把这些设计限制报告为已证实的跨请求污染。应用试验先用独立实例隔离任务。引擎不支持 hardened macOS 应用和 iOS 下的 JIT，目标平台需保留解释器。

### 发布前检查

- `mochie-js` 是本地工作名，`github.com/im-mochie/mochie-js` 仅为候选。尚未注册路径或完成品牌核查。没有批准创建远程、向共享仓库推送、联系上游、发布或部署。
- 若决定独立发行，专门迁移根、bench、bench/race 三个模块及 replace、内部导入、测试、生成器、脚本和示例。用干净外部调用方验证没有依赖两套引擎类型。不要把所有上游署名当成可替换字符串。
- 保留 [LICENSE](../LICENSE)、[THIRD_PARTY_NOTICES](../THIRD_PARTY_NOTICES) 和适用版权标识，给修改文件加显著声明。按发布物核对第三方许可、二进制随附声明、标志资源和上游数据来源。核查贡献指南、问题模板和安全报告渠道，当前仍有指向上游的入口。
- 另取本项目发行版本，不复用上游标签。发布说明区分已验证结果、已知限制和未测平台。没有外部授权时停在本地验收阶段。

## 7. 可直接交给下一位工程师的首单

> 从 mochie-js/pilot 的 ec0de6b 基线处理 A1。保留四份本地文档和仓库外的复现材料。先重现 readonly.go 的 8 例、2 失败，再写可失败的公开 API 测试。预期在调用前独立冻结，覆盖精确整数、nil 切片、RawMessage 复制时机、真正写入、删除、嵌套更新和两次导出。按本机 Rattle On T2 流程完成设计、独立预期、真实 Go 回放和变异验证。给出旧版失败、新版通过、对照项无回退和剩余缺口的证据。保持模块路径、Mochie Connect、JIT 和其余独立缺陷不变。不要推送或发布。

每次交付请记录基线和候选提交、涉及文件、首次失败样本、修复后的可观察值、测试命令、失败与跳过的解释、验证器和向量摘要、回退方式及未解决事项。下一位接手人应能在独立目录复现结论。
