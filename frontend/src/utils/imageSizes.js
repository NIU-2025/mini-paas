export function formatImageSize(bytes) {
  if (!Number.isSafeInteger(bytes) || bytes < 0) return '—'
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  let value = bytes, unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit++
  }
  return `${Number(value.toFixed(2))} ${units[unit]}`
}

export function imageSizeRef(row) {
  return row.image_digest ? row.image_ref.split('@')[0] + '@' + row.image_digest : row.image_ref
}

export async function loadImageSizes(rows, request, signal) {
  const groups = new Map()
  for (const row of rows) {
    const ref = imageSizeRef(row)
    if (!groups.has(ref)) groups.set(ref, [])
    groups.get(ref).push(row)
  }
  const refs = [...groups.keys()]
  for (let i = 0; i < refs.length && !signal.aborted; i += 8) {
    const batch = refs.slice(i, i + 8)
    let sizes
    try {
      sizes = (await request(batch, signal)).data.sizes
    } catch {
      // Size lookup is optional. Keep all image actions available on failure.
    }
    if (signal.aborted) return
    for (const ref of batch) {
      for (const row of groups.get(ref)) row.size_bytes = sizes?.[ref] ?? null
    }
  }
}
