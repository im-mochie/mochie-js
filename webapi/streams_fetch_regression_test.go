package webapi_test

import (
	"testing"

	"github.com/MoeForge/moejs"
	"github.com/MoeForge/moejs/eventloop"
	"github.com/MoeForge/moejs/webapi"
	"github.com/stretchr/testify/require"
)

func runWebAPIScript(t *testing.T, source string) string {
	t.Helper()
	rt := moejs.NewRuntime(moejs.Options{})
	loop, err := eventloop.New(rt, eventloop.Options{})
	require.NoError(t, err)
	api, err := webapi.Install(loop, webapi.Options{})
	require.NoError(t, err)
	defer api.Close()
	result := ""
	require.NoError(t, rt.SetGlobal("done", moejs.NativeFunc(func(_ *moejs.Realm, _ moejs.Value, args []moejs.Value) (moejs.Value, error) {
		result = moejs.Arg(args, 0).String()
		return moejs.Undefined(), nil
	})))
	s, err := moejs.CompileScript("regression.js", source)
	require.NoError(t, err)
	require.NoError(t, loop.Run(func(rt *moejs.Runtime) error {
		_, err := rt.RunScript(s)
		return err
	}))
	require.NotEmpty(t, result, "script did not settle")
	return result
}

func TestByteStreamTransferOwnership(t *testing.T) {
	got := runWebAPIScript(t, `(async () => {
  const out = {};
  for (const kind of ["bytes", "default"]) {
    const chunk = new Uint8Array([65, 66]);
    const stream = new ReadableStream({
      type: kind === "bytes" ? "bytes" : undefined,
      start(c) {
        c.enqueue(chunk);
        chunk[0] = 88;
        c.close();
      }
    });
    const first = await stream.getReader().read();
    out[kind] = [chunk.byteLength, first.value === chunk, new TextDecoder().decode(first.value)];
  }
  const raw = new Uint8Array([9, 65, 66, 9]);
  const view = raw.subarray(1, 3);
  const offsetStream = new ReadableStream({
    type: "bytes",
    start(c) { c.enqueue(view); view[0] = 88; c.close(); }
  });
  const offRes = await offsetStream.getReader().read();
  out.offset = [view.byteLength, raw.byteLength, offRes.value.byteOffset, offRes.value.byteLength, new TextDecoder().decode(offRes.value)];

  const dvBuf = new ArrayBuffer(4);
  const dv = new DataView(dvBuf, 1, 2);
  dv.setUint8(0, 65); dv.setUint8(1, 66);
  const dvStream = new ReadableStream({ type: "bytes", start(c) { c.enqueue(dv); c.close(); } });
  const dvRes = await dvStream.getReader().read();
  out.dataview = [dvBuf.byteLength, dvBuf.detached, dvRes.value.byteOffset, dvRes.value.byteLength, new TextDecoder().decode(dvRes.value)];

  let ctrl;
  const pendingStream = new ReadableStream({ type: "bytes", start(c) { ctrl = c; } });
  const pr = pendingStream.getReader().read();
  const c3 = new Uint8Array([65, 66]);
  ctrl.enqueue(c3);
  c3[0] = 88;
  ctrl.close();
  const pRes = await pr;
  out.pending = [c3.byteLength, new TextDecoder().decode(pRes.value)];

  new ReadableStream({
    type: "bytes",
    start(c) {
      try { c.enqueue(new Uint8Array(0)); out.zero = "ok"; }
      catch (e) { out.zero = e.name; }
      c.close();
    }
  });
  return JSON.stringify(out);
})().then(done, e => done("ERROR: " + e))`)

	require.Equal(t,
		`{"bytes":[0,false,"AB"],"default":[2,true,"XB"],"offset":[0,0,1,2,"AB"],"dataview":[0,true,1,2,"AB"],"pending":[0,"AB"],"zero":"TypeError"}`,
		got,
	)
}

