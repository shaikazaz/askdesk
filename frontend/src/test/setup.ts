/// <reference types="node" />
import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterEach } from 'vitest'

// Vitest can't send a jsdom File inside FormData as a fetch body ("cannot read the bytes of
// a jsdom Blob", jsdom 31). Upload tests use Node's own File and FormData, as a browser
// would. jsdom's Blob stays, so Vitest leaves these Node files alone.
// React also calls `new FormData(formElement)` when a form is submitted: Node's FormData
// can't read a form, so the test FormData copies the fields from jsdom's own FormData.
const JsdomFormData = globalThis.FormData
const NodeFormData = (await new Response(new URLSearchParams('a=1')).formData())
  .constructor as typeof FormData

class TestFormData extends NodeFormData {
  constructor(form?: HTMLFormElement, submitter?: HTMLElement | null) {
    super()
    if (form) {
      for (const [key, value] of new JsdomFormData(form, submitter)) {
        if (typeof value === 'string') this.append(key, value)
      }
    }
  }
}

Object.assign(globalThis, { FormData: TestFormData, File: (await import('node:buffer')).File })

afterEach(() => cleanup())

// 9C known issue (Insights test timed out once under load): findBy*/waitFor gave up after
// Testing Library's default 1 s. A cold first render on a busy laptop or CI runner can take
// longer; 5 s keeps real failures (a page that never appears) and stops false ones.
configure({ asyncUtilTimeout: 5000 })

// 9C2 ST5: the chat keeps messages in sessionStorage; every test starts with an empty one.
import { beforeEach } from 'vitest'
beforeEach(() => {
  sessionStorage.clear()
  localStorage.clear() // 9D: the remembered department must not leak from one test to the next
})
