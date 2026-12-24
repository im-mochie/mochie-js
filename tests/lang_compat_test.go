package tests

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/MoeForge/moejs"
	"github.com/stretchr/testify/require"
)

func TestJSONNumberNegativeZeroParity(t *testing.T) {
	rt := moejs.NewRuntime(moejs.Options{})
	mod, err := moejs.Compile("sign.js", `export function isNegZero(x) { return Object.is(x, -0); }`)
	require.NoError(t, err)
	require.NoError(t, rt.Load(mod))
	hook, err := mod.Hook("isNegZero")
	require.NoError(t, err)

	evalSign := func(v moejs.Value) bool {
		res, err := rt.Call(hook, v)
		require.NoError(t, err)
		g, err := rt.ToGo(res)
		require.NoError(t, err)
		b, ok := g.(bool)
		require.True(t, ok)
		return b
	}

	for _, s := range []string{"-0", "-0.0", "-0e0", "0", "1"} {
		want := strings.HasPrefix(s, "-")
		var x any
		d := json.NewDecoder(strings.NewReader(s))
		d.UseNumber()
		require.NoError(t, d.Decode(&x))

		fromGoVal, err := rt.FromGo(x)
		require.NoError(t, err)
		parsedVal, err := rt.ParseJSONString(s)
		require.NoError(t, err)
		require.Equal(t, want, evalSign(fromGoVal), "FromGo(%s)", s)
		require.Equal(t, want, evalSign(parsedVal), "ParseJSONString(%s)", s)
		rt.ReleaseCallData()
	}
}

func TestFinalSigmaBMPScan(t *testing.T) {
	rt := moejs.NewRuntime(moejs.Options{})
	s, err := moejs.CompileScript("sigma_scan.js", `(() => {
  const cased = [], ignored = [];
  for (let i = 0; i <= 65535; i++) {
    const x = String.fromCharCode(i);
    if (/\p{Case_Ignorable}/u.test(x)) {
      if (("ΑΣ" + x + "Α").toLowerCase()[1] !== "σ") ignored.push(i.toString(16));
    } else if (/\p{Cased}/u.test(x)) {
      if (!(x + "Σ").toLowerCase().endsWith("ς")) cased.push(i.toString(16));
    }
  }
  return JSON.stringify([cased.length, cased.slice(0, 10), ignored.length, ignored.slice(0, 10)]);
})()`)
	require.NoError(t, err)
	out, err := rt.RunScript(s)
	require.NoError(t, err)
	require.Equal(t, `[0,[],0,[]]`, out.String())
}
