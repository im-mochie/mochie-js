package node_test

import (
	"os"
	"testing"

	"github.com/MoeForge/moejs"
	"github.com/MoeForge/moejs/eventloop"
	"github.com/MoeForge/moejs/node"
	"github.com/stretchr/testify/require"
)

func TestBufferUTF16LEAlignment(t *testing.T) {
	mod, err := moejs.Compile("utf16_align.mjs", `import { Buffer } from "node:buffer";
export function run() {
  const b = Buffer.from("A一", "utf16le");
  const aa = Buffer.from("AA", "utf16le");
  const odd = Buffer.from([0x41, 0x00, 0x42]);
  return JSON.stringify({
    hex: b.toString("hex"),
    indexOfNul: b.indexOf("\0", 0, "utf16le"),
    lastIndexOfNul: b.lastIndexOf("\0", undefined, "ucs2"),
    includesNul: b.includes("\0", "utf16le"),
    realChar: b.indexOf("一", 0, "utf16le"),
    rawBytes: b.indexOf(Buffer.from([0, 0])),
    neg3: b.indexOf("A", -3, "utf16le"),
    neg2: b.indexOf("一", -2, "utf16le"),
    neg1: b.indexOf("一", -1, "utf16le"),
    lastNeg1: b.lastIndexOf("一", -1, "utf16le"),
    lastOne: b.lastIndexOf("一", 1, "utf16le"),
    aaOne: aa.indexOf("A", 1, "utf16le"),
    aaLastOne: aa.lastIndexOf("A", 1, "utf16le"),
    oddB: odd.indexOf("B", 0, "utf16le"),
    oddA: odd.indexOf("A", 0, "utf16le"),
  });
}`)
	require.NoError(t, err)
	linked, err := moejs.Link(mod, node.Resolver(func(moejs.Referrer, string) (*moejs.Module, error) {
		return nil, os.ErrNotExist
	}))
	require.NoError(t, err)
	rt := moejs.NewRuntime(moejs.Options{})
	loop, err := eventloop.New(rt, eventloop.Options{})
	require.NoError(t, err)
	api, err := node.InstallLoop(loop, node.Options{})
	require.NoError(t, err)
	defer api.Close()
	hook, err := linked.Hook("run")
	require.NoError(t, err)
	var out moejs.Value
	require.NoError(t, loop.Run(func(rt *moejs.Runtime) error {
		if err := rt.Load(linked); err != nil {
			return err
		}
		var err error
		out, err = rt.Call(hook)
		return err
	}))
	require.Equal(t,
		`{"hex":"4100004e","indexOfNul":-1,"lastIndexOfNul":-1,"includesNul":false,"realChar":2,"rawBytes":1,"neg3":0,"neg2":2,"neg1":-1,"lastNeg1":2,"lastOne":-1,"aaOne":0,"aaLastOne":0,"oddB":-1,"oddA":0}`,
		out.String(),
	)
}
