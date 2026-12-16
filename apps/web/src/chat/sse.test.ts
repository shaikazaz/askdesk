import { describe, expect, it } from 'vitest'
import { readSse } from './sse'

function streamOf(pieces: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const p of pieces) controller.enqueue(typeof p === 'string' ? encoder.encode(p) : p)
      controller.close()
    },
  })
}

async function all(stream: ReadableStream<Uint8Array>) {
  const out = []
  for await (const e of readSse(stream)) out.push(e)
  return out
}

describe('readSse', () => {
  it('reads events split anywhere across network pieces', async () => {
    const text = 'event: meta\ndata: {"a":1}\n\nevent: token\ndata: {"text":"Hi"}\n\n'
    const pieces = text.split('') // one character per piece
    expect(await all(streamOf(pieces))).toEqual([
      { event: 'meta', data: '{"a":1}' },
      { event: 'token', data: '{"text":"Hi"}' },
    ])
  })

  it('keeps a UTF-8 letter that is split between two pieces', async () => {
    const bytes = new TextEncoder().encode('event: token\ndata: {"text":"₹ 500 – fee"}\n\n')
    const cut = bytes.indexOf(0xe2) + 1 // inside the 3-byte "₹"
    const events = await all(streamOf([bytes.slice(0, cut), bytes.slice(cut)]))
    expect(JSON.parse(events[0].data).text).toBe('₹ 500 – fee')
  })

  it('handles CRLF, a CR split from its LF, comments and multi-line data', async () => {
    const events = await all(
      streamOf([': keep-alive\r\n\r\nevent: done\r', '\ndata: line1\r\ndata: line2\r\n\r\n']),
    )
    expect(events).toEqual([{ event: 'done', data: 'line1\nline2' }])
  })

  it('reads a last event that has no blank line after it', async () => {
    expect(await all(streamOf(['event: error\ndata: {}']))).toEqual([{ event: 'error', data: '{}' }])
  })

  it('an event without a name is a "message"', async () => {
    expect(await all(streamOf(['data: x\n\n']))).toEqual([{ event: 'message', data: 'x' }])
  })
})
