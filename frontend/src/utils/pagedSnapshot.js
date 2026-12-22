// Used only after an administrator explicitly requests a cross-page filter.
export async function readPagedSnapshot(fetchPage, pageSize, isCurrent = () => true) {
  const items = [], seen = new Set()
  for (let page = 1; ; page++) {
    const data = await fetchPage(page)
    if (!isCurrent()) return null
    if (!data || !Array.isArray(data.items) || (data.page != null && data.page !== page)) throw new Error('Invalid page response')
    let added = 0
    for (const item of data.items) {
      if (item.id == null) throw new Error('Missing item ID')
      if (seen.has(item.id)) continue
      seen.add(item.id); items.push(item); added++
    }
    if (data.items.length && !added) throw new Error('Repeated page response')
    if (data.items.length < pageSize || (Number.isInteger(data.total) && page * pageSize >= data.total)) return items
  }
}
