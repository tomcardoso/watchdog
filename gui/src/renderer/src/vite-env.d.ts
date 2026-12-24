/// <reference types="vite/client" />

/** The guide's sections, made from docs/ at build time (electron.vite.config.ts). */
declare module 'virtual:guide' {
  const guide: import('@shared/guide').GuideSection[]
  export default guide
}
