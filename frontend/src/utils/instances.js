export const validInstanceName = value => value.length >= 1 && value.length <= 40 && /^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$/.test(value)
export const validResourceSize = (value, minimum, maximum) => Number.isInteger(value) && Number.isInteger(minimum) && Number.isInteger(maximum) && value >= minimum && value <= maximum
export const instanceOperationUncertain = error => !error?.response || error.response.status === 503
export const instancePayload = ({ name, image_id, cpu_millicores, memory_mib, storage_gib, ssh_enabled = false }) =>
  ({ name, image_id, cpu_millicores, memory_mib, storage_gib, ssh_enabled })
