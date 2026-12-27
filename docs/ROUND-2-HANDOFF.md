# mochie-js 第二轮修复交接

2026-12-24 · 仓库 `mochie-js` · 审核基线 `2f375b656b3524d7d2a92201128d9d21f046ed0c` · 上游 [ec0de6b](https://github.com/MoeForge/moejs/tree/ec0de6bdb1fb450955bfd2c50950acfff9995cf7)

**先复现一个会改变业务数据的只读操作。** 只读取 `x.extra.ok`，就可能让 `9007199254740993` 变为 `9007199254740992`，让 `null` 变为 `[]`。让 Rattle 模型、独立参考程序和 Go 回放器都能识别这个反例，再动引擎。第二轮的交付目标是让真实插件在承诺的输入范围内正确处理数据、结束请求和执行预算，并用同一业务任务判断是否值得接入。

本文是实施说明。第 1 节配合复现包可在当前仓库运行。第 2–6 节是待实现的设计与验收。第 7 节是本机 Rattle On 操作手册。第 8 节区分项目工具、Rattle On 服务与 Legion 的改进。第 9 节用于交付。**本次没有启动第二轮实现、远端证明或发布。** 所有 V2 名称、任务编号前缀、目标名和文件布局均为建议，除非明确注明已存在。

**按需要跳转**　[首单](#starter) · [基线](#base) · [数据保真](#interop) · [Request](#fetch) · [宿主预算](#budget) · [Node](#node) · [性能](#perf) · [Rattle On 实操](#operations) · [平台改进](#improvements) · [签收](#signoff)

<a id="starter"></a>

## 0. 第一张工单

把下面这段交给下一次执行会话，同时给出解压目录。`/rattle-on` 是技能入口，不能在 shell 直接执行。若会话已由 Legion 分派，沿用它的任务 ID。

```text
/rattle-on T2 在 mochie-js 做第二轮 A1 互操作修复。先读 docs/ROUND-2-HANDOFF.md
和 docs/mochie-js-review-2f375b6.md。工作树缺文件时读解压目录中的同名交接和 probes/REVIEW.md。
按第 1 节核对 HEAD 和外部探针。
先做 R0 与 A1 的验证设计，保留 V1，分开记录已展开、显式写入与原缓冲复用。
用真实可调用的 Rattle 模型和独立 Python Oracle 比对，补齐状态 3、别名、
同一 Number 的显式赋值、typed nil、有效等长复用、连续导出和反向对照。
先展示旧版失败和对照通过，再冻结 V2、实现并回放真实 Go，引入有效源码变异。
证明不可用就记录 PROOF_PENDING，继续独立测试设计，不宣称已冻结。
不要改公开模块路径，不接入真实用户请求，不推送或发布。单独报告剩余工单。
```

| 顺序 | 建议任务与负责人 | 完成时应能展示 |
|---|---|---|
| R0 | 验证工具维护者，T1 | 复现包可重放，错误分类正确，验证器能拒绝假通过。先提交工具和测试，保留引擎行为。 |
| A1 | 引擎与 Go 互操作负责人，T2 | 5 项新增失败转绿，V1 全部保留，V2 覆盖只读、写入与复用的组合。 |
| F1 | Web API 负责人，T2 | 关闭、错误、释放锁和 3 个构造反例通过，48 组继承矩阵保持正确。 |
| BUD1 | 宿主运行时负责人，T2 | 字节和节点 3 项反例通过，限额边界与恢复行为明确。 |
| N1 | Node 兼容负责人，T1 | 3 项编码反例修复，4 项文件差异逐项修复或登记。 |
| PERF1 | 性能与集成负责人，T1 | 保留透传与模型路由两个独立场景，输出先验收，再给出同任务性能结果。 |
| D1 | 集成负责人，随最终变更 | 中英文文档、验收清单、变更说明和回退记录与最终 SHA 一致。 |

先让 R0 跑通。R0 只做验证工具的自测、错误分类和基线重放。A1 再随完整设计启用正式策略。A1、F1、BUD1 可分工作树做设计。A1 与 BUD1 共用 `engine/hostconv.go`，约定由 BUD1 维护节点计数，A1 只提供原值复用与快照信息。A1 先合入，BUD1 基于合入结果重放。F1、N1 不依赖 A1。PERF1 的样本与预期可提前准备，最终计时等功能版本稳定。验证策略由 R0 统一维护，独立复核者只看证据与反例，不用实现生成预期。

<a id="base"></a>

## 1. 恢复现场，先记录失败样例

### 1.1 起点与复现包

- 主检出为 `~/github/xiaolai/myprojects/mochie/mochie-js`。`docs/mochie-js-review-2f375b6.md` 是第一轮复核，`docs/HANDOFF.md` 记录更早的上游问题。旧文档里的 pilot 目录和相对路径不适用于当前检出。
- 使用随附的 `mochie-js-round-2-handoff.zip`。解压后的目录包含本文和 `probes/`，其中有上轮原始审核、程序及对照日志。若手边只有旧复核包，可把 `PROBES` 直接设为解压后含 `check.py` 的目录。任务工作树默认看不到尚未提交的文档，启动时应传入解压目录或文档绝对路径。
- 审核环境为 macOS arm64、Go 1.27.4、Node 24.18.0、Python 3。模块声明 `github.com/MoeForge/moejs`，根 `go.mod` 的最低版本声明为 Go 1.25。用原环境做首轮对照，另外记录团队支持平台的差异。
- 只读复现从解压目录执行下列命令。项目已迁移时调整 `REPO`。不要重置、清理或覆盖操作者已有工作。

```sh
export PROBES="$PWD/probes"
export REPO="$HOME/github/xiaolai/myprojects/mochie/mochie-js"
export L="${LEGION_CLI:-$HOME/tools/legion.py}"
export GOWORK=off
export REVIEW_SHA=2f375b656b3524d7d2a92201128d9d21f046ed0c
(cd "$PROBES" && shasum -a 256 -c SHA256SUMS.txt)
cd "$REPO"
git status --short
git rev-parse HEAD
go version
node --version
python3 --version
go list -mod=readonly -f '{{.Dir}}' github.com/MoeForge/moejs
python3 -B verification/interop_fidelity/oracle.py
go run -mod=readonly ./verification/interop_fidelity/replay.go
```

若 HEAD 已变，记录实际 SHA，再用独立只读副本复测历史基线。只对照 Go 行为时，先在仓库根目录用 `BASE_DIR=$(mktemp -d)` 创建空目录，再执行 `git archive "$REVIEW_SHA" | tar -x -C "$BASE_DIR"`，核实导出完整。`check.py` 需要 Git HEAD，运行该脚本应使用带 Git 元数据的独立检出。`go list` 必须指向目标检出。原始 V1 只执行读取模式，避免在源仓库运行 `--freeze` 或执行会写收据的 V1 `prove.py`、`mutants.py`。

以下命令逐条运行，前两条在基线**预期退出 1**，要读最后的汇总和失败名称。编译错误、缺依赖、进程中断均不构成预期的失败。

```sh
GOFLAGS=-mod=readonly python3 "$PROBES/check.py"
MOEJS_JIT=1 GOFLAGS="-mod=readonly -tags=moejs_jit" python3 "$PROBES/check.py"
go run -mod=readonly "$PROBES/twice.go"
python3 "$PROBES/parity.py"
```

| 观察 | 已测基线 | 第二轮期望 |
|---|---|---|
| `check.py` 默认与 JIT 构建 | 各 20 通过、17 失败，共 37 项/次 | 两种构建各 37/37，并核对用例名集合。若上游接口变化，保留旧程序和适配说明。 |
| `twice.go` | 9/9 连续导出稳定，原始宿主 JSON 无意外变化 | 继续通过，并检查 Go 类型、键存在性与原始字节。两次一样仍可能两次都错。 |
| `parity.py` | 原测试 PASS，同时 `equal=666 different=334` | 仅作为改前证据。新测试源码改变后旧 overlay 可能失效，用第 6 节独立同任务测试取代。 |
| A1 旧向量 | 上游 15/25，本地 25/25，6/6 已登记源码变异被检出 | 25/25 继续通过。旧变异位点漂移时保留旧清单和一对一的新位点映射。 |
| 第一轮大套件 | 根模块顶层 2,023 通过、79 跳过。默认和 JIT 的 Test262 各 80,971 通过、14,268 跳过。标准 vet 和全仓竞态检查通过。 | 记录失败、跳过、语料版本及用例身份变化。单靠总数不能证明宿主契约。 |

V1 向量 SHA-256 为 `6b5f0b6fc514b03bc2554726b0c6658b91d0678087ecd2d6248422d580a15035`。复核时已重放旧向量和变异，原远端证明只核过输入摘要。本文交付时再跑过默认探针、连续导出、基准计数和 V1 Oracle/回放。原始明细均在 probes 目录，见 `probes/check.log`、`check-jit.log`、`base-vectors.log`、`vectors.log`、`mut.log`、`audit.log`、`parity.log`。

### 1.2 固定范围

17 项失败由 5 项互操作、3 项流结束、3 项构造、3 项预算和 3 项 Buffer 组成。不要把多个断言当作多个根因。文件系统、真实负载、历史证明质量另列。保留已通过的字节流所有权、负零、词尾 Σ 和原有取消恢复。C1 顶层 RawMessage 原文、C2 完整 Intl 和 locale 校验继续独立跟踪。第一轮额外 intl402/String 检查为 16 通过、22 失败，不能混入 Test262 主套件。

只在独立调用方试验模型名输入和白名单字符串返回。Go 保管原始 ID、正文、权限与发送动作。暂不把整个生产请求交给 JS，不换模块名，不提交外部服务配置，不发布。

<a id="interop"></a>

## 2. R0 和 A1 · 让验证能识别真正的数据损失

### 2.1 先定契约

第一轮模型在 `verification/interop_fidelity/`。保留原文件和摘要。建议新增 `verification/interop_fidelity/v2/`，内含 `rattle/`、`oracle.py`、`prove.py`、`atlas/README.md`、`vectors.json`、摘要、Go 回放、变异清单与 `verify.py`。所有新增路径都是待交付项。先增加测试和独立期望，再写产品代码。

建议本轮采用下列决策，尤其要在冻结前把第 2、3 条写进契约。

1. **只读保真。** 非空 Go map 传入并原样返回时，无论访问的是 model 还是嵌套非空对象或数组，只要没有有效写入且宿主内容未变，都保留原 ID、原 Go 类型、nil 与缺失键。原本保证原对象返回的路径也要检查身份。
2. **显式写入优先。** 对计划保护的字段，成功赋值以 JS 实际写入值为准。即使原 Go 整数与所写数字映射到同一个 Number，也必须能区分从未写过与已经写过。`x.id = x.id` 属于成功赋值。赋值遭拒、抛错前未发生的写入、删除不存在的键不计成有效修改。失败前已经成功的修改保留。该决定收紧了 `engine/hostlazy.go:47–55,783–794` 的最终值比较语义。
3. **写入或宿主复用后仍沿用 V1 的快照边界。** 有效修改必须可见，原始 Go 对象不能被插件改写。宿主在约定的转换点之后复用缓冲区，JS 读取和导出都应来自当时的独立副本或后续 JS 真正写入的值。V1 的快照会将未改的长 ID 转为 JS Number、nil 切片转为数组。为兼容旧向量，本轮不额外承诺在这些快照中逐字段保留兄弟字段的 Go 类型。若要扩展，单独版本化并列出每项差异。
4. **重复导出。** 第一次导出后立即保存稳定的类型化结果、对象身份和 JSON。第二次独立检查。两次 marshal 错误都必须处理，原对象在调用前先保存键、类型、原字节深拷贝。宿主主动复用只允许计划中的那次字节改变。

### 2.2 第一组可运行反例

在 `tests/host_roundtrip_test.go` 中通过公开 API 执行 `FromGo → Call → ToGo → ToGo`。外部原型见 `probes/roundtrip.go` 和 `twice.go`。每例新建输入，避免共享上一次已写过的 map。

```go
input := map[string]any{
    "model": "chat", "id": int64(9007199254740993),
    "tags": []string(nil), "extra": json.RawMessage(`{"ok":true}`),
}
```

| 编号 | 最短动作 | 当前错误或应保留的对照 | 必须观察到 |
|---|---|---|---|
| I01 | `if (!x.extra.ok) throw Error(); return x` | id 变成 9007199254740992，tags 变成 [] | id 仍为精确 int64 9007199254740993，tags 编码为 null。仅读 model 也通过。 |
| I02 | `x.id = 9007199254740992; return x` | 回传了原 Go ID | 导出刚写的 9007199254740992，原 map 不变。 |
| I03 | extra 初始为数值原文 9007199254740993，赋值 `x.extra = 9007199254740992` | 与 I02 相同的精度碰撞 | 导出新值，原始数字文本不变。 |
| I04 | extra 初始为数值原文 9007199254740992，读 model 展开父容器，宿主等长覆盖为 9007199254740993，再导出 | 导出了复用后的新值 | 仍观察到转换时的 9007199254740992。等长的 `1e1 → 1e2` 继续导出 10。 |
| I05 | 增加 `headers := map[string][]string{"tags": nil}`，执行 `x.headers.tags = []` | 错误返回 null | 新数组导出 []，未写对照保持 null。再测 push/pop。 |

把对象访问扩展到数组下标、局部别名、连续读取和枚举。把写入扩展到修改嵌套值、替换、删除、null、空数组、先写后还原以及复用与写入的不同顺序。验证 `Reflect.set`、`Object.assign`、`Object.defineProperty`、索引写和拒绝写入。不能用 JS stringify 或 ToGo 自己给自己生成预期。

### 2.3 模型、Oracle 和冻结顺序

旧 `rattle/interop_fidelity/src/main.rt` 将 `raw_state=3` 定义为“已展开且未改”，`classify_export` 未给它只读保证。旧 `oracle.py:37–46` 没有生成该状态，`replay.go:62–65` 只读 model。**V1 的 `pub fn main() {}` 没有提供可比对的输出，`oracle.py` 只识别 `--freeze`，未知参数可能被忽略。** 给旧程序附加 `--binary` 得到 ORACLE_OK 不能证明它运行了模型。

1. **独立期望先行。** Python 使用精确整数、带类型的十进制串、显式成功写集合和从输入复制的 raw 字节。区分 ABSENT、NULL、EMPTY_ARRAY。用操作序列演算期望，不能复制 Go 的 `hostUnchanged` 分支，也不能只翻译旧模型的状态枚举。
2. **抽象的状态。** 将 raw 类型、展开程度、有效写入集合、宿主缓冲是否复用、当前字段的来源分开。来源至少含原宿主、转换时副本、JS 新值。枚举有限合法状态与操作对。为每个状态、转换、后置条件前件和关键组合打印命中用例。不可能到达的组合写明原因。必须命中已展开未改、写后复用、复用后写、别名修改、同数值写入和连续导出。
3. **可执行模型。** 纯函数定义导出模式、ID 表示、tags 状态、extra 来源及第二次观察。对“无写入、宿主未变、已展开”显式证明精确 ID 和 nil 保真。加入按行输入与输出的薄驱动，逐案调用已证明函数。把输入输出外壳与证明范围分开，证明函数与证明文件零逃逸。不能把“原样返回上次模式”的恒等式当作两次真实导出无副作用的证明。
4. **执行真实证明和独立比对。** 在已配置的可信证明环境固定工具链和模型输入。V2 `prove.py` 先构建和证明，再调用严格解析参数的 `oracle.py --binary <本次模型可执行文件>`。校验可执行文件身份、输入顺序、输出行数、字段类型与逐项值。空输出、少一行、重复 ID、未知参数、错序和错误输出都应使运行失败。另把驱动换成“永远输出只读成功”的错误实现，确认 Python 能拒绝。
5. **证明负对照。** 分别故意让“已展开”走快照、合并 nil 与 []、宿主复用读新字节、忽略成功写入。每个对照要求命中约定的证明义务失败。语法错误、编译失败、工具失联和超时归为无法判断。旧 `prove.py:118–122` 的非零退出判定需要在 V2 替换。
6. **最后冻结。** 证明、独立比对及负对照全部满足后，生成指定序列化格式的向量、SHA-256、覆盖清单、证据及 Atlas。Atlas 包括状态流转、异常判定表和关键操作的前后对照。先记录设计提交 D，之后才开始产品实现。V2 验证命令只读取冻结输入，任何改动都要重新审查和冻结。

建议接入 worker 时向量采用 `[input, observations]` 的行数组，输入中包含明确的操作与初值，稳定 ID 只用于定位。观察量以带标签的十进制串表达数值来源和精度。以下只展示一行的结构，不能直接当作已冻结向量。

```json
[{"case":"I01","id":"9007199254740993","tags":"NIL_SLICE","extra":"{\"ok\":true}","ops":["READ_EXTRA_OK","EXPORT","EXPORT"]},{"idKind":"INT64","id":"9007199254740993","tags":"NULL","extra":"{\"ok\":true}","originalUnchanged":true,"reExportEqual":true}]
```

### 2.4 引擎落点与风险

- `engine/hostraw.go:123–131` 在对象展开时清除占位标记。保留转换时的不可变文本和父字段来源，覆盖数字等立即解析的标量。以 `docs/guide.md:762–769` 为复制时点。只在确认字节未变时复用宿主数据。禁止把 float64 比较当作原始字节相同。
- `engine/hostlazy.go:915–1038,1081–1094` 分开处理展开与写入。为需要保真的宿主字段追踪成功写入和子别名变更。也可先将这些接收对象导向可追踪的慢路径。不能只改 SetProp，解释器内联缓存和 `engine/jit_ops_props.go:409–545` 等直接写槽路径也需核实。冷调用与热点重复调用都要过。开启 JIT 标志不证明某段代码已编译。
- 对 `map[string][]string` 的 `stringArray` 建立 nil 来源，在 `hostStringsMatch` 中核对，并保持数组修改后来源清除。覆盖普通动态 map 与具名容器。避免用调用 getter 或 toJSON 的方式判断相等。
- 来源记录跟随对象寿命。检查 `ReleaseCallData`、跨调用保留的 JS 引用、内存预算和 `TestRealmSizeClass`。复查共享判定逻辑对 `unmarshal.go`、`unmarshal_limits.go` 的影响。计量新增开销，避免用全局强引用或无条件深拷贝全部请求解决。
- `replay.go:214,296–304` 的复用样例用 12 字节覆盖 11 字节，会截掉右花括号。V1 作为历史保留，V2 增加 `{"ok":true} → {"ok":null}`、等长数值和真正的非法输入，显式核对复制长度与有效性。先固定首次观察再做第二次导出。

### 2.5 真实变异的验收

保留六类旧错误及对应样例。M1 是局部回退，基线 16/25，不能代替真实上游的 15/25。新增下列最小错误，每种都要在临时副本改到实际产品源文件。变异只改一个行为，回放器和预期保持不变。

| 故意引入的错误 | 区分它的用例 |
|---|---|
| 已展开即脏 | I01 与仅读 model 形成对照 |
| 只看最后的 Number | I02、I03 和无赋值对照 |
| 数值近似相等就复用缓冲 | I04 与无复用对照 |
| typed nil 与新空数组合并 | I05 与原始 nil 对照 |
| 父节点未替换就忽略子写入 | `const y=x.extra; y.ok=false; return x`，原 raw 仍为 true |
| 第一次导出改变第二次导出 | 每次导出立刻固定快照并验错，第二次必须与预期一致 |
| 热路径跳过写入标记 | 相同钩子预热后再执行 I02，另查实际执行路径 |

`verify.py` 必须先核对未变异实现零差异。每项变异都要有唯一 ID、唯一源位置、指定见证用例、期望差异字段、编译及运行结果。只有构建成功、有效观察在目标用例产生指定差异才算检出。未命中、重复 ID、构建失败、超时、进程崩溃、缺行或缺清单分别报告并阻止通过。旧 `mutants.py:89–98` 将任意非零退出视为成功，不能直接作为新门槛。验收要求已审清单非空，清单与检出 ID 完全相等，未检出、无效和未运行均为零。

<a id="fetch"></a>

## 3. F1 · Request 正文和代理流

首批落点为 `webapi/body.go:528–545,576,587–590,659–733` 和 `webapi/streams_fetch_regression_test.go`。对照 [Fetch 请求构造](https://fetch.spec.whatwg.org/#dom-request)、[正文提取](https://fetch.spec.whatwg.org/#concept-bodyinit-extract)、[Streams 代理流](https://streams.spec.whatwg.org/#readablestream-create-a-proxy) 及 [管道传播](https://streams.spec.whatwg.org/#readable-stream-pipe-to)。复现程序只构造 Request，无需发出网络请求。

| 编号 | 操作 | 本轮验收 |
|---|---|---|
| F01、F02 | 在空流上构造 `new Request(a)`，监听新 reader.closed，不调用 read，分别让源 close 或 error | 到下一轮事件循环已兑现或拒绝，错误原因保真，旧流已解锁。旧版两项均 pending 且锁定。 |
| F03 | 读到 done，等管道清理 | 旧流最终解锁，正文只交付一次。另测缓存有数据且下游尚未读时，不提前丢弃数据。 |
| F04 | 旧请求包含 duplex，`new Request(old,{body:newStream})` | 缺少本次 init.duplex 时 TypeError，旧请求状态不变。单纯继承原正文仍能成功。 |
| F05、F06 | 新流带合法 duplex，分别附加 `mode:"no-cors"`、`keepalive:true` | 两项拒绝，旧请求未消费。合法替换成功并读到新正文。 |
| 保持原行为 | 3 个源状态 × 4 种方法 × 4 种正文参数 | 48 组逐项比较成功/异常类型、正文和旧请求 bodyUsed，不能只比较是否抛错。 |

**实现建议。** 先复用 `webapi/transform.go` 的内部恒等变换和 `webapi/writable.go:872–914,955–985,1036–1041` 的管道。查看 `e.newTransform`、`e.pipe`、`e.markHandled` 及错误清理。只获取一次读锁，不依赖用户可替换的 JS 方法。保持无流时原有字节路径。区分可重建的 source 与真正流式正文，不能因已有 stream 对象就改变来源分类，也不能无条件复制字节流标志。覆盖无 init、空 init 两个分支。只读取一次新 init.duplex，避免有副作用的 getter 被重复调用，校验失败前不得扰动旧请求。

**T2 模型。** 输入用离散事件表示源状态、锁、队列和需求、close、error、cancel、read、清理完成。证明旧引用不能抢读、只交付一次、失败保留源状态、结束仅传播一次。对“最终释放”明确队列已排空且调度有机会执行的条件，模型中给出有限步观察，真实回放用受控事件循环与超时保护。`probes/closure.go` 保留同运行时恒等变换及 Node 双对照。`duplex.go` 的取消时序仅用于观察，另断言取消原因只转发一次、清理调用确实完成、无未处理拒绝。避免固定毫秒顺序断言。

**反向验证。** 分别去掉无 read 的终态传播、释放锁、错误原因、背压或新 init 校验，再让 F01–F06 和缓存数据用例逐个检出。保留 `probes/original/fetch.go`、`views.go` 与原字节流测试，确认普通流引用、字节所有权、偏移和空块不退化。

<a id="budget"></a>

## 4. BUD1 · 宿主输出与节点预算

| 编号 | 原结果 | 新契约与边界 |
|---|---|---|
| B01 | `MaxOutputBytes=3` 时 undefined 写出 `p:null`，null 被拒 | 只计新增 UTF-8 字节。前缀 `p:` 保持。null、undefined 按 4 字节计算，3 拒绝，4、5 成功。数字 123 在 3 成功。 |
| B02 | `MaxToGoNodes=1` 下，Go 的 `[[],[]]` 被接受，JS 被拒 | 根值 1，两个空容器各 1，共 3。1、2 拒绝，3、4 成功。 |
| B03 | 节点上限为 2，动态 map 失败，字符串 map 与 JS 成功 | `{"a":"b"}` 为 2 个节点。三条路径在 1 都失败，在 2 都成功。必须断言绝对结果，防止三条路径一起错误拒绝。 |

- `runtime.go:789–820` 在引擎返回 ok=false 时回填 null。把检查放在真实输出边界，超限返回原前缀和可由 `errors.Is(err, ErrOutputLimit)` 识别的错误。覆盖函数、Symbol、toJSON 返回 undefined、中文与转义字符、已有容量与扩容、排队的 job。严格 JSON 模式继续遵守 `LossyJSONError` 规则，底层 `Realm.AppendJSON` 保留“不产生表示”的约定。
- `engine/hostconv.go:451–570,768–782` 拆开字节和节点计量。建议根一次，之后每个导出的值位置一次，空容器也计。键名只计估算字节。相同对象重复引用和循环边占一个位置，已访问的内容不再递归。不要二次计根。覆盖 typed map、动态 map、具名类型、反射值、JS 普通与字典对象、数组及共享引用。`MaxOutputBytes` 在 ToGo 上是估算值，不能当作内存峰值保证。
- 公开入口用 `Runtime.ToGo`，底层错误检查用 `Realm.ToGoStrict`。先写计数表，再让独立 Python 计算 N−1、N、N+1 的结果。0 是无限制，单独用例处理。使用有界图和访问集合，检验相同结构的计量、限额单调性、循环终止、失败不污染下次调用。每个有效结构都要有成功对照。
- 变异分别为跳过回填字节、跳过空容器、动态 map 多计键、重复展开共享值。保留 `tests/host_budget_test.go` 的取消压力、内存上限恢复、重复指针与循环用例。`ResetAfterCancel` 保留模块全局状态，隔离要求高的任务仍使用独立 Runtime。未发现跨请求污染的证据。

<a id="node"></a>

## 5. N1 · Node 兼容和已知差异

**Buffer。** `node/buffer.go:1100–1131` 的编码解析与双字节对齐只处理了字符串。把 `probes/buffer-encoding.js` 转成 `node/buffer_utf16_test.go` 的固定对照。对 `Buffer.from("A一","utf16le")` 查 `[0,0]`，三元组按 indexOf、lastIndexOf、includes 排列。

| 用例 | Node 24.18.0 |
|---|---|
| N01 Buffer + utf16le，N02 Uint8Array + utf16le，N03 Buffer + ucs2 | `[-1,-1,false]` |
| 不指定编码的原始字节 | `[1,1,true]` |
| 指定编码的对齐字节 `[0,78]` | `[2,2,true]` |

增加正反向、奇数偏移、负偏移、奇数长度查找值、空查找值、未知编码和数字分支。以固定 Node 同机观测为准，防止用“所有查找都按双字节”掩盖原始字节回归。

**文件系统。** `node/fs_diff_test.go:197–307` 会调整 Darwin 预期，实时读取还会过滤部分链接，写入测试继续读基准。只设 `MOEJS_NODE` 无法覆盖原始读写差异。保留一条不删项的本机对照，分别在新建的隔离夹具上运行 Node 和候选的写操作。检查 `node/fs_ops.go`、`node/fsys.go`、`node/glob.go`。

| 需逐项结案 | 原观察 | 怎样验收 |
|---|---|---|
| `glob **/*` 和 `glob exclude` | 本机 Node 结果包含被调整掉的符号链接路径 | 比较原始集合和差集。若为既定的访问边界，保留约束并对每项差异单独断言。 |
| unlink 目录 | Node EPERM，候选 EISDIR | 比较 code、errno、syscall 和行为。 |
| copyFile 以目录为源 | Node ENOTSUP，候选 EISDIR | 同上并检查目标文件副作用。 |

记录 OS、文件系统大小写特性、Node 版本、结果、保留差异的理由和复查条件。不要扩大文件访问权限来换取一致。`python3 "$PROBES/original/audit.py" . --fs` 可用于历史对照，同时含延期组，退出码不能单独判定本任务。把本机原始差异清单和策略允许的差异清单分别保存。新增未解释差异必须失败。

<a id="perf"></a>

## 6. PERF1 · 重新做接入决策所需的对照

`tests/mochie_bench_test.go:24–59,91–120,125–175` 生成 1,000 个合成请求，其中 334 个需要改写。旧对象钩子只透传，独立计数 666 相同、334 不同。**这些差异来自任务不同，不能算作引擎损坏 334 个请求。**

1. 将任务拆为“原样透传”和“chat 变 chat-v2，其他不变”。同一个场景只用一份冻结输入和一份独立预期。测试前按字段精确比较模型、长整数、缺失/null/[]、正文、错误类型。注入一个漏改 chat 的实现，确认旧样本中恰有 334 条被抓住。
2. 每个场景至少对照直接 Go、固定上游、候选。标清插件入参与返回接口。建议同时记录字符串、最小修改指令和完整对象路径。不可将只读的延迟拿来支持改写路由的性能结论。若完整对象路径因 V1 快照改变 ID，应显示失败并排除该路径的选型排名，不能降低数据保真预期。
3. 用独立调用模块，按上游和候选分别构建可执行文件。`go.mod replace` 指向各自检出，`go list` 核实来源。公共对照只用两端都有的 API。候选独有的预算和复位单列。保存插件源码摘要和样本摘要。无已授权脱敏样本时先用合成数据，将真实负载验收明确记为待测。
4. 每路径独立进程，记录 CPU、系统、Go 版本、JIT、并发度、预热和轮数。先验收输出，再计时。将断言和额外序列化移出计时区，所有方案计入相同必要工作。建议至少 5 次独立运行，报告 N、分位数算法、每轮 P50/P95/P99、分配次数、每次分配字节、冷启动和峰值。最后一次 HeapInuse 只是一张快照，采样峰值注明采样间隔，进程峰值 RSS 另列。
5. `tests/mochie_bench_test.go:178–193` 先确认预期中断，再分别测取消生效和复位至下一次成功调用的时间。明确错误和超时数。混入正常请求检查恢复后的业务结果。
6. 先记录目前可接受的延迟和内存预算，再看结果。若尚无产品阈值，只报告与 Go、上游的绝对开销和比例，保留模型名接口。真实负载未测或关键路径语义有差异时，不宣称生产接入已通过。

<a id="operations"></a>

## 7. Rattle On 实操手册

### 7.1 先选择能交付证据的路径

本文核对了本机 `rattle-on` 技能、Legion 代码 `18c7c9a`、Rattle On 本地检出 `70d2806` 和当前连接的 MCP 可见目标。远端安装版本未由本地 Git 版本推断。

| 层 | 当前可做 | 不能单独证明的事 |
|---|---|---|
| `/rattle-on` 技能 | 选择 T1/T2，设计测试，组织工作流 | 聊天里写出目标不等于已经执行 |
| Legion `rattle-on` CLI | 记录状态、校验收据、组织审核与合并 | 传入成功标志不会执行模型、证明器或变异测试 |
| 项目 `verification/` | 直接链接目标 Go 引擎，复用旧回放，扩展新证明和变异程序 | V1 的向量一致不覆盖所有状态 |
| Rattle On worker / MCP | 执行已安装、已授权的设计和适配器 | 不读取当前 Mac 工作树，提交返回的 ID 只表示排队 |

**今天的主路径**是项目内的独立设计与 Go 验证器，加可信证明环境和 Legion 的 SHA 验收。当前 MCP 返回 `admission`、`access`、`legion-workflow`，可见列表没有 mochie-js。不要拿 admission 的 Go 演示替代本项目。可直接使用已配置的真实证明环境完成本项目证明，MCP 新目标注册不必成为本轮修复的前置条件。若所有真实证明方式都不可用，按 7.3 保持 PROOF_PENDING。

### 7.2 建立独立任务

每项用新任务 ID。上一轮审核与本次写交接的 ID 都不用于新实现。优先使用第 0 节的技能指令。以下是手工排查和接管步骤。**按状态分段执行**，不要从头到尾粘贴。已存在的任务先查 status，避免重复 ask、run 或 init。`L` 从第 1 节取得，新 shell 中重新设置。

```sh
export L="${LEGION_CLI:-$HOME/tools/legion.py}"
python3 "$L" inbox --project mochie-js --json
python3 "$L" ask mochie-js '第二轮 A1。按 ROUND-2-HANDOFF 第 2 和 7 节修复 Go 与 JS 数据保真。保留 V1，先完成可执行模型、独立 Oracle、负对照和 V2 冻结，再实现和验证。'
```

将 ask 返回的编号保存为 `ID`，去掉 #。若是新任务，先初始化工作流再启动执行者。若打算亲自在现有执行会话中逐步操作，先确认任务已经由该会话持有，避免额外派工。`run` 会实际分派，在平台或会话已分派时不要重复执行。让执行者获取第 0 节的文档和复现包。若文档尚未跟踪，可在工单中附上已解压目录的绝对路径。

```sh
python3 "$L" rattle-on init "$ID" --tier T2_FORMAL --json
python3 "$L" rattle-on status "$ID" --json
python3 "$L" run "$ID" --cpu auto --role vorenus --timeout 5400
```

下文由执行者在 Legion 分配的工作树运行。新进程重新设置环境变量，尤其是主检出 REPO、解压目录下的 PROBES 和脚本路径 L。任务开始时记录实际 `BASE`，它是这一任务改动前的提交。第 1 节的 `REVIEW_SHA` 永远只是历史对照。若接手已进行的任务，恢复原 base，避免用中途提交代替它。

```sh
export GOWORK=off
export BASE=$(git rev-parse HEAD)
git status --short
python3 "$L" rattle-on status "$ID" --json
python3 "$L" rattle-on transition "$ID" --event START_WORK --json
```

OPEN 时才发 START_WORK。T2 应进入 PREDESIGN_MODELING。T1 使用 `--tier T1_STANDARD`，进入 IMPLEMENTING，先写行为反例再改代码，略过 7.3 的形式化预设计。`--design-only` 只适用于专门交付模型的 T2，冻结后用 DELIVER_DESIGN 结束。要在同一任务内实现和合并，初始化时不要加它。

### 7.3 T2 设计到实现

先按第 2 节完成模型、Oracle、负对照和 Atlas。F1、BUD1 分别用第 3、4 节规定的状态与真实观察。预设计阶段可以写测试、验证工具和针对旧引擎的只读回放，产品补丁等冻结完成再写。

**建议的 V2 命令接口，尚待 R0/A1 落地。** 在可信证明环境的临时副本，用 `prove.py --rattle-root "$RATTLE_ROOT" --out-dir "$NEW_OUT"` 生成新目录。输入是已固定的工具链、模型和 Python 参考程序。`NEW_OUT` 事先不存在。程序内部强制执行 `oracle.py --binary "$MODEL_BIN"`，对每个负对照校对预期失败，再产出 `proof_receipt.json` 与 `vectors.json`。`RATTLE_ROOT` 指向证明工具链源码，区别于 Rattle On 服务代码。现场可参考 Rattle On 的 `verification/design/prove.py` 和 `verification/design/oracle.py`。旧版只接受 `--rattle-root`，直接写本地收据，不能冒充此新接口。

- 若本次输入已更改且证明器下线，执行下面的待定分支。保留证明请求和输入摘要，可继续不依赖它的测试设计及其他独立工单。证明器恢复后对同一输入补跑，失败则修设计。**真实证明失败与证明环境不可用要分别记录。**

```sh
python3 "$L" rattle-on transition "$ID" --event SUBMIT_PREDESIGN \
  --rattle-inputs-changed 1 --prover-available 0 --json
python3 "$L" rattle-on status "$ID" --json
```

- 成功分支要求证明已通过、逃逸为零、Oracle 与模型逐行一致、负对照符合预期、输入和输出摘要匹配、关键组合已覆盖。审阅并提交设计文件后记 `D`。下面假设验证器和目标在同一个仓库，故两个 Git SHA 相同。CLI 标志仅记录已核实的事实。

```sh
export D=$(git rev-parse HEAD)
python3 "$L" rattle-on transition "$ID" --event SUBMIT_PREDESIGN \
  --head-sha "$D" --verifier-sha "$D" --rattle-inputs-changed 1 \
  --prover-available 1 --proof-escapes 0 --oracle-passed 1 --json
python3 "$L" rattle-on status "$ID" --json
python3 "$L" rattle-on receipt "$ID" --json
```

检查 `workflow_state=PREDESIGN_FROZEN`，留存 D、工具版本、证明输入、Oracle、向量、控制清单和 Atlas 摘要。首次 init 建议不预填 SHA。若已有的非空 SHA 与 D 不同，当前实现会清掉 Oracle 标记，即使同一次提交传了通过参数。先在建模或待证状态用 `SHA_DRIFT` 同步两项 SHA，重新核对 D 的证明与 Oracle，再按同一 D 提交。每次都读实际状态，不能以进程退出 0 或 ok=true 推断状态已改变。

```sh
python3 "$L" rattle-on transition "$ID" --event START_IMPL --json
python3 "$L" rattle-on status "$ID" --json
```

只有进入 IMPLEMENTING 后才做产品实现。若处于要求设计交付的任务，用 DELIVER_DESIGN 代替 START_IMPL。冻结后再改模型、Oracle、预期或控制清单，需要重新预设计和冻结，保留旧 D，不能就地修改绿色结果。若当前状态不支持回到建模，单开关联的设计修订任务，明确新 D 后再继续，保留原任务的失败记录。

### 7.4 建立实际执行的项目验证

基线没有 `.legion/verification.yaml`。先在独立工作树做出可执行的 `verify.py` 并验证失败路径，再与策略一起交付。以下是**待落地的最小配置**，用本机策略加载器校验语法。命令文件不存在时不得登记为可用。

```yaml
version: "2"
always_required:
  - interop-v2
verifiers:
  interop-v2:
    repo: "."
    runner: local
    command: "python3 -B verification/interop_fidelity/v2/verify.py"
    timeout_sec: 1800
    spec_version: "interop-v2.1"
    replay_target: REAL_IMPL
```

`verify.py` 应做下列工作。验证器自身变更也要接受反向测试。

1. 从环境读取 `LEGION_TARGET_REPO`、`LEGION_TARGET_SHA`、`LEGION_VERIFIER_SHA`。核对实际 HEAD、干净的目标源码、模块解析、冻结 D 与预期摘要。确认候选自 D 起没有偷偷改变设计输入。用临时目录写回放日志和变异副本。不得写回被验收的跟踪文件。
2. 重读证明与独立比对结果，验证其对应同一设计、向量和控制清单。复算 Python 期望。运行 V1、V2 的真实 Go 入口，验证所有行的输入身份、输出形状和精确值，再执行完整变异清单。缺证据、错版本、没有运行、基线失败、漏项或无效变异都返回非零。
3. 输出结构化结果，至少含运行状态、D、候选 H、验证器 SHA、规格版本、向量摘要、用例名集合、失败详情、每项变异和证据摘要。验证器要主动检查证据完整性。控制台成功退出或存在文件都不足以证明内容完整。
4. F1、BUD1 准备好后各自添加真实验证器和选择规则。`webapi/**` 涉及请求与流，`engine/**`、根级 Go 文件及预算测试涉及 A1 和 BUD1，变更共享依赖时联跑。策略文件本身变更会触发全部验证器。先验证任务工作树和主检出策略不同的场景，确认每个必需项都出现在实际计划中。

### 7.5 实现后的验证、审查与合并

产品补丁和测试已提交后记录 H。在同仓验证器的场景用 H 作 verifier SHA，独立验证器取它自己的真实 Git SHA。`BASE` 从本次任务开始时保留。

```sh
export H=$(git rev-parse HEAD)
export V="$H"
git status --short
python3 "$L" rattle-on transition "$ID" --event SUBMIT_IMPL \
  --head-sha "$H" --verifier-sha "$V" --json
python3 "$L" gate-check --project mochie-js --repo "$PWD" \
  --base "$BASE" --head "$H" --plan --json
```

要求进入 VERIFYING，计划中 `policy_present=true`、`plan.required_verifiers` 与预期相符。若只得到无策略成功或必需项为空，先修配置。对缓存收据查当前 SHA、规格、验证器、关联输入和实际运行来源。初次验收应另留一份在候选上实际执行的干净回放。第 9 节的项目检查也要通过。

```sh
python3 "$L" gate-check --project mochie-js --repo "$PWD" \
  --base "$BASE" --head "$H" --run --json
GOFLAGS="-mod=readonly -timeout=25m" LEGION_VERIFY_TIMEOUT=3600 python3 "$L" verify "$ID"
python3 "$L" rattle-on receipt "$ID" --json
```

在 SHA 从 D 变为 H 时，状态机可能清除旧 Oracle 标记。保留冻结证据，先核对 H 所用设计与 D 一致并重新验证 Oracle。仅当该项和真实验证都成功，才执行以下 T2 示例。T1 不声明未执行的 Oracle，省略 `--oracle-passed 1`。

```sh
python3 "$L" rattle-on transition "$ID" --event VERIFY_COMPLETE \
  --head-sha "$H" --verifier-sha "$V" --replay-target REAL_IMPL \
  --verify-passed 1 --oracle-passed 1 --want-simplify 1 --json
python3 "$L" rattle-on status "$ID" --json
```

`verify` 和 VERIFY_COMPLETE 是两步。进入 FORGE_SIMPLIFY 后执行 `/forge` 的精简与复核。若改动代码，提交后用 SIMPLIFY_EDIT 携带新的 H/V 重回 VERIFYING。其他已验证阶段的漂移用 SHA_DRIFT 更新，重验全部受影响证据。没有改动时才用下列路径。若 `/forge` 已发出相应事件，先检查 status，跳过重复操作。

```sh
python3 "$L" rattle-on transition "$ID" --event SIMPLIFY_CLEAN --json
python3 "$L" rattle-on shard-plan --repo "$PWD" --base "$BASE" --head "$H" --json
python3 "$L" rattle-on preflight "$ID" --head-sha "$H" --no-run --json
```

preflight 的 `--no-run` 仅检查现有证据，缺项时去掉该选项执行正常预检并解决失败。若有需要锁定的反例，先让对应真实回归在 H 通过，再用 `python3 "$L" rattle-on lock-regression "$ID" --sha "$H" --digest "$VECTOR_SHA" --json` 记录。`VECTOR_SHA` 是该反例向量文件的真实 SHA-256。另存向量与 H 的映射，见第 8 节。

- 所有大小的变更均用 `python3 "$L" audit "$ID" --json` 审完整差异。达到 12 个文件或 600 行增删时，本机审核器自动分片并做集成复核。核对实际分组和收据。手工 `--shard` 或 `--shard-path` 只做局部诊断，不能替代最终全量审核。
- 审计得出 NEEDS_FIX 时提交对应事件回到实现，修完重新验证。SHARD_RETRY 补审，ESCALATE_CTO 或 BLOCKED_P0 按 CTO 流程处理。不要手工伪造 PASS。大改动确认自动记录了 `diff_bucket=LARGE` 与 `sharded_audit_passed=1`。缺少记录应查明原因并复审，不能手工补标。若使用并行 wave，先登记父子关系，核对所有子任务验收后随父任务结算，不能用取消表示完成。
- 下面只适用于已有同一 H、同一差异摘要的完整差异 PASS 且所需分片及集成都已通过的情况。核实 READY_TO_MERGE 后才能运行最后的 merge。合并在任务工作树之外的稳定目录执行，避免工作树回收后当前目录失效。

```sh
python3 "$L" rattle-on transition "$ID" --event AUDIT_COMPLETE \
  --audit-verdict PASS --head-sha "$H" --verifier-sha "$V" --json
python3 "$L" rattle-on status "$ID" --json
```

```sh
cd "$REPO"
python3 "$L" merge "$ID"
python3 "$L" rattle-on receipt "$ID" --json
git rev-parse HEAD
```

保存实际合入的提交与 H 的关系，必要时在最终组合版本重跑全部验收。不要用单独的 MERGE 状态事件代替 Git 合并。本轮交接不含共享远端推送、部署或发布。

<a id="improvements"></a>

## 8. Rattle On 本身要改什么

### 8.1 按责任边界建单

**先修项目工具，平台增强可以并行。** 本轮发现的具体问题有些来自 mochie-js 自写的验证脚本。Rattle On 本地服务的示例已经校对证明失败类型，回放器也区分构建失败、存活和已检出的变异。优先复用这些做法。以下为建议，不代表平台已经实现或发生过误放行。

| 建议项与责任归属 | 代码入口及交付 | 必须能拒绝或检测的反例 |
|---|---|---|
| R0-A · mochie-js，先做 | V2 `prove.py`、`oracle.py` 与模型可执行入口。证明前件覆盖清单、独立比对、可复现冻结。 | 遗漏状态 3、模型输出为空、参数拼错、工具链断开时均不得冻结。 |
| R0-B · mochie-js，先做 | V2 `verify.py` 与变异运行器，真实 Go 源码加指定见证。H 与冻结 D 的输入摘要逐项比对。 | 空变异列表、少一项、重复 ID、Go 语法错误、错误用例碰巧失败、收据来自上次提交。均不得通过。 |
| RO-1 · Rattle On 服务，优先 | 在 `rattle_server/replay.py`、`engine.py`、注册格式与测试增加多文件 Go 模块执行模式。保留已有单文件 Go。 | 只修改适配器而引擎未变、错误模块路径、依赖漂移、变异只打在包装层，不能获得真实引擎通过结论。 |
| RO-2 · Rattle On 服务与技能 | 增加可选的设计覆盖清单，保存状态、有效组合、不可达理由和后置条件触发计数。允许项目定义必须命中的状态。 | 模型中声明“已展开未改”，但 25 个样例都没走到。即使行为一致，也要报告覆盖不足。 |
| RO-3 · Rattle On 服务与安装工具 | 出具可核对的安装清单，绑定仓库提交、源码树摘要、依赖、适配器、规格、控制与变异清单、工具链及向量字节。 | 注册后换源、旧设计 ID 配新模型、只有执行器变更、摘要顺序不同，必须可定位具体漂移。 |
| L-1 · Legion | `legion_kernel/rattle_off.py:1588–1638` 及锁定命令。当前校验摘要格式，查询记录能取回的锁定值是 SHA。持久化反例摘要、用例 ID 与验证器版本，合并前重新核对。 | 分别测试相同 H 替换外部向量、删除已锁定的反例和读取缺摘要的旧记录。应要求补验，禁止默默沿用。 |
| L-2 · Legion | 复核 `_resolve_task_repo_path` 与 `_has_db_verification_receipt`。按任务实际工作树和候选版本解析策略，记录用到的策略摘要与必需项。 | 主分支没有策略，任务分支新增策略，或两边必需验证器不同。缺任一候选所需收据都应阻止通过。 |
| L-3 · Legion 与技能 | 将工作流事件与已核验的证明、Oracle、真实回放及审核收据关联。为状态未前进输出具体原因。 | 只有调用方的成功标志、错误的向量或验证器版本、缺远端结果、设计漂移后重用旧证据，都应被区分。 |

平台工单各用所属仓库的独立任务。Rattle On 工程文档放该项目 `dev-docs/`，Legion 的改动放其 `docs/`。涉及准入语义的 L-1 至 L-3 与 RO-1 建议 T2，先更新状态模型和兼容测试。避免把本轮插件修复、服务部署和验收规则变更绑在同一提交。

### 8.2 RO-1 的最小可交付设计

本地检出的 `rattle_server/replay.py:21–34,325,592–620` 中，Go 适配器临时构建单个源文件，支持目录复制的 Cargo 路径使用另一套处理。mochie-js 的真实变异分布在 engine、webapi、node 与根模块。把规则复制成单文件 Go 会变成另一个模型。建议新增独立的模块模式，沿用服务已有的形状检查、目标清单与逐项见证。

- 受信任的安装包包含固定源码树、go.mod、go.sum、必要依赖、回放入口和独立维护的变异清单。运行时使用隔离的临时副本、已固定工具链、`GOWORK=off` 以及已备好的离线依赖。对 vendor 与只读模块缓存分别明确构建方式。记录最终加载的模块目录及源码摘要，禁止回退下载其他版本。
- 入口是安装包内已审核的 Go 包。测试和变异时构建整个模块内的真实调用链。变异记录带相对源路径、原始内容摘要、唯一变更点和期望命中的行。每次从未修改副本开始。构建、执行、输出校验和差异判定分开。所有路径须留在安装包内，保留已有资源上限和超时约束。MCP 只接收登记名和设计 ID。
- 先用最小双包 Go 夹具，入口调用另一个包里的业务函数。对业务包源码做变异，实际结果必须改变。然后用 I01 与“已展开即脏”变异验收，再扩大到整个 A1。最后重跑已有单文件 Go、Python、Rust 和项目覆盖的其他模式。未证实部署版本支持新模式前，继续使用第 7 节的项目内验证路径。

### 8.3 注册和使用 worker 的准确步骤

适用于服务可接收目标之后。只读端可先查 `rattle_capabilities()` 和 `rattle_targets()`。操作者按 Rattle On 仓库 `docs/SELF-HOSTING.md` 的 Register a trusted project 准备受信任的包。建议目标名 `mochie-js-interop-v2`，适配器名 `go`，两个名字以实际注册结果为准。

1. 注册设计目录、已审核负对照 ID 清单、适配器目录和独立变异 ID 清单。安装相对路径指向包内不可变内容。先注册设计，设计阶段没有适配器时仍提供空的 `adapters: {}`，再在实现准备好后部署实际适配器。服务只允许已授权的目标。不要提交 shell、工作树路径、凭据或生产样本。
2. 设计目录提供 `atlas/README.md`、符合 `--rattle-root … --out-dir …` 接口的 `prove.py`、模型、Oracle 和已审定的确定性 `proof_receipt.json`。当前本地服务会将新收据与已审收据逐项比较。时间戳、机器路径、作业 ID 放外部运行记录。旧 `atlas/ATLAS.md`、旧收据和带顶层 schema 的 V1 JSON 都需要转换。
3. 本地服务以行数组作为向量，要求非空，第一列是输入，剩余列为预期。按 `json.dumps(rows, separators=(",", ":"))` 加一个换行产生 UTF-8 字节并计算摘要。适配器只收到输入列数组，输出按原顺序返回完整观察行。结构稳定，不能把预期提供给被测程序。本项目应设置 `output_bits: false`。当前服务对输出递归检查类型、键和数组长度。用固定字段的字符串标签表示 ABSENT、NULL、EMPTY_ARRAY，避免把本该检出的语义错误混成输出形状无效。用同一套规范序列化一次，避免对漂亮打印的另一个文件取摘要。
4. 若暂时只安装了设计，可获得预设计证据，注明 Go 真实验证由项目本地单独提供。不能把其他目标的 adapter 当作已验过本引擎。

下列是 MCP 调用顺序示意，`T` 和 `A` 从可见注册表读取，`job` 取每次返回的 `data.id`。它们是工具调用，不能在终端粘贴运行。

```text
rattle_capabilities()
rattle_targets()
rattle_predesign(target=T)                 → 设计作业 D_job
rattle_status(id=D_job)                    → 等待结束
rattle_result(id=D_job)                    → 核对 FROZEN
rattle_audit(target=T, design=D_job, adapter=A)   → 诊断作业 A_job
rattle_status(id=A_job)
rattle_result(id=A_job)                    → 查看实际差异和每项见证
rattle_verify(target=T, design=D_job, adapter=A)  → 验证作业 V_job
rattle_status(id=V_job)
rattle_result(id=V_job)                    → 核对 VERIFIED
```

- 每次确认 `ok`，队列中或执行中采用退避轮询。超时保留原 ID 并标待定，丢失确认先查 `rattle_jobs()`。完成后核对 ID、操作、目标、`data.state == "succeeded"`、request 和 result。失败、取消与过期均无通过结论。
- 设计要求 FROZEN、PROVED、零逃逸、Oracle 通过、预期负对照全部对应、数量非零且与向量行数相符。D_job 是作业号，D 是本地设计提交，两者分开保存。
- audit 和 verify 都引用 **D_job**。AUDITED 提供诊断，包含漏检或构建失败时需处理。只有成功的 verify 且 verdict 为 VERIFIED 才支持 worker 验收。核对设计与适配器目录摘要、向量摘要、用例数、变异清单和实现清单。目录摘要不同于 Git SHA。可用同版本 `rattle_server.engine.tree` 在预期安装目录独立复算。缺少对应关系时结论仅限已安装副本。
- 设计变动重新预设计。只有实现变动时重新安装新版本、比对新摘要，复用未变化且核对通过的已冻结设计，再 audit/verify。把 worker、项目本地回放和 Legion 准入分栏记录。

<a id="signoff"></a>

## 9. 最终验收与回退

### 9.1 检查清单

每个工单先跑自身新增的失败测试及邻近对照。以下命令从候选工作树的根目录执行，覆盖已有八个测试、标准全仓检查、指定六包竞态和旧基准入口。新增测试必须加入相应套件。原基准入口若已更名，记录新旧入口的映射，检查输出确实包含目标测试。

```sh
go test -count=1 -v -run '^Test(HostRoundTripFidelity|HostBudgetsAndCancelIsolation|ByteStreamTransferOwnership|RequestBodyTransferAndMatrix|BufferUTF16LEAlignment|JSONNumberNegativeZeroParity|FinalSigmaBMPScan|MochieWorkloadComparison)$' ./tests ./webapi ./node
go test -count=1 -run '^TestRealmSizeClass$' ./engine
go vet ./...
go test -count=1 -timeout 25m ./...
go test -race -count=1 -timeout 25m . ./tests ./eventloop ./syntax ./compiler ./engine
go test -race -count=1 -timeout 25m ./...
go test -run '^$' -bench '^BenchmarkMochiePluginCompare$' -benchmem -count=5 ./tests
```

`webapi` 的部分测试需要临时回环端口。环境拒绝监听时记录受影响包和用例，在允许回环的隔离环境重跑整个包并单列结果。根模块不会递归覆盖 `bench`、`bench/race` 两个嵌套模块。检查 Test262 时先将 `MOEJS_TEST262_DIR` 设为已有语料库的绝对路径，核对其实际提交与 `bench/test262/REVISION` 相同。基线为 `045bf6f9966ce3291b8fbc1e0403cd97b9201b00`。

```sh
export MOEJS_TEST262_DIR
test -n "$MOEJS_TEST262_DIR" && test -d "$MOEJS_TEST262_DIR/test" &&
  test "$(git -C "$MOEJS_TEST262_DIR" rev-parse HEAD)" = "$(head -n 1 bench/test262/REVISION)" &&
  (cd bench && go test -count=1 -v -run '^TestTest262$' -timeout 30m ./test262/) &&
  (cd bench && MOEJS_JIT=1 go test -tags moejs_jit -count=1 -v -run '^TestTest262$' -timeout 30m ./test262/)
python3 "$PROBES/original/audit.py" . --tc39 "$MOEJS_TEST262_DIR" --fs
python3 "$PROBES/original/audit.py" . --jit
```

两个 Test262 构建都必须输出非空的用例数与 pass、fail、skip 统计，并逐项与历史语料比较。语料缺失可能让整个测试跳过并以成功退出。每条有差异的命令要逐项解释，尤其区分 C1、C2、node:fs 和本轮新回归。重跑第 1 节的外部探针，重跑第 2–4 节实际产品入口及已登记变异。不要在完成正式验收时靠跳过老用例获得通过。

### 9.2 交付人可以直接填写的记录

```text
任务及负责边界 =
历史版本 / 本次 BASE / 设计 D / 候选 H / 验证器 V / 最终合入 SHA =
OS、工具链、语料与待测模块路径核对 =
旧版最短失败 / 对照通过 / 新版同例结果 =
证明版本、输入摘要、逃逸、负对照、独立 Oracle、关键状态覆盖 =
冻结向量名称、总数、SHA-256、Atlas、冻结提交 =
真实回放入口、未执行数、首个差异、重复导出与原件检查 =
变异清单、检出用例、存活 / 无效 / 未运行及原因 =
worker 设计、诊断、验证 ID 和安装映射，或注明未使用 =
Legion 必需验证器、实际收据、独立审查与分片结果 =
外部 37 项、V1、48 矩阵、竞态、Test262、跳过和已知差异 =
样本来源与摘要、任务、逐条语义、尾延迟与内存、取消恢复 =
尚不能使用的路径、回退目标、下一位负责人 =
```

**签收标准。** 每个工单对应的历史失败转绿，原通过对照保持通过。T2 提供已核实的设计、真实回放零差异和有效登记清单 100% 检出。每次提交后都核对当前版本的证据。延期项目、未测平台和未获真实样本分别记载。同步 `README.md`、`README.zh_CN.md`、`docs/mochie-js.md`，保留旧交接和原审计为历史。不要把本机地址、凭据、私有拓扑或原始客户数据写入提交。

**回退。** 应用侧继续持有原始数据，只开放已验证的模型名钩子。发现 ID、空值、正文、预算或取消恢复回归时，立即停止受影响的插件路径，回到 Go 直处理或已验证的窄接口。独立消费方的 replace 可切回此前验证过的提交，核对 go list 及相同探针。引擎按工单单独回退并重跑依赖检查，保留反例、历史预期及失败收据。不要把有已知问题的 `2f375b6` 当作完整对象路径的安全兜底。
