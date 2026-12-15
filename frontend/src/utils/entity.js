export function firstDefined(...values) {
  for (const value of values) {
    if (value !== null && value !== undefined) return value
  }
  return undefined
}

export function entityFrom(response, keys = []) {
  const data = response?.data ?? response
  return firstDefined(...keys.map(key => data?.[key]), data) ?? null
}