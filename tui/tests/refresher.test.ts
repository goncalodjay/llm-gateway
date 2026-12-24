import { expect, test } from "bun:test"
import { Refresher } from "../src/refresher"

test("a burst of notices reloads at once and then at most once per interval", async () => {
  const starts: number[] = []
  let simultaneous = 0
  const refresher = new Refresher(async () => {
    starts.push(performance.now())
    expect(++simultaneous).toBe(1)
    await Bun.sleep(30)
    simultaneous--
    return true
  }, 100)

  for (let notice = 0; notice < 40; notice++) {
    refresher.request()
    await Bun.sleep(5)
  }
  await Bun.sleep(250)
  refresher.stop()

  const gaps = starts.slice(1).map((start, index) => start - starts[index]!)
  expect(gaps.length).toBeGreaterThanOrEqual(2)
  expect(Math.min(...gaps)).toBeGreaterThanOrEqual(95)
})
