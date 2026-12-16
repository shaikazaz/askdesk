/// <reference types="node" />
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// Vitest can't send a jsdom File inside FormData as a fetch body ("cannot read the bytes of
// a jsdom Blob", jsdom 31). Upload tests use Node's own File and FormData, as a browser
// would. jsdom's Blob stays, so Vitest leaves these Node files alone.
const nodeForm = await new Response(new URLSearchParams('a=1')).formData()
Object.assign(globalThis, {
  FormData: nodeForm.constructor,
  File: (await import('node:buffer')).File,
})

afterEach(() => cleanup())
