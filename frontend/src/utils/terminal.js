export const canOpenTerminal = row => row.creation_status === 'created' && row.desired_state === 'running' && row.operation_status === 'idle' && row.pod_ready === true
export const terminalUrl = (location, id) => `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/ws/instances/${id}/terminal`
