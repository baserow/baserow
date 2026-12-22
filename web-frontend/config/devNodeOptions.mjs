const LOW_MEMORY_OLD_SPACE_MB = 1024

/**
 * Returns the NODE_OPTIONS for the dev server, capping the heap in low memory
 * mode unless the developer already set their own limit.
 */
export function devNodeOptions(env) {
  const options = env.NODE_OPTIONS || ''
  if (
    env.BASEROW_FRONTEND_LOW_MEMORY !== 'true' ||
    options.includes('--max-old-space-size')
  ) {
    return options
  }
  return `${options} --max-old-space-size=${LOW_MEMORY_OLD_SPACE_MB}`.trim()
}

if (import.meta.main) {
  process.stdout.write(devNodeOptions(process.env))
}