func TestRequestBodyTransferAndMatrix(t *testing.T) {
	got := runWebAPIScript(t, `(async () => {
  const url = "https://example.org/submit";
  const post = () => new Request(url, { method: "POST", body: "abc" });
  const out = {};
  for (const method of ["GET", "HEAD", "PUT"]) {
    const input = post();
    try {
      const req = new Request(input, { method });
      out[method] = [req.method, await req.text(), input.bodyUsed];
    } catch (e) {
      out[method] = [e.name, input.bodyUsed];
    }
  }
  const input = post(), stream = input.body;
  const next = new Request(input);
  out.transfer = [stream === input.body, stream === next.body, stream.locked, input.bodyUsed, next.bodyUsed];
  try {
    const reader = stream.getReader();
    out.oldStreamRead = new TextDecoder().decode((await reader.read()).value);
    reader.releaseLock();
  } catch (e) { out.oldStreamRead = e.name; }
  out.newRequestRead = await next.text();

  // With init object preserving body from input Request whose stream was read.
  const input2 = post(), stream2 = input2.body;
  const next2 = new Request(input2, { method: "PUT" });
  out.initTransfer = [stream2 === input2.body, stream2 === next2.body, stream2.locked, await next2.text(), input2.bodyUsed];

  for (const [label, opts] of Object.entries({
    cacheWithoutMode: { cache: "only-if-cached" },
    cacheWithMode: { cache: "only-if-cached", mode: "same-origin" },
    streamWithoutDuplex: { method: "POST", body: new ReadableStream() },
    streamWithDuplex: { method: "POST", body: new ReadableStream(), duplex: "half" }
  })) {
    try { new Request(url, opts); out[label] = "ok"; }
    catch (e) { out[label] = e.name; }
  }

  let badCount = 0;
  for (const state of ["empty", "fresh", "used"]) {
    for (const method of ["GET", "HEAD", "PUT", "POST"]) {
      for (const variant of ["absent", "null", "emptyString", "replacement"]) {
        const req = state === "empty" ? new Request(url, { method: "POST" }) : post();
        if (state === "used") await req.text();
        const init = { method };
        if (variant !== "absent") init.body = variant === "null" ? null : variant === "emptyString" ? "" : "new";
        const expectTypeError =
          ((method === "GET" || method === "HEAD") && (variant === "emptyString" || variant === "replacement")) ||
          (state === "fresh" && (method === "GET" || method === "HEAD") && (variant === "absent" || variant === "null")) ||
          (state === "used" && (variant === "absent" || variant === "null"));
        if (state === "used" && (method === "GET" || method === "HEAD") && (variant === "absent" || variant === "null")) {
          // Per Fetch spec / Node 24: used body + GET/HEAD throws TypeError with bodyUsed=true.
        }
        let ok = true, body = "", used = req.bodyUsed;
        try {
          const result = new Request(req, init);
          body = await result.text();
          used = req.bodyUsed;
        } catch (e) {
          ok = false;
          used = req.bodyUsed;
          if (e.name !== "TypeError") badCount++;
        }
        if (expectTypeError && ok) badCount++;
        if (!expectTypeError && !ok) badCount++;
        if (state === "fresh" && (method === "GET" || method === "HEAD") && (variant === "absent" || variant === "null") && used !== false) badCount++;
      }
    }
  }
  out.matrixBadCount = badCount;
  return JSON.stringify(out);
})().then(done, e => done("ERROR: " + e))`)

	require.Equal(t,
		`{"GET":["TypeError",false],"HEAD":["TypeError",false],"PUT":["PUT","abc",true],"transfer":[true,false,true,true,false],"oldStreamRead":"TypeError","newRequestRead":"abc","initTransfer":[true,false,true,"abc",true],"cacheWithoutMode":"TypeError","cacheWithMode":"ok","streamWithoutDuplex":"TypeError","streamWithDuplex":"ok","matrixBadCount":0}`,
		got,
	)
}

func TestRequestBodyTransferCancelPropagation(t *testing.T) {
	got := runWebAPIScript(t, `(async () => {
  const url = "https://example.org/upload";
  const out = {};

  let seenReason = "";
  const rejectingStream = new ReadableStream({
    cancel(reason) {
      seenReason = reason;
      return Promise.resolve().then(() => { throw new Error("cancel boom: " + reason); });
    }
  });
  const r1 = new Request(url, { method: "POST", body: rejectingStream, duplex: "half" });
  void r1.body;
  const r2 = new Request(r1);
  try {
    await r2.body.cancel("why");
    out.reject = "unexpectedly fulfilled";
  } catch (e) {
    out.reject = [seenReason, e.name, e.message];
  }

  let settled = false;
  const resolvingStream = new ReadableStream({
    cancel(reason) {
      return Promise.resolve().then(() => { settled = reason === "done"; });
    }
  });
  const r3 = new Request(url, { method: "POST", body: resolvingStream, duplex: "half" });
  void r3.body;
  const r4 = new Request(r3);
  const v = await r4.body.cancel("done");
  out.resolve = [settled, v === undefined];

  return JSON.stringify(out);
})().then(done, e => done("ERROR: " + e))`)

	require.Equal(t, `{"reject":["why","Error","cancel boom: why"],"resolve":[true,true]}`, got)
}
