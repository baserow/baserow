// Native build tools read this once at load and otherwise keep freed memory.
if (process.env.BASEROW_FRONTEND_LOW_MEMORY === 'true') {
  process.env.MIMALLOC_PURGE_DELAY ??= '0'
}
