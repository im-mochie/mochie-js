# mochie-js 本地试验与维护决策

2026-12-24 · 本地分支 `mochie-js/pilot` · [上游 ec0de6b](https://github.com/MoeForge/moejs/tree/ec0de6bdb1fb450955bfd2c50950acfff9995cf7)

## 当前选择

在 Mochie 里先验证一个问题。插件能否选择供应商或模型，同时让 Go 保留未授权修改的业务字段？用独立调用方试验，Mochie Connect 的依赖和已安装程序保持原样。核心引擎仍是上游版本，本文的示例规避了一个数据转换问题，其他调用方不会自动受益。

| 维护方案 | 收益 | 代价和退出条件 |
|---|---|---|
| 直接用上游 | 合并成本最低 | 若上游修好关键问题、插件只需少量 Go 适配，回到这一方案 |
| 本地兼容分支，当前选择 | 保留真实缺陷的基线，可分别回放上游和本地改动 | 上游更新先单独验证，再逐项应用仍需要的差异 |
| 独立 Go 模块 | 第三方可直接导入自己的版本 | 根模块、bench、bench/race 及内部导入需要同步迁移。只有要独立分发且长期差异有收益时才值得承担 |

<a id="local"></a>
## 本地接入

在空白的试验目录建一个调用方。将下面完整 Go 代码保存为 main.go，再运行这些命令。请替换本地路径。Go 的 replace 仅在主模块生效。核对 go list 输出指向本地 mochie-js。

```sh
go mod init example.org/mochie-js-check
go mod edit -require=github.com/MoeForge/moejs@v0.2.0-alpha.6
go mod edit -replace=github.com/MoeForge/moejs=/absolute/path/to/mochie-js
go mod tidy
go list -f '{{.Dir}}' github.com/MoeForge/moejs
go run -mod=readonly .
```

```go
package main

import (
	"encoding/json"
	"fmt"
	"github.com/MoeForge/moejs"
)

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	mod, err := moejs.Compile("model.js", `export function selectModel(model) {
   return model === "chat" ? "chat-v2" : model;
 }`)
	check(err)
	hook, err := mod.Hook("selectModel")
	check(err)
	rt := moejs.NewRuntime(moejs.Options{})
	check(rt.Load(mod))
	for _, original := range []string{"chat", "other"} {
		input := map[string]any{
			"model": original, "id": int64(9007199254740993),
			"tags": []string(nil), "extra": json.RawMessage(`{"ok":true}`),
		}
		out, err := rt.Call(hook, moejs.String(original))
		check(err)
		v, err := rt.ToGo(out)
		check(err)
		rt.ReleaseCallData()
		model, ok := v.(string)
		if !ok || (model != "chat-v2" && model != "other") {
			panic("unknown model")
		}
		input["model"] = model
		b, err := json.Marshal(input)
		check(err)
		fmt.Println(string(b))
	}
}
```

本地两次运行路径分别覆盖改名和原样保留。两行输出都应保留长整数和 null。

```json
{"extra":{"ok":true},"id":9007199254740993,"model":"chat-v2","tags":null}
{"extra":{"ok":true},"id":9007199254740993,"model":"other","tags":null}
```

这里使用固定、可信、同步的示例函数。不要把样例当作运行任意第三方代码的完整宿主。生产接入还要设计资源预算、取消处理和实例生命周期。

## 改进顺序

| 顺序 | 负责组件 | 第一个能判定失败的观察 | 通过条件 |
|---|---|---|---|
| 1 | Go 互操作 | 带 RawMessage 的 map 仅读 model，ToGo 后 tags 从 null 变为 [] | 只读保真，写入、删除、嵌套写入真实可见，精确 ID 不因读取无关字段改变 |
| 2 | Web Streams | 字节块入队后改源数组，消费者读到 XB | 字节流读 AB，普通流保留引用行为，覆盖偏移视图和空块 |
| 3 | Fetch | 旧 Request 的流引用能读走新请求正文 | 新请求可用，旧引用遵循代理语义，48 组方法与正文组合符合标准 |
| 4 | 语言和 Node 兼容 | UTF-16LE 搜索跨字符误命中、-0 符号丢失、词尾 Σ 误判 | 保留逐项回归和对照，区分已声明限制，macOS 文件测试使用本机 Node 预期 |
| 5 | Go 宿主与运行时 | 取消后的下一次请求受影响，或结果大小不可控 | 先定义可计量预算与状态隔离策略，再在真实插件上测试，当前没有认定发生串扰 |
| 6 | 性能与接入 | 优化改变输出或拖慢真实插件的尾延迟 | 同一批脱敏请求逐条比语义、P95/P99、分配量与峰值内存，对照直接 Go 实现 |

### Rattle On 的第一个模型

操作集为读取、替换、删除、导出、再次导出。独立 Python 参考模型只从输入及显式写集合生成期望。把缺失、null 和空数组分开。未修改的 Go 整数与已转换为 JS Number 的数分开。最短反例是带 RawMessage 和 nil 切片的对象，只读 model，立刻导出。增加真正写入的对照，防止总是返回原对象的错误实现过关。

模型和独立参考结果一致后冻结向量和 Atlas，实际回放 FromGo → Call → ToGo。用保留所有写入前状态、忽略删除、只读时一律快照等错误版本验证测试能否发现偏差。单独存证模型、实现、测试和运行平台。这里还没有完成形式化证明。

## 来源与发布边界

- 上游来源为 MoeForge/moejs，保留 Git 历史、[Apache 2.0](../LICENSE) 和 [第三方声明](../THIRD_PARTY_NOTICES)。上游名称用于指明来源。修改过的文件各自注明变更。发布时核查每项第三方许可与署名，随二进制保留适用声明。
- 本地副本仅从 upstream 读取。基线是上游标签，不能作为本项目发行版本。不要将上游性能数据归为本地改进。
- 独立发布前确认命名权、仓库归属、问题模板、贡献指南、安全报告渠道和标志资产。当前模板及 SECURITY.md 仍指向上游，只适用于原项目的问题。提议的路径 github.com/im-mochie/mochie-js 尚未注册。
- 未来若迁移模块路径，机械替换与行为修改分别审查。测试根模块及两个嵌套模块，确认 Go 调用方的依赖图只加载一套引擎类型。保留现有构建标签和环境变量兼容性。
