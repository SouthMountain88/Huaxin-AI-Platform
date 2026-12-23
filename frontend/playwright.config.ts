import {defineConfig} from '@playwright/test'

export default defineConfig({
  testDir:'tests/e2e', globalSetup:'./tests/setup.ts',
  workers:1, timeout:100_000,
  expect:{timeout:12_000},
  use:{
    baseURL:'http://127.0.0.1:18283',channel:'chrome',
    viewport:{width:1440,height:960},trace:'off',video:'off',screenshot:'off'
  },
})
