import { test } from "node:test"
import { cache } from "./helpers.js"
import { setTimeout } from "node:timers/promises"

test("cached sync", async (t) => {
  const fn = t.mock.fn(() => "foo")

  const getFoo = cache(fn)

  t.assert.equal(fn.mock.callCount(), 0)
  t.assert.deepStrictEqual(getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 1)
  t.assert.deepStrictEqual(getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 1)

  t.assert.deepStrictEqual(await getFoo(), "foo")
})

test("cached async", async (t) => {
  const fn = t.mock.fn(async () => {
    await setTimeout(500)
    return "foo"
  })

  const getFoo = cache(fn)

  t.assert.equal(fn.mock.callCount(), 0)
  t.assert.deepStrictEqual(await getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 1)
  t.assert.deepStrictEqual(await getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 1)

  t.assert.equal(getFoo() instanceof Promise, true)
})

test("cached () => Promise", async (t) => {
  const fn = t.mock.fn(() => {
    return Promise.resolve("foo")
  })

  const getFoo = cache(fn)

  t.assert.equal(fn.mock.callCount(), 0)
  t.assert.deepStrictEqual(await getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 1)
  t.assert.deepStrictEqual(await getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 1)

  t.assert.equal(getFoo() instanceof Promise, true)
})

test("failed async call is retried without an unhandled rejection", async (t) => {
  let calls = 0
  const fn = t.mock.fn(async () => {
    calls++
    if (calls === 1) throw new Error("boom")
    return "foo"
  })

  const getFoo = cache(fn)

  await t.assert.rejects(getFoo(), /boom/)
  t.assert.equal(fn.mock.callCount(), 1)
  t.assert.equal(await getFoo(), "foo")
  t.assert.equal(fn.mock.callCount(), 2)
})
